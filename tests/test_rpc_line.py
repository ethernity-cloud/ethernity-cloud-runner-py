"""What the log holds of a node's JSON-RPC error answer, over a stand-in
chain with the release's contracts (runner_world.py): web3 writes a record of
its own beginning WEB3_LINE for each such answer, and none of them reaches a
log of level INFO or above; the runner's own line names the read or the send
that met the error, the node's message and what follows, for a read of the
wait for a node, a gas estimate and a hand-over; reads of a wait that fail for
READS_FAILING_SECONDS with none answering are told once at WARNING, and once
more when a read answers."""
import logging

import pytest
import requests
from eth_utils import keccak

import test_request_flow as flow
from chain_standin import rpc_error
from ethernity_cloud_runner_py.runner import CHAIN_POLL_SECONDS, WAIT_ANSWERS, WAIT_FAILING
from ethernity_cloud_runner_py.sends import SendRefused
from runner_world import WALLET, world

WEB3_LINE = "An RPC error was returned by the node"
MESSAGE = "the node is out of its request quota"


@pytest.fixture(autouse=True)
def keys(monkeypatch, tmp_path):
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))


def _world(monkeypatch, caplog):
    """The world of test_request_flow, its log open to INFO, the runner's among it."""
    w = flow._world(monkeypatch)
    caplog.set_level(logging.INFO)
    caplog.set_level(logging.INFO, logger="ethernity_cloud_runner_py.runner")
    return w


def _web3_lines(caplog):
    return [r for r in caplog.records if r.levelno >= logging.INFO and r.getMessage().startswith(WEB3_LINE)]


def _once(answered, method, selector=None, answer=None):
    """A call hook that answers the first `method` (of the function `selector`, where given) with `answer`,
    by default MESSAGE under a code and no data."""

    def hook(asked, tx):
        data = tx.get("data") or tx.get("input") or ""
        if asked == method and not answered and (selector is None or data.startswith(selector)):
            answered.append(asked)
            return answer or rpc_error(MESSAGE)
        return None

    return hook


ORDER_OF_REQUEST = "0x" + keccak(text="orderOfDORequest(uint256)")[:4].hex()


@pytest.mark.parametrize("answer", [rpc_error(MESSAGE), rpc_error(MESSAGE, 3), rpc_error(MESSAGE, -32000, None)],
                         ids=["a code and a message", "under code 3", "data null"])
def test_a_read_of_the_wait_that_meets_an_rpc_error_is_told_by_the_runner_and_asked_again(monkeypatch, caplog,
                                                                                          answer):
    """web3 raises the second and the third answer as a ContractLogicError: the node's own message and data
    tell it from a revert."""
    w = _world(monkeypatch, caplog)
    answered = []
    w.chain.call_hooks.append(_once(answered, "eth_call", ORDER_OF_REQUEST, answer))
    state = flow._run(w)
    assert state["status"] == "SUCCESS" and answered == ["eth_call"]
    assert _web3_lines(caplog) == []
    told = (f"The read of orderOfDORequest({w.runner.do_request}) met the node's error ({MESSAGE}); it is made "
            f"again in {CHAIN_POLL_SECONDS} s.")
    assert told in caplog.messages


@pytest.mark.parametrize("answer", [rpc_error("Internal JSON-RPC error.", -32603, {"message": "Failed to fetch"}),
                                    rpc_error(MESSAGE, -32000, {"reason": "busy"})],
                         ids=["a relay whose data holds no code", "a data object without a code"])
def test_a_read_of_the_wait_answered_with_no_nodes_answer_is_made_again_and_told_at_debug(monkeypatch, caplog,
                                                                                          answer):
    w = _world(monkeypatch, caplog)
    caplog.set_level(logging.DEBUG, logger="ethernity_cloud_runner_py.runner")
    answered = []
    w.chain.call_hooks.append(_once(answered, "eth_call", ORDER_OF_REQUEST, answer))
    state = flow._run(w)
    assert state["status"] == "SUCCESS" and answered == ["eth_call"]
    assert [m for m in caplog.messages if m.startswith("A read of the wait failed (")]
    assert not [m for m in caplog.messages if "met the node's error" in m]


@pytest.mark.parametrize("failing, told", [(70, True), (55, False)], ids=["70 s", "55 s"])
def test_reads_of_a_wait_that_fail_for_60_s_are_told_once_at_warning_and_once_when_a_read_answers(
        monkeypatch, caplog, failing, told):
    """The head's read of ledger_balance() fails for `failing` seconds of the runner's clock, then answers."""
    w = world(monkeypatch)
    w.pox.ledger[WALLET.lower()] = 7
    w.chain.mine()
    caplog.set_level(logging.WARNING, logger="ethernity_cloud_runner_py.runner")
    started = w.clock.now

    def unserved(method, params):
        if method == "eth_getBlockByNumber" and w.clock.now - started < failing:
            raise requests.exceptions.ConnectionError("Connection refused by the RPC")

    w.chain.request_hooks.append(unserved)
    assert w.runner.ledger_balance() == 7
    lines = [(r.levelname, r.getMessage()) for r in caplog.records if r.getMessage().startswith("The reads of")]
    assert lines == ([("WARNING", WAIT_FAILING.format(wait="the wait", seconds=60,
                                                       message="Connection refused by the RPC")),
                      ("WARNING", WAIT_ANSWERS.format(wait="the wait", seconds=70))] if told else [])
    assert w.clock.now - started == (70 if told else 55)


def test_a_gas_estimate_that_meets_an_rpc_error_is_told_by_the_runner(monkeypatch, caplog):
    w = _world(monkeypatch, caplog)
    w.pox.ledger[WALLET.lower()] = 100
    w.chain.mine()
    answered = []
    w.chain.call_hooks.append(_once(answered, "eth_estimateGas"))
    with pytest.raises(Exception) as raised:
        w.runner.withdraw(30)
    assert MESSAGE in str(raised.value) and answered == ["eth_estimateGas"]
    assert _web3_lines(caplog) == [] and w.chain.sent == []
    assert (f"The withdrawal of 30 wei: the node answered its gas estimate with an error ({MESSAGE}); nothing was "
            "sent.") in caplog.messages


def test_a_hand_over_that_meets_an_rpc_error_is_told_by_the_runner(monkeypatch, caplog):
    w = _world(monkeypatch, caplog)
    w.pox.ledger[WALLET.lower()] = 100
    w.chain.mine()
    w.chain.send_hooks.append(lambda transaction_hash, handed: rpc_error(MESSAGE))
    with pytest.raises(SendRefused):
        w.runner.withdraw(30)
    assert _web3_lines(caplog) == []
    assert f"The withdrawal of 30 wei: the node refused the transaction ({MESSAGE}); nothing was sent." in \
        caplog.messages
