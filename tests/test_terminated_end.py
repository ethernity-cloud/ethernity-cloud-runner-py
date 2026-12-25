"""The end of a run whose order its data owner terminated (task code 43, the
row terminated), over a stand-in chain with the release's contracts
(runner_world.py) whose node posts the order's result: the run ends in ERROR
with the sentence of a termination, the hours billed the reader's
settlementOf answers where that read answers, and settlement(<n>); every
other failing code keeps the sentence of a failure in the enclave."""
import requests
from eth_utils import keccak

import ethernity_cloud_runner_py.ipfs as ipfs_module
import test_request_flow as flow
import test_result_wait as wait
from chain_standin import node_result
from ethernity_cloud_runner_py.runner import TERMINATED_END, TERMINATED_HOURS
from result_standin import install, stored_of
from runner_world import ADDRESSES, POX, WALLET

import pytest


@pytest.fixture(autouse=True)
def folders(monkeypatch, tmp_path):
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))


def _ended(monkeypatch, code, text, settlement_served=True, seen=None):
    """A run whose node posts a result of `code` over `text` once its order is PROCESSING; the reader's
    settlementOf of the order bills 1 hour, and is not served where `settlement_served` is False. Where `seen`
    is a list, each read of settlementOf adds get_state()'s status, progress and last_error to it."""
    w = flow._world(monkeypatch)
    del w.runner.process_task
    endpoints = install(monkeypatch, ipfs_module)
    monkeypatch.setattr(ipfs_module.requests, "post", lambda url, **kwargs: (
        endpoints.post(url, **kwargs) if url.endswith("/cat") else w.kubo.post(url, **kwargs)))
    w.reader.settlements[0] = (1, 10 ** 18, 17 * 10 ** 16, 0, 0, 0)
    w.chain.mine()
    posted = []

    def post(now):
        if w.pox.orders and w.pox.orders[0]["status"] == 1 and not posted and w.runner.request_keys:
            stored, result_txt, cid = stored_of(w.runner.request_keys, 0, wait.CHAIN, POX, code=code, text=text)
            endpoints.served["http://kubo.invalid:5001/api/v0"] = {cid: (200, result_txt)}
            posted.append(cid)
            node_result(w.chain, POX, wait.NODE, 0, stored, task_wallet=WALLET)

    selector = "0x" + keccak(text="settlementOf(uint256)")[:4].hex()
    if seen is not None:
        def state_read(method, tx):
            data = tx.get("data") or tx.get("input") or ""
            if method == "eth_call" and tx["to"].lower() == ADDRESSES["reader"].lower() and data.startswith(selector):
                state = w.runner.get_state()
                seen.append((state["status"], state["progress"], state["last_error"]))

        w.chain.call_hooks.append(state_read)
    if not settlement_served:
        def unserved(method, tx):
            data = tx.get("data") or tx.get("input") or ""
            if method == "eth_call" and tx["to"].lower() == ADDRESSES["reader"].lower() and data.startswith(selector):
                raise requests.exceptions.HTTPError("503 Server Error: Service Unavailable for url: RPC")

        w.chain.call_hooks.append(unserved)
    w.clock.waits.append(post)
    return w, flow._run(w)


def test_a_run_whose_order_its_data_owner_terminated_ends_with_the_sentence_and_the_hours_billed(monkeypatch):
    w, state = _ended(monkeypatch, 43, "TERMINATED: the order was terminated by its data owner.")
    assert state["status"] == "ERROR" and w.runner.get_result()["report"]["row"] == "terminated"
    block = int(state["last_error"].split("at block ")[1].split(" ")[0])
    assert state["last_error"] == TERMINATED_END.format(order=0, hours=TERMINATED_HOURS.format(block=block, hours=1))
    assert state["last_error"] == (f"Order 0 was terminated by its data owner: the hours it served are billed, at "
                                   f"least one once it started; at block {block} the reader's settlementOf answers "
                                   "hoursBilled 1. settlement(0) reads what the validators' verdict decides.")
    assert "failed in the enclave" not in state["last_error"]


def test_while_the_settlement_is_read_the_state_is_running_and_after_it_error_with_the_sentence(monkeypatch):
    seen = []
    w, state = _ended(monkeypatch, 43, "TERMINATED: the order was terminated by its data owner.", seen=seen)
    assert seen == [("RUNNING", "IN_PROGRESS", None)]
    assert (state["status"], state["progress"]) == ("ERROR", "FINISHED")
    assert state["last_error"].startswith("Order 0 was terminated by its data owner")


def test_where_the_settlement_is_not_read_the_sentence_names_no_hours(monkeypatch):
    w, state = _ended(monkeypatch, 43, "TERMINATED: the order was terminated by its data owner.",
                      settlement_served=False)
    assert state["status"] == "ERROR"
    assert state["last_error"] == TERMINATED_END.format(order=0, hours="")


def test_another_failing_code_keeps_the_sentence_of_a_failure_in_the_enclave(monkeypatch):
    w, state = _ended(monkeypatch, 4, "BASE_EXCEPTION: boom")
    assert state["last_error"] == ("The task failed in the enclave with BASE_EXCEPTION (4); the result holds its "
                                   "error report.")
