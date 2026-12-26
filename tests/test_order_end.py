"""An order without a result, and the money, over a stand-in chain with the
release's contracts (runner_world.py) whose PoX ends orders by its own rules
(chain_standin.Pox: _due, _requireOverdue, notice, expire, reclaim,
terminateOrder, withdraw): the expiry of an order past its deadline, at a
block 60 s of chain time past the first read beyond it, with a notice first
on a chain with a base fee and both within the order's gas price cap; an
order whose session holds a row judged by the validators first; a verdict
the approvals contract holds; the setting expire_orders; terminate_order,
settlement, ledger_balance, withdraw, reclaim; and attach_task, which
approves nothing without the keys of its request or with a file nobody
serves."""
import pytest
from web3 import Web3

import ethernity_cloud_runner_py.ipfs as ipfs_module
import test_result_wait as wait
from chain_standin import Approvals, node_place, node_result
from ethernity_cloud_runner_py.enums import ECEvent, ECNetwork, ECStatus
from ethernity_cloud_runner_py.ipfs import unixfs_cid
from ethernity_cloud_runner_py.request_strings import image_string
from ethernity_cloud_runner_py.result_keys import new_request_keys
from ethernity_cloud_runner_py.chain_reads import ReadReverted
from ethernity_cloud_runner_py.runner import (CANCEL_AFTER_SECONDS, EXPIRY_OFF, FILE_NOT_SERVED, KEYS_CANCEL,
                                              KEYS_NOT_HELD, TOO_NEAR_BOOKED, VALIDATORS_JUDGE, VERDICT_HELD,
                                              NoNodeError, RequestError)
from result_standin import stored_of
from runner_world import ADDRESSES, POX, WALLET

NODE = wait.NODE
OTHER = Web3.to_checksum_address("0x" + "44" * 20)


@pytest.fixture(autouse=True)
def folders(monkeypatch, tmp_path):
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))


def _order(monkeypatch, base_fee=None):
    """order 0 PROCESSING with no start, the approvals contract deployed; on a chain with a base fee where
    `base_fee` is given, whose fees the network's entry takes as EIP-1559's."""
    w, endpoints, keys = wait._order(monkeypatch)
    w.approvals = w.chain.deploy(ADDRESSES["approvals"], Approvals())
    if base_fee is not None:
        w.chain.base_fee = base_fee
        w.pricing.base_fee = True
        entry = ECNetwork.BLOXBERG.TESTNET
        for name, value in (("EIP1559", True), ("GAS_PRICE_MEASURE", "wei"), ("MAX_FEE_PER_GAS", 10 ** 12),
                            ("MAX_PRIORITY_FEE_PER_GAS", 1)):
            monkeypatch.setattr(entry, name, value)
    w.chain.mine()
    return w, endpoints, keys


def _sent(w):
    """(function name, maxFeePerGas or None, the time of its block) of each transaction the wallet sent."""
    sent = []
    for transaction_hash in dict.fromkeys(w.chain.sent):
        tx = w.chain.transactions[transaction_hash]
        receipt = w.chain.receipts.get(transaction_hash)
        at = w.chain.blocks[int(receipt["blockNumber"], 16)]["timestamp"] if receipt else None
        sent.append((w.chain.functions[bytes(tx["data"][:4])]["name"], tx["max_fee"], at))
    return sent


def _due(w):
    order = w.pox.orders[0]
    return order["approved_at"] + 900 + 1


def _jump(w, seconds):
    """The test's clock `seconds` on with no block between, then one block at that time."""
    w.chain.every = None
    w.clock.sleep(seconds)
    w.chain.every, w.chain._last_auto = 5, w.clock.now
    w.chain.mine()


def test_an_order_whose_start_never_comes_is_expired_60_s_past_its_deadline_at_any_gas_price(monkeypatch):
    w, _, _ = _order(monkeypatch)
    result = w.runner.get_result_from_order(0)
    [(name, max_fee, at)] = _sent(w)
    assert (name, max_fee) == ("expire", None) and at >= _due(w) + CANCEL_AFTER_SECONDS
    assert (result["ended"], result["outcome"]) == ("it expired", 3)
    assert result["report"]["row"] == "ended" and result["report"]["sent_again"]
    # The members of a stored result's read stand on an order canceled with no result as well.
    assert [result[key] for key in ("result_states", "outputs_counted", "output_head", "landed_at")] == [
        [], None, None, None]
    assert w.pox.ledger[WALLET.lower()] == w.pox.requests[0]["escrow"]


def test_on_a_chain_with_a_base_fee_a_notice_comes_first_and_both_within_the_orders_cap(monkeypatch):
    w, _, _ = _order(monkeypatch, base_fee=1_000_000)
    result = w.runner.get_result_from_order(0)
    sent = _sent(w)
    assert [name for name, _, _ in sent] == ["notice", "expire"]
    assert all(max_fee <= w.pox.gas_cap for _, max_fee, _ in sent)
    assert sent[0][2] >= _due(w) + CANCEL_AFTER_SECONDS
    assert sent[1][2] >= w.pox.notices[0] + w.pox.end_terms[1]
    assert result["outcome"] == 3


def test_a_base_fee_above_the_orders_cap_is_waited_for_and_nothing_sent_above_it(monkeypatch):
    w, _, _ = _order(monkeypatch, base_fee=3_000_000)
    lowered = []

    def lower(now):
        if not lowered and now >= w.clock.now and w.chain.blocks[-1]["timestamp"] >= _due(w) + 900:
            lowered.append(w.chain.blocks[-1]["timestamp"])
            w.chain.base_fee = 1_500_000

    w.clock.waits.append(lower)
    w.runner.get_result_from_order(0)
    sent = _sent(w)
    assert [name for name, _, _ in sent] == ["notice", "expire"] and sent[0][2] > lowered[0]
    assert all(max_fee <= w.pox.gas_cap for _, max_fee, _ in sent)


def test_a_start_after_a_standstill_carries_the_gap_and_nothing_is_expired(monkeypatch):
    """No block from before the start deadline to after it; the first block after the standstill holds the
    node's start, and the result follows."""
    w, endpoints, keys = _order(monkeypatch)
    stored, result_txt, cid = stored_of(keys, 0, wait.CHAIN, POX)
    endpoints.served[wait.API] = {cid: (200, result_txt)}
    w.chain.every = None
    resumed = []

    def resume(now):
        if not resumed and now >= w.chain.blocks[-1]["timestamp"] + 2000:
            resumed.append(now)
            w.chain.actions.append((POX, NODE, "start", (0, WALLET)))
            w.chain.mine()
            node_result(w.chain, POX, NODE, 0, stored)
            w.chain.every = 5
            w.chain._last_auto = now

    w.clock.waits.append(resume)
    result = w.runner.get_result_from_order(0)
    assert _sent(w) == [] and result["value"] == "Hello, World!"


def test_an_order_whose_session_holds_a_row_is_judged_first_and_expired_alone_at_its_late_end(monkeypatch, caplog):
    import logging
    w, _, _ = _order(monkeypatch, base_fee=1_000_000)
    caplog.set_level(logging.WARNING, logger="ethernity_cloud_runner_py.runner")
    order = w.pox.orders[0]
    order.update(started_at=order["placed_at"], start_block=1, task_wallet=WALLET, last_output_at=order["placed_at"])
    w.pox.end_terms[2] = 1200
    _jump(w, 7200 - 100)
    due = order["placed_at"] + 3600 + w.pricing.values[10]
    result = w.runner.get_result_from_order(0)
    [(name, max_fee, at)] = _sent(w)
    assert name == "expire" and at >= due + 1200 + CANCEL_AFTER_SECONDS
    assert VALIDATORS_JUDGE in caplog.text and result["outcome"] == 3


def test_a_verdict_the_approvals_contract_holds_is_waited_for_and_decides(monkeypatch, caplog):
    import logging
    w, _, _ = _order(monkeypatch)
    caplog.set_level(logging.INFO, logger="ethernity_cloud_runner_py.runner")
    w.approvals.held.add(0)
    order = w.pox.orders[0]
    order.update(started_at=order["placed_at"], start_block=1, last_output_at=order["placed_at"])
    w.pox.end_terms[2] = 0
    _jump(w, 7200 - 100)
    due = order["placed_at"] + 3600 + w.pricing.values[10]
    judged = []

    def verdict(now):
        if not judged and w.chain.blocks[-1]["timestamp"] >= due + 600:
            judged.append(True)
            w.approvals.held.discard(0)
            w.chain.actions.append((POX, OTHER, "judge", (0, 0x403, 2)))

    w.clock.waits.append(verdict)
    result = w.runner.get_result_from_order(0)
    assert _sent(w) == [] and VERDICT_HELD in caplog.text
    assert (result["ended"], result["outcome"]) == ("the validators refunded the order while it ran", 2)


def test_an_expiry_another_sent_ends_the_wait_and_nothing_is_sent(monkeypatch):
    w, _, _ = _order(monkeypatch)
    expired = []

    def another(now):
        if not expired and w.chain.blocks[-1]["timestamp"] >= _due(w) + 10:
            expired.append(True)
            w.chain.actions.append((POX, OTHER, "expire", (0,)))

    w.clock.waits.append(another)
    assert w.runner.get_result_from_order(0)["outcome"] == 3 and _sent(w) == []


def test_a_notice_another_sent_stands_and_the_expiry_follows_its_time(monkeypatch):
    w, _, _ = _order(monkeypatch, base_fee=1_000_000)
    noticed = []

    def another(now):
        if not noticed and w.chain.blocks[-1]["timestamp"] >= _due(w) + 10:
            noticed.append(True)
            w.chain.actions.append((POX, OTHER, "notice", (0,)))

    w.clock.waits.append(another)
    w.runner.get_result_from_order(0)
    [(name, _, at)] = _sent(w)
    assert name == "expire" and at >= w.pox.notices[0] + w.pox.end_terms[1]


def test_with_expire_orders_off_the_wait_ends_naming_the_order_as_live(monkeypatch):
    w, _, _ = _order(monkeypatch)
    w.runner.set_expire_orders(False)
    with pytest.raises(RequestError) as ended:
        w.runner.get_result_from_order(0)
    assert EXPIRY_OFF.format(order=0) in str(ended.value) and _sent(w) == []
    assert w.pox.orders[0]["status"] == 1


def test_terminate_order_ends_a_running_order_of_this_wallet_once(monkeypatch):
    w, _, _ = _order(monkeypatch)
    assert w.runner.terminate_order(0) is True
    assert w.pox.orders[0]["terminated_at"] and [name for name, _, _ in _sent(w)] == ["terminateOrder"]
    assert w.runner.terminate_order(0) is True and len(_sent(w)) == 1
    w.pox.orders[0]["owner"] = OTHER
    w.chain.mine()
    with pytest.raises(RequestError):
        w.runner.terminate_order(0)
    w.pox.orders[0].update(owner=WALLET, status=2, terminated_at=0)
    w.chain.mine()
    with pytest.raises(RequestError):
        w.runner.terminate_order(0)
    assert len(_sent(w)) == 1


def test_settlement_reads_the_readers_settlement_and_the_poxs_verdict(monkeypatch):
    w, _, _ = _order(monkeypatch)
    w.reader.settlements[0] = (1, 10, 2, 3, 4, 1)
    w.pox.verdicts[0] = (0x10, 1234)
    w.chain.mine()
    assert w.runner.settlement(0) == {
        "order_id": 0, "hours_billed": 1, "work_wei": 10, "fees_wei": 2, "chain_paid_wei": 3, "refund_wei": 4,
        "outcome": 1, "outcome_name": "validated", "verdict_word": 0x10, "judged_at": 1234}


def test_settlement_of_an_id_the_pox_does_not_hold_ends_at_the_poxs_revert(monkeypatch):
    """The reader's settlementOf answers zeros for an order it does not hold; the read of the order before it
    reverts."""
    w, _, _ = _order(monkeypatch)
    assert w.reader.settlementOf(None, 5) == [0, 0, 0, 0, 0, 0]
    with pytest.raises(ReadReverted) as refused:
        w.runner.settlement(5)
    assert str(refused.value) == (f"The contract reverts the read at block {refused.value.block}: The order id does "
                                  "not exist. Nothing was sent.")
    assert _sent(w) == []


def test_the_ledger_balance_is_withdrawn_in_part_or_whole_and_never_above_it(monkeypatch):
    w, _, _ = _order(monkeypatch)
    w.pox.ledger[WALLET.lower()] = 100
    w.chain.mine()
    assert w.runner.ledger_balance() == 100
    assert w.runner.withdraw(30) == 30 and w.runner.ledger_balance() == 70
    with pytest.raises(ValueError):
        w.runner.withdraw(71)
    assert w.runner.withdraw() == 70 and w.runner.ledger_balance() == 0
    assert w.runner.withdraw() == 0
    assert [name for name, _, _ in _sent(w)] == ["withdraw", "withdraw"]


def test_reclaim_takes_back_an_unjudged_result_only_from_its_time(monkeypatch):
    w, _, _ = _order(monkeypatch)
    w.pox.end_terms[2] = 1200
    order = w.pox.orders[0]
    with pytest.raises(RequestError):
        w.runner.reclaim(0)
    order.update(status=2, result_at=w.chain.blocks[-1]["timestamp"], result_block=w.chain.head)
    w.chain.mine()
    with pytest.raises(RequestError) as early:
        w.runner.reclaim(0)
    assert "reclaimable from" in str(early.value) and _sent(w) == []
    w.clock.sleep(1300)
    w.reader.settlements[0] = (0, 0, 0, 0, w.pox.requests[0]["escrow"], 5)
    settled = w.runner.reclaim(0)
    assert order["outcome"] == 5 and settled["outcome"] == 5
    assert [name for name, _, _ in _sent(w)] == ["reclaim"]


def test_reclaim_on_a_runner_that_checked_no_pox_and_a_pox_of_another_version_ends_with_the_check(monkeypatch):
    """The approvals contract the reclaim's reads ask is learned once, outside them: the check of the PoX
    refuses it and ends the call."""
    w, _, _ = _order(monkeypatch)
    w.runner.release_contracts = None
    w.pox.version = "1.0"
    w.chain.mine()
    with pytest.raises(RuntimeError) as refused:
        w.runner.reclaim(0)
    assert "answers VERSION() '1.0'" in str(refused.value) and _sent(w) == []


def test_reclaim_waits_while_a_verdict_is_held_and_the_verdict_decides(monkeypatch):
    w, _, _ = _order(monkeypatch)
    w.pox.end_terms[2] = 1200
    order = w.pox.orders[0]
    order.update(status=2, result_at=w.chain.blocks[-1]["timestamp"], result_block=w.chain.head)
    w.approvals.held.add(0)
    _jump(w, 2000)
    judged, when = [], w.clock.now + 30

    def verdict(now):
        if not judged and now >= when:
            judged.append(True)
            w.approvals.held.discard(0)
            w.chain.actions.append((POX, OTHER, "judge", (0, 0x10, 1)))

    w.clock.waits.append(verdict)
    assert w.runner.reclaim(0)["verdict_word"] == 0x10 and _sent(w) == []


# ---- attach_task ----

def _attachable(monkeypatch, served=True, kept=True, placed_ago=0, approved=False):
    """A request of the wallet added with its strings, its keys kept in the store where `kept`, its files
    served by the caller's API where `served`, and an order of NODE placed on it `placed_ago` seconds ago,
    approved where `approved`; the runner holds no keys of it."""
    w, endpoints, _ = _order(monkeypatch)
    w.pox.escrow_wei = 0
    keys = new_request_keys()
    challenge, payload = b"the challenge's line", b"the sealed payload"
    challenge_cid, payload_cid = unixfs_cid(challenge), unixfs_cid(payload)
    if kept:
        w.runner.key_ring.keep(challenge_cid, keys)
    endpoints.served[wait.API] = {challenge_cid: (200, challenge)}
    if served:
        endpoints.served[wait.API][payload_cid] = (200, payload)
    strings = (image_string("QmSecurelockTree", "tz", "QmCompose", challenge_cid), f"v4:{payload_cid}:{'a' * 64}",
               f"v4::{'b' * 64}", "")
    w.chain.actions.append((POX, WALLET, "addDORequestV2", ((1, 1, 1, 1, 1, 1, 100), 0, 1, 1, 1, 0, 10 ** 18, 0, 0)
                            + strings))
    w.chain.mine()
    request_id = len(w.pox.requests) - 1
    node_place(w.chain, POX, NODE, request_id)
    w.chain.mine()
    order_id = len(w.pox.orders) - 1
    if approved:
        w.pox.orders[order_id].update(status=1, approved_at=w.pox.orders[order_id]["placed_at"])
    if placed_ago:
        _jump(w, placed_ago)
    w.chain.mine()
    w.runner.request_keys, w.runner.running = None, False
    return w, endpoints, keys, request_id, order_id


def test_attach_task_without_the_keys_of_its_request_approves_nothing(monkeypatch):
    w, _, _, request_id, order_id = _attachable(monkeypatch, kept=False)
    with pytest.raises(RequestError) as refused:
        w.runner.attach_task(order_id)
    assert str(refused.value) == KEYS_NOT_HELD.format(id=request_id, location=w.runner.key_store.location(),
                                                      instead=KEYS_CANCEL.format(id=request_id))
    assert str(refused.value).endswith(f"Attach where they are, or cancel_request({request_id}).")
    assert _sent(w) == [] and w.pox.orders[order_id]["status"] == 0


@pytest.mark.parametrize("stands, ends", [
    ("available", "Attach where they are, or cancel_request({request}).", ),
    ("processing", "Attach where they are, or terminate_order({order}).", ),
    ("ended", "Attach where they are.", )])
def test_keys_not_held_names_the_call_that_serves_the_order(monkeypatch, stands, ends):
    """A request AVAILABLE (attach_task(request_id=...), before a node placed an order), an order that runs and
    one that has ended (attach_task(order_id)): the sentence names what serves it, by the status read at the
    call's head."""
    w, _, _, request_id, order_id = _attachable(monkeypatch, kept=False, approved=stands != "available")
    if stands == "available":
        w.pox.orders[order_id].update(status=3, outcome=4)
        w.pox.requests[request_id]["status"] = 0
    elif stands == "ended":
        w.pox.orders[order_id]["status"] = 2
    w.chain.mine()
    with pytest.raises(RequestError) as refused:
        if stands == "available":
            w.runner.attach_task(request_id=request_id)
        else:
            w.runner.attach_task(order_id)
    assert str(refused.value) == (f"The keys of request {request_id} are not in {w.runner.key_store.location()}: "
                                  "its result could not be opened. " + ends.format(request=request_id,
                                                                                    order=order_id))
    assert _sent(w) == []


def test_attach_task_with_a_file_nobody_serves_approves_nothing(monkeypatch):
    w, _, _, request_id, order_id = _attachable(monkeypatch, served=False)
    with pytest.raises(RequestError) as refused:
        w.runner.attach_task(request_id=request_id)
    payload_cid = w.pox.requests[request_id]["strings"][1].split(":")[1]
    assert str(refused.value) == FILE_NOT_SERVED.format(cid=payload_cid, id=request_id)
    assert _sent(w) == [] and w.pox.orders[order_id]["status"] == 0


def test_attach_task_of_an_order_placed_hours_ago_rejects_it_and_cancels_its_request(monkeypatch):
    w, _, _, request_id, order_id = _attachable(monkeypatch, placed_ago=3 * 3600)
    with pytest.raises(NoNodeError):
        w.runner.attach_task(order_id)
    assert [name for name, _, _ in _sent(w)] == ["rejectOrder", "_cancelDORequest"]
    assert w.pox.requests[request_id]["status"] == 2 and not w.runner.is_running()


def test_attach_task_of_an_order_too_near_its_end_whose_request_a_node_books_before_the_cancel_says_so(
        monkeypatch):
    """A node places an order on the request in the block of the rejection, after it: the cancel is refused at
    its estimate and nothing more is sent, and the RequestError says the order was rejected and names the order
    placed and attach_task, and not that the request was cancelled."""
    w, _, _, request_id, order_id = _attachable(monkeypatch, placed_ago=3 * 3600)
    placed = []

    def book(transaction_hash, handed):
        if not placed and handed == 0:
            placed.append(transaction_hash)
            node_place(w.chain, POX, OTHER, request_id)

    w.chain.send_hooks.append(book)
    with pytest.raises(RequestError) as refused:
        w.runner.attach_task(order_id)
    assert not isinstance(refused.value, NoNodeError)
    booked = len(w.pox.orders) - 1
    assert str(refused.value) == TOO_NEAR_BOOKED.format(order=order_id, id=request_id, placed=booked,
                                                        call="attach_task")
    assert "rejected" in str(refused.value) and f"attach_task({booked})" in str(refused.value)
    assert "was cancelled" not in str(refused.value) and "balance" not in str(refused.value)
    assert (refused.value.do_request_id, refused.value.order_id) == (request_id, order_id)
    assert [name for name, _, _ in _sent(w)] == ["rejectOrder"]
    assert w.pox.orders[order_id]["outcome"] == 4 and w.pox.requests[request_id]["status"] == 1
    assert w.pox.orders[booked]["status"] == 0 and not w.runner.is_running()


def _as_a_run_left_it(runner):
    """The runner's state as a run that ended with a result leaves it, two events left in its queue."""
    runner.status, runner.progress, runner.last_error = ECStatus.SUCCESS, ECEvent.FINISHED, None
    runner.result = {"success": True, "order_id": 99, "value": "the run before's"}
    runner.processed_events = ["INIT", "CREATED", "ORDER_PLACED", "IN_PROGRESS", "FINISHED"]
    runner.event_queue.put(ECEvent.IN_PROGRESS)
    runner.event_queue.put(ECEvent.FINISHED)


def _state(runner):
    state = runner.get_state()
    return (state["status"], state["progress"], state["last_error"], runner.get_result(), state["processed_events"],
            state["remaining_events"])


def test_attach_task_begins_as_a_run_does_and_keeps_no_result_of_the_runners(monkeypatch):
    w, endpoints, keys, request_id, order_id = _attachable(monkeypatch)
    _as_a_run_left_it(w.runner)
    stored, result_txt, cid = stored_of(keys, order_id, wait.CHAIN, POX, text="attached")
    endpoints.served[wait.API][cid] = (200, result_txt)
    seen = []

    def post(now):
        if not seen and w.pox.orders[order_id]["status"] == 1:
            seen.append(_state(w.runner))
            node_result(w.chain, POX, NODE, order_id, stored, task_wallet=WALLET)

    w.clock.waits.append(post)
    result = w.runner.attach_task(order_id)
    begun = ("RUNNING", "INIT", None, None, [], [])
    assert seen == [begun] and _state(w.runner) == begun
    assert result["value"] == "attached" and result["order_id"] == order_id


def test_attach_task_that_raises_once_it_has_begun_leaves_error_with_the_errors_text(monkeypatch):
    w, _, _, request_id, order_id = _attachable(monkeypatch, kept=False)
    _as_a_run_left_it(w.runner)
    with pytest.raises(RequestError) as refused:
        w.runner.attach_task(order_id)
    assert _state(w.runner) == ("ERROR", "INIT", str(refused.value), None, [], [])
    assert str(refused.value).startswith(f"The keys of request {request_id} are not in ")


def test_attach_task_on_a_pox_of_another_version_is_refused_and_approves_nothing(monkeypatch):
    w, _, _, request_id, order_id = _attachable(monkeypatch)
    w.pox.version = "1.0"
    w.chain.mine()
    with pytest.raises(RuntimeError) as refused:
        w.runner.attach_task(order_id)
    assert str(refused.value) == (f"The PoX {POX} answers VERSION() '1.0', not '2.0': it is no PoX of this "
                                  "release. Nothing was sent.")
    assert _sent(w) == [] and w.pox.orders[order_id]["status"] == 0


def test_a_direct_read_of_a_running_order_on_a_pox_of_another_version_ends_with_the_check(monkeypatch):
    """The order is PROCESSING with no result, and the runner has checked no PoX: the figures of its end are
    read through the terms reads, whose check of the PoX refuses it once and ends the read."""
    w, _, _ = _order(monkeypatch)
    w.runner.release_contracts = None
    w.pox.version = "1.0"
    w.chain.mine()
    with pytest.raises(RuntimeError) as refused:
        w.runner.get_result_from_order(0)
    assert "answers VERSION() '1.0'" in str(refused.value) and _sent(w) == []


def test_attach_task_approves_an_open_order_and_reads_its_result(monkeypatch):
    w, endpoints, keys, request_id, order_id = _attachable(monkeypatch)
    stored, result_txt, cid = stored_of(keys, order_id, wait.CHAIN, POX, text="attached")
    endpoints.served[wait.API][cid] = (200, result_txt)
    posted = []

    def post(now):
        if not posted and w.pox.orders[order_id]["status"] == 1:
            posted.append(True)
            node_result(w.chain, POX, NODE, order_id, stored, task_wallet=WALLET)

    w.clock.waits.append(post)
    result = w.runner.attach_task(order_id)
    assert result["value"] == "attached" and [name for name, _, _ in _sent(w)] == ["_approveOrder"]
    assert not w.runner.is_running()
