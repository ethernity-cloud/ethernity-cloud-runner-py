"""What the log holds of a node's JSON-RPC error answer, over a stand-in
chain with the release's contracts (runner_world.py): web3 writes a record of
its own beginning WEB3_LINE for each such answer, and none of them reaches a
log of level INFO or above; the runner's own line names the read or the send
that met the error, the node's message and what follows, for a read of the
wait for a node, a gas estimate and a hand-over."""
import logging

import pytest
from eth_utils import keccak

import test_request_flow as flow
from chain_standin import rpc_error
from ethernity_cloud_runner_py.runner import CHAIN_POLL_SECONDS
from ethernity_cloud_runner_py.sends import SendRefused
from runner_world import WALLET

WEB3_LINE = "An RPC error was returned by the node"
MESSAGE = "the node is out of its request quota"


@pytest.fixture(autouse=True)
def keys(monkeypatch, tmp_path):
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))
    monkeypatch.setenv("ETHERNITY_CLOUD_HELD_DIR", str(tmp_path / "held"))


def _world(monkeypatch, caplog):
    """The world of test_request_flow, its log open to INFO, the runner's among it."""
    w = flow._world(monkeypatch)
    caplog.set_level(logging.INFO)
    caplog.set_level(logging.INFO, logger="ethernity_cloud_runner_py.runner")
    return w


def _web3_lines(caplog):
    return [r for r in caplog.records if r.levelno >= logging.INFO and r.getMessage().startswith(WEB3_LINE)]


def _once(answered, method, selector=None):
    """A call hook that answers the first `method` (of the function `selector`, where given) with MESSAGE."""

    def hook(asked, tx):
        data = tx.get("data") or tx.get("input") or ""
        if asked == method and not answered and (selector is None or data.startswith(selector)):
            answered.append(asked)
            return rpc_error(MESSAGE)
        return None

    return hook


def test_a_read_of_the_wait_that_meets_an_rpc_error_is_told_by_the_runner_and_asked_again(monkeypatch, caplog):
    w = _world(monkeypatch, caplog)
    answered = []
    selector = "0x" + keccak(text="orderOfDORequest(uint256)")[:4].hex()
    w.chain.call_hooks.append(_once(answered, "eth_call", selector))
    state = flow._run(w)
    assert state["status"] == "SUCCESS" and answered == ["eth_call"]
    assert _web3_lines(caplog) == []
    told = (f"The read of orderOfDORequest({w.runner.do_request}) met the node's error ({MESSAGE}); it is made "
            f"again in {CHAIN_POLL_SECONDS} s.")
    assert told in caplog.messages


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
