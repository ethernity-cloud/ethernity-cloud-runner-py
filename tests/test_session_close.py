"""A session's ends on EthernityCloudSession: close() writes the close row
through the handle's sender, its effect orderCloseRowAt not 0, or terminates
the order where no place is left for it, and tells how the order is billed
(CLOSE_BILLS); a close row refused once the session takes no input is told
and the summary answered; close(wait=True) tells once (CLOSE_AWAITS) where
the order holds no result once the limit of a final result has passed since
the close row's block time with an hour or more of the order left, with the
hours the reader answers; terminate() says what a
termination pays, how long an open input has been on its way (from the later
of its row's block and the start plus the run's allowance) and terminates
the order, and returns for a session that never started with a summary that
says so; a program that ended before its
session opened ends wait_output and terminates the order; the result is read
with the keys of the session's request, and its summary holds the result's
members, the output rows it counts with their head and time, the inputs no
output answers and whether field 9 is the fold of the session's rows. The
chain is the stand-in (session_world.py); the node's result is the
trustedzone's stand-in (result_standin.py)."""
import json

import pytest
import requests
from eth_account import Account
from eth_utils import keccak

from chain_standin import Approvals, parameter_set
from ethernity_cloud_runner_py.key_sets import KeySet
from ethernity_cloud_runner_py.runner import (CHAIN_POLL_SECONDS, EXPIRY_OFF, OUTPUT_COVER, STARTED, TERMINATED,
                                              RequestError)
from ethernity_cloud_runner_py.sends import SendRefused
from ethernity_cloud_runner_py.session import (CLOSE_AWAITS, CLOSE_BILLS, CLOSE_SO_FAR, COUNTED, ON_ITS_WAY,
                                               SessionError, TERMINATE_PAYS)
from ethernity_cloud_runner_py.session_rows import close_row, fold_head
from result_standin import stored_of
from runner_world import ADDRESSES, KEY, TOKEN, WALLET
from session_world import NODE, OTHER, input_rows, logged_rows, session_world, texts
from suite2_reference import hexbytes, spec

# What a provider's RPC raises for a call it does not serve in these tests.
UNSERVED = "503 Server Error: Service Unavailable for url: RPC"

# The session summaries of the two securelocks: the JavaScript one's compact, the Python one's with json's
# default spacing.
JS_SUMMARY = '{"session":"v1","reason":"CLOSED","seen":2,"processed":2,"emitted":2,"unprocessed":[]}'
PY_SUMMARY = '{"session": "v1", "reason": "CLOSED", "seen": 2, "processed": 2, "emitted": 2, "unprocessed": []}'


def _closing(monkeypatch, **settings):
    """A started session of the vectors' start, its trustedzone's key set key-set.json's; w.result_now(...) makes
    the node post the order's result in the next block (stored_of's fields: field 9 the fold of the session's
    output rows where `head` is not given, field 10 their count where `outputs` is not), and w.posts(...) once
    `when(order)` holds of the PoX's order."""
    sr = spec("session-rows.json")
    key_set = KeySet(1, hexbytes(spec("key-set.json")["vectors"]["images"]["trustedzone"]["publicKey"]))
    w = session_world(monkeypatch, sr, spec("capability-record.json")["trustedzoneKey"]["publicKeyPem"],
                      key_set=key_set, **settings)
    w.start()
    w.mine()
    w.order_model = lambda: w.pox.orders[w.order_id]

    def result_now(**result):
        rows = logged_rows(w, "OutputRow")
        head = hexbytes(sr["suite2Session"]["start"]["startHead"])
        for row in rows:
            head = fold_head(head, row)
        fields = dict(outputs=str(len(rows)), head=head.hex(), status="00", landed_at=str(int(w.clock.now)))
        fields.update(result)
        stored, result_txt, cid = stored_of(w.keys, w.order_id, sr["chainId"], sr["pox"], **fields)
        if cid is not None:
            w.kubo.serve(cid, result_txt)
        w.result(stored)

    def posts(when=lambda o: o.get("inputs_closed"), **result):
        posted = []

        def post(now):
            if posted or not when(w.order_model()):
                return
            posted.append(now)
            result_now(**result)

        w.clock.waits.append(post)

    w.result_now = result_now
    w.posts = posts
    return w


def _later(w, seconds):
    """The clock moved on by `seconds` and a block made then, the chain's own blocks counted from it."""
    w.clock.now += seconds
    w.chain._last_auto = w.clock.now
    w.chain.mine()


def _awaits(w):
    """The lines of CLOSE_AWAITS the runner told, (level, message)."""
    return [record for record in w.logged.records if " holds no result " in record[1]]


def _bills(w):
    """The lines of CLOSE_BILLS the runner told, (level, message)."""
    return [record for record in w.logged.records if record[1].startswith("A paying verdict without a bound bills")]


def _seconds_of(line):
    """The seconds a line of CLOSE_AWAITS names."""
    return int(line.split(" holds no result ")[1].split(" s ")[0])


def _block_at(w, timestamp):
    """The block of the chain whose time is `timestamp`."""
    return next(block["number"] for block in w.chain.blocks if block["timestamp"] == timestamp)


def _after_close_row(w, seconds):
    """Whether the order's close row has landed and `seconds` of the clock have passed since its block time."""
    at = w.order_model().get("close_row_at")
    return bool(at) and w.clock.now >= at + seconds


def _so_far_hours(w, hours):
    """The hours the PoX's reader answers of the world's order whose session its close row closed, with no result
    and no termination (PoxReader.sol _billedHours): from its placement to the later of its close row's time and
    its last output row's, rounded up, one at least and its `hours` at most."""
    o = w.order_model()
    later = max(o["close_row_at"], o.get("last_output_at", 0))
    return min(hours, max(1, -(-(later - o["placed_at"]) // 3600)))


def _reader_answers(w, hours):
    """The stand-in reader answers settlementOf of the world's order, from the block after its close row, with the
    hours the PoX's reader answers of it (_so_far_hours) and outcome 0."""
    def fill(now):
        if w.order_id not in w.reader.settlements and w.order_model().get("close_row_at"):
            w.reader.settlements[w.order_id] = (_so_far_hours(w, hours), 0, 0, 0, 0, 0)

    w.clock.waits.append(fill)


def _unserved(signature, address=None, when=lambda: True, zero=False):
    """A call hook of the stand-in chain: an eth_call of `signature` (to `address` where given) while `when()`
    holds is answered 0 where `zero`, else fails as an RPC that does not serve it."""
    selector = "0x" + keccak(text=signature)[:4].hex()

    def hook(method, tx):
        data = tx.get("data") or tx.get("input") or ""
        if (method == "eth_call" and data.startswith(selector) and when()
                and (address is None or tx["to"].lower() == address.lower())):
            if zero:
                return {"jsonrpc": "2.0", "id": 1, "result": "0x" + "00" * 32}
            raise requests.exceptions.HTTPError(UNSERVED)
        return None

    return hook


def test_runner_terms_rules_close_bills_a_close_by_a_paying_verdict_without_a_bound():
    """spec/runner-terms.json rules.close at SPEC_COMMIT, read from the suite's copy: what a session's spot order
    is billed with a close row, with a result and no close row, with neither, and terminated."""
    close = spec("runner-terms.json")["rules"]["close"]
    for phrase in ("is billed by a paying verdict without a bound",
                   "to the latest of the block time of that row, the time of the session's last output row and the "
                   "time of the order's result",
                   "in whole hours rounded up, one hour at least and the booked hours at most",
                   "one that holds a result, no close row and no termination is billed the same to the time of its "
                   "result",
                   "and no hours where its session never started",
                   "one that holds no result, no close row and no termination is billed its booked hours",
                   "one its data owner terminates is billed to its termination, whatever close row it holds"):
        assert phrase in close, phrase


def test_a_session_of_two_exchanges_and_its_close_the_close_row_the_hours_and_the_summary(monkeypatch):
    w = _closing(monkeypatch, hours=2)
    first = w.session.send_input("one")
    w.output(w.row(0, 0))
    second = w.session.send_input("two")
    w.output(w.row(1, 1))
    assert w.session.wait_output(first, 60)["position"] == 0
    assert w.session.wait_output(second, 60)["position"] == 1
    w.posts(text=JS_SUMMARY)
    summary = w.session.close()
    assert input_rows(w)[2] == close_row(w.order_id)
    bills = CLOSE_BILLS.format(order=w.order_id, hours=2)
    assert _bills(w) == [("WARNING", bills)]
    messages = [message for _, message in w.logged.records]
    assert messages.index(bills) < messages.index(f"The close row of session {w.order_id} is on the chain.")
    assert "paid for its 2 hours" not in texts(w)
    assert w.order_model()["close_row_at"] == w.chain.blocks[w.session.input_rows[2].block]["timestamp"]
    assert summary["success"] is True and summary["result"] == JS_SUMMARY
    head = fold_head(fold_head(hexbytes(w.sr["suite2Session"]["start"]["startHead"]), w.row(0, 0)), w.row(1, 1))
    assert (summary["outputs_counted"], summary["output_head"], summary["unanswered"], summary["fold_matches"]) == (
        2, head.hex(), [], True)
    assert isinstance(summary["landed_at"], int) and summary["result_states"] == []
    assert summary["session_started"] is True
    assert json.loads(json.dumps(summary)) == summary
    assert w.session not in w.runner._sessions
    assert not [m for m in texts(w).split("\n") if "posted a cover" in m]


def test_the_summary_of_either_securelock_is_the_results_text_as_it_stands(monkeypatch):
    w = _closing(monkeypatch)
    w.posts(text=PY_SUMMARY)
    summary = w.session.close()
    assert summary["result"] == PY_SUMMARY
    assert json.loads(summary["result"]) == json.loads(JS_SUMMARY)


def test_with_less_than_an_hour_left_nothing_is_said_of_the_hours_and_nothing_is_sent_to_a_session_closed(
        monkeypatch):
    w = _closing(monkeypatch)
    w.mine(w.session.end - 3000 - w.clock.now)
    assert w.session.close(False) is None
    assert _bills(w) == []
    assert len(input_rows(w)) == 1
    assert w.session.close(False) is None
    assert len(input_rows(w)) == 1, "no second close row"
    assert f"The session of order {w.order_id} takes no close row (its status is 2): nothing was sent." in texts(w)


def test_the_three_texts_of_a_close_letter_for_letter():
    assert CLOSE_BILLS.format(order=7, hours=2) == (
        "A paying verdict without a bound bills order 7: closed by its close row and not terminated, from its "
        "placement to the latest of that row, its session's last output row and its result, in whole hours rounded "
        "up, one at least and its 2 booked hours at most; with a result, no close row and no termination, the same "
        "to the time of its result, and no hours where its session never started; with no result, no close row and "
        "no termination, its 2 booked hours; terminated, to its termination, whatever close row it holds; and it "
        "refunds the rest of the escrow. terminate() ends the bill at the termination, and so does "
        "terminate_order(7).")
    assert CLOSE_AWAITS.format(order=7, seconds=700, hours=2, so_far="") == (
        "Order 7 holds no result 700 s after its close row. A paying verdict without a bound bills it to the latest "
        "of that row, its session's last output row and its result, its 2 booked hours at most. terminate() ends the "
        "bill at the termination, and so does terminate_order(7).")
    assert CLOSE_AWAITS.format(order=7, seconds=700, hours=2, so_far=CLOSE_SO_FAR.format(block=12, billed=1)) == (
        "Order 7 holds no result 700 s after its close row. A paying verdict without a bound bills it to the latest "
        "of that row, its session's last output row and its result, its 2 booked hours at most; at block 12 the "
        "reader's settlementOf answers hoursBilled 1, the hours to the later of the two rows, which each output row "
        "that lands and then the result move. terminate() ends the bill at the termination, and so does "
        "terminate_order(7).")


def test_a_result_100_s_after_the_close_row_tells_no_close_awaits(monkeypatch):
    w = _closing(monkeypatch, hours=2)
    w.posts(when=lambda o: _after_close_row(w, 100), text=JS_SUMMARY)
    summary = w.session.close()
    assert summary["result"] == JS_SUMMARY
    assert w.order_model()["result_at"] >= w.order_model()["close_row_at"] + 100
    assert _awaits(w) == []


def test_a_close_with_no_result_past_the_limit_tells_close_awaits_once_with_the_hours_the_reader_answers(
        monkeypatch):
    """No parameter set is in force: the limit is the entry's run allowance, 600 s. No line before it; at the first
    read at or past it CLOSE_AWAITS once, with that read's seconds and the hours the stand-in's reader answers; no
    second line while the wait goes on, which ends 60 s later as its runner holds no run, nor at a second close()
    with a wait; the summary once the result lands."""
    w = _closing(monkeypatch, hours=2)
    limit = w.runner.network_config.RUN_ALLOWANCE[0]
    assert limit == 600
    _reader_answers(w, 2)
    stopped = []

    def stop(now):
        told = [m for _, m in _awaits(w)]
        if told and not stopped and now >= w.order_model()["close_row_at"] + _seconds_of(told[0]) + 60:
            stopped.append(now)
            w.runner.running = False

    w.clock.waits.append(stop)
    with pytest.raises(SessionError) as ended:
        w.session.close()
    assert str(ended.value) == f"The result of order {w.order_id} was not read: its runner holds no run."
    assert stopped and len(_awaits(w)) == 1 and w.session in w.runner._sessions
    w.runner.running = True
    w.posts(when=lambda o: _after_close_row(w, 900), text=JS_SUMMARY)
    summary = w.session.close()
    assert summary["result"] == JS_SUMMARY
    assert f"The session of order {w.order_id} takes no close row (its status is 2): nothing was sent." in texts(w)
    [(level, line)] = _awaits(w)
    seconds, close_at = _seconds_of(line), w.order_model()["close_row_at"]
    block = int(line.split("at block ")[1].split(" ")[0])
    assert level == "WARNING" and limit <= seconds < limit + CHAIN_POLL_SECONDS
    assert w.chain.blocks[block]["timestamp"] - close_at == seconds
    assert line == CLOSE_AWAITS.format(order=w.order_id, seconds=seconds, hours=2,
                                       so_far=CLOSE_SO_FAR.format(block=block, billed=_so_far_hours(w, 2)))
    assert _so_far_hours(w, 2) == 1


@pytest.mark.parametrize("in_force", [True, False])
def test_the_limit_is_limit_seconds_of_the_set_in_force_at_the_approval_else_the_entrys_run_allowance(monkeypatch,
                                                                                                    in_force):
    """A parameter set whose limitSeconds is 200, in force from 0, or taking effect after the order's approval:
    the line comes at the first read at or past 200 s of chain time past the close row's time, or past the entry's
    600 s."""
    w = _closing(monkeypatch, hours=2)
    w.matching.sets = [parameter_set(0 if in_force else w.session.approved_at + 1, 104_857_600, limit_seconds=200)]
    w.mine()
    limit = 200 if in_force else w.runner.network_config.RUN_ALLOWANCE[0]
    w.posts(when=lambda o: _after_close_row(w, limit + 60), text=JS_SUMMARY)
    w.session.close()
    [(level, line)] = _awaits(w)
    assert level == "WARNING" and limit <= _seconds_of(line) < limit + CHAIN_POLL_SECONDS


@pytest.mark.parametrize("answer", ["fails", "zeros", "judged"])
def test_a_reader_that_fails_or_answers_no_figure_gives_close_awaits_without_the_hours(monkeypatch, answer):
    """settlementOf fails, answers zeros (an order no test filled) or an outcome other than 0: the line holds no
    clause, and the read is told at DEBUG."""
    w = _closing(monkeypatch, hours=2)
    if answer == "fails":
        w.chain.call_hooks.append(_unserved("settlementOf(uint256)", ADDRESSES["reader"]))
    if answer == "judged":
        w.reader.settlements[w.order_id] = (1, 0, 0, 0, 0, 2)
        w.mine()
    w.posts(when=lambda o: _after_close_row(w, 700), text=JS_SUMMARY)
    w.session.close()
    [(level, line)] = _awaits(w)
    seconds = _seconds_of(line)
    assert line == CLOSE_AWAITS.format(order=w.order_id, seconds=seconds, hours=2, so_far="")
    block = _block_at(w, w.order_model()["close_row_at"] + seconds)
    message = {"fails": UNSERVED, "zeros": f"the reader answers hoursBilled 0 and outcome 0 at block {block}",
               "judged": f"the reader answers hoursBilled 1 and outcome 2 at block {block}"}[answer]
    assert [record for record in w.logged.records if record[1].startswith("The settlement of order ")] == [
        ("DEBUG", f"The settlement of order {w.order_id} was not read ({message})")]


def test_a_close_row_whose_limit_passes_with_less_than_an_hour_left_tells_no_close_awaits(monkeypatch):
    """The close row lands 3,900 s before the order's end, so its limit of 600 s passes with 3,300 s left: no line
    in the order's last hour, nor after the order's end, where the result lands."""
    w = _closing(monkeypatch, hours=2)
    _later(w, w.session.end - 3900 - w.clock.now)
    jumped = []

    def past_the_end(now):
        if not jumped and _after_close_row(w, 700):
            jumped.append(now)
            _later(w, w.session.end + 30 - w.clock.now)

    w.clock.waits.append(past_the_end)
    w.posts(when=lambda o: w.clock.now >= w.session.end + 60, text=JS_SUMMARY)
    summary = w.session.close()
    assert summary["result"] == JS_SUMMARY and jumped
    assert w.session.end - w.order_model()["close_row_at"] <= 3900
    assert _bills(w) == [("WARNING", CLOSE_BILLS.format(order=w.order_id, hours=2))]
    assert w.order_model()["result_at"] > w.session.end
    assert _awaits(w) == []


def test_the_handle_of_a_session_closed_past_the_limit_sends_nothing_and_tells_close_awaits_at_its_first_read(
        monkeypatch):
    """The requester's close row landed 700 s before a handle is made: its close() with a wait sends nothing, tells
    no CLOSE_BILLS, and tells CLOSE_AWAITS at the first read of its wait, the line after the one of the start."""
    w = _closing(monkeypatch, hours=2)
    w.input(close_row(w.order_id))
    w.mine()
    w.reader.settlements[w.order_id] = (_so_far_hours(w, 2), 0, 0, 0, 0, 0)
    _later(w, 700)
    w.runner.verify_protocol()
    session = w.make()
    w.posts(when=lambda o: bool(_awaits(w)), text=JS_SUMMARY)
    summary = session.close()
    assert summary["result"] == JS_SUMMARY
    assert w.chain.sent == [] and input_rows(w) == [close_row(w.order_id)]
    assert _bills(w) == []
    assert f"The session of order {w.order_id} takes no close row (its status is 2): nothing was sent." in texts(w)
    messages = [message for _, message in w.logged.records]
    [(level, line)] = _awaits(w)
    assert messages[messages.index(line) - 1].startswith(STARTED)
    block = int(line.split("at block ")[1].split(" ")[0])
    seconds = _seconds_of(line)
    assert seconds == w.chain.blocks[block]["timestamp"] - w.order_model()["close_row_at"]
    assert seconds >= w.runner.network_config.RUN_ALLOWANCE[0]
    assert line == CLOSE_AWAITS.format(order=w.order_id, seconds=seconds, hours=2,
                                       so_far=CLOSE_SO_FAR.format(block=block, billed=1))


@pytest.mark.parametrize("after", [300, 700])
def test_a_termination_while_close_waits_lands_and_no_close_awaits_follows_it(monkeypatch, after):
    """The data owner terminates the order `after` s past the close row's time, before the limit or once the line
    was told; the node posts the result of a termination 600 s later: the summary holds task code 43, and no
    CLOSE_AWAITS follows the termination."""
    w = _closing(monkeypatch, hours=2)
    terminated = []

    def terminate(now):
        if not terminated and _after_close_row(w, after):
            terminated.append(now)
            w.terminate()

    w.clock.waits.append(terminate)
    w.posts(when=lambda o: o.get("terminated_at") and w.clock.now >= o["terminated_at"] + 600, code=43, text="")
    summary = w.session.close()
    assert summary["result_task_code_int"] == 43 and w.order_model()["terminated_at"]
    told = _awaits(w)
    assert len(told) == (0 if after == 300 else 1)
    for _, line in told:
        assert w.order_model()["close_row_at"] + _seconds_of(line) < w.order_model()["terminated_at"]


def test_a_close_that_terminates_the_order_for_want_of_a_row_tells_no_close_awaits(monkeypatch):
    w = _closing(monkeypatch, hours=2, admitted=1)
    w.input(hexbytes(w.sr["suite2Outputs"]["answers"]["vectors"]["rows"][0]["row"]))
    w.mine()
    w.posts(when=lambda o: o.get("terminated_at") and w.clock.now >= o["terminated_at"] + 700, code=43, text="")
    summary = w.session.close()
    assert summary["result_task_code_int"] == 43 and len(input_rows(w)) == 1
    assert _awaits(w) == [] and _bills(w) == []


@pytest.mark.parametrize("answer", ["zero", "fails"])
def test_a_close_rows_time_not_answered_up_to_one_read_past_the_bound_is_told_at_debug_and_counted_nowhere(
        monkeypatch, answer):
    """orderCloseRowAt answers 0, or fails, at every read of the wait up to the first one past the bound: no line
    at WARNING at those reads (no line of failed reads either), each told at DEBUG as a failed read of the handle,
    and CLOSE_AWAITS at the first read at which it answers, with that read's seconds."""
    w = _closing(monkeypatch, hours=2)
    limit = w.runner.network_config.RUN_ALLOWANCE[0]
    w.chain.call_hooks.append(_unserved("orderCloseRowAt(uint256)", zero=answer == "zero",
                                        when=lambda: not _after_close_row(w, limit + CHAIN_POLL_SECONDS)))
    w.posts(when=lambda o: _after_close_row(w, limit + 60), text=JS_SUMMARY)
    w.session.close()
    [(level, line)] = _awaits(w)
    seconds = _seconds_of(line)
    assert level == "WARNING" and limit + CHAIN_POLL_SECONDS <= seconds < limit + 2 * CHAIN_POLL_SECONDS
    failed = [message for level, message in w.logged.records
              if message.startswith(f"Session {w.order_id}: a read failed (")]
    assert len(failed) >= limit // CHAIN_POLL_SECONDS
    assert all(level == "DEBUG" for level, message in w.logged.records if message in failed)
    for message in failed:
        if answer == "zero":
            block = int(message.split("at block ")[1].split(")")[0])
            assert message == f"Session {w.order_id}: a read failed (orderCloseRowAt answers 0 at block {block}); it is made again"
            assert w.chain.blocks[block]["timestamp"] - w.order_model()["close_row_at"] < seconds
        else:
            assert message == f"Session {w.order_id}: a read failed ({UNSERVED}); it is made again"
    assert not [message for message in texts(w).split("\n") if "have failed for" in message]


def test_a_close_rows_time_answered_0_at_every_read_tells_no_warning_and_the_summary_comes_with_the_result(
        monkeypatch):
    """orderCloseRowAt answers 0 at every read of the wait, for more than 60 s of the runner's clock and past the
    limit: no line at WARNING of it, and the summary once the result lands."""
    w = _closing(monkeypatch, hours=2)
    w.chain.call_hooks.append(_unserved("orderCloseRowAt(uint256)", zero=True))
    started = w.clock.now
    w.posts(when=lambda o: _after_close_row(w, 700), text=JS_SUMMARY)
    summary = w.session.close()
    assert summary["result"] == JS_SUMMARY and w.clock.now - started > 60
    assert _awaits(w) == []
    assert not [message for message in texts(w).split("\n") if "have failed for" in message]
    assert [message for level, message in w.logged.records
            if message.startswith(f"Session {w.order_id}: a read failed (orderCloseRowAt answers 0 at block ")
            and level == "DEBUG"]


def test_a_close_row_whose_nonce_another_transaction_takes_while_the_result_closes_the_session_is_lost(monkeypatch):
    """Another transaction of the wallet takes the close row's nonce as it is handed over, and the node's result
    closes the session in the same block: judged by its effect the send is lost and no line says that the close
    row is on the chain; the close row sent again is refused (session not running), the session is read again at
    status 3, and close() tells the refusal at WARNING and answers the summary."""
    w = _closing(monkeypatch, hours=2)
    w.chain.replicas[1].lag = 10 ** 6
    w.chain.route = lambda method: 1 if method == "eth_getTransactionReceipt" else 0
    token = w.runner.contract.token_contract
    taken = []

    def take_the_nonce(transaction_hash, handed):
        if taken:
            return None
        taken.append(transaction_hash)
        nonce = w.chain.nonces.get(WALLET.lower(), 0)
        approval = token.functions.approve(NODE, 1).build_transaction(
            {"from": WALLET, "nonce": nonce, "gas": 60_000, "gasPrice": 3_000_000, "chainId": w.chain.chain_id})
        signed = Account.sign_transaction(approval, KEY)
        w.chain.pool["0x" + bytes(signed.hash).hex()] = {
            "sender": WALLET.lower(), "nonce": nonce, "to": TOKEN, "data": bytes.fromhex(approval["data"][2:]),
            "max_fee": None, "raw": bytes(signed.raw_transaction)}
        w.result_now(text=JS_SUMMARY)
        return {"jsonrpc": "2.0", "id": 1, "result": transaction_hash}

    w.chain.send_hooks.append(take_the_nonce)
    summary = w.session.close()
    refusal = (f"The close row of session {w.order_id}: the transaction was not taken (execution reverted: session not "
               "running). Nothing was sent.")
    assert ("WARNING", refusal) in w.logged.records
    assert f"The close row of session {w.order_id} is on the chain." not in texts(w)
    assert "takes no close row" not in texts(w)
    assert input_rows(w) == [] and not w.order_model().get("close_row_at")
    assert summary["result"] == JS_SUMMARY and _awaits(w) == []


def test_a_close_row_mined_reverted_once_the_result_closed_the_session_is_told_and_the_summary_answered(
        monkeypatch):
    """The node's result lands between the handle's read and the close row's block: the row is mined reverted
    (session not running), the session is read again at status 3, close() tells the sender's message at WARNING,
    sends nothing more and answers the summary."""
    w = _closing(monkeypatch, hours=2)
    handed = []

    def result_first(transaction_hash, count):
        if not handed:
            handed.append(transaction_hash)
            w.result_now(text=JS_SUMMARY)
            w.chain.mine()

    w.chain.send_hooks.append(result_first)
    summary = w.session.close()
    reverted = [record for record in w.logged.records
                if record[1].startswith(f"The close row of session {w.order_id}: transaction ")]
    assert reverted == [("WARNING", f"The close row of session {w.order_id}: transaction {handed[0]} was mined and "
                                    "reverted (execution reverted: session not running).")]
    assert f"The close row of session {w.order_id} is on the chain." not in texts(w)
    assert len(dict.fromkeys(w.chain.sent)) == 1 and input_rows(w) == []
    assert summary["result"] == JS_SUMMARY


def test_a_close_row_refused_while_the_session_runs_ends_close_with_the_senders_error(monkeypatch):
    w = _closing(monkeypatch, hours=2)
    w.pox.orders[w.order_id]["owner"] = OTHER
    w.mine()
    with pytest.raises(SendRefused) as refused:
        w.session.close()
    assert refused.value.reason == "execution reverted: allowed only for the order's requester"
    assert w.session.state.status == 1 and not w.order_model().get("close_row_at")
    assert w.session in w.runner._sessions


def test_close_without_a_wait_returns_once_the_close_row_landed_and_runs_no_guard(monkeypatch):
    w = _closing(monkeypatch, hours=2)
    assert w.session.close(wait=False) is None
    assert w.order_model()["close_row_at"] and input_rows(w) == [close_row(w.order_id)]
    assert f"The close row of session {w.order_id} is on the chain." in texts(w)
    _later(w, 700)
    w.session.read()
    assert w.session.state.status == 2 and _awaits(w) == []


def test_a_session_whose_result_lands_with_no_close_row_takes_none_and_tells_no_close_awaits(monkeypatch):
    w = _closing(monkeypatch, hours=2)
    w.result_now(text=JS_SUMMARY)
    w.mine()
    summary = w.session.close()
    assert input_rows(w) == [] and w.chain.sent == []
    assert f"The session of order {w.order_id} takes no close row (its status is 3): nothing was sent." in texts(w)
    assert _awaits(w) == [] and _bills(w) == []
    assert summary["result"] == JS_SUMMARY


def test_a_session_that_uses_its_rows_up_is_terminated_by_its_close_and_its_result_counts_the_answers(
        monkeypatch):
    w = _closing(monkeypatch, admitted=2)
    v = w.sr["suite2Outputs"]["answers"]["vectors"]
    w.input(hexbytes(v["rows"][0]["row"]))
    w.input(hexbytes(v["rows"][1]["row"]))
    w.output(w.row(0, 0))
    w.mine()
    w.posts(when=lambda o: o.get("terminated_at"), code=43, text="")
    summary = w.session.close()
    assert len(input_rows(w)) == 2, "no close row"
    assert w.order_model().get("terminated_at")
    assert (f"Session {w.order_id}: the rows of this purchase leave no place for the close row, and the order is "
            "terminated.") in texts(w)
    assert TERMINATED.format(order=w.order_id) in texts(w)
    assert (summary["result_task_code_int"], summary["outputs_counted"]) == (43, 1)
    assert summary["unanswered"] == [{"order_id": w.order_id, "position": 1}]
    assert COUNTED.format(n=1) in texts(w)


def _on_its_way(w):
    """The lines of ON_ITS_WAY the runner told."""
    return [m for m in texts(w).split("\n") if m.startswith("Message ")]


def _seconds(w, read_at, allowance):
    """(the seconds input row 0 has been on its way at `read_at`, counted from the later of its row's block time
    and the session's start time plus `allowance`, 0 before it; whether its row landed after the start's time
    plus the allowance)."""
    landed = w.chain.blocks[w.session.input_rows[0].block]["timestamp"]
    reference = w.pox.orders[w.order_id]["started_at"] + allowance
    return max(0, read_at - max(landed, reference)), landed > reference


@pytest.mark.parametrize("matching", [True, False])
def test_terminate_of_a_session_with_an_input_open_says_what_it_pays_and_how_long_the_message_is_on_its_way(
        monkeypatch, matching):
    """With the parameter set in force (an input limit of 90 s, an allowance of 0) the seconds count from the
    input row's block; with none, the entry's allowance of 600 s from the start is not past at the read, and
    they are 0."""
    w = _closing(monkeypatch, matching=matching)
    if matching:
        values = list(parameter_set(0, 104_857_600))
        values[34], values[35] = 90, 3
        w.matching.sets = [tuple(values)]
        w.mine()
    handle = w.session.send_input("open")
    w.mine(20)
    read_at = w.chain.blocks[-1]["timestamp"]
    w.posts(when=lambda o: o.get("terminated_at"), code=43, text="")
    summary = w.session.terminate()
    told = texts(w)
    assert TERMINATE_PAYS in told
    entry = w.runner.network_config
    limit, allowance = (90, 0) if matching else (entry.INPUT_LIMIT[0], entry.RUN_ALLOWANCE[0])
    assert allowance == (0 if matching else 600)
    seconds, after = _seconds(w, read_at, allowance)
    assert (seconds > 0, after) == ((True, True) if matching else (False, False))
    assert _on_its_way(w) == [ON_ITS_WAY.format(position=0, seconds=seconds, limit=limit)]
    assert _on_its_way(w)[0] == (f"Message 0 has been on its way for {seconds} s. Cancelled after {limit} s you "
                                 "pay up to the last answer alone; cancelled now, up to now.")
    assert w.order_model().get("terminated_at")
    assert summary["unanswered"] == [handle] and summary["session_started"] is True
    assert COUNTED.format(n=0) in told


@pytest.mark.parametrize("allowance, before, after, reference", [
    (10, 30, 20, "the row's block"), (100, 0, 150, "the start and the allowance"),
    (1000, 0, 20, "not past")])
def test_terminate_counts_an_open_input_from_the_later_of_its_row_and_the_start_plus_the_allowance(
        monkeypatch, allowance, before, after, reference):
    """The parameter set in force at the approval holds an input limit of 300 s and the allowance; the input is
    sent `before` s after the start and terminated `after` s later."""
    w = _closing(monkeypatch)
    values = list(parameter_set(0, 104_857_600))
    values[34], values[35], values[36] = 300, 3, allowance
    w.matching.sets = [tuple(values)]
    w.mine(before)
    w.session.send_input("open")
    w.mine(after)
    read_at = w.chain.blocks[-1]["timestamp"]
    w.session.terminate(wait=False)
    seconds, landed_after = _seconds(w, read_at, allowance)
    landed = w.chain.blocks[w.session.input_rows[0].block]["timestamp"]
    started = w.pox.orders[w.order_id]["started_at"]
    expected = {"the row's block": read_at - landed, "the start and the allowance": read_at - (started + allowance),
                "not past": 0}[reference]
    assert seconds == expected and landed_after is (reference == "the row's block")
    assert (expected > 0) is (reference != "not past")
    assert _on_its_way(w) == [ON_ITS_WAY.format(position=0, seconds=expected, limit=300)]


def test_with_no_parameter_set_in_force_at_the_approval_the_allowance_and_the_limit_are_the_entrys(monkeypatch):
    """The one parameter set takes effect after the order's approval: the entry's input limit of 120 s and
    allowance of 600 s count, the start plus the allowance is not past, and the seconds are 0."""
    w = _closing(monkeypatch)
    values = list(parameter_set(w.session.approved_at + 1, 104_857_600))
    values[34], values[36] = 300, 0
    w.matching.sets = [tuple(values)]
    w.mine()
    w.session.send_input("open")
    w.mine(20)
    read_at = w.chain.blocks[-1]["timestamp"]
    w.session.terminate(wait=False)
    entry = w.runner.network_config
    assert (entry.INPUT_LIMIT[0], entry.RUN_ALLOWANCE[0]) == (120, 600)
    assert _seconds(w, read_at, 600) == (0, False)
    assert _on_its_way(w) == [ON_ITS_WAY.format(position=0, seconds=0, limit=120)]


def test_terminate_of_a_session_that_never_started_returns_a_summary_that_says_so(monkeypatch):
    """The order is approved and no node starts its session: terminate(wait=True) sends the termination, the
    order ends past its start deadline (the runner expires it), and the call returns the summary."""
    sr = spec("session-rows.json")
    w = session_world(monkeypatch, sr, spec("capability-record.json")["trustedzoneKey"]["publicKeyPem"])
    w.chain.deploy(ADDRESSES["approvals"], Approvals())
    w.mine()
    summary = w.session.terminate()
    order = w.pox.orders[w.order_id]
    assert order.get("terminated_at") and not order.get("started_at")
    assert (order["status"], order["outcome"]) == (3, 3)
    assert summary["session_started"] is False and (summary["unanswered"], summary["fold_matches"]) == ([], None)
    assert (summary["ended"], summary["outcome"], summary["result_task_code_int"]) == ("it expired", 3, None)
    assert json.loads(json.dumps(summary)) == summary
    assert w.session not in w.runner._sessions


def test_terminate_of_an_order_terminated_already_tells_neither_text_and_answers_the_summary(monkeypatch):
    """An input is open and the data owner's termination has landed before terminate(): it tells neither
    TERMINATE_PAYS nor ON_ITS_WAY, terminate_order() answers True, and the summary holds task code 43."""
    w = _closing(monkeypatch)
    w.session.send_input("open")
    w.terminate()
    w.mine()
    w.posts(when=lambda o: o.get("terminated_at"), code=43, text="")
    summary = w.session.terminate()
    assert TERMINATE_PAYS not in texts(w) and _on_its_way(w) == []
    assert summary["result_task_code_int"] == 43
    assert [name for name, _ in _sent(w)] == ["addInput"]


def test_terminate_of_an_order_that_has_ended_ends_with_the_refusal_and_tells_neither_text(monkeypatch):
    w = _closing(monkeypatch)
    w.session.send_input("open")
    w.result_now(text=JS_SUMMARY)
    w.mine()
    with pytest.raises(RequestError) as refused:
        w.session.terminate()
    assert str(refused.value) == f"Order {w.order_id} is not running (status 2): nothing was sent."
    assert TERMINATE_PAYS not in texts(w) and _on_its_way(w) == []
    assert [name for name, _ in _sent(w)] == ["addInput"]


def test_a_close_before_a_start_at_the_start_deadline_sends_nothing_and_says_so(monkeypatch):
    sr = spec("session-rows.json")
    w = session_world(monkeypatch, sr, spec("capability-record.json")["trustedzoneKey"]["publicKeyPem"])
    _later(w, w.session.start_deadline - w.clock.now)
    with pytest.raises(SessionError) as ended:
        w.session.close()
    assert str(ended.value) == (f"Order {w.order_id} has no start at its start deadline {w.session.start_deadline}: "
                                "nothing was sent.")
    assert w.chain.sent == [] and input_rows(w) == []


def _sent(w):
    """(function name, its first argument) of each transaction the wallet sent."""
    sent = []
    for transaction_hash in dict.fromkeys(w.chain.sent):
        data = bytes(w.chain.transactions[transaction_hash]["data"])
        sent.append((w.chain.functions[data[:4]]["name"], int.from_bytes(data[4:36], "big")))
    return sent


@pytest.mark.parametrize("terminates", [True, False])
def test_a_program_that_ended_before_its_session_opened_ends_wait_output_and_terminates_the_order(monkeypatch,
                                                                                              terminates):
    w = _closing(monkeypatch)
    w.session.set_terminate_ended(terminates)
    w.output(w.ended_row(0, 4))
    w.mine()
    with pytest.raises(SessionError) as ended:
        w.session.wait_output(w.handle(0), 60)
    assert (ended.value.reason, ended.value.code) == ("program-ended", 4)
    assert bool(w.order_model().get("terminated_at")) is terminates


def test_a_result_whose_field_9_is_not_the_fold_of_its_rows_is_told_once_and_nothing_else_changes(monkeypatch):
    w = _closing(monkeypatch)
    w.output(w.row(0, 7))
    w.mine()
    w.posts(text=JS_SUMMARY, head="ab" * 32)
    summary = w.session.close()
    assert summary["fold_matches"] is False
    assert summary["success"] is True and summary["outputs_counted"] == 1
    session_head = fold_head(hexbytes(w.sr["suite2Session"]["start"]["startHead"]), w.row(0, 7)).hex()
    told = [m for m in texts(w).split("\n") if "ab" * 32 in m]
    assert told == [OUTPUT_COVER.format(order=w.order_id, counted="1", head="ab" * 32, outputs=1,
                                        session_head=session_head)]


def test_a_summary_answered_once_takes_the_handle_out_and_a_later_call_reads_nothing(monkeypatch):
    w = _closing(monkeypatch)
    w.posts(text=JS_SUMMARY)
    summary = w.session.close()
    served = len(w.chain.served)
    assert w.session.close() == summary and w.session.terminate() == summary
    assert w.session.close(wait=False) is None
    assert len(w.chain.served) == served
    assert w.session not in w.runner._sessions


def test_a_close_whose_results_read_raises_is_raised_and_the_handle_stays_for_a_second_close(monkeypatch):
    w = _closing(monkeypatch)
    w.runner.set_expire_orders(False)
    w.mine(w.session.end + 3600 - w.clock.now)
    with pytest.raises(RequestError) as raised:
        w.session.close()
    assert str(raised.value).startswith(EXPIRY_OFF.format(order=w.order_id))
    assert w.session in w.runner._sessions
    w.posts(when=lambda o: True, text=JS_SUMMARY)
    w.clock.sleep(5)
    w.mine()
    summary = w.session.close()
    assert summary["result"] == JS_SUMMARY
    assert w.session not in w.runner._sessions


def test_a_runner_closed_during_the_summarys_wait_ends_it_with_the_handles_session_error(monkeypatch):
    w = _closing(monkeypatch)
    at = w.clock.now + 30

    def close_once(now):
        if now >= at and w.runner.contract is not None:
            w.runner.close()

    w.clock.waits.append(close_once)
    with pytest.raises(SessionError) as ended:
        w.session.close()
    assert str(ended.value).startswith("The runner was closed with close(): this handle of a session")
    assert input_rows(w)[-1] == close_row(w.order_id)
