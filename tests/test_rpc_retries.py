"""What the runner asks again of an RPC that does not serve a request, now
that web3 sends each request once (rpc.rpc_provider).

A metadata row of protocolContract (_build_sign_send, through
add_metadata_to_request) hands its signed transaction to the node again, the
same bytes, while the hand-over is not answered: an HTTP 429 or 503, a
connection reset, an HTTP 504, a read timeout or a body that is no JSON-RPC
answer after the node took it. A node that holds the transaction already
gives its hash back, and so does any answer after a hand-over that lost its
answer, an answer that the nonce is used among them, and five hand-overs
none of which is answered: no second transaction is built for the row. A
run's send (sends.Sender, which also sends a session's rows) over the same
node hands its bytes over until a node takes them, is refused where no node
received them, lands by its receipt or, where the receipt lags, by the count
and its effect, and is sent again at the next nonce only where another
sender took its nonce and its purpose does not stand. attach_session()'s
reads of the order, its request and its status, esr_version and esr_nonce
and the question whether the RPC answers (connect, set_network,
check_web3_connection) are asked again while the RPC does not serve them; a
revert of the order's read is the contract's answer, raised at once.

No chain: the node of the send cases is a provider that keeps a pool of the
transactions it took; the other cases use test_set_network.py's chain."""
import json
import threading
from types import SimpleNamespace

import pytest
import requests
import rlp
from eth_account import Account
from eth_utils import keccak
from urllib3.exceptions import ConnectTimeoutError, MaxRetryError, NewConnectionError
from web3.exceptions import BadResponseFormat, Web3RPCError
from web3.providers.base import BaseProvider

import ethernity_cloud_runner_py.contract.operation.protocolContract as protocol_module
import ethernity_cloud_runner_py.rpc as rpc_module
import ethernity_cloud_runner_py.runner as runner_module
import runner_world
from chain_standin import Clock, state_commit
from ethernity_cloud_runner_py.chain_reads import ReadReverted
from ethernity_cloud_runner_py.contract.operation.protocolContract import protocolContract
from ethernity_cloud_runner_py.ipfs import cidv1_raw
from ethernity_cloud_runner_py.errors import FeeCeilingError, RunEndedError
from ethernity_cloud_runner_py.sends import HANDOVER_REFUSED, POLL_SECONDS, Send, Sender, SendRefused
from ethernity_cloud_runner_py.session import EthernityCloudSession

from test_set_network import (  # noqa: F401 (chain is the fixture the cases ask for)
    AMOY, DEPLOYMENTS, SEPOLIA, ORDER, SESSION_CHALLENGE, SESSION_KEYS, Reverted, _called, _entry, _runner, _switch,
    chain, in_session,
)

SIGNER = Account.from_key("0x" + "11" * 32)
NONCE = 7
GWEI = 10 ** 9
DO_REQUEST = 41
# A metadata row of a DO request: the send of protocolContract the hand-over cases make.
ROW =(DO_REQUEST, "etny-si", "v1:0:7:c:d")
TESTNET = ("BLOXBERG", "TESTNET")
GETH_HELD = {"code": -32000, "message": "already known"}
PARITY_HELD = {"code": -32010, "message": "Transaction with the same hash was already imported."}
# What nodes answer to a transaction whose nonce is used: geth and bor, Nethermind, OpenEthereum and Parity
# (bloxberg's).
NONCE_USED = {
    "geth": {"code": -32000, "message": "nonce too low"},
    "nethermind": {"code": -32010, "message": "OldNonce"},
    "openethereum": {"code": -32010, "message": "Transaction nonce is too low. Try incrementing the nonce."},
}


@pytest.fixture(autouse=True)
def no_waits(monkeypatch):
    """The waits between two hand-overs and between two reads take no time."""
    monkeypatch.setattr(protocol_module, "HANDOVER_RETRY_SECONDS", 0)
    monkeypatch.setattr(rpc_module, "RPC_READ_RETRY_SECONDS", 0)


def _http_error(status):
    """The requests error of an answer of HTTP status `status`, as raise_for_status raises it."""
    response = requests.Response()
    response.status_code = status
    return requests.exceptions.HTTPError(f"{status} Server Error for url: RPC", response=response)


def _nonce_of(raw):
    """The nonce of a signed transaction: a type-2 one, or a legacy one."""
    fields = rlp.decode(raw[1:]) if raw[0] == 2 else rlp.decode(raw)
    return int.from_bytes(fields[1] if raw[0] == 2 else fields[0], "big")


class _Node(BaseProvider):
    """A node of chain `chain_id` with a pool of the transactions it took (by hash). The wallet's transaction
    count, at the latest block and pending alike, is NONCE, raised by each transaction taken and each one
    another sender of the wallet mined (`stolen`). Each hand-over (eth_sendRawTransaction) is answered as the
    next of `handovers` says, and once `handovers` is spent as "take". "429" and "503" are answered by the
    RPC, which does not pass the request on, with that HTTP status; "refused" and "connect timeout" raise
    requests' errors for a connection that was never made (refused, or not made within the connect timeout);
    "reset" raises the error of a connection reset after the request was sent, which does not reach the node;
    "lost 504" is an HTTP 504 of a gateway that did not pass the request on; "stolen 504" and "stolen 429" are
    an HTTP 504 and an HTTP 429 after another transaction of the wallet was mined at the current nonce; a dict
    is the node's error answer, the transaction not taken. The others reach the node. A transaction whose nonce is below the count, and which
    the node does not hold, is answered `nonce_used`. Else the node takes a transaction it does not hold:
    "take" answers its hash, "504" and "slow" raise the error of an HTTP 504 and of a read timeout, "mined 504"
    and "mined 503" mine it and raise the error of an HTTP 504 and of an HTTP 503 (a gateway that passed the
    request on), "html" and "no result" raise web3's errors for a body that is not
    JSON and for a JSON body with neither a result nor an error. A transaction the node holds is answered
    "take" with `held`, or with `nonce_used` once mined, and the others raise their errors for it.
    eth_getTransactionByHash is answered from the pool where `gettx` is "ok"; "429" raises the requests error
    of an HTTP 429 and "null" answers null, a replica that has not seen the transaction. A receipt is a mined
    one for a transaction in the pool while `mines` holds, and null otherwise; where `receipts` is "null" or
    "503" every receipt is answered null or raises the requests error of an HTTP 503, a replica behind the one
    that mined it. The latest block carries the base fee `base_fee`. `answers` gives, by method, the answers
    of the first requests of a read, in order: None serves it, a dict is the node's error answer and "429"
    raises the requests error of an HTTP 429. `handed` lists the raw bytes of every hand-over and `reads`
    every method asked but the hand-overs."""

    def __init__(self, chain_id, handovers, held=GETH_HELD, nonce_used=NONCE_USED["geth"], gettx="ok", mines=True,
                 receipts="mined", base_fee=20 * GWEI, answers=None):
        super().__init__()
        self.chain_id = chain_id
        self.handovers = list(handovers)
        self.held, self.nonce_used, self.gettx, self.mines = held, nonce_used, gettx, mines
        self.receipts = receipts
        self.base_fee = base_fee
        self.answers = {method: list(given) for method, given in (answers or {}).items()}
        self.pool, self.mined, self.handed, self.reads = {}, set(), [], []
        self.stolen = 0

    def count(self):
        return NONCE + len(self.pool) + self.stolen

    def is_connected(self, show_traceback=False):
        return True

    def make_request(self, method, params):
        if method != "eth_sendRawTransaction":
            self.reads.append(method)
        if method == "eth_chainId":
            return self._answer(hex(self.chain_id))
        given = self.answers.get(method)
        answer = given.pop(0) if given else None
        if answer == "429":
            raise _http_error(429)
        if isinstance(answer, dict):
            return {"jsonrpc": "2.0", "id": 1, "error": answer}
        if method == "eth_getTransactionCount":
            return self._answer(hex(self.count()))
        if method == "eth_getBlockByNumber":
            return self._answer({"number": "0x1", "timestamp": "0x1", "baseFeePerGas": hex(self.base_fee)})
        if method == "eth_estimateGas":
            return self._answer(hex(50_000))
        if method == "eth_getTransactionByHash":
            if self.gettx == "429":
                raise _http_error(429)
            found = self.gettx == "ok" and params[0] in self.pool
            return self._answer({"hash": params[0]} if found else None)
        if method == "eth_getTransactionReceipt":
            if self.receipts == "503":
                raise _http_error(503)
            mined = self.receipts == "mined" and self.mines and params[0] in self.pool
            return self._answer({"transactionHash": params[0], "status": "0x1", "blockNumber": "0x1", "logs": []}
                                if mined else None)
        if method == "eth_sendRawTransaction":
            raw = bytes.fromhex(params[0][2:])
            self.handed.append(raw)
            tx_hash = "0x" + keccak(raw).hex()
            answer = self.handovers.pop(0) if self.handovers else "take"
            if answer in ("429", "503", "lost 504"):
                raise _http_error(int(answer[-3:]))
            if answer in ("stolen 504", "stolen 429"):
                self.stolen += 1
                raise _http_error(int(answer[-3:]))
            if answer == "refused":
                raise requests.exceptions.ConnectionError(MaxRetryError(None, "/", NewConnectionError(
                    None, "Failed to establish a new connection: [WinError 10061] No connection could be made")))
            if answer == "connect timeout":
                raise requests.exceptions.ConnectTimeout(MaxRetryError(None, "/", ConnectTimeoutError(
                    None, "Connection to 127.0.0.1 timed out. (connect timeout=5)")))
            if answer == "reset":
                raise requests.exceptions.ConnectionError("Connection aborted.")
            if isinstance(answer, dict):
                return {"jsonrpc": "2.0", "id": 1, "error": answer}
            held = tx_hash in self.pool
            if not held and _nonce_of(raw) < self.count():
                return {"jsonrpc": "2.0", "id": 1, "error": self.nonce_used}
            self.pool[tx_hash] = raw
            if answer in ("mined 504", "mined 503"):
                self.mined.add(tx_hash)
            if answer in ("504", "mined 504"):
                raise requests.exceptions.HTTPError("504 Server Error: Gateway Timeout for url: RPC")
            if answer == "mined 503":
                raise _http_error(503)
            if answer == "slow":
                raise requests.exceptions.ReadTimeout("Read timed out. (read timeout=10)")
            if answer == "html":
                raise json.JSONDecodeError("Expecting value", "<html>gateway</html>", 0)
            if answer == "no result":
                raise BadResponseFormat("The response was in an unexpected format and unable to be parsed.")
            if held:
                return {"jsonrpc": "2.0", "id": 1, "error": self.nonce_used if tx_hash in self.mined else self.held}
            return self._answer(tx_hash)
        raise AssertionError(f"unexpected request {method}")

    @staticmethod
    def _answer(result):
        return {"jsonrpc": "2.0", "id": 1, "result": result}


def _contract(node, network=AMOY):
    contract = protocolContract(SIGNER, *network, contracts=DEPLOYMENTS.get(network))
    contract.provider.provider = node
    return contract


def _taken(node):
    """The hash of the one transaction the node took."""
    hashes = list(node.pool)
    assert len(hashes) == 1, hashes
    return hashes[0]


# ---- the hand-over of a send ----

@pytest.mark.parametrize("refusal", ["429", "503", "reset"])
def test_a_hand_over_the_rpc_did_not_take_is_made_again_with_the_same_transaction(refusal):
    node = _Node(80002, [refusal])
    assert _contract(node).add_metadata_to_request(*ROW) == _taken(node)
    assert len(node.handed) == 2 and node.handed[0] == node.handed[1]
    assert node.reads.count("eth_getTransactionCount") == 1


@pytest.mark.parametrize("lost", ["504", "slow"])
def test_a_hand_over_whose_answer_was_lost_is_followed_by_no_second_transaction(lost):
    """The node took the transaction and its answer did not reach the runner; the same bytes go to it again,
    and its "already known" gives the hash back."""
    node = _Node(80002, [lost])
    assert _contract(node).add_metadata_to_request(*ROW) == _taken(node)
    assert len(node.handed) == 2 and node.handed[0] == node.handed[1]
    assert node.reads.count("eth_getTransactionCount") == 1


@pytest.mark.parametrize("unreadable", ["html", "no result"])
def test_a_hand_over_whose_answer_cannot_be_read_is_followed_by_no_second_transaction(unreadable):
    """The node took the transaction and the RPC answered a body that is no JSON-RPC answer."""
    node = _Node(80002, [unreadable])
    assert _contract(node).add_metadata_to_request(*ROW) == _taken(node)
    assert len(node.handed) == 2 and node.handed[0] == node.handed[1]
    assert node.reads.count("eth_getTransactionCount") == 1


def test_bloxbergs_answer_for_a_transaction_it_holds_gives_its_hash_back():
    node = _Node(8995, ["504"], held=PARITY_HELD)
    assert _contract(node, TESTNET).add_metadata_to_request(*ROW) == _taken(node)
    assert len(node.handed) == 2


def _first_hash(node):
    """The hash of the transaction the first hand-over carried."""
    return "0x" + keccak(node.handed[0]).hex()


@pytest.mark.parametrize("gettx", ["ok", "429", "null"])
@pytest.mark.parametrize("client", list(NONCE_USED))
def test_a_transaction_mined_before_its_answer_was_lost_gives_its_hash_back_and_no_second_one(client, gettx):
    """The node took and mined the transaction, and the answer of its hand-over was lost. The same bytes go to
    it again and it answers that their nonce is used: the send takes the hash whether the transaction is found
    by its hash, not found (null, a replica that has not seen it) or not read (an HTTP 429)."""
    node = _Node(80002, ["mined 504"], nonce_used=NONCE_USED[client], gettx=gettx)
    assert _contract(node).add_metadata_to_request(*ROW) == _taken(node)
    assert len(node.handed) == 2 and node.handed[0] == node.handed[1]
    assert node.reads.count("eth_getTransactionCount") == 1


def test_any_answer_after_a_lost_answer_gives_the_hash_back_and_no_transaction_is_built_at_another_nonce():
    """The hand-over's connection was reset, and the next hand-over is answered that another transaction holds
    the nonce in the pool: the first may be held by another replica, and the receipt decides."""
    node = _Node(80002, ["reset", {"code": -32000, "message": "replacement transaction underpriced"}])
    assert _contract(node).add_metadata_to_request(*ROW) == _first_hash(node)
    assert len(node.handed) == 2 and len(set(node.handed)) == 1
    assert node.pool == {}
    assert node.reads.count("eth_getTransactionCount") == 1


@pytest.mark.parametrize("status", ["lost 504", "503"])
def test_a_send_none_of_whose_hand_overs_is_answered_gives_its_hash_back_and_builds_no_second_transaction(status):
    """A gateway answers each hand-over with an HTTP 504 or 503: it may have passed the request on, and the
    receipt decides."""
    node = _Node(80002, [status] * protocol_module.HANDOVER_ATTEMPTS)
    assert _contract(node).add_metadata_to_request(*ROW) == _first_hash(node)
    assert len(node.handed) == protocol_module.HANDOVER_ATTEMPTS
    assert len(set(node.handed)) == 1
    assert node.pool == {}
    assert node.reads.count("eth_getTransactionCount") == 1


UNTAKEN = ["429", "refused", "connect timeout"]


@pytest.mark.parametrize("refusal", UNTAKEN)
def test_a_send_every_hand_over_of_which_was_refused_untaken_raises(refusal):
    """No node took the request: the send raises, and the transaction is the runner's to build again."""
    node = _Node(80002, [refusal] * protocol_module.HANDOVER_ATTEMPTS)
    with pytest.raises(Exception, match="^Unable to send transaction: "):
        _contract(node).add_metadata_to_request(*ROW)
    assert len(node.handed) == protocol_module.HANDOVER_ATTEMPTS and len(set(node.handed)) == 1
    assert node.pool == {}


@pytest.mark.parametrize("refusal", UNTAKEN)
def test_a_hand_over_that_went_unanswered_among_refusals_gives_the_hash_back(refusal):
    """One HTTP 504 among the refusals: the node may hold the transaction."""
    handovers = [refusal] * protocol_module.HANDOVER_ATTEMPTS
    handovers[2] = "lost 504"
    node = _Node(80002, handovers)
    assert _contract(node).add_metadata_to_request(*ROW) == _first_hash(node)
    assert len(set(node.handed)) == 1 and node.pool == {}


@pytest.mark.parametrize("error, untaken", [
    (_http_error(429), True), (_http_error(503), False), (_http_error(504), False), (_http_error(502), False),
    (requests.exceptions.ConnectionError(MaxRetryError(None, "/", NewConnectionError(None, "refused"))), True),
    (requests.exceptions.ConnectTimeout(MaxRetryError(None, "/", ConnectTimeoutError(None, "timed out"))), True),
    (requests.exceptions.ConnectionError("Connection aborted."), False),
    (requests.exceptions.ReadTimeout("Read timed out."), False),
    (requests.exceptions.HTTPError("429 Server Error"), False),
    (json.JSONDecodeError("Expecting value", "<html>", 0), False),
], ids=["429", "503", "504", "502", "refused", "connect timeout", "reset", "read timeout", "no response",
        "not json"])
def test_the_errors_that_show_no_node_took_the_request(error, untaken):
    assert protocol_module.refused_untaken(error) is untaken


@pytest.mark.parametrize("answer", [GETH_HELD, {"code": -32000, "message": "known transaction: 5180e592"},
                                    {"code": -32010, "message": "AlreadyKnown"}, PARITY_HELD],
                         ids=["geth", "geth before 1.9", "nethermind", "openethereum"])
def test_a_node_that_answers_it_holds_the_transaction_gives_its_hash(answer):
    node = _Node(80002, [answer])
    assert _contract(node).add_metadata_to_request(*ROW) == _first_hash(node)
    assert len(node.handed) == 1


def test_an_answer_that_holds_a_held_phrase_inside_a_word_is_the_nodes_refusal():
    """"unknown transaction" is not "known transaction": the node refused the transaction, and the send raises
    its error."""
    node = _Node(80002, [{"code": -32000, "message": "rlp: unknown transaction type 7"}] * 20)
    with pytest.raises(Web3RPCError):
        _contract(node).add_metadata_to_request(*ROW)
    assert node.pool == {}


# ---- a run's send over the node: one transaction for one purpose (sends.Sender) ----

def _purpose(contract, effect=lambda block: True):
    """A run's send through `contract`: the approval of ORDER, whose purpose stands where `effect` says."""
    return Send("The approval", lambda: contract.pox_contract.functions._approveOrder(ORDER), effect)


def _sender(contract, ended=lambda: False):
    return Sender(contract, lambda text: None, ended, Clock())


def test_a_first_hand_over_answered_unknown_transaction_type_is_the_nodes_refusal():
    """"rlp: unknown transaction type 7" holds "known transaction" inside a word: it is the node's refusal of
    bytes it did not take, told, and nothing of the send is in the pool."""
    node = _Node(80002, [{"code": -32000, "message": "rlp: unknown transaction type 7"}] * 20)
    contract = _contract(node)
    told = []
    with pytest.raises(SendRefused) as refused:
        Sender(contract, told.append, lambda: False, Clock()).send(_purpose(contract))
    assert refused.value.reason == "rlp: unknown transaction type 7"
    assert told == ["The approval: the node refused the transaction (rlp: unknown transaction type 7); nothing was "
                    "sent."]
    assert len(node.handed) == 1 and node.pool == {}


@pytest.mark.parametrize("answer", [GETH_HELD, {"code": -32000, "message": "known transaction: 5180e592"},
                                    {"code": -32010, "message": "AlreadyKnown"}, PARITY_HELD],
                         ids=["geth", "geth before 1.9", "nethermind", "openethereum"])
def test_a_first_hand_over_answered_that_the_node_holds_the_transaction_is_no_refusal_of_the_send(answer):
    """The node's answer that it holds the bytes is no refusal: the same bytes are handed over again until the
    node takes them, and the send lands with one transaction."""
    node = _Node(80002, [answer])
    contract = _contract(node)
    landed = _sender(contract).send(_purpose(contract))
    assert landed.transaction_hash == _taken(node)
    assert len(set(node.handed)) == 1


@pytest.mark.parametrize("message", ["xalready known", "nonce too lowest", "replacement transaction underpriced2",
                                     "\N{LATIN SMALL LETTER E WITH ACUTE}already known",
                                     "already known\N{LATIN SMALL LETTER E WITH ACUTE}",
                                     "nonce too low\N{ARABIC-INDIC DIGIT FIVE}"], ids=ascii)
def test_a_phrase_with_a_letter_or_a_digit_of_any_script_directly_beside_it_is_the_nodes_refusal(message):
    """A phrase of NOT_REFUSED or NONCE_HELD with a letter or a digit directly before or after it names nothing:
    the first hand-over's answer is the node's refusal, told, and the bytes were handed over once."""
    node = _Node(80002, [{"code": -32000, "message": message}] * 20)
    contract = _contract(node)
    told = []
    with pytest.raises(SendRefused) as refused:
        Sender(contract, told.append, lambda: False, Clock()).send(_purpose(contract))
    assert refused.value.reason == message
    assert told == [HANDOVER_REFUSED.format(what="The approval", message=message)]
    assert len(node.handed) == 1 and node.pool == {}


@pytest.mark.parametrize("message", ["xalready known; already known", "nonce too low: next nonce 5, tx nonce 3",
                                     "OldNonce", "Transaction nonce is too low. Try incrementing the nonce."])
def test_a_first_hand_over_answered_that_its_nonce_is_used_or_with_a_whole_phrase_elsewhere_is_no_refusal(message):
    """The phrase stands whole at one of its places, or the answer is a node's that the nonce is used: the
    node may have mined these very bytes, which go to it again until it takes them, and the send lands with
    one transaction."""
    node = _Node(80002, [{"code": -32000, "message": message}])
    contract = _contract(node)
    told = []
    landed = Sender(contract, told.append, lambda: False, Clock()).send(_purpose(contract))
    assert landed.transaction_hash == _taken(node)
    assert len(set(node.handed)) == 1 and told == []


# ---- the reads of a send made again ----

NODE_ERROR = {"code": -32000, "message": "the node is out of its request quota"}


def _sent_with(node, fee_cap=None):
    """A send of the approval over `node`, of the fee cap `fee_cap` where given: (what landed, what was told,
    the clock)."""
    contract = _contract(node)
    told, clock = [], Clock()
    landed = Sender(contract, told.append, lambda: False, clock).send(_purpose(contract)._replace(fee_cap=fee_cap))
    return landed, told, clock


@pytest.mark.parametrize("answers", [
    {"eth_getBlockByNumber": [NODE_ERROR]},
    {"eth_getBlockByNumber": [None, NODE_ERROR]},
    {"eth_getTransactionCount": ["429"]},
    {"eth_getTransactionCount": [NODE_ERROR]},
], ids=["the head", "the fee's block", "the pending count answered 429", "the pending count"])
def test_a_read_of_a_send_that_fails_once_is_made_again_and_the_send_lands_with_nothing_told(answers):
    """The head the estimate is made at, the latest block whose base fee the fee is computed at and the
    wallet's pending count: each read that fails is made again at the next poll."""
    node = _Node(80002, [], answers=answers)
    landed, told, clock = _sent_with(node)
    assert landed.transaction_hash == _taken(node) and len(node.handed) == 1
    assert told == [] and clock.slept == [POLL_SECONDS]
    assert node.reads.count("eth_getBlockByNumber") == 2 + ("eth_getBlockByNumber" in answers)
    assert node.reads.count("eth_getTransactionCount") == 1 + ("eth_getTransactionCount" in answers)


def test_the_head_read_of_a_send_of_a_fee_cap_that_fails_once_is_made_again():
    """A send of a fee cap reads the head for its base fee once more, after its fee is computed."""
    node = _Node(80002, [], answers={"eth_getBlockByNumber": [None, None, NODE_ERROR]})
    landed, told, clock = _sent_with(node, fee_cap=100 * GWEI)
    assert landed.transaction_hash == _taken(node) and len(node.handed) == 1
    assert told == [] and clock.slept == [POLL_SECONDS]
    assert node.reads.count("eth_getBlockByNumber") == 4


def test_a_count_read_that_fails_after_a_nonce_was_passed_over_is_made_again():
    """Another transaction holds the nonce in the pool (NONCE_HELD), and the count read for the next nonce
    fails once: it is made again, and the send is signed at the next nonce."""
    node = _Node(80002, [{"code": -32000, "message": "replacement transaction underpriced"}],
                 answers={"eth_getTransactionCount": [None, NODE_ERROR]})
    landed, told, _ = _sent_with(node)
    assert _nonce_of(node.pool[landed.transaction_hash]) == NONCE + 1 and len(node.pool) == 1
    assert node.reads.count("eth_getTransactionCount") == 3 and told == []


def test_a_fee_above_the_ceiling_is_refused_at_once_and_no_read_is_made_again():
    node = _Node(80002, [], base_fee=426 * GWEI)
    contract, clock = _contract(node), Clock()
    with pytest.raises(FeeCeilingError):
        Sender(contract, lambda text: None, lambda: False, clock).send(_purpose(contract))
    assert node.reads.count("eth_getBlockByNumber") == 2 and node.handed == [] and clock.slept == []


def test_a_send_whose_hand_overs_are_answered_503_hands_the_same_transaction_over_until_it_is_taken():
    """The gateway passes none of the first hand-overs on and answers each HTTP 503: the transaction may be
    held, so its bytes go to the node again until it takes them, and no other transaction is built."""
    node = _Node(80002, ["503"] * protocol_module.HANDOVER_ATTEMPTS)
    landed = _sender(_contract(node)).send(_purpose(_contract(node)))
    assert landed.transaction_hash == _taken(node)
    assert len(set(node.handed)) == 1 and len(node.handed) > protocol_module.HANDOVER_ATTEMPTS


def test_a_send_mined_behind_a_gateways_503_is_sent_once():
    """The gateway passes the transaction on, the node mines it, and the gateway answers HTTP 503: its receipt
    lands the send."""
    node = _Node(80002, ["mined 503"])
    contract = _contract(node)
    landed = _sender(contract).send(_purpose(contract))
    assert landed.receipt is not None and landed.transaction_hash == _taken(node)
    assert len(set(node.handed)) == 1


@pytest.mark.parametrize("refusal", UNTAKEN)
def test_a_send_no_node_received_is_refused_and_nothing_of_it_is_on_chain(refusal):
    node = _Node(80002, [refusal] * protocol_module.HANDOVER_ATTEMPTS)
    contract = _contract(node)
    with pytest.raises(SendRefused, match="no node received it"):
        _sender(contract).send(_purpose(contract))
    assert len(set(node.handed)) == 1 and node.pool == {}


@pytest.mark.parametrize("receipts", ["null", "503"])
def test_a_mined_transaction_whose_receipt_and_lookup_lag_lands_by_its_effect_and_is_not_sent_again(receipts):
    """The node mines the transaction; its receipt is answered null or HTTP 503 and its lookup by hash null,
    while the wallet's transaction count is current: the count past the nonce and the effect land it."""
    node = _Node(80002, [], gettx="null", receipts=receipts)
    contract = _contract(node)
    landed = _sender(contract).send(_purpose(contract))
    assert landed.receipt is None and landed.effect is True
    assert landed.transaction_hash == _taken(node) and len(node.handed) == 1


def test_a_send_whose_nonce_another_sender_took_is_sent_again_where_its_purpose_does_not_stand():
    """Another sender of the wallet mines a transaction at the nonce while the hand-over's answer is lost: the
    count passes the nonce and the effect does not stand, so the purpose is sent again at the next nonce."""
    node = _Node(80002, ["stolen 504"])
    contract = _contract(node)
    effects = [False, True]
    landed = _sender(contract).send(_purpose(contract, lambda block: effects.pop(0)))
    assert landed.transaction_hash == _taken(node) and _nonce_of(node.pool[landed.transaction_hash]) == NONCE + 1
    assert len(set(node.handed)) == 2 and node.stolen == 1


def test_a_send_the_run_ended_while_its_hand_over_answers_were_lost_names_its_transaction():
    """The node takes the transaction at its first hand-over, whose answer is lost; the run ends in the wait
    for its receipt."""
    node = _Node(80002, ["504"], mines=False)
    contract = _contract(node)
    ended = []
    sender = _sender(contract, lambda: bool(ended))
    sender.clock.waits.append(lambda now: ended.append(now))
    with pytest.raises(RunEndedError) as stopped:
        sender.send(_purpose(contract, lambda block: None))
    tx = _taken(node)
    assert stopped.value.transaction_hash == tx and tx in str(stopped.value)
    assert len(set(node.handed)) == 1


def test_a_send_whose_nonce_another_sender_took_after_a_refusal_is_signed_at_the_next_nonce():
    """The hand-over is answered HTTP 429, not passed on, while another sender of the wallet mines a
    transaction at the nonce: the next hand-over is answered that the nonce is used, and the purpose, which
    does not stand, is sent again at the next nonce."""
    node = _Node(80002, ["stolen 429"])
    contract = _contract(node)
    effects = [False, True]
    landed = _sender(contract).send(_purpose(contract, lambda block: effects.pop(0)))
    assert _nonce_of(node.pool[landed.transaction_hash]) == NONCE + 1


def test_a_contract_retired_between_two_hand_overs_of_a_runs_send_hands_nothing_more_over():
    """The hand-over is answered HTTP 503 and the contract is retired before the next: nothing more goes out
    and the error names the transaction the node may hold."""
    node = _Node(80002, ["503"], mines=False)
    contract = _contract(node)
    sender = _sender(contract)
    sender.clock.waits.append(lambda now: contract.retire("Retired"))
    with pytest.raises(RunEndedError) as ended:
        sender.send(_purpose(contract, lambda block: None))
    assert len(node.handed) == 1 and node.pool == {}
    assert ended.value.transaction_hash == _first_hash(node)


def test_a_contract_retired_between_two_hand_overs_hands_nothing_more_over(monkeypatch):
    node = _Node(80002, ["503"])
    contract = _contract(node)
    monkeypatch.setattr(protocol_module, "time", SimpleNamespace(sleep=lambda seconds: contract.retire("Retired")))
    with pytest.raises(RunEndedError):
        contract.add_metadata_to_request(*ROW)
    assert len(node.handed) == 1 and node.pool == {}


# ---- the reads asked again ----

def _miss_once(chain, function):
    """The first read of `function` is not served (a connection reset); the list given counts its reads."""
    reads = []

    def hook(url, method, params):
        if method == "eth_call" and _called(params[0]["to"], params[0].get("data") or params[0]["input"])[1][
                "name"] == function:
            reads.append(function)
            if len(reads) == 1:
                raise requests.exceptions.ConnectionError("Connection aborted.")
    chain.hooks.append(hook)
    return reads


@pytest.mark.parametrize("function", ["_getOrder", "getDORequestStamp", "getDORequestImages", "getOrderStatus"])
def test_attach_session_reads_the_order_and_its_request_again_after_a_read_the_rpc_did_not_serve(chain, function):
    in_session(chain)
    runner = _runner(AMOY)
    runner.key_ring.keep(SESSION_CHALLENGE, SESSION_KEYS)
    reads = _miss_once(chain, function)
    session = runner.attach_session(ORDER)
    assert isinstance(session, EthernityCloudSession) and session.order_id == ORDER
    assert len(reads) >= 2


def test_attach_session_raises_a_revert_of_the_order_read_at_once(chain):
    in_session(chain)
    chain.answers["_getOrder"] = Reverted("The order id does not exist")
    runner = _runner(AMOY)
    del chain.log[:]
    with pytest.raises(ReadReverted) as reverted:
        runner.attach_session(ORDER)
    assert reverted.value.reason == "The order id does not exist"
    assert [entry[3] for entry in chain.log] == ["_getOrder"]


def test_esr_version_and_esr_nonce_read_again_after_a_read_the_rpc_did_not_serve(monkeypatch):
    """Over the stand-in chain of runner_world.py: the first getState of each call is not served (an HTTP 429)."""
    w = runner_world.world(monkeypatch)
    wallet = "0x" + "5e" * 20
    for index in range(4):
        state_commit(w.chain, runner_world.ADDRESSES["state_registry"], wallet, "counter", cidv1_raw(b"%d" % index))
        w.chain.mine()
    missed = []

    def unserved(method, tx):
        if method == "eth_call" and tx["to"].lower() == runner_world.ADDRESSES["state_registry"].lower():
            missed.append(tx)
            if len(missed) % 2:
                raise requests.exceptions.HTTPError("429 Client Error: Too Many Requests for url: RPC")

    w.runner.verify_protocol()
    w.chain.call_hooks.append(unserved)
    assert w.runner.esr_version("counter", enclave_wallet=wallet)["version"] == 4
    assert w.runner.esr_nonce("counter", enclave_wallet=wallet)["nonce"] == 4
    assert len(missed) == 4


def _unanswered_once(chain, network):
    """The RPC of `network` answers no is_connected question until it has been asked once; the list given
    counts the questions."""
    url = _entry(network).RPC_URL
    chain.down.add(url)
    asked = []

    def hook(hook_url, method, params):
        if method == "is_connected" and hook_url == url:
            asked.append(method)
            if len(asked) == 2:
                chain.down.discard(url)
    chain.hooks.append(hook)
    return asked


def test_connect_asks_again_whether_the_rpc_answers(chain):
    runner = _runner(AMOY, connect=False)
    asked = _unanswered_once(chain, AMOY)
    runner.connect()
    assert runner.contract is not None and len(asked) == 2


def test_set_network_asks_again_whether_the_rpc_of_the_network_set_answers(chain):
    runner = _runner(AMOY)
    asked = _unanswered_once(chain, SEPOLIA)
    _switch(runner, SEPOLIA)
    assert (runner.network_name, runner.network_type) == SEPOLIA and len(asked) == 2


def test_the_web3_check_of_a_run_asks_again_whether_the_rpc_answers(chain):
    runner = _runner(AMOY)
    asked = _unanswered_once(chain, AMOY)
    assert runner.check_web3_connection() is True and len(asked) == 2


def test_the_web3_check_of_a_run_close_ended_asks_once(chain):
    runner = _runner(AMOY)
    asked = _unanswered_once(chain, AMOY)
    run = runner_module._Run(runner.contract)
    outcome = {}

    def check():
        runner._calling.run = run
        outcome["connected"] = runner.check_web3_connection()

    thread = threading.Thread(target=check)
    thread.start()
    thread.join(10)
    assert outcome == {"connected": False} and len(asked) == 1
