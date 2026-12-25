"""The wait for a node's order and what its lines say of the AVAILABLE
offers, over a stand-in chain with the release's contracts (runner_world.py)
on which no node places an order: the PoX's reader (cheapestOffer) is asked,
at one block, over the newest 1,024 DP requests in windows of 256, when the
wait begins and at every tenth line after, for an offer that covers the
request's resources within its ceiling, its ask holding the GFLOPS a node
holds an offer to (request_terms.need_gflops, spec matching.md section 4),
and where none does, under no ceiling. A read that fails changes nothing of
the wait. attach_task of a request the runner did not add, and of one it
added before a set_network moved it, reads no offers."""
import logging
import re

import pytest
import requests
from eth_utils import keccak

import test_request_flow as flow
from chain_standin import rpc_error
from ethernity_cloud_runner_py import request_terms
from ethernity_cloud_runner_py.runner import (NO_OFFER, NO_OFFER_WITHIN, OFFER_WINDOW, OFFERS_AT, OFFERS_EVERY,
                                              OFFERS_NEWEST, OFFERS_READ, EthernityCloudRunner, NoNodeError)
from litvm_spec import SPEC_COMMIT, spec_bytes
from runner_world import ADDRESSES, KEY

READER = ADDRESSES["reader"].lower()
CHEAPEST_OFFER = "0x" + keccak(
    text="cheapestOffer(uint256,uint256,(uint16,uint16,uint16,uint16,uint16,uint16,uint32),uint32)")[:4].hex()
# The request's resources (test_request_flow.RESOURCES): cpu 1, memory 1, storage 40, bandwidth 1, enclave memory
# 1, EPC 1 unit, a ceiling of 100 GFLOPS.
COVERING = (2, 2, 100, 10, 2, 1, 100)
LINE = re.compile(r"Request (\d+): no node has placed an order on it for (\d+) min\.(.*)")


@pytest.fixture(autouse=True)
def keys(monkeypatch, tmp_path):
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))


def _waited(monkeypatch, caplog, offers=(), resources=flow.RESOURCES, minutes=11, failing=False, answered=None,
            level=logging.INFO):
    """The lines of a run's wait of `minutes` for a node, beside `offers` (resources, AVAILABLE), and the
    world, whose `offer_reads` count the reader's cheapestOffer calls; each of them fails where `failing`,
    and is answered `answered` where given (a node's JSON-RPC error answer). The runner's log is held from
    `level` up."""
    w = flow._world(monkeypatch, place=False)
    for offer in offers:
        w.pox.offer(offer)
    w.chain.mine()
    w.offer_reads = []

    def reader(method, tx):
        data = tx.get("data") or tx.get("input") or ""
        if method == "eth_call" and tx["to"].lower() == READER and data.startswith(CHEAPEST_OFFER):
            w.offer_reads.append(data)
            if failing:
                raise requests.exceptions.HTTPError("503 Server Error: Service Unavailable for url: RPC")
            return answered

    w.chain.call_hooks.append(reader)
    w.runner.set_order_wait(minutes * 60)
    caplog.set_level(level, logger="ethernity_cloud_runner_py.runner")
    state = flow._run(w, resources=resources)
    assert state["status"] == "ERROR" and "was cancelled" in state["last_error"]
    lines = [LINE.fullmatch(m) for m in caplog.messages if LINE.fullmatch(m)]
    assert len(lines) >= minutes - 1
    return w, lines


def _block(note):
    return int(re.search(r"at block (\d+)", note).group(1))


def test_the_need_is_the_stated_figure_else_the_ceiling_below_100_else_100():
    text = spec_bytes("matching.md", SPEC_COMMIT)
    if text is None:
        pytest.skip(f"spec/matching.md at {SPEC_COMMIT} is not held")
    rule = " ".join(text.decode("utf-8").split())
    assert "`need = needStated` when it is not 0, else `ceil` when `0 < ceil < 100`, else 100" in rule
    assert request_terms.DEFAULT_NEED_GFLOPS == 100
    cases = [(250, 100, 250), (0, 100, 100), (0, 0, 100), (0, 80, 80), (0, 1, 1), (0, 99, 99), (0, 6400, 100),
             (30, 80, 30)]
    for required, ceiling, need in cases:
        assert request_terms.need_gflops(required, ceiling) == need, (required, ceiling)
    terms = {"resources": {"cpu": 1, "memGB": 2, "storageGB": 40, "bandwidthMbps": 1, "enclaveGiB": 2,
                           "epcUnits": 3, "gflops": 0}, "maxGflops": 80}
    assert request_terms.offer_ask(terms) == ((1, 2, 40, 1, 2, 3, 80), 80)


def test_an_offer_above_the_ceiling_is_named_with_its_gflops(monkeypatch, caplog):
    """A request of ceiling 100 beside one AVAILABLE offer of 126 GFLOPS that covers its resources."""
    w, lines = _waited(monkeypatch, caplog, offers=[COVERING[:6] + (126,)])
    note = lines[0].group(3)
    assert note == NO_OFFER_WITHIN.format(scope=OFFERS_AT.format(block=_block(note)), ceiling=100, gflops=126)
    assert note == (f" No AVAILABLE offer at block {_block(note)} covers it within its ceiling of 100 GFLOPS; the "
                    "cheapest AVAILABLE offer that covers its resources holds 126 GFLOPS.")


def test_resources_no_offer_covers_are_told(monkeypatch, caplog):
    w, lines = _waited(monkeypatch, caplog, offers=[(2, 2, 20, 10, 2, 1, 100), (2, 2, 100, 10, 2, 1, 99)])
    note = lines[0].group(3)
    assert note == NO_OFFER.format(scope=OFFERS_AT.format(block=_block(note)))
    assert note == f" No AVAILABLE offer at block {_block(note)} covers its resources."


def test_a_ceiling_below_100_is_the_need_and_an_offer_below_it_covers_nothing(monkeypatch, caplog):
    """A ceiling of 80 GFLOPS beside an offer of 50: no node takes the request, and the line says so."""
    w, lines = _waited(monkeypatch, caplog, offers=[COVERING[:6] + (50,)],
                       resources=dict(flow.RESOURCES, execution={"maxGflops": 80}))
    note = lines[0].group(3)
    assert note == NO_OFFER.format(scope=OFFERS_AT.format(block=_block(note)))


def test_where_an_offer_covers_the_request_the_line_is_the_waits_alone(monkeypatch, caplog):
    w, lines = _waited(monkeypatch, caplog, offers=[(2, 2, 20, 10, 2, 1, 100), COVERING])
    assert all(line.group(3) == "" for line in lines)
    assert lines[0].group(0) == f"Request {w.runner.do_request}: no node has placed an order on it for 1 min."


def test_a_read_of_the_reader_that_fails_changes_nothing_of_the_wait(monkeypatch, caplog):
    w, lines = _waited(monkeypatch, caplog, offers=[COVERING[:6] + (126,)], failing=True, level=logging.DEBUG)
    assert all(line.group(3) == "" for line in lines) and len(w.offer_reads) == 2
    assert [m for m in caplog.messages if m.startswith(f"The offers of request {w.runner.do_request} were not read")]


def test_a_read_of_the_reader_that_meets_a_nodes_error_is_told_with_the_nodes_message(monkeypatch, caplog):
    message = "the node is out of its request quota"
    w, lines = _waited(monkeypatch, caplog, offers=[COVERING[:6] + (126,)], answered=rpc_error(message),
                       level=logging.DEBUG)
    assert all(line.group(3) == "" for line in lines) and len(w.offer_reads) == 2
    told = f"The offers of request {w.runner.do_request} were not read ({message})"
    assert caplog.messages.count(told) == 2


def test_the_offers_are_read_when_the_wait_begins_and_at_every_tenth_line(monkeypatch, caplog):
    """One offer that covers nothing: each read is a call within the ceiling and one under none."""
    w, lines = _waited(monkeypatch, caplog, offers=[(2, 2, 20, 10, 2, 1, 100)], minutes=21)
    assert OFFERS_EVERY == 10
    blocks = [_block(line.group(3)) for line in lines]
    assert len(set(blocks[:OFFERS_EVERY - 1])) == 1 and blocks[OFFERS_EVERY - 1] > blocks[0]
    assert len(set(blocks[OFFERS_EVERY - 1:2 * OFFERS_EVERY - 1])) == 1 and blocks[-1] > blocks[OFFERS_EVERY - 1]
    assert len(w.offer_reads) == 2 * len(set(blocks)) == 6


def _left_open(monkeypatch):
    """A run that added request 0 and ended before a node took it: the request stays AVAILABLE, its keys in
    the key store and its files served by the caller's API; `offer_reads` count the reader's cheapestOffer
    calls from then on."""
    w = flow._world(monkeypatch, place=False)
    waits = [lambda since=None: False, w.runner.check_order_for_task]
    w.runner.check_order_for_task = lambda since=None: waits.pop(0)(since)
    assert flow._run(w)["status"] == "ERROR" and w.pox.requests[0]["status"] == 0
    for cid, content in w.kubo.files().items():
        w.kubo.serve(cid, content)
    w.offer_reads = []

    def reader(method, tx):
        data = tx.get("data") or tx.get("input") or ""
        if method == "eth_call" and tx["to"].lower() == READER and data.startswith(CHEAPEST_OFFER):
            w.offer_reads.append(data)

    w.chain.call_hooks.append(reader)
    return w


def test_attach_task_of_an_available_request_another_runner_added_waits_and_reads_no_offers(monkeypatch):
    w = _left_open(monkeypatch)
    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    runner._clock = w.clock
    runner.set_private_key(KEY)
    runner.set_storage_ipfs("http://kubo.invalid:5001/api/v0", "writer-token")
    runner.connect()
    runner.set_order_wait(60)
    with pytest.raises(NoNodeError):
        runner.attach_task(request_id=0)
    assert w.offer_reads == [] and w.pox.requests[0]["status"] == 2


def test_attach_task_of_a_request_this_runner_added_before_a_set_network_reads_no_offers(monkeypatch):
    """The ask of the request a runner added does not outlive its move: a request of the same number on the
    network set is not one it added."""
    w = _left_open(monkeypatch)
    assert w.runner._offer_ask is not None and w.runner._offer_ask[0] == 0
    w.runner.set_network("BLOXBERG", "TESTNET")
    assert w.runner._offer_ask is None
    w.runner.set_order_wait(60)
    with pytest.raises(NoNodeError):
        w.runner.attach_task(request_id=0)
    assert w.offer_reads == [] and w.pox.requests[0]["status"] == 2


def test_only_the_newest_offers_are_read_in_windows_and_the_line_says_so(monkeypatch, caplog):
    """A covering offer among the oldest, past the newest 1,024 of 1,100 offers that cover nothing."""
    offers = [COVERING] + [(2, 2, 20, 10, 2, 1, 100)] * 1099
    w, lines = _waited(monkeypatch, caplog, offers=offers, minutes=2)
    note = lines[0].group(3)
    assert (OFFERS_READ, OFFER_WINDOW) == (1024, 256)
    assert note == NO_OFFER.format(scope=OFFERS_NEWEST.format(count=OFFERS_READ, block=_block(note)))
    assert f"among the newest 1,024 offers at block {_block(note)}" in note
    assert len(w.offer_reads) == 2 * OFFERS_READ // OFFER_WINDOW
