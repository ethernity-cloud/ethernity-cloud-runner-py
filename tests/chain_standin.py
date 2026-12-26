"""A chain of the test's own behind a web3 provider: blocks the test makes,
the wallets' nonces, a pool, contracts modelled in Python, and replicas that
serve the requests, of which one may lag the head, answer every log query
with an empty list or hold no state of a block. A request goes to the replica
`route(method)` names (by default the two in turn). The contracts are
addressed by the fragments of contract/abi/poxAbi.py and keySetAbi.py: a
call or a transaction is decoded from its selector and runs the model's
method of the function's name, whose state is kept block by block.

The test's Clock stands for the steady clock: its sleep moves the time and,
where the chain mines on its own (Chain.every), makes the blocks that time
holds. Nothing listens on a port."""
import copy
import itertools

import requests
import rlp
from eth_abi import decode, encode
from eth_account import Account
from eth_utils import keccak, to_checksum_address
from web3 import Web3
from web3.providers.base import BaseProvider

from ethernity_cloud_runner_py.contract.abi import poxAbi
from ethernity_cloud_runner_py.contract.abi.keySetAbi import (APPROVALS_ABI, KEY_STORE_ABI, POX_APPROVALS_ABI,
                                                             VALIDATOR_REGISTRY_ABI)
from ethernity_cloud_runner_py.ipfs import cid_pointer
from ethernity_cloud_runner_py.state_registry import key_hash

ESTIMATE = 100_000
NOT_HELD = "header not found"


class Revert(Exception):
    """A model's refusal: the reason a call or a transaction reverts with."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def type_of(parameter):
    if parameter["type"].startswith("tuple"):
        return "(" + ",".join(type_of(c) for c in parameter["components"]) + ")" + parameter["type"][5:]
    return parameter["type"]


def signature_of(fragment):
    return f"{fragment['name']}({','.join(type_of(p) for p in fragment['inputs'])})"


# The `data` of an rpc_error that holds none.
NO_DATA = object()


def rpc_error(message, code=-32000, data=NO_DATA):
    """A node's JSON-RPC error answer: its code, its message and, where given, its data (None: "data": null)."""
    error = {"code": code, "message": message}
    if data is not NO_DATA:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": 1, "error": error}


class Clock:
    """The test's steady clock: monotonic() is `now`, and sleep(s) moves it
    and calls each of `waits` with the new time."""

    def __init__(self, start=1_000.0):
        self.now = float(start)
        self.waits = []
        self.slept = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds
        for wait in list(self.waits):
            wait(self.now)


class Replica:
    """A view of the chain: its head is the chain's less `lag`, or `frozen`
    where set; `empty_logs` answers every log query with an empty list,
    `empty_ranges` every one over more than one block, and `hides_pool`
    counts no transaction of the pool in a pending count."""

    def __init__(self, lag=0):
        self.lag = lag
        self.frozen = None
        self.empty_logs = False
        self.empty_ranges = False
        self.hides_pool = False
        # Where set, what the replica answers a log query with in the place of the logs found.
        self.logs_of = None


class Context:
    """What a model's method is given: the models of the state it runs on,
    the sender, the block it runs in and its time, and emit(address, event,
    values) for its logs."""

    def __init__(self, chain, sender, number, timestamp, address, models=None):
        self.chain = chain
        self.models = chain.models if models is None else models
        self.sender = sender
        self.number = number
        self.timestamp = timestamp
        self.address = address
        self.logs = []

    def emit(self, event, values, address=None):
        fragment = self.chain.events[event]
        topics = [keccak(text=signature_of(fragment))]
        kinds, data = [], []
        for parameter, value in zip(fragment["inputs"], values):
            if parameter["indexed"]:
                topics.append(encode([type_of(parameter)], [value]))
            else:
                kinds.append(type_of(parameter))
                data.append(value)
        self.logs.append((address or self.address, topics, encode(kinds, data)))


class Chain:
    """The chain `chain_id`, its genesis at the clock's time. `base_fee` is
    the base fee of each block (None: a chain without one); `every`, where
    set, the seconds between the blocks the clock's sleeps make."""

    def __init__(self, clock, chain_id=8995, base_fee=None):
        self.clock = clock
        self.chain_id = chain_id
        self.base_fee = base_fee
        self.models = {}
        self.functions = {}
        self.events = {}
        self.nonces = {}
        self.pool = {}
        self.receipts = {}
        self.transactions = {}
        self.blocks = []
        self.replicas = [Replica(), Replica()]
        self._turn = itertools.cycle([0, 1])
        self.route = lambda method: next(self._turn)
        self.served = []
        # The blocks (from, to) of each log query, in order.
        self.log_queries = []
        # The contract each eth_call was made of, its address in lower case, in order.
        self.called = []
        # Each is called with the method and the transaction of an eth_call or an eth_estimateGas before it is
        # answered: what it raises the node raises, and an answer it returns (rpc_error) is the node's.
        self.call_hooks = []
        # Each is called with the method and the params of every request but eth_chainId before it is answered:
        # what it raises the node raises, and an answer it returns (rpc_error) is the node's.
        self.request_hooks = []
        self.sent = []
        # Each is called with the transaction's hash and the count of its hand-overs before it is taken; it
        # raises what the node raises or returns a JSON-RPC error, and None takes it.
        self.send_hooks = []
        # What another party does in the next block: (contract, sender, method of its model, arguments).
        self.actions = []
        # How many raw transactions the node takes and answers with a read time-out.
        self.lost_answers = 0
        # The node's error answers to raw transactions, in order.
        self.refusals = []
        self.every = None
        self._last_auto = clock.now
        clock.waits.append(self._auto)
        for abi in (poxAbi.POX_ABI, poxAbi.TOKEN_ABI, poxAbi.PRICING_ABI, poxAbi.READER_ABI, poxAbi.MATCHING_ABI,
                    poxAbi.MATCH_READER_ABI, poxAbi.REGISTRY_ABI, poxAbi.STATE_REGISTRY_ABI, POX_APPROVALS_ABI,
                    APPROVALS_ABI, VALIDATOR_REGISTRY_ABI, KEY_STORE_ABI):
            for fragment in abi:
                if fragment["type"] == "function":
                    self.functions.setdefault(keccak(text=signature_of(fragment))[:4], fragment)
                else:
                    self.events[fragment["name"]] = fragment
        self._block([], [])

    # ---- the chain ----

    def deploy(self, address, model):
        self.models[address.lower()] = model
        self.blocks[-1]["state"] = copy.deepcopy(self.models)
        return model

    @property
    def head(self):
        return self.blocks[-1]["number"]

    def _block(self, hashes, logs):
        number = len(self.blocks)
        timestamp = int(self.clock.now)
        if self.blocks and timestamp <= self.blocks[-1]["timestamp"]:
            timestamp = self.blocks[-1]["timestamp"] + 1
        self.blocks.append({"number": number, "timestamp": timestamp, "base_fee": self.base_fee,
                            "hashes": hashes, "logs": logs, "state": copy.deepcopy(self.models),
                            "nonces": dict(self.nonces)})

    def mine(self, count=1):
        """Makes `count` blocks, each holding the pool's transactions of the
        next nonce of each sender, in nonce order, whose fee is not below its
        base fee."""
        for _ in range(count):
            number = len(self.blocks)
            timestamp = max(int(self.clock.now), self.blocks[-1]["timestamp"] + 1)
            hashes, logs = [], []
            progressed = True
            while progressed:
                progressed = False
                for transaction_hash, tx in sorted(self.pool.items(), key=lambda item: item[1]["nonce"]):
                    if tx["nonce"] != self.nonces.get(tx["sender"], 0):
                        continue
                    if self.base_fee is not None and tx["max_fee"] is not None and tx["max_fee"] < self.base_fee:
                        continue
                    del self.pool[transaction_hash]
                    self._execute(transaction_hash, tx, number, timestamp, len(hashes), logs)
                    hashes.append(transaction_hash)
                    progressed = True
            for transaction_hash, tx in list(self.pool.items()):
                if tx["nonce"] < self.nonces.get(tx["sender"], 0):
                    del self.pool[transaction_hash]
            for address, sender, method, arguments in self.actions:
                context = Context(self, sender.lower(), number, timestamp, address)
                getattr(self.models[address.lower()], method)(context, *arguments)
                for log_address, topics, data in context.logs:
                    logs.append({"address": to_checksum_address(log_address),
                                 "topics": ["0x" + t.hex() for t in topics], "data": "0x" + data.hex(),
                                 "blockNumber": hex(number), "transactionHash": "0x" + "00" * 32,
                                 "transactionIndex": "0x0", "blockHash": "0x" + keccak(text=str(number)).hex(),
                                 "logIndex": hex(len(logs)), "removed": False})
            self.actions = []
            self._block(hashes, logs)
            self.blocks[-1]["timestamp"] = timestamp

    def _execute(self, transaction_hash, tx, number, timestamp, index, block_logs):
        self.nonces[tx["sender"]] = tx["nonce"] + 1
        saved = copy.deepcopy(self.models)
        status, logs = 1, []
        try:
            _, logs = self._run(self.models, tx["sender"], tx["to"], tx["data"], number, timestamp)
        except Revert:
            # The models keep their identity: a test holds them.
            for address, model in self.models.items():
                model.__dict__ = saved[address].__dict__
            status = 0
        receipt_logs = []
        for address, topics, data in logs:
            entry = {"address": to_checksum_address(address), "topics": ["0x" + t.hex() for t in topics],
                     "data": "0x" + data.hex(), "blockNumber": hex(number), "transactionHash": transaction_hash,
                     "transactionIndex": hex(index), "blockHash": "0x" + keccak(text=str(number)).hex(),
                     "logIndex": hex(len(block_logs)), "removed": False}
            receipt_logs.append(entry)
            block_logs.append(entry)
        self.receipts[transaction_hash] = {
            "transactionHash": transaction_hash, "blockNumber": hex(number), "status": hex(status),
            "blockHash": "0x" + keccak(text=str(number)).hex(), "transactionIndex": hex(index),
            "from": to_checksum_address(tx["sender"]), "to": to_checksum_address(tx["to"]), "logs": receipt_logs,
            "gasUsed": hex(ESTIMATE), "cumulativeGasUsed": hex(ESTIMATE), "contractAddress": None,
            "logsBloom": "0x" + "00" * 256, "type": "0x0", "effectiveGasPrice": "0x1"}

    def _run(self, models, sender, to, data, number, timestamp):
        model = models.get(to.lower())
        fragment = self.functions.get(bytes(data[:4]))
        if model is None or fragment is None or not hasattr(model, fragment["name"]):
            raise Revert("no such function")
        arguments = decode([type_of(p) for p in fragment["inputs"]], bytes(data[4:]))
        context = Context(self, sender, number, timestamp, to, models)
        values = getattr(model, fragment["name"])(context, *arguments)
        kinds = [type_of(p) for p in fragment["outputs"]]
        return encode(kinds, list(values or [])), context.logs

    def _auto(self, now):
        if self.every is None:
            return
        while now - self._last_auto >= self.every:
            self._last_auto += self.every
            self.mine()

    # ---- what the test reads ----

    def model(self, address):
        return self.models[address.lower()]

    def provider(self):
        return StandInProvider(self)

    def web3(self):
        return Web3(self.provider())


def _decoded(raw):
    """(sender, nonce, to, data, maxFeePerGas or None) of a signed transaction."""
    sender = Account.recover_transaction(raw).lower()
    if raw[0] == 2:
        fields = rlp.decode(raw[1:])
        return sender, int.from_bytes(fields[1], "big"), "0x" + fields[5].hex(), fields[7], \
            int.from_bytes(fields[3], "big")
    fields = rlp.decode(raw)
    return sender, int.from_bytes(fields[0], "big"), "0x" + fields[3].hex(), fields[5], None


class StandInProvider(BaseProvider):
    """The provider of a Chain: each request answered by the replica the
    chain's route names; chain.served keeps (method, replica)."""

    def __init__(self, chain):
        super().__init__()
        self.chain = chain

    def is_connected(self, show_traceback=False):
        return True

    @staticmethod
    def _answer(result):
        return {"jsonrpc": "2.0", "id": 1, "result": result}

    @staticmethod
    def _error(message, code=-32000, data=None):
        error = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        return {"jsonrpc": "2.0", "id": 1, "error": error}

    def _refused(self, message):
        """The node's error answer to a raw transaction, kept in chain.refusals."""
        self.chain.refusals.append(message)
        return self._error(message)

    @staticmethod
    def _matches(logged, wanted):
        """Whether a log's topics answer a query's: each wanted position None or holding the logged topic."""
        for i, want in enumerate(wanted):
            if want is None:
                continue
            if i >= len(logged) or logged[i].lower() not in [w.lower() for w in (want if isinstance(want, list)
                                                                                  else [want])]:
                return False
        return True

    def _head(self, replica):
        chain = self.chain
        return replica.frozen if replica.frozen is not None else max(0, chain.head - replica.lag)

    def _number(self, tag, replica):
        if tag in ("latest", "pending", "safe"):
            return self._head(replica)
        if tag == "finalized":
            return max(0, self._head(replica) - 8)
        if tag == "earliest":
            return 0
        return int(tag, 16) if isinstance(tag, str) else int(tag)

    def make_request(self, method, params):
        chain = self.chain
        if method == "eth_chainId":
            return self._answer(hex(chain.chain_id))
        for hook in list(chain.request_hooks):
            answer = hook(method, params)
            if answer is not None:
                return answer
        index = chain.route(method)
        replica = chain.replicas[index]
        chain.served.append((method, index))
        head = self._head(replica)
        if method == "eth_blockNumber":
            return self._answer(hex(head))
        if method == "eth_getBlockByNumber":
            number = self._number(params[0], replica)
            if number > head:
                return self._answer(None)
            block = chain.blocks[number]
            answer = {"number": hex(number), "timestamp": hex(block["timestamp"]),
                      "hash": "0x" + keccak(text=str(number)).hex(),
                      "parentHash": "0x" + keccak(text=str(number - 1)).hex(), "extraData": "0x",
                      "gasLimit": hex(30_000_000), "gasUsed": "0x0", "miner": "0x" + "00" * 20,
                      "transactions": [], "difficulty": "0x0"}
            if block["base_fee"] is not None:
                answer["baseFeePerGas"] = hex(block["base_fee"])
            return self._answer(answer)
        if method == "eth_getTransactionCount":
            account = params[0].lower()
            if params[1] == "pending":
                count = chain.blocks[head]["nonces"].get(account, 0)
                while not replica.hides_pool and any(
                        tx["sender"] == account and tx["nonce"] == count for tx in chain.pool.values()):
                    count += 1
                return self._answer(hex(count))
            number = self._number(params[1], replica)
            if number > head:
                return self._error(NOT_HELD)
            return self._answer(hex(chain.blocks[number]["nonces"].get(account, 0)))
        if method in ("eth_call", "eth_estimateGas"):
            tag = params[1] if len(params) > 1 else "latest"
            number = self._number(tag, replica)
            if number > head:
                return self._error(NOT_HELD)
            block = chain.blocks[number]
            tx = params[0]
            if method == "eth_call":
                chain.called.append(tx["to"].lower())
            for hook in list(chain.call_hooks):
                answer = hook(method, tx)
                if answer is not None:
                    return answer
            data = bytes.fromhex((tx.get("data") or tx.get("input"))[2:])
            sender = (tx.get("from") or "0x" + "00" * 20).lower()
            try:
                output, _ = chain._run(copy.deepcopy(block["state"]), sender, tx["to"], data, number + 1,
                                       block["timestamp"])
            except Revert as revert:
                reason = "0x08c379a0" + encode(["string"], [revert.reason]).hex()
                return self._error(f"execution reverted: {revert.reason}", 3, reason)
            if method == "eth_estimateGas":
                return self._answer(hex(ESTIMATE))
            return self._answer("0x" + output.hex())
        if method == "eth_sendRawTransaction":
            raw = bytes.fromhex(params[0][2:])
            transaction_hash = "0x" + keccak(raw).hex()
            handed = sum(1 for h in chain.sent if h == transaction_hash)
            chain.sent.append(transaction_hash)
            for hook in list(chain.send_hooks):
                answer = hook(transaction_hash, handed)
                if answer is not None:
                    return answer
            sender, nonce, to, data, max_fee = _decoded(raw)
            if transaction_hash in chain.pool:
                return self._refused("already known")
            if nonce < chain.nonces.get(sender, 0):
                return self._refused("nonce too low")
            for held_hash, held in list(chain.pool.items()):
                if held["sender"] == sender and held["nonce"] == nonce:
                    if max_fee is not None and held["max_fee"] is not None and max_fee * 10 >= held["max_fee"] * 11:
                        del chain.pool[held_hash]
                    else:
                        return self._refused("replacement transaction underpriced")
            chain.pool[transaction_hash] = {"sender": sender, "nonce": nonce, "to": to, "data": data,
                                            "max_fee": max_fee, "raw": raw}
            chain.transactions[transaction_hash] = chain.pool[transaction_hash]
            if chain.lost_answers:
                chain.lost_answers -= 1
                raise requests.exceptions.ReadTimeout("Read timed out.")
            return self._answer(transaction_hash)
        if method == "eth_getTransactionReceipt":
            receipt = chain.receipts.get(params[0])
            if receipt is None or int(receipt["blockNumber"], 16) > head:
                return self._answer(None)
            return self._answer(receipt)
        if method == "eth_getLogs":
            query = params[0]
            low = self._number(query.get("fromBlock", "latest"), replica)
            high = min(self._number(query.get("toBlock", "latest"), replica), head)
            chain.log_queries.append((low, high))
            if replica.empty_logs or (replica.empty_ranges and high > low):
                return self._answer([])
            addresses = query.get("address")
            addresses = [addresses] if isinstance(addresses, str) else (addresses or [])
            topics = query.get("topics") or []
            found = []
            for number in range(low, high + 1):
                for log in chain.blocks[number]["logs"]:
                    if addresses and log["address"].lower() not in [a.lower() for a in addresses]:
                        continue
                    if self._matches(log["topics"], topics):
                        found.append(log)
            return self._answer(found if replica.logs_of is None else replica.logs_of(found))
        if method == "eth_gasPrice":
            return self._answer(hex(1))
        raise AssertionError(f"unexpected request {method} {params}")


# ---- the contracts ----

class Token:
    """The token: balances, allowances, transferFrom for the PoX and faucet()."""

    def __init__(self, faucet_amount=1000 * 10 ** 18):
        self.balances = {}
        self.allowances = {}
        self.faucet_amount = faucet_amount

    def balanceOf(self, context, account):
        return [self.balances.get(account.lower(), 0)]

    def allowance(self, context, owner, spender):
        return [self.allowances.get((owner.lower(), spender.lower()), 0)]

    def approve(self, context, spender, amount):
        self.allowances[(context.sender, spender.lower())] = amount
        return [True]

    def faucet(self, context):
        self.balances[context.sender] = self.balances.get(context.sender, 0) + self.faucet_amount
        return [True]

    def pull(self, owner, spender, amount):
        owner, spender = owner.lower(), spender.lower()
        if self.allowances.get((owner, spender), 0) < amount or self.balances.get(owner, 0) < amount:
            raise Revert("token transfer failed")
        self.allowances[(owner, spender)] -= amount
        self.balances[owner] -= amount


class Pox:
    """The PoX's requests, orders and ledger, with the views and sends the
    runner makes; place(node, request) is a node's placement."""

    def __init__(self, token_address, named=None):
        self.token_address = token_address
        self.named = dict(named or {})
        self.requests = []
        self.orders = []
        self.ledger = {}
        self.version = "2.0"
        self.suites = 2
        # The escrow of every add where set; else the PoX's arithmetic over the fees below.
        self.escrow_wei = 10 ** 18
        self.network_fee, self.validator_fee = 5, 2
        # (template fee, securelock fee) by (field 2, field 1) of metadata1.
        self.publisher = {}
        self.gflops_default = 400
        # The chain fee of chainFeeOf: a fixed fee and its serving gas; the arguments each call was asked.
        self.chain_fee, self.serving_gas = 3 * 10 ** 15, 1_500_000
        self.fees_asked = Kept()
        # Per node: (recordInForce, bonded, paused, offers).
        self.nodes = {}
        # endTerms(): bondPerOffer, noticeSeconds, judgingSeconds, unbondSeconds, graceSeconds.
        self.end_terms = [20 * 10 ** 18, 600, 604_800, 691_200, 600]
        # The time of each order's notice, and each order's verdictOf (word, judgedAt).
        self.notices = {}
        self.verdicts = {}
        # Each order's gasPriceCapWei (orderTerms' fourth value).
        self.gas_cap = 2_000_000
        # The DP requests, by id: each offer's resources (the struct Resources), its tip per CU-hour and
        # whether it is AVAILABLE.
        self.offers = []

    def offer(self, resources, tip=10 ** 15, available=True):
        """A node's offer, the next DP request."""
        self.offers.append({"resources": tuple(resources), "tip": tip, "available": available})

    def _getDPRequestsCount(self, context):
        return [len(self.offers)]

    def NETWORK_FEE_PERCENT(self, context):
        return [self.network_fee]

    def VALIDATOR_FEE_PERCENT(self, context):
        return [self.validator_fee]

    def _publisher(self, metadata1):
        fields = metadata1.split(":")
        key = (fields[2] if len(fields) > 2 else "", fields[1] if len(fields) > 1 else "")
        return self.publisher.get(key, (0, 0))

    def publisherFees(self, context, metadata1):
        return list(self._publisher(metadata1))

    def chainFeeOf(self, context, relays, hours, gas_level, session, commits, new_keys):
        self.fees_asked.append((relays, hours, gas_level, session, commits, new_keys))
        return [self.chain_fee, 2_000_000, self.serving_gas]

    def nodeTermsOf(self, context, node):
        in_force, bonded, paused, _ = self.nodes.get(node.lower(), (False, False, False, []))
        return [in_force, bonded, 0, 0, in_force, 0, 0, paused]

    def recordOf(self, context, node):
        offers = self.nodes.get(node.lower(), (False, False, False, []))[3]
        return [0, 0, 0, 1, bool(offers), 0, b"\x00" * 32, list(offers)]

    def escrow_of(self, bid, max_gflops, hours, metadata1):
        if self.escrow_wei is not None:
            return self.escrow_wei
        work = bid * (max_gflops or self.gflops_default) * hours // 100
        template, securelock = self._publisher(metadata1)
        return (work + work * self.network_fee // 100 + work * self.validator_fee // 100 + work * template // 100
                + work * securelock // 100 + self.chain_fee)

    def _token(self, context):
        return context.models[self.token_address.lower()]

    def VERSION(self, context):
        return [self.version]

    def erc20Address(self, context):
        return [self.token_address]

    def suitesAdmitted(self, context):
        return [self.suites]

    def _named(self, key):
        return [self.named.get(key, "0x" + "00" * 20)]

    def imageRegistryAddress(self, context):
        return self._named("image_registry")

    def stateRegistryAddress(self, context):
        return self._named("state_registry")

    def approvalsAddress(self, context):
        return self._named("approvals")

    def matchingAddress(self, context):
        return self._named("matching")

    def pricingAddress(self, context):
        return self._named("pricing")

    def readerAddress(self, context):
        return self._named("reader")

    def reservationBrokerAddress(self, context):
        return self._named("reservation_broker")

    def balanceOfLedger(self, context, account):
        return [self.ledger.get(account.lower(), 0)]

    def _getDORequestsCount(self, context):
        return [len(self.requests)]

    def _request(self, request_id):
        if request_id >= len(self.requests):
            raise Revert("The request id does not exist")
        return self.requests[request_id]

    def _getDORequest(self, context, request_id):
        r = self._request(request_id)
        return [r["owner"], 1, 1, 1, 1, r["hours"], 0, r["status"]]

    def getDORequestStamp(self, context, request_id):
        r = self._request(request_id)
        return [1, 1, 1, 1, r["hours"] * 3600, 1, r["created_at"], r["created_block"], b"\x00" * 22, r["status"]]

    def escrowOf(self, context, request_id):
        return [self.requests[request_id]["escrow"] if request_id < len(self.requests) else 0]

    def addDORequestV2(self, context, resources, max_gflops, duration, instances, bid, relays, gas_level, commits,
                       new_keys, metadata1, metadata2, metadata3, metadata4):
        escrow = self.escrow_of(bid, max_gflops, duration, metadata1)
        taken = min(self.ledger.get(context.sender, 0), escrow)
        self.ledger[context.sender] = self.ledger.get(context.sender, 0) - taken
        if escrow - taken:
            self._token(context).pull(context.sender, context.address, escrow - taken)
        request_id = len(self.requests)
        self.requests.append({"owner": to_checksum_address(context.sender), "hours": duration, "status": 0,
                              "created_at": context.timestamp, "created_block": context.number, "escrow": escrow,
                              "strings": (metadata1, metadata2, metadata3, metadata4), "bid": bid,
                              "taken": taken, "arguments": (resources, max_gflops, duration, instances, bid, relays,
                                                            gas_level, commits, new_keys)})
        context.emit("_addDORequestEV", [context.sender, request_id])
        context.emit("DORequestData", [request_id, metadata1, metadata2, metadata3, metadata4])
        return [request_id]

    def orderOfDORequest(self, context, request_id):
        if request_id >= len(self.requests):
            return [False, 0]
        r = self.requests[request_id]
        return [r["status"] == 1, r.get("order", 0)]

    def _order(self, order_id):
        if order_id >= len(self.orders):
            raise Revert("The order id does not exist")
        return self.orders[order_id]

    def _getOrder(self, context, order_id):
        o = self._order(order_id)
        return [o["owner"], o["node"], o["request"], 0, o["status"]]

    def getOrderStatus(self, context, order_id):
        return [self._order(order_id)["status"]]

    def orderPlacedAt(self, context, order_id):
        return [self.orders[order_id]["placed_at"] if order_id < len(self.orders) else 0]

    def orderApprovedAt(self, context, order_id):
        return [self.orders[order_id]["approved_at"] if order_id < len(self.orders) else 0]

    def orderDeclared(self, context, order_id):
        return [0, 0, self.orders[order_id].get("start_timeout", 900)] if order_id < len(self.orders) else [0, 0, 0]

    def settlementOutcome(self, context, order_id):
        return [self.orders[order_id]["outcome"] if order_id < len(self.orders) else 0]

    def _of(self, order_id, key, default=0):
        return self.orders[order_id].get(key, default) if order_id < len(self.orders) else default

    def orderStartedAt(self, context, order_id):
        return [self._of(order_id, "started_at")]

    def orderResultAt(self, context, order_id):
        return [self._of(order_id, "result_at"), self._of(order_id, "result_block")]

    def orderResultDigest(self, context, order_id):
        return [self._of(order_id, "digest", b"\x00" * 32)]

    @staticmethod
    def _session_status(o):
        """The status of an order's session: 0 before its start; 3 once the order is CLOSED, CANCELED or
        terminated; 2 once a close row closed its inputs; 1 while it runs."""
        if not o.get("started_at"):
            return 0
        if o.get("status") in (2, 3) or o.get("terminated_at"):
            return 3
        return 2 if o.get("inputs_closed") else 1

    def sessionOf(self, context, order_id):
        """The order's session: its task wallet, start, status, the count, the last block and the head of each
        direction's rows (the rows of a session the node started with start_session, else the order's
        `outputs` and `output_head`), lastOutputAt and the rows its purchase admits."""
        o = self.orders[order_id] if order_id < len(self.orders) else {}
        rows = o.get("session") or {}
        return [o.get("task_wallet", "0x" + "00" * 20), o.get("started_at", 0), o.get("start_block", 0),
                self._session_status(o), rows.get("outputs", o.get("outputs", 0)), rows.get("inputs", 0),
                rows.get("last_output_block", 0), rows.get("last_input_block", 0), o.get("last_output_at", 0),
                rows.get("admitted", 0), rows.get("output_head", o.get("output_head", b"\x00" * 32)),
                rows.get("input_head", b"\x00" * 32), o.get("node", "0x" + "00" * 20),
                o.get("owner", "0x" + "00" * 20)]

    def getDORequestImages(self, context, request_id):
        """The request's images: no indexes or key in this model, whether it is a session's (its metadata3's
        prefix v4s, or `session`), its pinned node."""
        r = self._request(request_id)
        session = r.get("session", str(r["strings"][2]).startswith("v4s:"))
        return [0, 0, b"\x00" * 32, session, r["strings"][3] or "0x" + "00" * 20]

    def start_session(self, context, order_id, task_wallet, attestation, admitted):
        """The node's start of the order's session with `task_wallet` and `attestation`, its purchase admitting
        `admitted` rows in each direction, as the PoX's start leaves it: the output head the start head
        (keccak256(abi.encode("PoxSessions.start", chainId, pox, orderId, taskWallet,
        keccak256(attestation)))), the input head 32 zero bytes, the last blocks of both directions the start's,
        SessionStarted."""
        self.start(context, order_id, task_wallet)
        head = keccak(encode(["string", "uint256", "address", "uint256", "address", "bytes32"],
                             ["PoxSessions.start", context.chain.chain_id, to_checksum_address(context.address),
                              order_id, to_checksum_address(task_wallet), keccak(bytes(attestation))]))
        self.orders[order_id]["session"] = {"outputs": 0, "inputs": 0, "last_output_block": context.number,
                                            "last_input_block": context.number, "admitted": admitted,
                                            "output_head": head, "input_head": b"\x00" * 32}
        context.emit("SessionStarted", [order_id, task_wallet, bytes(attestation)])
        return []

    def output_row(self, context, order_id, row, signature):
        """The node's output row `row` with `signature`, as the PoX's addOutput leaves it: the row at the next
        position below the purchase, the output head folded over it, the block and the time of the last output
        row, OutputRow."""
        o = self._order(order_id)
        rows = o["session"]
        if rows["outputs"] >= rows["admitted"]:
            raise Revert("rows above the purchase")
        context.emit("OutputRow", [order_id, rows["outputs"], rows["last_output_block"], rows["output_head"],
                                   bytes(row), bytes(signature)])
        rows["output_head"] = keccak(rows["output_head"] + keccak(bytes(row)))
        rows["outputs"] += 1
        rows["last_output_block"] = context.number
        o["last_output_at"] = context.timestamp
        return []

    def addInput(self, context, order_id, row):
        """The PoX's addInput: its refusals in their order (Ethernity20.sol), "session inputs closed", "session not
        running", "allowed only for the order's requester", "rows above the purchase", "row invalid" (no byte or
        more than 512), and for a row whose first byte is 0x02 "close row invalid" unless it is 9 or 13 bytes whose
        bytes 1 to 8 are the order, each before anything is logged or written; the row at the next position, the
        input head folded over it, InputRow; the close row alone closes the session's inputs and records its
        block's time (orderCloseRowAt)."""
        o = self.orders[order_id] if order_id < len(self.orders) else {}
        status = self._session_status(o)
        if status == 2:
            raise Revert("session inputs closed")
        if status != 1:
            raise Revert("session not running")
        if o["owner"].lower() != context.sender:
            raise Revert("allowed only for the order's requester")
        rows = o["session"]
        if rows["inputs"] >= rows["admitted"]:
            raise Revert("rows above the purchase")
        row = bytes(row)
        if not 1 <= len(row) <= 512:
            raise Revert("row invalid")
        close = row[0] == 0x02
        if close and (len(row) not in (9, 13) or int.from_bytes(row[1:9], "big") != order_id):
            raise Revert("close row invalid")
        position = rows["inputs"]
        context.emit("InputRow", [order_id, position, rows["last_input_block"], rows["input_head"], row])
        rows["input_head"] = keccak(rows["input_head"] + keccak(row))
        rows["inputs"] += 1
        rows["last_input_block"] = context.number
        if close:
            o["inputs_closed"] = True
            o["close_row_at"] = context.timestamp
        return [position]

    def orderCloseRowAt(self, context, order_id):
        """The block time of the order's close row: 0 for an order with none and for an unknown one."""
        return [self._of(order_id, "close_row_at")]

    def orderTerminatedAt(self, context, order_id):
        return [self._of(order_id, "terminated_at")]

    def orderTerms(self, context, order_id):
        return [10 ** 18, 100, self.chain_fee, self.gas_cap, 1_500_000, 10 ** 18]

    def endTerms(self, context):
        return list(self.end_terms)

    def verdictOf(self, context, order_id):
        return list(self.verdicts.get(order_id, (0, 0)))

    def _due(self, context, order_id):
        """The PoX's deadline of a live order (_due): with no start, the second after its approval plus its
        start time-out; else the earlier of its end and its termination, plus the pricing's epoch."""
        o = self._order(order_id)
        if o["status"] not in (0, 1):
            raise Revert("order not live")
        epoch = context.models[self.named["pricing"].lower()].values[10]
        if o.get("started_at") or o["status"] == 0:
            due = o["placed_at"] + self.requests[o["request"]]["hours"] * 3600 + epoch
            if o.get("terminated_at") and o["terminated_at"] + epoch < due:
                due = o["terminated_at"] + epoch
            return due
        return o["approved_at"] + o.get("start_timeout", 900) + 1

    def _overdue(self, context, order_id):
        """_requireOverdue: the deadline, and a session's row judged first and held while a verdict is."""
        due, o = self._due(context, order_id), self._order(order_id)
        if context.timestamp < due:
            raise Revert("order not yet expired")
        if o["status"] == 1 and o.get("last_output_at"):
            if context.timestamp < due + self.end_terms[2]:
                raise Revert("order to be judged")
            approvals = context.models.get(self.named.get("approvals", "").lower())
            if approvals is not None and order_id in approvals.held:
                raise Revert("verdict held")
        return due

    def _base_fee(self, context):
        return context.models[self.named["pricing"].lower()].base_fee

    def notice(self, context, order_id):
        due = self._overdue(context, order_id)
        if self.end_terms[2] and context.timestamp >= due + self.end_terms[2]:
            raise Revert("late end")
        if not self._base_fee(context):
            raise Revert("no notice on this chain")
        if self.notices.get(order_id, 0) >= due:
            raise Revert("order noticed")
        self.notices[order_id] = context.timestamp
        context.emit("OrderNoticed", [order_id, context.sender])
        return []

    def expire(self, context, order_id):
        due = self._overdue(context, order_id)
        late = self.end_terms[2] and context.timestamp >= due + self.end_terms[2]
        noticed = self.notices.get(order_id, 0)
        if not late and self._base_fee(context) and (noticed < due or context.timestamp < noticed + self.end_terms[1]):
            raise Revert("notice required")
        o = self._order(order_id)
        o["status"], o["outcome"] = 3, 3
        refund = self.requests[o["request"]]["escrow"]
        self.ledger[o["owner"].lower()] = self.ledger.get(o["owner"].lower(), 0) + refund
        context.emit("OrderExpired", [order_id, refund])
        return []

    def terminateOrder(self, context, order_id):
        o = self._order(order_id)
        if o["owner"].lower() != context.sender:
            raise Revert("allowed only for downer")
        if o["status"] != 1:
            raise Revert("order must be processing")
        if o.get("terminated_at"):
            raise Revert("already terminated")
        o["terminated_at"] = context.timestamp
        return []

    def reclaim(self, context, order_id):
        o = self._order(order_id)
        if o["status"] != 2 or o["outcome"] != 0:
            raise Revert("order not closed")
        if not self.end_terms[2]:
            raise Revert("reclaim not set")
        if context.timestamp < o["result_at"] + self.end_terms[2]:
            raise Revert("order not yet reclaimable")
        approvals = context.models.get(self.named.get("approvals", "").lower())
        if approvals is not None and order_id in approvals.held:
            raise Revert("verdict held")
        o["outcome"] = 5
        refund = self.requests[o["request"]]["escrow"]
        self.ledger[o["owner"].lower()] = self.ledger.get(o["owner"].lower(), 0) + refund
        context.emit("OrderReclaimed", [order_id, refund])
        return []

    def withdraw(self, context, amount):
        if self.ledger.get(context.sender, 0) < amount:
            raise Revert("ledger balance exceeded")
        self.ledger[context.sender] -= amount
        token = self._token(context)
        token.balances[context.sender] = token.balances.get(context.sender, 0) + amount
        return []

    def judge(self, context, order_id, word, outcome):
        """The validators' verdict: the word, the outcome, and a LIVE refund's CANCELED of a running order."""
        o = self._order(order_id)
        self.verdicts[order_id] = (word & 0xFFFFFF, context.timestamp)
        o["outcome"] = outcome
        if o["status"] == 1:
            o["status"] = 3
        return []

    def start(self, context, order_id, task_wallet):
        """The node's start of the order's session."""
        o = self._order(order_id)
        if o["status"] != 1 or o.get("started_at"):
            raise Revert("order not live")
        o["started_at"], o["start_block"], o["task_wallet"] = context.timestamp, context.number, task_wallet
        return []

    def refuse_commit(self, context, order_id, enclave, key, position):
        """A record of output row `position` of the order that the registry refused: CommitRefused."""
        context.emit("CommitRefused", [order_id, enclave, bytes(key), position])
        return []

    def post_result(self, context, order_id, stored):
        """The node's _addResultToOrderV2: the order CLOSED with the result's time, block and digest, and
        OrderResult logging the stored result's bytes."""
        o = self._order(order_id)
        if o["status"] != 1:
            raise Revert("order must be processing")
        o["status"], o["result_at"], o["result_block"] = 2, context.timestamp, context.number
        o["digest"] = keccak(stored)
        context.logs.append((context.address, [keccak(text="OrderResult(uint256,string)"),
                                               int(order_id).to_bytes(32, "big")], encode(["bytes"], [stored])))
        return []

    def add_request(self, context, owner, hours, strings, order_id):
        """A request of `owner` for `hours` whose strings are `strings`, BOOKED by order `order_id`, logged as an
        add logs it (_addDORequestEV, DORequestData)."""
        request_id = len(self.requests)
        self.requests.append({"owner": to_checksum_address(owner), "hours": hours, "status": 1,
                              "created_at": context.timestamp, "created_block": context.number, "escrow": 10 ** 18,
                              "strings": tuple(strings), "bid": 0, "taken": 0, "arguments": (), "order": order_id})
        context.emit("_addDORequestEV", [owner, request_id])
        context.emit("DORequestData", [request_id, *strings])
        return [request_id]

    def place(self, context, node, request_id):
        r = self.requests[request_id]
        if r["status"] != 0:
            raise Revert("request not available")
        pinned = r["strings"][3]
        if pinned and pinned.lower() != node.lower():
            raise Revert("node address invalid")
        order_id = len(self.orders)
        self.orders.append({"owner": r["owner"], "node": to_checksum_address(node), "request": request_id,
                            "status": 1 if pinned else 0, "placed_at": context.timestamp,
                            "approved_at": context.timestamp if pinned else 0, "outcome": 0})
        r["status"], r["order"] = 1, order_id
        context.emit("_placeOrderEV", [node, order_id])
        context.emit("_orderPlacedEV", [order_id, request_id, 0])
        return [order_id]

    def node_reject(self, context, order_id):
        """The order's node rejects it once its start time-out passed."""
        self.rejectOrder(context, order_id)

    def _approveOrder(self, context, order_id):
        o = self._order(order_id)
        if o["owner"].lower() != context.sender:
            raise Revert("downer or dproc invalid")
        if o["status"] != 0:
            raise Revert("order must be open")
        o["status"], o["approved_at"] = 1, context.timestamp
        context.emit("_orderApprovedEV", [o["owner"], o["node"], order_id])
        return [True]

    def rejectOrder(self, context, order_id):
        o = self._order(order_id)
        if o["status"] != 0:
            raise Revert("order must be open")
        o["status"], o["outcome"] = 3, 4
        self.requests[o["request"]]["status"] = 0
        context.emit("OrderRejected", [order_id, o["request"]])
        return []

    def _cancelDORequest(self, context, request_id):
        r = self._request(request_id)
        if r["owner"].lower() != context.sender:
            raise Revert("Allowed only for delegated owner")
        if r["status"] != 0:
            raise Revert("status must be available")
        r["status"] = 2
        self.ledger[context.sender] = self.ledger.get(context.sender, 0) + r["escrow"]
        return []


class Pricing:
    """The pricing's params(): by default the figures of the bloxberg testnet's PoX 2.0 deployment of
    2026-12-22 (gflopsMax 6,400, maxOrderHours 168, gflopsMaxDefault 400)."""

    def __init__(self):
        self.values = [2 * 10 ** 17, 10 ** 18, 8000, 0, 0, 0, 1, 1, 100, 6400, 3600, 168, 24, 0, 3600, 20, 24,
                       400]
        self.base_fee = False

    def params(self, context):
        return [tuple(self.values)]

    def hasBaseFee(self, context):
        return [self.base_fee]


class Reader:
    """The reader's quote(): the price per CU-hour `price`; cheapestOffer over the offers of the PoX at `pox`."""

    def __init__(self, pricing, price=10 ** 18, pox=None):
        self.pricing = pricing
        self.price = price
        self.pox = pox
        # settlementOf by order: hoursBilled, workWei, feesWei, chainPaidWei, refundWei, outcome.
        self.settlements = {}

    def cheapestOffer(self, context, from_id, count, ask, max_gflops):
        """Among DP requests from_id to from_id + count - 1 (or the last), the AVAILABLE one whose every
        resource is at least the ask's (0 for no bound) and whose GFLOPS are at most max_gflops (0: any), with
        the lowest tip, between equal tips the lowest id: (id, tip, gflops), (0, 0, 0) where none is."""
        offers = context.models[self.pox.lower()].offers
        best = (0, 0, 0)
        for offer_id in range(from_id, min(from_id + count, len(offers))):
            offer = offers[offer_id]
            resources = offer["resources"]
            if not offer["available"] or any(have < want for have, want in zip(resources, ask)):
                continue
            if max_gflops and resources[6] > max_gflops:
                continue
            if best[2] == 0 or offer["tip"] < best[1]:
                best = (offer_id, offer["tip"], resources[6])
        return list(best)

    def quote(self, context):
        return [self.price, 10 ** 18, 2_000_000, 0, 0, 0, 1, tuple(self.pricing.values)]

    def keysOf(self, context, metadata1):
        fields = metadata1.split(":")
        return [keccak(text=fields[2] if len(fields) > 2 else ""), keccak(text=fields[1] if len(fields) > 1 else "")]

    def settlementOf(self, context, order_id):
        return list(self.settlements.get(order_id, (0, 0, 0, 0, 0, 0)))


class Approvals:
    """The approvals contract: the orders whose sealed verdict it holds (verdictHeld) and the validator registry
    it names (registry())."""

    def __init__(self):
        self.held = set()
        self.registry_address = "0x" + "00" * 20

    def registry(self, context):
        return [self.registry_address]

    def verdictHeld(self, context, order_id):
        return [order_id in self.held]


class Validators:
    """The validator registry: the key store it names (keyStore())."""

    def __init__(self, store):
        self.store = store

    def keyStore(self, context):
        return [self.store]


class KeyStore:
    """The validators' key store: `records` (name -> (version, key, recordedAt)), version 0 and an empty key for
    a name it holds none of (identityKey)."""

    def __init__(self, records=None):
        self.records = dict(records or {})

    def identityKey(self, context, name):
        return list(self.records.get(name, (0, b"", 0)))


class Matching:
    """PoxMatching: claims, its parameter sets (`sets`, tuples of 40 values), the images it marks, the nodes'
    standing and its reader."""

    def __init__(self, reader_address):
        self.claims = False
        self.sets = []
        self.marked = set()
        self.banned = {}
        self.reader_address = reader_address

    def claimsOn(self, context):
        return [self.claims]

    def parameterSetCount(self, context):
        return [len(self.sets)]

    def parameterSet(self, context, index):
        return [tuple(self.sets[index])]

    def imageHealth(self, context, key):
        return [0, 0, 0, 0, bytes(key) in self.marked]

    def nodeStanding(self, context, node):
        return [0, 0, self.banned.get(node.lower(), 0)]

    def reader(self, context):
        return [self.reader_address]


def parameter_set(effect_at, file_max_bytes, claims=False, limit_seconds=600):
    """A parameter set of 40 values with `effect_at`, `claims`, `file_max_bytes` and the limit of a final result in
    seconds, `limit_seconds` (member 32, limitSeconds, above 0 in every set of the chain: result-fields.json
    v6.run.networksRule; 600 by default, the bloxberg testnet's row of v6.limits.networks)."""
    values = [0] * 40
    values[0], values[1], values[31], values[32] = effect_at, claims, file_max_bytes, limit_seconds
    return tuple(values)


class Kept(list):
    """A list a state's copy shares with the model: what a call was asked, kept across the copies a call
    runs on."""

    def __deepcopy__(self, memo):
        return self


class MatchReader:
    """bidQuoteFor over `pages`, each (counted, minBidWei): the page a call's `from` names, the last done;
    `asked` keeps every call's arguments."""

    def __init__(self, pages=((0, 2 ** 256 - 1),)):
        self.pages = list(pages)
        self.asked = Kept()

    def bidQuoteFor(self, context, *arguments):
        self.asked.append(arguments)
        index = arguments[11]
        counted, least = self.pages[min(index, len(self.pages) - 1)]
        done = index >= len(self.pages) - 1
        return [counted, min(least, arguments[13]) if arguments[13] else least, 0, 0, index + 1, done]


class Registry:
    """ECImageRegistryV4: `images` (name -> (tree, certificate, compose)) and `trustedzones` the same, each
    tree's records, EPC units, key sets and sessions; `builds`, each trustedzone name's list of certified builds
    (tree, certificate) from the oldest, whose getter reverts past its end."""

    def __init__(self):
        self.images = {}
        self.trustedzones = {}
        self.records = {}
        self.epc = {}
        self.key_sets = {}
        self.sessions = {}
        self.builds = {}

    def trustedZoneVersionsHash(self, context, name, version, index):
        builds = self.builds.get(name, [])
        if index >= len(builds):
            raise Revert("")
        return [builds[index][0]]

    def getTrustedZoneImageCertPublicKey(self, context, tree):
        for builds in self.builds.values():
            for held, certificate in builds:
                if held == tree:
                    return [certificate]
        raise Revert("Image not found")

    def getLatestImageVersionPublicKey(self, context, name, version):
        if name not in self.images:
            raise Revert("Image not found")
        return list(self.images[name])

    def getLatestTrustedZoneImageCertPublicKey(self, context, name, version):
        if name not in self.trustedzones:
            raise Revert("Image not found")
        return list(self.trustedzones[name])

    def imageRecords(self, context, tree):
        return [tuple(self.records.get(tree, (0, 0, False, 0, False, 0, b"\x00" * 32, b"\x00" * 32)))]

    def imageEpcUnits(self, context, tree):
        return [self.epc.get(tree, 0)]

    def imageKeySet(self, context, tree, suite):
        return [self.key_sets.get(tree, b"")]

    def trustedZoneImageKeySet(self, context, tree, suite):
        return [self.key_sets.get(tree, b"")]

    def getImageSession(self, context, tree):
        return [self.sessions.get(tree, "")]

    def getTrustedZoneImageSession(self, context, tree):
        return [self.sessions.get(tree, "")]


class StateRegistry:
    """The EnclaveStateRegistry: each (enclave, key) its pointer's kind and digest, its version and the block of
    its last commit (getState). commit(context, enclave, key, kind, digest) is a commit the registry takes: the
    version one more, StateCommitted logged with the block of the key's commit before it."""

    def __init__(self):
        self.entries = {}
        self.sequence = 0
        self.last_block = 0

    def getState(self, context, enclave, key):
        return list(self.entries.get((enclave.lower(), bytes(key)), (0, b"\x00" * 32, 0, 0)))

    def commit(self, context, enclave, key, kind, digest):
        held = (enclave.lower(), bytes(key))
        _, _, version, previous = self.entries.get(held, (0, b"\x00" * 32, 0, 0))
        self.sequence += 1
        self.entries[held] = (kind, bytes(digest), version + 1, context.number)
        context.emit("StateCommitted", [enclave, bytes(key), kind, bytes(digest), version + 1, self.sequence,
                                        previous, self.last_block])
        self.last_block = context.number
        return []


def state_commit(chain, registry_address, wallet, key, cid):
    """A commit of `cid` under the key of text `key` of `wallet` (its hash state_registry.key_hash) that the
    registry takes in the next block."""
    kind, digest = cid_pointer(cid)
    chain.actions.append((registry_address, "0x" + "00" * 20, "commit", (wallet, key_hash(key), kind, digest)))


def commit_refused(chain, pox_address, order_id, wallet, key, position):
    """The PoX's CommitRefused of a record of `wallet` and the key of text `key` (its hash
    state_registry.key_hash) in output row `position` of `order_id`, in the next block."""
    chain.actions.append((pox_address, "0x" + "00" * 20, "refuse_commit",
                          (order_id, wallet, key_hash(key), position)))


def node_place(chain, pox_address, node, request_id):
    """A node's placement of an order on `request_id`, in the next block."""
    chain.actions.append((pox_address, node, "place", (node, request_id)))


def node_result(chain, pox_address, node, order_id, stored, task_wallet=None):
    """A node's start of `order_id` with `task_wallet` where it is given, and its result `stored` (bytes), in
    the next block."""
    if task_wallet is not None:
        chain.actions.append((pox_address, node, "start", (order_id, task_wallet)))
    chain.actions.append((pox_address, node, "post_result", (order_id, stored)))
