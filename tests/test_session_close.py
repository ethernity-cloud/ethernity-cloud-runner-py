"""A session's ends on EthernityCloudSession: close() writes the close row
through the handle's sender, or terminates the order where no place is left
for it, and says what the order is paid for; terminate() says what a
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

from chain_standin import Approvals, parameter_set
from ethernity_cloud_runner_py.key_sets import KeySet
from ethernity_cloud_runner_py.runner import EXPIRY_OFF, OUTPUT_COVER, TERMINATED, RequestError
from ethernity_cloud_runner_py.session import CLOSED_PAID, COUNTED, ON_ITS_WAY, SessionError, TERMINATE_PAYS
from ethernity_cloud_runner_py.session_rows import close_row, fold_head
from result_standin import stored_of
from runner_world import ADDRESSES
from session_world import input_rows, logged_rows, session_world, texts
from suite2_reference import hexbytes, spec

# The session summaries of the two securelocks: the JavaScript one's compact, the Python one's with json's
# default spacing.
JS_SUMMARY = '{"session":"v1","reason":"CLOSED","seen":2,"processed":2,"emitted":2,"unprocessed":[]}'
PY_SUMMARY = '{"session": "v1", "reason": "CLOSED", "seen": 2, "processed": 2, "emitted": 2, "unprocessed": []}'


def _closing(monkeypatch, **settings):
    """A started session of the vectors' start, its trustedzone's key set key-set.json's; w.posts(...) makes
    the node post the order's result (stored_of's fields: field 9 the fold of the session's output rows where
    `head` is not given, field 10 their count where `outputs` is not) once `when(order)` holds of the PoX's
    order."""
    sr = spec("session-rows.json")
    key_set = KeySet(1, hexbytes(spec("key-set.json")["vectors"]["images"]["trustedzone"]["publicKey"]))
    w = session_world(monkeypatch, sr, spec("capability-record.json")["trustedzoneKey"]["publicKeyPem"],
                      key_set=key_set, **settings)
    w.start()
    w.mine()
    w.order_model = lambda: w.pox.orders[w.order_id]

    def posts(when=lambda o: o.get("inputs_closed"), **result):
        posted = []

        def post(now):
            if posted or not when(w.order_model()):
                return
            posted.append(now)
            rows = logged_rows(w, "OutputRow")
            head = hexbytes(sr["suite2Session"]["start"]["startHead"])
            for row in rows:
                head = fold_head(head, row)
            fields = dict(outputs=str(len(rows)), head=head.hex(), status="00", landed_at=str(int(now)))
            fields.update(result)
            stored, result_txt, cid = stored_of(w.keys, w.order_id, sr["chainId"], sr["pox"], **fields)
            if cid is not None:
                w.kubo.serve(cid, result_txt)
            w.result(stored)

        w.clock.waits.append(post)

    w.posts = posts
    return w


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
    assert CLOSED_PAID.format(hours=2, order=w.order_id) in texts(w)
    assert "paid for its 2 hours" in texts(w)
    assert f"The close row of session {w.order_id} is on the chain." in texts(w)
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
    assert "Closed by its close row" not in texts(w)
    assert len(input_rows(w)) == 1
    assert w.session.close(False) is None
    assert len(input_rows(w)) == 1, "no second close row"
    assert f"The session of order {w.order_id} takes no close row (its status is 2): nothing was sent." in texts(w)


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
