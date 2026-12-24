"""Reading a suite-2 session on EthernityCloudSession: the rows of each
direction walked back from the blocks sessionOf names, one query a block,
taken only where their count and their fold are the state's; an answer matched
by its input row's position and never by a seq (spec/session-rows.json
suite2Outputs.answers); a row of status save gives no output; an answer that
cannot come, by each reason, read at one block; the order's figures; what a
handle gives written by json.dumps. The chain is the stand-in
(session_world.py); time is its own."""
import hashlib
import json

import pytest

from ethernity_cloud_runner_py.session import PROGRAM_ENDED_TEXT, ROWS_USED, SessionError
from ethernity_cloud_runner_py.session_rows import NO_INPUT_ACK
from session_world import session_world
from suite2_reference import hexbytes, spec


def _started(monkeypatch, **settings):
    """A started session of suite2Session's start."""
    sr = spec("session-rows.json")
    w = session_world(monkeypatch, sr, spec("capability-record.json")["trustedzoneKey"]["publicKeyPem"], **settings)
    w.start()
    w.mine()
    return w


def _queries(w):
    return [entry for entry in w.chain.served if entry[0] == "eth_getLogs"]


def test_the_sessions_end_is_its_placement_and_its_requests_hours(monkeypatch):
    w = _started(monkeypatch, hours=2)
    assert w.session.end == w.placed_at + 2 * 3600
    assert w.session.duration_hours == 2 and isinstance(w.session.duration_hours, int)
    assert w.session.start_deadline == w.placed_at + 900 + 1


def test_an_answer_is_matched_by_its_input_rows_position_never_by_seq(monkeypatch):
    """suite2Outputs.answers.vectors rows, outputs, matched and bySeq: a match by seq would name two rows."""
    w = _started(monkeypatch)
    v = w.sr["suite2Outputs"]["answers"]["vectors"]
    for row in v["rows"]:
        w.input(hexbytes(row["row"]))
    for output in v["outputs"]:
        w.output(w.row(output["position"], int(output["ack"]), output["status"], output["code"]))
    w.mine()
    for matched in v["matched"]:
        handle = {"order_id": matched["handle"]["orderId"], "position": matched["handle"]["position"]}
        assert w.session.wait_output(handle, 60)["position"] == matched["output"]
    assert [v["rows"][p]["seq"] for p in v["bySeq"]["inputPositions"]] == [v["bySeq"]["seq"]] * 2
    answers = [w.session.wait_output(w.handle(p), 60) for p in v["bySeq"]["inputPositions"]]
    assert [answer["position"] for answer in answers] == v["bySeq"]["inputPositions"]
    assert [row.position for row in w.session.input_rows] == [row["position"] for row in v["rows"]]


def test_a_row_whose_ack_names_no_input_is_given_with_ack_minus_1_and_answers_no_handle(monkeypatch):
    w = _started(monkeypatch)
    no_input = w.sr["suite2Outputs"]["answers"]["vectors"]["noInput"]
    assert int(no_input["ack"]) == NO_INPUT_ACK
    w.output(w.row(0, NO_INPUT_ACK, "error", 5))
    w.mine()
    [given] = w.session.poll_outputs()
    assert (given["ack"], given["row_ack"], given["name"]) == (-1, no_input["ack"], "handler-not-defined")
    assert w.session.wait_output(w.handle(0), 20) is None


def test_two_rows_in_one_block_are_read_with_one_query_of_that_block(monkeypatch):
    w = _started(monkeypatch)
    assert w.session.poll_outputs() == []
    w.output(w.row(0, 0))
    w.output(w.row(1, 1))
    w.mine()
    before = len(_queries(w))
    assert [(o["position"], o["ack"]) for o in w.session.poll_outputs()] == [(0, 0), (1, 1)]
    assert len(_queries(w)) - before == 1


def test_the_rows_are_walked_back_by_previous_block_one_query_a_block_and_never_read_as_a_range(monkeypatch):
    w = _started(monkeypatch)
    assert w.session.poll_outputs() == []
    for position in range(3):
        w.output(w.row(position, position))
        w.mine()
    del w.chain.log_queries[:]
    assert [o["position"] for o in w.session.poll_outputs()] == [0, 1, 2]
    assert len(w.chain.log_queries) == 3 and all(low == high for low, high in w.chain.log_queries)


def test_a_replica_that_answers_no_log_one_that_holds_a_row_back_and_a_count_that_falls_lose_no_row(monkeypatch):
    w = _started(monkeypatch)
    w.output(w.row(0, 0))
    w.output(w.row(1, 1))
    w.mine()
    w.chain.route = lambda method: 1 if method == "eth_getLogs" else 0
    w.chain.replicas[1].empty_logs = True
    assert w.session.poll_outputs() == [], "a replica that answers no log"
    w.chain.replicas[1].empty_logs = False
    w.chain.replicas[1].logs_of = lambda logs: logs[1:]
    assert w.session.poll_outputs() == [], "a replica that holds the row of position 0 back"
    w.chain.replicas[1].logs_of = lambda logs: logs[:1]
    assert w.session.poll_outputs() == [], "a replica that holds the row of position 1 back"
    w.chain.replicas[1].logs_of = None
    assert [o["position"] for o in w.session.poll_outputs()] == [0, 1]
    w.output(w.row(2, 2))
    w.mine()
    assert [o["position"] for o in w.session.poll_outputs()] == [2]
    held = w.session.state
    w.output(w.row(3, 3))
    w.mine()
    w.chain.route = lambda method: 1
    w.chain.replicas[1].lag = 2
    assert w.session.poll_outputs() == [], "a replica behind answers a lower count"
    assert w.session.state is held
    assert len(w.session.output_rows) == 3
    w.chain.replicas[1].lag = 0
    assert [o["position"] for o in w.session.poll_outputs()] == [3]


def test_a_save_row_between_two_answers_gives_no_output_and_answers_nothing(monkeypatch):
    w = _started(monkeypatch)
    w.output(w.row(0, 0))
    w.output(w.row(1, NO_INPUT_ACK, "save", sha256=hashlib.sha256(b"the commits object").digest()))
    w.output(w.row(2, 1))
    w.mine()
    assert [(o["position"], o["ack"]) for o in w.session.poll_outputs()] == [(0, 0), (2, 1)]
    assert w.session.wait_output(w.handle(1), 60)["position"] == 2


def _reason(w, handle):
    with pytest.raises(SessionError) as ended:
        w.session.wait_output(handle, 600)
    return ended.value.reason, ended.value.code, str(ended.value)


def test_an_answer_that_cannot_come_ends_the_wait_by_its_reason_read_at_one_block(monkeypatch):
    used = _started(monkeypatch, admitted=2)
    used.output(used.row(0, 7))
    used.output(used.row(1, 8))
    used.mine()
    reason, _, text = _reason(used, used.handle(0))
    assert reason == "rows-used" and text == f"Session {used.order_id}: {ROWS_USED}."

    terminated = _started(monkeypatch)
    terminated.output(terminated.row(0, 7))
    terminated.terminate()
    terminated.mine()
    assert _reason(terminated, terminated.handle(0))[::2] == (
        "terminated", f"Order {terminated.order_id} is terminated: this input gets no answer.")

    closed = _started(monkeypatch)
    closed.output(closed.row(0, 7))
    closed.result(b"v3:the stored result")
    closed.mine()
    assert _reason(closed, closed.handle(0))[::2] == (
        "closed", f"The session of order {closed.order_id} is closed: this input gets no answer.")

    ended = _started(monkeypatch)
    ended.output(ended.row(0, NO_INPUT_ACK, "error", 4, sha256=hashlib.sha256(PROGRAM_ENDED_TEXT.encode()).digest()))
    ended.mine()
    ended.session.set_terminate_ended(False)
    assert _reason(ended, ended.handle(0)) == (
        "program-ended", 4, f"The program of order {ended.order_id} ended before its session opened, under "
                            "BASE_EXCEPTION (4): this input gets no answer.")


def test_what_a_handle_gives_is_written_by_json_dumps(monkeypatch):
    w = _started(monkeypatch)
    w.output(w.row(0, 0))
    w.mine()
    [output] = w.session.poll_outputs()
    status = w.session.get_status()
    for value in (output, status, w.handle(0), w.session.handles()):
        assert json.loads(json.dumps(value)) == value
    assert set(output) == {"position", "ack", "row_ack", "status", "code", "name", "cid", "data", "block", "why"}
    assert set(status) == {"order_id", "running", "session_status", "terminated", "remaining_seconds", "admitted",
                           "inputs", "outputs", "unanswered", "outputs_given"}
    assert (status["running"], status["session_status"], status["admitted"], status["outputs_given"]) == (
        True, 1, 16, 1)


def test_the_status_before_the_start_names_no_figure_of_a_read(monkeypatch):
    sr = spec("session-rows.json")
    w = session_world(monkeypatch, sr, spec("capability-record.json")["trustedzoneKey"]["publicKeyPem"])
    status = w.session.get_status()
    assert status["running"] is False and status["session_status"] == 0
    assert w.session.handles() == []
    assert w.session.remaining_seconds() == w.session.end - w.chain.blocks[-1]["timestamp"]
