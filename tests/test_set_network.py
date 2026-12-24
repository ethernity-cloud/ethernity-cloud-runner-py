"""EthernityCloudRunner.set_network moves a runner to another network whole.
On a connected runner the protocol and token contracts are built again for
the network set, as connect() builds them, and the image registry contract,
the node, the order and the enclave details of the network left are dropped,
so every read and every transaction of a later run goes to the contracts of
the network set, at that network's RPC and signed for its chain. A call that
raises changes nothing: a name the table does not hold (ValueError), a run or
a session in progress (RuntimeError), a provider of the network set that does
not answer (ConnectionError). No chain: the protocol contracts and the image
registries the runner builds are the real ones over a provider that answers
each read from the ABI of the function called and keeps, with the RPC URL of
the network its contract was built for, every read and every transaction it
is sent; the reads of the terms, the request's add and the approval are
stand-ins that send fixed transactions through the runner's sends, and the
order a node places and the task's result are stand-ins (test_request_flow.py
runs them over a stand-in chain). The registry answers each image's suite-2
key set and session, and the validators' key store, reached through the PoX,
answers each key set's record (suite2_reference)."""
import hashlib
import threading
from types import SimpleNamespace

import pytest
import rlp
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from eth_abi import decode, encode
from eth_account import Account
from eth_utils import function_abi_to_4byte_selector, keccak
from eth_utils.abi import get_abi_input_types, get_abi_output_types
from web3 import Web3
from web3.providers.base import BaseProvider

import ethernity_cloud_runner_py.runner as runner_module
import ethernity_cloud_runner_py.session as session_module
from ethernity_cloud_runner_py.contract.abi.keySetAbi import (APPROVALS_ABI, KEY_STORE_ABI, POX_APPROVALS_ABI,
                                                             VALIDATOR_REGISTRY_ABI)
from chain_standin import Clock
from ethernity_cloud_runner_py.contract.abi.olderCallsAbi import OLDER_CALLS_ABI
from ethernity_cloud_runner_py.contract.abi.poxAbi import POX_ABI, REGISTRY_ABI, TOKEN_ABI
from ethernity_cloud_runner_py.contract.operation.imageRegistryContract import ImageRegistryContract
from ethernity_cloud_runner_py.contract.operation.protocolContract import protocolContract
from ethernity_cloud_runner_py.enums import ZERO_CHECKSUM, ECNetwork, ECStatus
from ethernity_cloud_runner_py.ipfs import cidv1_raw
from ethernity_cloud_runner_py.proof_tags import OrderOf, proof_key, start_tag_message, tag
from ethernity_cloud_runner_py.request_strings import image_string, input_string
from ethernity_cloud_runner_py.result_keys import RequestKeys, new_request_keys
from ethernity_cloud_runner_py.sends import Send
from ethernity_cloud_runner_py.session_rows import start_head, start_statement_bytes
from suite2_reference import hybrid_key_pair, key_set_value
from ethernity_cloud_runner_py.runner import EthernityCloudRunner

KEY = "0x" + "11" * 32
WALLET = Account.from_key(KEY).address
TX = "0x" + "ab" * 32
NONCE = 7
BASE_FEE = 20 * 10 ** 9
ORDER = 7
SECURELOCK = "my-dapp-securelock"
RESOURCES = {"cpu": 1, "memory": 1, "storage": 40, "bandwidth": 1, "max_price_per_cu_hour_wei": 3 * 10 ** 18}
# The arguments of the add the stand-in of create_task sends.
ADD = ((1, 1, 40, 1, 1, 1, 0), 100, 1, 1, 3 * 10 ** 18, 0, 10 ** 18, 0, 0, "image", "code", "input", "")
RESULT = {"success": True, "result_task_code": "SUCCESS", "result_task_code_int": 0, "value": "ok"}

AMOY = ("POLYGON", "AMOY")
AMOY_UNSAFE = ("POLYGON", "AMOY_UNSAFE")
TESTNET = ("BLOXBERG", "TESTNET")
TESTNET_UNSAFE = ("BLOXBERG", "TESTNET_UNSAFE")
SEPOLIA = ("ETHEREUM", "SEPOLIA")
IOTEX = ("IOTEX", "TESTNET")
# The PoX and the token the runner is given on each network the table records none of: addresses of the
# test's own. BLOXBERG TESTNET's are the table's.
DEPLOYMENTS = {
    AMOY: {"pox": Web3.to_checksum_address("0x" + "b1" * 20), "token": Web3.to_checksum_address("0x" + "c1" * 20)},
    AMOY_UNSAFE: {"pox": Web3.to_checksum_address("0x" + "b1" * 20),
                  "token": Web3.to_checksum_address("0x" + "c1" * 20)},
    TESTNET_UNSAFE: {"pox": ECNetwork.BLOXBERG.TESTNET.PROTOCOL_ADDRESS,
                     "token": ECNetwork.BLOXBERG.TESTNET.TOKEN_ADDRESS},
    SEPOLIA: {"pox": Web3.to_checksum_address("0x" + "b2" * 20), "token": Web3.to_checksum_address("0x" + "c2" * 20)},
    IOTEX: {"pox": Web3.to_checksum_address("0x" + "b3" * 20), "token": Web3.to_checksum_address("0x" + "c3" * 20)},
}
# The image registry every PoX names (imageRegistryAddress()).
REGISTRY = Web3.to_checksum_address("0x" + "e1" * 20)
# (network connected on, network set): a pair of networks on one chain, both ways, and pairs across chains.
SWITCHES = [(TESTNET, TESTNET_UNSAFE), (TESTNET_UNSAFE, TESTNET), (AMOY, TESTNET), (TESTNET, AMOY),
            (AMOY, IOTEX), (IOTEX, TESTNET)]
EVERY_SWITCH = pytest.mark.parametrize(
    "first, second", SWITCHES, ids=[f"{a[0]} {a[1]} to {b[0]} {b[1]}" for a, b in SWITCHES])

# The functions of the protocol, the token and the image registry, by selector.
FUNCTIONS = {bytes(function_abi_to_4byte_selector(entry)): entry
             for abi in (OLDER_CALLS_ABI, POX_ABI, TOKEN_ABI, REGISTRY_ABI, POX_APPROVALS_ABI,
                         APPROVALS_ABI, VALIDATOR_REGISTRY_ABI, KEY_STORE_ABI)
             for entry in abi if entry.get("type") == "function"}
# The images' suite-2 key sets the registry answers, their sessions, the road
# to the validators' key store and its records of the key sets' digests.
SECURELOCK_SESSION, TRUSTEDZONE_SESSION = "my-dapp-securelock-session", "trustedzone-session"
SECURELOCK_KEY_SET = key_set_value(hybrid_key_pair(b"\x01" * 32)[1])
TRUSTEDZONE_PRIVATE_KEY, TRUSTEDZONE_PUBLIC_KEY = hybrid_key_pair(b"\x02" * 32)
TRUSTEDZONE_KEY_SET = key_set_value(TRUSTEDZONE_PUBLIC_KEY)
APPROVALS, VALIDATORS, KEY_STORE = (Web3.to_checksum_address("0x" + byte * 20) for byte in ("a1", "a2", "a3"))
RECORDS = {f"{SECURELOCK_SESSION}/keyset/2": [1, hashlib.sha256(SECURELOCK_KEY_SET).digest(), 0],
           f"{TRUSTEDZONE_SESSION}/keyset/2": [1, hashlib.sha256(TRUSTEDZONE_KEY_SET).digest(), 0]}
# What a read answers where the zero value of its outputs does not do: a wallet of 1000 tokens and an image
# the registry records.
ANSWERS = {
    "VERSION": ["2.0"],
    "suitesAdmitted": [2],
    "imageRegistryAddress": [REGISTRY],
    "balanceOf": [Web3.to_wei(1000, "ether")],
    "getLatestTrustedZoneImageCertPublicKey": ["QmTrustedzone", "trustedzone certificate", "QmTrustedzoneCompose"],
    "getLatestImageVersionPublicKey": ["QmSecurelock", "securelock certificate", "QmCompose"],
    "imageKeySet": [SECURELOCK_KEY_SET],
    "trustedZoneImageKeySet": [TRUSTEDZONE_KEY_SET],
    "getImageSession": [SECURELOCK_SESSION],
    "getTrustedZoneImageSession": [TRUSTEDZONE_SESSION],
    "approvalsAddress": [APPROVALS],
    "registry": [VALIDATORS],
    "keyStore": [KEY_STORE],
    "identityKey": lambda arguments: RECORDS.get(arguments[0], [0, b"", 0]),
}
# The answer of a read the contract reverts.
REVERTS = object()


class Reverted:
    """The answer of a call that reverts with the contract's reason `reason` (_Rpc)."""

    def __init__(self, reason):
        self.reason = reason


def _entry(network):
    return getattr(getattr(ECNetwork, network[0]), network[1])


def _deployment(network):
    """(PoX, token) of `network` in a test: those it is given (DEPLOYMENTS), else the table's."""
    given = DEPLOYMENTS.get(network)
    if given is not None:
        return given["pox"], given["token"]
    entry = _entry(network)
    return Web3.to_checksum_address(entry.PROTOCOL_ADDRESS), Web3.to_checksum_address(entry.TOKEN_ADDRESS)


# The token each PoX of a test names (erc20Address()).
TOKENS = {_deployment(network)[0]: _deployment(network)[1] for network in [TESTNET] + list(DEPLOYMENTS)}


def _zero(kind):
    """The zero value of an ABI type."""
    if kind.endswith("]"):
        return []
    if kind.startswith(("uint", "int")):
        return 0
    if kind == "bool":
        return False
    if kind == "string":
        return ""
    if kind == "address":
        return "0x" + "00" * 20
    raise AssertionError(f"no zero value for {kind}")


def _called(to, data):
    """(contract, function, arguments) of a call: the contract's address in its EIP-55 form, the ABI entry of
    the function its selector names and its decoded arguments, addresses in their EIP-55 form."""
    data = bytes.fromhex(data[2:]) if isinstance(data, str) else data
    function = FUNCTIONS[data[:4]]
    kinds = get_abi_input_types(function)
    arguments = tuple(Web3.to_checksum_address(value) if kind == "address" else value
                      for kind, value in zip(kinds, decode(kinds, data[4:])))
    return Web3.to_checksum_address(to), function, arguments


def _signed(raw):
    """(chain id, recipient, data) of a signed transaction: a type-2 one, or a legacy one signed for a chain."""
    if raw[0] == 2:
        fields = rlp.decode(raw[1:])
        return int.from_bytes(fields[0], "big"), fields[5], fields[7]
    fields = rlp.decode(raw)
    return (int.from_bytes(fields[6], "big") - 35) // 2, fields[3], fields[5]


class _Rpc(BaseProvider):
    """The RPC endpoint of a table entry. A read is answered with the test's `answers` for the function called,
    else ANSWERS' values, else the zero value of each of its outputs, and kept in `log` as ("read", RPC URL,
    contract, function, arguments); an answer that is a function is called with the read's arguments, and the
    answer REVERTS is the node's error for a call that reverts, Reverted(reason) its error for a call that
    reverts with the contract's reason. A log query is answered by the function
    answers["logs"] of the query, none where it holds none. A raw transaction is answered with TX and
    kept as ("send", RPC URL, the chain id it is signed for, contract, function, arguments); its receipt is a
    mined one without logs. An endpoint whose URL is in `down` does not answer is_connected. `wallets` keeps,
    in order, the wallet each request names or is signed by: ("nonce", address) for a transaction count,
    ("estimate", address) for a gas estimate's sender, ("call", address) for a read made from an address,
    ("signed", address) for the signer recovered from a raw transaction. Each of `hooks` is called with (RPC
    URL, method, params) before a request is answered, and with the method "is_connected" before that
    question is."""

    def __init__(self, entry, log, down, wallets, answers, hooks):
        super().__init__()
        self.url = entry.RPC_URL
        self.chain_id = entry.CHAIN_ID
        self.log = log
        self.down = down
        self.wallets = wallets
        self.answers = answers
        self.hooks = hooks

    def is_connected(self, show_traceback=False):
        for hook in list(self.hooks):
            hook(self.url, "is_connected", ())
        return self.url not in self.down

    def make_request(self, method, params):
        for hook in list(self.hooks):
            hook(self.url, method, params)
        if method == "eth_chainId":
            return self._answer(hex(self.chain_id))
        if method == "eth_call":
            to, function, arguments = _called(params[0]["to"], params[0].get("data") or params[0]["input"])
            self.log.append(("read", self.url, to, function["name"], arguments))
            if params[0].get("from"):
                self.wallets.append(("call", Web3.to_checksum_address(params[0]["from"])))
            kinds = get_abi_output_types(function)
            values = self.answers.get(function["name"], ANSWERS.get(function["name"]))
            if function["name"] == "erc20Address" and values is None:
                values = [TOKENS[to]]
            if callable(values):
                values = values(arguments)
            if values is REVERTS:
                return {"jsonrpc": "2.0", "id": 1, "error": {"code": 3, "message": "execution reverted"}}
            if isinstance(values, Reverted):
                return {"jsonrpc": "2.0", "id": 1, "error": {
                    "code": 3, "message": f"execution reverted: {values.reason}",
                    "data": "0x08c379a0" + encode(["string"], [values.reason]).hex()}}
            return self._answer("0x" + encode(kinds, values or [_zero(kind) for kind in kinds]).hex())
        if method == "eth_getLogs":
            return self._answer(self.answers.get("logs", lambda query: [])(params[0]))
        if method == "eth_getTransactionReceipt":
            return self._answer({"transactionHash": params[0], "status": "0x1", "blockNumber": "0x1", "logs": []})
        if method == "eth_getTransactionCount":
            self.wallets.append(("nonce", Web3.to_checksum_address(params[0])))
            return self._answer(hex(NONCE))
        if method == "eth_getBlockByNumber":
            return self._answer({"number": "0x1", "timestamp": "0x1", "baseFeePerGas": hex(BASE_FEE)})
        if method == "eth_blockNumber":
            return self._answer("0x1")
        if method == "eth_estimateGas":
            self.wallets.append(("estimate", Web3.to_checksum_address(params[0]["from"])))
            return self._answer(hex(50_000))
        if method == "eth_sendRawTransaction":
            chain_id, recipient, data = _signed(bytes.fromhex(params[0][2:]))
            to, function, arguments = _called(recipient, data)
            self.log.append(("send", self.url, chain_id, to, function["name"], arguments))
            self.wallets.append(("signed", Account.recover_transaction(params[0])))
            return self._answer(TX)
        raise AssertionError(f"unexpected request {method}")

    @staticmethod
    def _answer(result):
        return {"jsonrpc": "2.0", "id": 1, "result": result}


@pytest.fixture
def chain(monkeypatch, tmp_path):
    """Every protocol contract and image registry the runner module builds sends its requests to a _Rpc of
    the network it is built for. chain.log lists what the endpoints were sent, in order, chain.wallets the
    wallet each request named or was signed by, and chain.down the RPC URLs that do not answer;
    chain.answers holds a test's own answers by function name and chain.hooks the functions called before
    each request. The held cache is a directory of the test's own and no fee ceiling is set in the
    environment."""
    log, down, wallets, answers, hooks = [], set(), [], {}, []

    class Protocol(protocolContract):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.provider.provider = _Rpc(self.network_config, log, down, wallets, answers, hooks)

    class Registry(ImageRegistryContract):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.provider.provider = _Rpc(self.network_config, log, down, wallets, answers, hooks)

    monkeypatch.setattr(runner_module, "protocolContract", Protocol)
    monkeypatch.setattr(runner_module, "ImageRegistryContract", Registry)
    monkeypatch.setenv("ETHERNITY_CLOUD_HELD_DIR", str(tmp_path / "held"))
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))
    monkeypatch.delenv("ECLD_MAX_FEE_PER_GAS", raising=False)
    return SimpleNamespace(log=log, down=down, wallets=wallets, answers=answers, hooks=hooks)


# A session order of the tests' own: its request DO_REQUEST, its keys and the CID of its challenge, the task
# wallet of its start, the trustedzone key that signs the start's statement and its public key in PEM.
DO_REQUEST, DP_REQUEST = 41, 5
NODE = Web3.to_checksum_address("0x" + "22" * 20)
SESSION_KEYS = RequestKeys("5e" * 32, bytes(32))
SESSION_CHALLENGE = cidv1_raw(b"the session's challenge line")
TASK_WALLET = Web3.to_checksum_address("0x" + "56" * 20)
START_KEY = ec.generate_private_key(ec.SECP384R1())
START_PEM = START_KEY.public_key().public_bytes(serialization.Encoding.PEM,
                                                serialization.PublicFormat.SubjectPublicKeyInfo).decode("ascii")
SESSION_STARTED = "0x" + keccak(text="SessionStarted(uint256,address,bytes)").hex()
DOREQUEST_DATA = "0x" + keccak(text="DORequestData(uint256,string,string,string,string)").hex()


def _log(address, topics, data):
    return {"address": address, "topics": topics, "data": "0x" + data.hex(), "blockNumber": "0x1",
            "transactionHash": "0x" + "00" * 32, "transactionIndex": "0x0", "blockHash": "0x" + "01" * 32,
            "logIndex": "0x0", "removed": False}


def in_session(chain, wallet=WALLET, network=AMOY):
    """The chain answers for order ORDER as a session of `wallet` running on `network`: its request DO_REQUEST
    of one hour, a session's (getDORequestImages), its strings logged in its block 1 naming SESSION_CHALLENGE
    and the trustedzone of `network`; the session started in block 1 by TASK_WALLET with an attestation that
    verifies under START_PEM, the trustedzone's newest certified build, and the tag of SESSION_KEYS's proof
    key; no row of either direction, 16 rows bought."""
    entry, pox = _entry(network), _deployment(network)[0]
    order = OrderOf(entry.CHAIN_ID, pox, ORDER, TASK_WALLET)
    attestation = (START_KEY.sign(start_statement_bytes(ORDER, TASK_WALLET), ec.ECDSA(hashes.SHA256()))
                   + tag(proof_key(SESSION_KEYS.client_challenge), start_tag_message(order)))
    order_topic = "0x" + ORDER.to_bytes(32, "big").hex()
    strings = (image_string("QmImage", entry.TRUSTEDZONE_IMAGE, "QmCompose", SESSION_CHALLENGE),
               f"v4:QmCode:{ZERO_CHECKSUM}", input_string("", ZERO_CHECKSUM, True), "")
    logs = {SESSION_STARTED: _log(pox, [SESSION_STARTED, order_topic], encode(["address", "bytes"],
                                                                              [TASK_WALLET, attestation])),
            DOREQUEST_DATA: _log(pox, [DOREQUEST_DATA, "0x" + DO_REQUEST.to_bytes(32, "big").hex()],
                                 encode(["string"] * 4, list(strings)))}
    chain.answers.update({
        "_getOrder": [wallet, NODE, DO_REQUEST, DP_REQUEST, 1],
        "getOrderStatus": [1],
        "getDORequestStamp": [1, 1, 1, 1, 3600, 1, 0, 1, b"\x00" * 22, 1],
        "orderDeclared": [0, 0, 900],
        "getDORequestImages": [0, 0, b"\x00" * 32, True, "0x" + "00" * 20],
        "sessionOf": [TASK_WALLET, 1, 1, 1, 0, 0, 1, 1, 0, 16, start_head(order, attestation), b"\x00" * 32, NODE,
                      wallet],
        "getLatestTrustedZoneImageCertPublicKey": ["QmTrustedzone", START_PEM, "QmTrustedzoneCompose"],
        "trustedZoneVersionsHash": REVERTS,
        "logs": lambda query: [logs[query["topics"][0]]] if query["topics"][0] in logs else [],
    })


def _runner(network, connect=True, key=KEY):
    """A `network` runner with `key`, a Kubo API of its own as storage and the test's clock, connected
    unless `connect` is false. The reads of the terms pass; its request is the add of ADD, made with
    SESSION_KEYS and SESSION_CHALLENGE as its keys and its challenge, which its key ring keeps, and its approval
    the approval of ORDER, each sent through the runner's sends to the contract it holds when it is made;
    a node places ORDER on the request; the task's result is RESULT."""
    runner = EthernityCloudRunner(*network, contracts=DEPLOYMENTS.get(network))
    runner.set_private_key(key)
    runner.set_storage_ipfs("http://kubo.invalid:5001/api/v0", "writer-token")
    runner._clock = Clock()
    if connect:
        runner.connect()

    def sent(what, call):
        pox = runner.contract.pox_contract
        runner._sends().send(Send(what, lambda: call(pox.functions), lambda block: True))
        return True

    def check_order_for_task():
        runner.order_id = ORDER
        return True

    def create_task(code):
        runner.request_keys, runner.challenge_ipfs_hash = SESSION_KEYS, SESSION_CHALLENGE
        runner.key_ring.keep(SESSION_CHALLENGE, SESSION_KEYS)
        return sent("The request", lambda functions: functions.addDORequestV2(*ADD))

    runner._check_terms = lambda session: None
    runner.create_task = create_task
    runner.check_order_for_task = check_order_for_task
    runner.approve_task = lambda: sent("The approval", lambda functions: functions._approveOrder(ORDER))
    runner.process_task = lambda: dict(RESULT)
    return runner


def stub_handle(runner, order_id, **made_with):
    """A handle that reads nothing: its order and its hours, in the place of EthernityCloudSession."""
    return SimpleNamespace(order_id=order_id, duration_hours=1)


def _switch(runner, network):
    """set_network to `network`, with the contracts the test gives it (DEPLOYMENTS)."""
    runner.set_network(*network, contracts=DEPLOYMENTS.get(network))


# The reads of the PoX's check before a run (verify_protocol), in their order.
VERIFY_READS = ["VERSION", "erc20Address", "suitesAdmitted", "imageRegistryAddress", "stateRegistryAddress",
                "approvalsAddress", "matchingAddress", "pricingAddress", "readerAddress", "reservationBrokerAddress"]


def _run(runner):
    """A run to its end, run() and the task thread it starts."""
    runner.run(RESOURCES, SECURELOCK, "v3", "code")
    runner.task_thread.join(10)
    assert not runner.task_thread.is_alive()
    assert runner.last_error is None
    assert runner.status == ECStatus.SUCCESS


def _key_set_reads(network):
    """The reads of the gate a run of `network` makes after the image registry's entries: the two images'
    key sets; then, off an -unsafe network, the securelock's session, the road to the validators' key store
    through the PoX, its record of the securelock's key set, the trustedzone's session and its record."""
    url = _entry(network).RPC_URL
    pox, registry = _deployment(network)[0], REGISTRY
    reads = [("read", url, registry, "imageKeySet", ("QmSecurelock", 2)),
             ("read", url, registry, "trustedZoneImageKeySet", ("QmTrustedzone", 2))]
    if network[1].endswith("_UNSAFE"):
        return reads
    return reads + [
        ("read", url, registry, "getImageSession", ("QmSecurelock",)),
        ("read", url, pox, "approvalsAddress", ()),
        ("read", url, APPROVALS, "registry", ()),
        ("read", url, VALIDATORS, "keyStore", ()),
        ("read", url, KEY_STORE, "identityKey", (f"{SECURELOCK_SESSION}/keyset/2",)),
        ("read", url, registry, "getTrustedZoneImageSession", ("QmTrustedzone",)),
        ("read", url, KEY_STORE, "identityKey", (f"{TRUSTEDZONE_SESSION}/keyset/2",)),
    ]


def _expected(network):
    """What a run of RESOURCES on `network` reads and sends, in order: every read at the network's PoX and
    image registry, the request and the approval of the order at the PoX, each at the network's RPC and
    each transaction signed for its chain."""
    entry = _entry(network)
    url, chain_id = entry.RPC_URL, entry.CHAIN_ID
    pox, registry = _deployment(network)[0], REGISTRY
    walk = [("read", url, pox, name, ()) for name in VERIFY_READS] + [
        ("read", url, registry, "getLatestTrustedZoneImageCertPublicKey", (entry.TRUSTEDZONE_IMAGE, "v3")),
        ("read", url, registry, "getLatestImageVersionPublicKey", (SECURELOCK, "v3")),
    ] + _key_set_reads(network)
    return walk + [
        ("send", url, chain_id, pox, "addDORequestV2", ADD),
        ("send", url, chain_id, pox, "_approveOrder", (ORDER,)),
    ]


def _held(runner):
    """What names the runner's network: the names, the table entry, the default trustedzone, the block time
    and the contract objects."""
    return (runner.network_name, runner.network_type, runner.network_config, runner.trustedZoneImage,
            runner.block_time, runner.contract, runner.protocol_contract, runner.token_contract,
            runner.image_registry_contract, runner.ipfs_client)


# ---- a run after a switch ----

@EVERY_SWITCH
def test_a_run_after_set_network_reads_and_sends_on_the_network_set(chain, first, second):
    runner = _runner(first)
    _run(runner)
    assert chain.log == _expected(first)
    del chain.log[:]
    _switch(runner, second)
    _run(runner)
    assert chain.log == _expected(second)
    assert {wallet for _, wallet in chain.wallets} == {WALLET}


@EVERY_SWITCH
def test_a_first_run_after_set_network_reads_and_sends_on_the_network_set(chain, first, second):
    runner = _runner(first)
    _switch(runner, second)
    assert chain.log == []
    _run(runner)
    assert chain.log == _expected(second)


@EVERY_SWITCH
def test_a_session_submitted_after_set_network_reads_and_sends_on_the_network_set(chain, monkeypatch, first, second):
    monkeypatch.setattr(session_module, "EthernityCloudSession", stub_handle)
    runner = _runner(first)
    _switch(runner, second)
    assert runner.run_session(RESOURCES, SECURELOCK, "v3", "code").order_id == ORDER
    assert chain.log == _expected(second)


def test_a_switch_to_the_unsafe_twin_runs_on_the_same_contracts_with_the_unsafe_trustedzone(chain):
    runner = _runner(TESTNET)
    _run(runner)
    del chain.log[:]
    _switch(runner, TESTNET_UNSAFE)
    runner.run(RESOURCES, f"{SECURELOCK}-unsafe", "v3", "code")
    runner.task_thread.join(10)
    assert runner.status == ECStatus.SUCCESS
    # The -unsafe twin's walk: its trustedzone's entry, and the two key sets
    # alone, with no session and no record read.
    walk = _expected(TESTNET_UNSAFE)
    registry_reads = len(VERIFY_READS)
    assert walk[registry_reads] == walk[registry_reads][:4] + (("etny-pynithy-testnet-pox20-unsafe", "v3"),)
    walk[registry_reads + 1] = walk[registry_reads + 1][:4] + ((f"{SECURELOCK}-unsafe", "v3"),)
    assert [step[3] for step in walk[registry_reads + 2:registry_reads + 4]] == ["imageKeySet",
                                                                                 "trustedZoneImageKeySet"]
    assert walk[registry_reads + 4][4] == "addDORequestV2"
    assert chain.log == walk


# ---- what the runner holds after a switch ----

@EVERY_SWITCH
def test_a_connected_runner_holds_the_contracts_of_the_network_set(chain, first, second):
    runner = _runner(first)
    left = runner.contract
    _switch(runner, second)
    entry = _entry(second)
    pox, token = _deployment(second)
    assert (runner.network_name, runner.network_type) == second
    assert runner.network_config is entry
    assert runner.contract is not left
    assert runner.contract.network_config is entry
    assert runner.contract.chain_id == entry.CHAIN_ID
    assert runner.contract.provider.provider.url == entry.RPC_URL
    assert runner.contract.get_protocol_address() == pox
    assert runner.contract.get_token_address() == token
    assert runner.protocol_contract is runner.contract.protocol_contract
    assert runner.protocol_contract.address == pox
    assert runner.token_contract is runner.contract.token_contract
    assert runner.token_contract.address == token
    assert runner.contract.signer is runner.signer
    assert runner.trustedZoneImage == entry.TRUSTEDZONE_IMAGE
    assert runner.block_time == entry.BLOCK_TIME
    assert chain.log == []


def test_a_read_outside_a_run_goes_to_the_pox_of_the_network_set(chain):
    """list_sessions reads through list_requests: the PoX's check and the counts of requests, every read at the
    PoX of the network set and its RPC."""
    runner = _runner(AMOY)
    _switch(runner, SEPOLIA)
    assert runner.list_sessions(hours=1) == []
    url, pox = ECNetwork.ETHEREUM.SEPOLIA.RPC_URL, DEPLOYMENTS[SEPOLIA]["pox"]
    assert chain.log == [("read", url, pox, name, ()) for name in VERIFY_READS + ["_getDORequestsCount"] * 2]


def test_the_network_left_keeps_nothing_of_its_last_run(chain):
    runner = _runner(AMOY)
    _run(runner)
    # What a request of the runner's own leaves beside the order: its keys and its challenge, its hash and
    # the node it names.
    runner.request_keys, runner.challenge_ipfs_hash = new_request_keys(), "bafkreichallenge"
    runner.do_request, runner.do_hash = 40, TX
    runner.node_address = Web3.to_checksum_address("0x" + "22" * 20)
    runner._esr_wallet_memo[SECURELOCK] = WALLET
    assert runner.image_registry_contract is not None
    assert (runner.order_id, runner.enclave_image_ipfs_hash) == (ORDER, "QmSecurelock")
    _switch(runner, SEPOLIA)
    assert runner.image_registry_contract is None
    assert runner.release_contracts is None
    assert (runner.order, runner.order_id, runner.do_request, runner.do_hash) == (None, -1, -1, None)
    assert (runner.request_keys, runner.challenge_ipfs_hash) == (None, "")
    assert runner.node_address == ""
    assert (runner.enclave_image_ipfs_hash, runner.enclave_public_key,
            runner.enclave_docker_compose_ipfs_hash) == ("", "", "")
    assert runner._esr_wallet_memo == {}
    # The last run's outcome, the resources, the securelock and the key stay the runner's.
    assert runner.get_result()["value"] == "ok"
    assert runner.status == ECStatus.SUCCESS
    assert runner.resources == RESOURCES
    assert (runner.securelock_enclave, runner.securelock_version) == (SECURELOCK, "v3")
    assert runner.signer.address == WALLET


def test_the_ceiling_set_with_set_max_fee_per_gas_is_the_ceiling_on_the_network_set(chain):
    runner = _runner(AMOY)
    runner.set_max_fee_per_gas(600)
    _switch(runner, SEPOLIA)
    assert runner.contract.fee_ceiling() == (600 * 10 ** 9, "set with set_max_fee_per_gas")


def test_without_a_ceiling_set_the_fees_are_those_of_the_network_set(chain):
    runner = _runner(AMOY)
    assert runner.contract.fee_ceiling() == (500 * 10 ** 9, "the network's default")
    _switch(runner, SEPOLIA)
    assert runner.contract.fee_ceiling() == (15 * 10 ** 9, "the network's default")
    assert runner.contract.max_priority_fee_per_gas == 1


def test_an_unconnected_runner_is_moved_without_a_contract_and_connects_on_the_network_set(chain):
    runner = _runner(AMOY, connect=False)
    _switch(runner, IOTEX)
    assert (runner.network_name, runner.network_type) == IOTEX
    assert runner.network_config is ECNetwork.IOTEX.TESTNET
    assert (runner.contract, runner.protocol_contract, runner.token_contract) == (None, None, None)
    runner.connect()
    assert runner.protocol_contract.address == DEPLOYMENTS[IOTEX]["pox"]
    _run(runner)
    assert chain.log == _expected(IOTEX)


def test_the_block_time_is_the_one_of_the_network_set():
    runner = EthernityCloudRunner(*TESTNET)
    assert runner.block_time == 5
    runner.set_network(*AMOY)
    assert runner.block_time == 2


# ---- a call that raises changes nothing ----

IN_PROGRESS = ("A run or a session of this runner is in progress on POLYGON AMOY: set_network() is refused "
               "until the run has ended or, after a session, the session is closed with session.close(wait=True) "
               "or the runner with close(). Use another EthernityCloudRunner for ETHEREUM SEPOLIA.")


def test_set_network_is_refused_while_a_run_is_in_progress(chain):
    runner = _runner(AMOY)
    reached, release = threading.Event(), threading.Event()

    def process_task():
        reached.set()
        assert release.wait(10)
        return dict(RESULT)

    runner.process_task = process_task
    runner.run(RESOURCES, SECURELOCK, "v3", "code")
    try:
        assert reached.wait(10)
        held = _held(runner)
        with pytest.raises(RuntimeError) as refusal:
            _switch(runner, SEPOLIA)
        assert str(refusal.value) == IN_PROGRESS
        assert _held(runner) == held
    finally:
        release.set()
        runner.task_thread.join(10)
    assert runner.status == ECStatus.SUCCESS
    assert chain.log == _expected(AMOY)
    # The run has ended: the switch is taken.
    _switch(runner, SEPOLIA)
    assert runner.protocol_contract.address == DEPLOYMENTS[SEPOLIA]["pox"]


def test_set_network_is_refused_while_a_session_is_open(chain, monkeypatch):
    monkeypatch.setattr(session_module, "EthernityCloudSession", stub_handle)
    runner = _runner(AMOY)
    runner.run_session(RESOURCES, SECURELOCK, "v3", "code")
    held = _held(runner)
    with pytest.raises(RuntimeError) as refusal:
        _switch(runner, SEPOLIA)
    assert str(refusal.value) == IN_PROGRESS
    assert _held(runner) == held
    assert runner.is_running()


def test_set_network_is_refused_while_a_submission_holds_the_runners_lock(chain):
    """run() and run_session() submit under the runner's lock, which a submission that is starting holds
    before is_running() says so."""
    runner = _runner(AMOY)
    held = _held(runner)
    with runner._run_lock:
        assert not runner.is_running()
        with pytest.raises(RuntimeError) as refusal:
            _switch(runner, SEPOLIA)
    assert str(refusal.value) == IN_PROGRESS
    assert _held(runner) == held
    _switch(runner, IOTEX)
    assert not runner._run_lock.locked()
    _run(runner)
    assert chain.log == _expected(IOTEX)


@pytest.mark.parametrize("name, kind, message", [
    ("POLYGON", "NOPE", "Invalid network type: NOPE for network POLYGON"),
    ("NOPE", "AMOY", "Invalid network name: NOPE"),
    ("BLOXBERG", "AMOY_POX10", "Invalid network type: AMOY_POX10 for network BLOXBERG"),
])
@pytest.mark.parametrize("connect", [True, False], ids=["connected", "unconnected"])
def test_a_name_the_table_does_not_hold_leaves_the_runner_on_its_network(chain, connect, name, kind, message):
    runner = _runner(AMOY, connect=connect)
    held = _held(runner)
    with pytest.raises(ValueError, match=f"^{message}$"):
        runner.set_network(name, kind)
    assert _held(runner) == held
    assert (runner.network_name, runner.network_type) == AMOY


def test_a_provider_that_does_not_answer_leaves_the_runner_on_its_network(chain):
    runner = _runner(AMOY)
    _run(runner)
    held = _held(runner)
    order = runner.order_id
    chain.down.add(ECNetwork.BLOXBERG.TESTNET.RPC_URL)
    with pytest.raises(ConnectionError, match="^Failed to connect to Web3 provider.$"):
        _switch(runner, TESTNET)
    assert _held(runner) == held
    assert runner.order_id == order
    chain.down.clear()
    _switch(runner, TESTNET)
    assert runner.protocol_contract.address == "0x692De5b4AB4f782a97CCBf795903824710D4DB71"


def test_an_intake_client_is_rebuilt_under_the_key_of_the_network_set_on_a_connected_runner(chain):
    runner = _runner(TESTNET)
    runner.set_public_intake()
    left = runner.ipfs_client
    _switch(runner, AMOY)
    assert runner.ipfs_client is not left
    assert runner.ipfs_client.network == "polygon_amoy"
    assert runner.ipfs_client.intake_url == left.intake_url
