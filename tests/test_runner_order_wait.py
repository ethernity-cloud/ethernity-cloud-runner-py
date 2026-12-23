"""The wait for the order a node places on a request (check_order_for_task):
orderOfDORequest at one block every CHAIN_POLL_SECONDS of the runner's clock;
after the order wait, by default DEFAULT_ORDER_WAIT_SECONDS of chain time
from the request's createdAt, the cancel; a cancel refused while no node has
booked the request ends the run with an error that names the request. Over
test_request_flow.py's world; its other cases of the wait are there."""
import pytest

import ethernity_cloud_runner_py.runner as runner_module
import test_request_flow as flow
from chain_standin import node_place
from ethernity_cloud_runner_py.runner import CHAIN_POLL_SECONDS
from runner_world import POX


@pytest.fixture(autouse=True)
def keys(monkeypatch, tmp_path):
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))
    monkeypatch.setenv("ETHERNITY_CLOUD_HELD_DIR", str(tmp_path / "held"))


def _sent(w, name):
    return [h for h in dict.fromkeys(w.chain.sent)
            if w.chain.functions[bytes(w.chain.transactions[h]["data"][:4])]["name"] == name]


def test_the_placed_order_is_taken_within_a_poll_of_its_block(monkeypatch):
    w = flow._world(monkeypatch, place=False)
    placed, taken = [], []

    def place_later(now):
        if w.pox.requests and not placed and now >= w.pox.requests[0]["created_at"] + 40:
            placed.append(now)
            node_place(w.chain, POX, flow.NODE, 0)

    w.clock.waits.append(place_later)
    take = w.runner._take_order
    w.runner._take_order = lambda order_id, block: taken.append(w.clock.now) or take(order_id, block)
    assert flow._run(w)["status"] == "SUCCESS"
    # The placement is mined in the next block, made every 5 s, and read at the next poll.
    assert 0 < taken[0] - placed[0] <= w.chain.every + CHAIN_POLL_SECONDS


def test_the_default_wait_is_thirty_minutes_of_chain_time(monkeypatch):
    w = flow._world(monkeypatch, place=False)
    state = flow._run(w)
    assert runner_module.DEFAULT_ORDER_WAIT_SECONDS == 1800
    assert state["last_error"] == "Request 0 was cancelled; its escrow is in your balance inside the PoX."
    [cancel] = _sent(w, "_cancelDORequest")
    block = int(w.chain.receipts[cancel]["blockNumber"], 16)
    assert w.chain.blocks[block]["timestamp"] >= w.pox.requests[0]["created_at"] + 1800 + 60


def test_a_cancel_refused_while_no_node_booked_the_request_ends_the_run_naming_the_request(monkeypatch):
    w = flow._world(monkeypatch, place=False)
    w.runner.set_order_wait(60)

    def refuse_the_cancel(transaction_hash, handed):
        # The run's third transaction is its cancel: approve, add, cancel.
        if len(dict.fromkeys(w.chain.sent)) == 3:
            return {"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "insufficient funds for gas"}}
        return None

    w.chain.send_hooks.append(refuse_the_cancel)
    state = flow._run(w)
    assert state["last_error"] == "The cancel of request 0 was refused (insufficient funds for gas)."
    assert w.pox.requests[0]["status"] == 0
