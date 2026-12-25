"""A node's error answer told from a revert (chain_reads.node_answer,
names_revert, node_error_message, reverts), each shape raised by web3 7.6
itself from the JSON-RPC answer of a stand-in chain (tests/chain_standin.py)
to a call, to a gas estimate and to a read of the head. web3 raises an error
answer to eth_call and eth_estimateGas as a ContractLogicError, which keeps
a message and a data, or as a Web3RPCError, which keeps the whole answer,
and every error answer to another request as a Web3RPCError. A revert is
the contract's answer, raised as web3 raises it; a node's other error is
chain_reads.NodeError, naming the read and the node's message; a block a
replica does not hold is NotHeld; an answer that carries no node's answer
is neither. A send tells and raises a node's error answer to its estimate,
refuses a send whose estimate and replay both revert, and makes every other
estimate and replay again. A provider of rpc.rpc_provider asks its RPC
alone: an off-chain look-up's answer is raised as a revert."""
import pytest
import requests
from eth_abi import encode
from eth_utils import keccak
from web3 import Web3
from web3.exceptions import ContractLogicError, OffchainLookup

from chain_standin import Chain, Clock, rpc_error
from ethernity_cloud_runner_py.chain_reads import (ChainReads, NodeError, NotHeld, node_error_message, read_name,
                                                   reverts)
from ethernity_cloud_runner_py.contract.abi.poxAbi import POX_ABI
from ethernity_cloud_runner_py.rpc import rpc_provider
from ethernity_cloud_runner_py.sends import ESTIMATE_ANSWERED, SendRefused
from test_sends import POX, WALLET, _add, _ours, _requests
from test_sends import _world as _send_world

MESSAGE = "the node is out of its request quota"
REASON = "no such order"
REASON_DATA = "0x08c379a0" + encode(["string"], [REASON]).hex()
CUSTOM_DATA = "0x" + keccak(text="OrderNotFound(uint256)")[:4].hex() + encode(["uint256"], [7]).hex()
PANIC_DATA = "0x4e487b71" + encode(["uint256"], [0x11]).hex()
NAMED_ANOTHER_WAY = f"VM Exception while processing transaction: revert {REASON}"
RELAYED = "Internal JSON-RPC error."
NO_METHOD = "the method eth_call does not exist/is not available"

# The answers that are the contract's: a revert.
REVERTS = {
    "Error(string) under code 3": rpc_error(f"execution reverted: {REASON}", 3, REASON_DATA),
    "Error(string) under another code": rpc_error(f"execution reverted: {REASON}", -32000, REASON_DATA),
    "execution reverted with no data": rpc_error("execution reverted", -32000),
    "OpenEthereum's reason": rpc_error("VM execution error.", -32015, "Reverted " + REASON_DATA),
    "OpenEthereum's selector alone": rpc_error("VM execution error.", -32015, "Reverted 0x08c379a0"),
    "OpenEthereum's revert of no data": rpc_error("VM execution error.", -32015, "Reverted 0x"),
    "a custom error": rpc_error("execution reverted", 3, CUSTOM_DATA),
    "a Panic": rpc_error("execution reverted", 3, PANIC_DATA),
    "0x under code 3": rpc_error("execution reverted", 3, "0x"),
    "named another way, with Error(string) data": rpc_error(NAMED_ANOTHER_WAY, -32000, REASON_DATA),
    "named another way, with no data": rpc_error(NAMED_ANOTHER_WAY, -32000),
    "relayed": rpc_error(RELAYED, -32603, {"code": 3, "message": f"execution reverted: {REASON}",
                                           "data": REASON_DATA}),
    "hex data of four bytes beside a message that names none": rpc_error("VM execution error.", -32015,
                                                                         "0x12345678"),
    "data null beside an empty message": rpc_error("", -32000, None),
}
# The answers that are a node's error, with the node's message the NodeError names.
NODE_ERRORS = {
    "a code and a message": (rpc_error(MESSAGE), MESSAGE),
    "a code and a message under code 3": (rpc_error(MESSAGE, 3), MESSAGE),
    "data null": (rpc_error(MESSAGE, -32000, None), MESSAGE),
    "a data text under ten characters": (rpc_error(MESSAGE, -32000, "busy"), MESSAGE),
    "relayed with a code of its own": (rpc_error(RELAYED, -32603, {"code": -32000, "message": MESSAGE}), MESSAGE),
    "a method the node does not hold": (rpc_error(NO_METHOD, -32601), NO_METHOD),
}
# A node's error whose data, a text of ten characters or more, web3 keeps alone: the data's text is its message.
DATA_TEXTS = {
    "out of gas": (rpc_error("VM execution error.", -32015, "Out of gas"), "Out of gas"),
    "a bad instruction": (rpc_error("VM execution error.", -32015, "Bad instruction fd"), "Bad instruction fd"),
}
# The answers that carry no node's answer: neither a revert nor a node's error.
NO_ANSWER = {
    "a relay whose data holds no code": rpc_error(RELAYED, -32603, {"message": "Failed to fetch"}),
    "a data object without a code": rpc_error(MESSAGE, -32000, {"reason": "busy"}),
}
# The answers of a replica that does not hold the block.
NOT_HELD = {
    "header not found": rpc_error("header not found"),
    "header not found with data null": rpc_error("header not found", -32000, None),
}


def _answering(answer, methods=("eth_call", "eth_estimateGas")):
    """A stand-in chain whose node answers every request of `methods` with `answer`, and the PoX's function
    getOrderStatus(7) over it, with the chain's reads."""
    chain = Chain(Clock())
    chain.request_hooks.append(lambda method, params: answer if method in methods else None)
    w3 = chain.web3()
    function = w3.eth.contract(address=POX, abi=POX_ABI).functions.getOrderStatus(7)
    return chain, function, ChainReads(w3, chain.clock)


def _raised(call):
    """The error `call()` raises."""
    try:
        call()
    except Exception as error:
        return error
    raise AssertionError("the call answered")


# web3 warns where the reason of a revert is no UTF-8 (OpenEthereum's selector alone).
NO_UTF8 = pytest.mark.filterwarnings("ignore:Could not decode revert reason as UTF-8:RuntimeWarning")
EVERY_REVERT = pytest.mark.parametrize("answer", [
    pytest.param(answer, id=name, marks=[NO_UTF8] if name == "OpenEthereum's selector alone" else [])
    for name, answer in REVERTS.items()])


@EVERY_REVERT
def test_a_revert_of_a_call_is_the_contracts_answer_raised_as_web3_raises_it(answer):
    chain, function, reads = _answering(answer)
    error = _raised(lambda: reads.call_at(chain.head, function))
    assert not isinstance(error, (NodeError, NotHeld))
    assert reverts(error) and node_error_message(error) is None
    assert error.read_block == chain.head


@EVERY_REVERT
def test_a_revert_of_an_estimate_is_the_contracts_answer(answer):
    _, function, _ = _answering(answer)
    error = _raised(lambda: function.estimate_gas({"from": WALLET}))
    assert reverts(error) and node_error_message(error) is None


@pytest.mark.parametrize("answer, message", list(NODE_ERRORS.values()) + list(DATA_TEXTS.values()),
                         ids=list(NODE_ERRORS) + list(DATA_TEXTS))
def test_a_nodes_error_answer_to_a_call_is_a_node_error_naming_the_call_and_the_nodes_message(answer, message):
    chain, function, reads = _answering(answer)
    error = _raised(lambda: reads.call_at(chain.head, function))
    assert isinstance(error, NodeError)
    assert (error.read, error.message) == (read_name(function), message) == ("getOrderStatus(7)", message)
    assert str(error) == f"The read of getOrderStatus(7) met the node's error ({message})"
    assert not reverts(error)


@pytest.mark.parametrize("answer, message", list(NODE_ERRORS.values()) + list(DATA_TEXTS.values()),
                         ids=list(NODE_ERRORS) + list(DATA_TEXTS))
def test_a_nodes_error_answer_to_an_estimate_is_the_nodes_message(answer, message):
    _, function, _ = _answering(answer)
    error = _raised(lambda: function.estimate_gas({"from": WALLET}))
    assert node_error_message(error) == message and not reverts(error)


@pytest.mark.parametrize("answer, message", list(NODE_ERRORS.values()), ids=list(NODE_ERRORS))
def test_a_nodes_error_answer_to_the_head_is_a_node_error_of_the_block_latest(answer, message):
    _, _, reads = _answering(answer, methods=("eth_getBlockByNumber",))
    error = _raised(reads.head)
    assert isinstance(error, NodeError)
    assert (error.read, error.message) == ("the block latest", message)


@pytest.mark.parametrize("answer", list(NO_ANSWER.values()), ids=list(NO_ANSWER))
def test_an_answer_that_carries_no_nodes_answer_is_neither_a_revert_nor_a_node_error(answer):
    chain, function, reads = _answering(answer, methods=("eth_call", "eth_estimateGas", "eth_getBlockByNumber"))
    for call in (lambda: reads.call_at(chain.head, function), lambda: function.estimate_gas({"from": WALLET}),
                 reads.head):
        error = _raised(call)
        assert not isinstance(error, (NodeError, NotHeld))
        assert not reverts(error) and node_error_message(error) is None


@pytest.mark.parametrize("answer", list(NOT_HELD.values()), ids=list(NOT_HELD))
def test_a_block_the_replica_does_not_hold_is_not_held(answer):
    chain, function, reads = _answering(answer)
    error = _raised(lambda: reads.call_at(chain.head, function))
    assert isinstance(error, NotHeld)
    estimated = _raised(lambda: function.estimate_gas({"from": WALLET}))
    assert not reverts(estimated) and node_error_message(estimated) is None


# ---- at a send ----

def _first(world, answers):
    """The node answers the first requests of each method of `answers` with its answers, in order."""
    given = {method: list(answer) for method, answer in answers.items()}

    def hook(method, tx):
        return given[method].pop(0) if given.get(method) else None

    world.chain.call_hooks.append(hook)
    return given


def test_a_nodes_error_answer_to_the_estimate_is_told_and_raised_and_nothing_is_sent():
    world = _send_world()
    _first(world, {"eth_estimateGas": [rpc_error(MESSAGE, -32000, None)]})
    with pytest.raises(ContractLogicError):
        world.sender.send(_add(world))
    assert world.told == [ESTIMATE_ANSWERED.format(what="The request", message=MESSAGE)]
    assert world.chain.sent == [] and _requests(world) == 0


REVERTED = rpc_error(f"execution reverted: {REASON}", 3, REASON_DATA)


@pytest.mark.parametrize("answers", [
    {"eth_estimateGas": [REVERTED], "eth_call": [rpc_error(MESSAGE, -32000, None)]},
    {"eth_estimateGas": [NOT_HELD["header not found"]]},
    {"eth_estimateGas": [NOT_HELD["header not found with data null"]]},
    {"eth_estimateGas": [REVERTED], "eth_call": [NOT_HELD["header not found"]]},
    {"eth_estimateGas": [REVERTED], "eth_call": [NOT_HELD["header not found with data null"]]},
], ids=["a node's error to the replay", "header not found to the estimate",
        "header not found with data null to the estimate", "header not found to the replay",
        "header not found with data null to the replay"])
def test_an_estimate_or_a_replay_that_is_no_revert_is_made_again_and_the_send_lands_with_nothing_told(answers):
    world = _send_world()
    _first(world, answers)
    landed = world.sender.send(_add(world))
    assert landed.transaction_hash == _ours(world)[0] and len(_ours(world)) == 1
    assert world.told == [] and _requests(world) == 1


def test_an_estimate_and_a_replay_that_both_revert_with_a_reason_refuse_the_send():
    world = _send_world()
    _first(world, {"eth_estimateGas": [REVERTED], "eth_call": [REVERTED]})
    with pytest.raises(SendRefused) as refused:
        world.sender.send(_add(world))
    assert refused.value.reason == f"execution reverted: {REASON}"
    assert world.chain.sent == [] and world.told == []


# ---- the off-chain look-up ----

def test_a_call_answered_with_an_offchain_lookup_is_raised_as_a_revert_and_no_other_url_is_asked(monkeypatch):
    """The answer's data is an OffchainLookup that names the called contract as its sender and a URL: web3's
    default would request that URL and call again; a provider of rpc_provider asks its RPC alone."""
    lookup = "0x556f1830" + encode(["address", "string[]", "bytes", "bytes4", "bytes"], [
        POX, ["https://lookup.invalid/{sender}/{data}.json"], b"\x01", b"\x12\x34\x56\x78", b""]).hex()
    provider = rpc_provider("https://rpc.invalid")
    asked, outside = [], []

    def answer(method, params):
        asked.append(method)
        if method == "eth_chainId":
            return {"jsonrpc": "2.0", "id": 1, "result": hex(80002)}
        return rpc_error("execution reverted", 3, lookup)

    def request(session, method, url, *arguments, **keywords):
        outside.append(url)
        raise requests.exceptions.ConnectionError("no host is contacted")

    provider.make_request = answer
    monkeypatch.setattr(requests.Session, "request", request)
    w3 = Web3(provider)
    function = w3.eth.contract(address=POX, abi=POX_ABI).functions.getOrderStatus(7)
    with pytest.raises(OffchainLookup) as raised:
        ChainReads(w3, Clock()).call_at(5, function)
    assert reverts(raised.value) and node_error_message(raised.value) is None
    assert outside == [] and asked.count("eth_call") == 1
