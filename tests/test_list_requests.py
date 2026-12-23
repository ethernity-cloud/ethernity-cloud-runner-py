"""EthernityCloudRunner.list_requests: this wallet's requests of the last
hours of chain time, read at one block, the head read first, and nothing
sent. The ids come from the wallet's _addDORequestEV logs up to the
network's reading depth below that block and, above it, from the requests
counted there whose owner is the wallet; each entry gives the request's
status and escrow, its order's id, status and outcome, whether it is a
session's and whether the key store holds its keys. Over the world of
test_request_flow.py: requests added by runs of the wallet whose wait for a
node ends at once, and requests the test adds for another wallet or for a
session."""
import pytest
from web3 import Web3

import test_request_flow as flow
from chain_standin import node_place
from ethernity_cloud_runner_py import request_terms
from ethernity_cloud_runner_py.enums import ZERO_CHECKSUM
from ethernity_cloud_runner_py.ipfs import unixfs_cid
from ethernity_cloud_runner_py.runner import (GET_LOGS_MAX_BLOCKS, LIST_REQUESTS_EXTRA_HOURS, NOT_CONNECTED,
                                              EthernityCloudRunner)
from runner_world import POX, WALLET

OTHER = Web3.to_checksum_address("0x" + "44" * 20)


@pytest.fixture(autouse=True)
def keys(monkeypatch, tmp_path):
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))
    monkeypatch.setenv("ETHERNITY_CLOUD_HELD_DIR", str(tmp_path / "held"))


def _world(monkeypatch):
    """The world, its runner's wait for a node ending at once: each run leaves its request open."""
    w = flow._world(monkeypatch, place=False)
    w.runner.check_order_for_task = lambda since=None: False

    def added(context, owner, strings):
        # An add the test makes for `owner`, with its strings and no escrow.
        w.pox.requests.append({"owner": owner, "hours": 1, "status": 0, "created_at": context.timestamp,
                               "created_block": context.number, "escrow": 0, "strings": strings, "bid": 0,
                               "taken": 0, "arguments": ()})
        context.emit("_addDORequestEV", [owner, len(w.pox.requests) - 1])
        context.emit("DORequestData", [len(w.pox.requests) - 1, *strings])

    w.pox.added = added
    return w


def _add(w, owner=WALLET, strings=None):
    """A request of `owner` the test adds in the next block, mined."""
    strings = strings or (f"v3:QmImage:tz:QmCompose:{unixfs_cid(b'other')}:", f"v4::{ZERO_CHECKSUM}",
                          f"v4::{ZERO_CHECKSUM}", "")
    w.chain.actions.append((POX, owner, "added", (owner, strings)))
    w.chain.mine()


def _run(w):
    state = flow._run(w)
    assert state["status"] == "ERROR"


def _later(w, seconds):
    """Chain time moves on by `seconds` in one block, after which blocks are made every 5 s again."""
    w.clock.now += seconds
    w.chain._last_auto = w.clock.now
    w.chain.mine()


def _listed(w, **kwargs):
    sent, served = list(w.chain.sent), len(w.chain.served)
    entries = w.runner.list_requests(**kwargs)
    assert w.chain.sent == sent, "list_requests sends nothing"
    assert len(w.chain.served) > served
    return entries


def test_each_request_of_the_wallet_is_listed_with_its_state(monkeypatch):
    w = _world(monkeypatch)
    for _ in range(3):
        _run(w)
    node_place(w.chain, POX, flow.NODE, 1)
    w.chain.mine()
    assert w.runner.cancel_request(2) is True
    _later(w, 60)
    assert _listed(w, hours=1) == [
        {"do_request_id": 0, "status": request_terms.REQUEST_AVAILABLE, "escrow_wei": w.pox.requests[0]["escrow"],
         "order_id": None, "order_status": None, "outcome": None, "session": False, "keys_held": True},
        {"do_request_id": 1, "status": request_terms.REQUEST_BOOKED, "escrow_wei": w.pox.requests[1]["escrow"],
         "order_id": 0, "order_status": request_terms.ORDER_OPEN, "outcome": 0, "session": False,
         "keys_held": True},
        {"do_request_id": 2, "status": request_terms.REQUEST_CANCELED, "escrow_wei": w.pox.requests[2]["escrow"],
         "order_id": None, "order_status": None, "outcome": None, "session": False, "keys_held": True},
    ]


def test_a_request_a_rejection_freed_keeps_the_rejected_order(monkeypatch):
    w = _world(monkeypatch)
    _run(w)
    node_place(w.chain, POX, flow.NODE, 0)
    w.chain.mine()
    w.chain.actions.append((POX, flow.NODE, "node_reject", (0,)))
    _later(w, 60)
    [entry] = _listed(w, hours=1)
    assert (entry["status"], entry["order_id"], entry["order_status"], entry["outcome"]) == (
        request_terms.REQUEST_AVAILABLE, 0, request_terms.ORDER_CANCELED, 4)


def test_another_wallets_requests_and_the_requests_before_the_hours_are_not_listed(monkeypatch):
    w = _world(monkeypatch)
    _run(w)
    _later(w, 2 * 3600)
    _add(w, owner=OTHER)
    _run(w)
    _later(w, 60)
    assert [entry["do_request_id"] for entry in _listed(w, hours=1)] == [2]
    assert [entry["do_request_id"] for entry in _listed(w, hours=3)] == [0, 2]


def test_the_default_hours_are_the_longest_order_and_a_day(monkeypatch):
    w = _world(monkeypatch)
    hours = w.pricing.values[11] + LIST_REQUESTS_EXTRA_HOURS
    assert hours == 168 + 24
    _run(w)
    _later(w, (hours - 1) * 3600)
    assert [entry["do_request_id"] for entry in _listed(w)] == [0]
    _later(w, 2 * 3600)
    assert _listed(w) == []


def test_a_sessions_request_is_told_and_one_whose_keys_the_store_does_not_hold_is_told_so(monkeypatch):
    w = _world(monkeypatch)
    _add(w, strings=(f"v3:QmImage:tz:QmCompose:{unixfs_cid(b'session')}:", f"v4::{ZERO_CHECKSUM}",
                     f"v4s::{ZERO_CHECKSUM}", ""))
    _later(w, 60)
    [entry] = _listed(w, hours=1)
    assert (entry["session"], entry["keys_held"]) == (True, False)


def test_the_requests_above_the_reading_depth_are_found_by_calls_where_the_scan_answers_none(monkeypatch):
    """Both replicas answer every log query over more than one block empty, as a replica behind does: a
    request added in the last blocks, above the reading depth, is listed all the same."""
    w = _world(monkeypatch)
    _run(w)
    _later(w, 60)
    w.chain.mine(10)
    for replica in w.chain.replicas:
        replica.empty_ranges = True
    _add(w)
    assert [entry["do_request_id"] for entry in _listed(w, hours=1)] == [1]


def test_a_block_without_the_log_its_state_names_is_read_again(monkeypatch):
    """The replica that answers the read of the request's strings first answers it empty: it is read again
    at the same block."""
    w = _world(monkeypatch)
    _run(w)
    _later(w, 60)
    w.chain.mine(10)
    empty = w.chain.replicas[0]
    empty.empty_logs = True
    w.clock.waits.append(lambda now: setattr(empty, "empty_logs", False))
    assert [entry["do_request_id"] for entry in _listed(w, hours=1)] == [0]


def test_a_replica_behind_by_less_than_the_reading_depth_lists_every_request(monkeypatch):
    w = _world(monkeypatch)
    for _ in range(2):
        _run(w)
    _later(w, 60)
    w.chain.mine(10)
    w.chain.replicas[1].lag = 3
    assert [entry["do_request_id"] for entry in _listed(w, hours=1)] == [0, 1]


@pytest.mark.parametrize("hours", [0, -1, 1.5, True, "1"], ids=repr)
def test_hours_that_are_no_whole_number_of_1_or_more_are_refused_before_any_read(monkeypatch, hours):
    w = _world(monkeypatch)
    served = len(w.chain.served)
    with pytest.raises(ValueError, match="hours is a whole number of 1 or more"):
        w.runner.list_requests(hours=hours)
    assert len(w.chain.served) == served


def test_a_runner_without_a_contract_is_refused():
    with pytest.raises(RuntimeError) as refused:
        EthernityCloudRunner("BLOXBERG", "TESTNET").list_requests()
    assert str(refused.value) == NOT_CONNECTED.format(call="list_requests()")


def test_the_wallets_logs_are_asked_in_queries_of_at_most_the_zeeve_rpcs_three_thousand_blocks():
    asked = []

    def get_logs(from_block, to_block, argument_filters):
        asked.append((from_block, to_block))
        return [{"args": {"_rowNumber": from_block}}]

    pox = type("Pox", (), {"events": type("Events", (), {"_addDORequestEV": type("Event", (), {
        "get_logs": staticmethod(get_logs)})})})
    assert GET_LOGS_MAX_BLOCKS == 3000
    assert request_terms.added_by(pox, WALLET, 0, 7000, GET_LOGS_MAX_BLOCKS) == [0, 3000, 6000]
    assert asked == [(0, 2999), (3000, 5999), (6000, 7000)]
