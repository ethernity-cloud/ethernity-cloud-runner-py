"""EthernityCloudRunner: the DO request id of a run, do_request_id, read by
ecld-run: the _rowNumber of the add's _addDORequestEV, or, where the receipt
carries no such log, the request the add's effect finds; -1 before a request
and after reset(). Over test_request_flow.py's world; attach_task's case
stands on a stand-in contract."""
from types import SimpleNamespace

import pytest
from web3 import Web3

import test_request_flow as flow
from ethernity_cloud_runner_py.runner import EthernityCloudRunner

OTHER = Web3.to_checksum_address("0x" + "44" * 20)


@pytest.fixture(autouse=True)
def keys(monkeypatch, tmp_path):
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))
    monkeypatch.setenv("ETHERNITY_CLOUD_HELD_DIR", str(tmp_path / "held"))


def _world_with_two_requests_of_another_wallet(monkeypatch):
    w = flow._world(monkeypatch)
    for _ in range(2):
        w.pox.requests.append({"owner": OTHER, "hours": 1, "status": 2, "created_at": 1, "created_block": 1,
                               "escrow": 0, "strings": ("", "", "", ""), "bid": 0, "taken": 0, "arguments": ()})
    w.chain.mine()
    return w


def test_a_runner_without_a_request_reports_minus_one():
    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    assert runner.do_request == -1
    assert runner.do_request_id == -1


def test_the_do_request_id_is_the_row_number_of_the_request_event(monkeypatch):
    w = _world_with_two_requests_of_another_wallet(monkeypatch)
    assert flow._run(w)["status"] == "SUCCESS"
    assert w.runner.do_request_id == w.runner.do_request == 2
    assert w.runner.do_hash in w.chain.receipts


def test_a_receipt_without_the_request_event_gives_the_request_its_effect_finds(monkeypatch):
    w = _world_with_two_requests_of_another_wallet(monkeypatch)

    def strip_the_add_logs(now):
        # The add's receipt as a replica gives it without its logs.
        for transaction_hash in dict.fromkeys(w.chain.sent):
            data = w.chain.transactions[transaction_hash]["data"]
            if w.chain.functions[bytes(data[:4])]["name"] == "addDORequestV2" and transaction_hash in w.chain.receipts:
                w.chain.receipts[transaction_hash]["logs"] = []

    w.clock.waits.append(strip_the_add_logs)
    assert flow._run(w)["status"] == "SUCCESS"
    assert w.runner.do_request_id == 2
    assert w.runner.request_start_block == w.pox.requests[2]["created_block"]


def test_attach_task_reads_the_orders_request():
    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    order = (0, "0x" + "00" * 20, 13)
    runner.protocol_contract = SimpleNamespace(
        caller=lambda: SimpleNamespace(_getOrder=lambda order_id: order))
    runner.get_result_from_order = lambda order_id: None
    assert runner.attach_task(7) is None
    assert runner.order_id == 7
    assert runner.do_request_id == 13


def test_reset_clears_the_do_request_id(monkeypatch):
    w = flow._world(monkeypatch)
    flow._run(w)
    assert w.runner.do_request_id == 0
    w.runner.reset()
    assert w.runner.do_request == -1
    assert w.runner.do_request_id == -1
