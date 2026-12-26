"""A plain task's output rows in its result, against pox-smart-contract-litvm
spec/ at SPEC_COMMIT (result-fields.json v6.plainTaskRows and v6.limits.texts,
agent-objects.json vectors.result.plain and result.call), over a stand-in
chain with the release's contracts (runner_world.py) whose node starts the
order and posts its result (test_result_wait): a result whose every test
stands and that holds field 11 (0f, or a session's status) gives fields 10, 9
and 15 as outputs_counted, output_head and landed_at, each None outside its
form; fields 10 and 9 are held to the order's session, a difference told and
nothing else changed; the rows of a 39
and a 43 stand, and the task is not sent again where the session holds a
row."""
import json
import logging

from web3 import Web3

import test_result_wait as wait
from ethernity_cloud_runner_py import stored_result
from ethernity_cloud_runner_py.result_report import ANSWER_LATE
from ethernity_cloud_runner_py.runner import OUTPUT_COVER, SAVES_STAND
from result_standin import output_head
from runner_world import POX

from suite2_reference import spec

TASK_WALLET = Web3.to_checksum_address("0x" + "56" * 20)
ROWS = [bytes([3]) * 119, bytes([4]) * 119]
MEMBERS = ("outputs_counted", "output_head", "landed_at")


def _head(rows):
    return output_head(wait.CHAIN, POX, 0, TASK_WALLET, b"the start's attestation", rows)


def _result(monkeypatch, caplog, rows=ROWS, session_rows=None, code=0, text="Hello, World!", **fields):
    """The result of order 0, a plain task whose run staged `rows`, its session holding `session_rows` (the
    same where None); `fields` stand in the result string's place of the rows' own."""
    session_rows = rows if session_rows is None else session_rows
    w, endpoints, keys = wait._order(monkeypatch)
    caplog.set_level(logging.WARNING, logger="ethernity_cloud_runner_py.runner")
    landed = w.chain.blocks[-1]["timestamp"] + 20
    made = dict(outputs=str(len(rows)), head=_head(rows).hex(), landed_at=str(landed if rows else 0))
    made.update(fields)
    stored, result_txt, cid = wait._posts(w, keys, code=code, text=text, **made)
    endpoints.served[wait.API] = {cid: (200, result_txt)}
    w.pox.orders[0].update(outputs=len(session_rows), output_head=_head(session_rows),
                           last_output_at=landed if session_rows else 0)
    return w, landed


def test_a_plain_tasks_result_with_two_rows_gives_their_count_head_and_time(monkeypatch, caplog):
    rule = spec("result-fields.json")["v6"]["plainTaskRows"]
    assert "field 10 the count of the output rows the run staged" in rule and "fields 18 and 19 0 and 0" in rule
    w, landed = _result(monkeypatch, caplog)
    result = w.runner.get_result_from_order(0)
    assert result["success"] and result["result_reading"] is None
    assert (result["outputs_counted"], result["output_head"], result["landed_at"]) == (2, _head(ROWS).hex(), landed)
    assert not [m for m in caplog.messages if "posted a cover" in m]
    assert json.loads(json.dumps(result, default=str))["output_head"] == _head(ROWS).hex()


def test_a_count_or_a_head_that_is_not_the_sessions_is_told_and_changes_nothing_else(monkeypatch, caplog):
    w, _ = _result(monkeypatch, caplog)
    held = w.runner.get_result_from_order(0)
    for fields in ({"outputs": "3"}, {"head": _head(ROWS[:1]).hex()}):
        caplog.clear()
        w, _ = _result(monkeypatch, caplog, **fields)
        result = w.runner.get_result_from_order(0)
        told = OUTPUT_COVER.format(order=0, counted=fields.get("outputs", "2"),
                                   head=fields.get("head", _head(ROWS).hex()), outputs=2,
                                   session_head=_head(ROWS).hex())
        assert caplog.messages.count(told) == 1, fields
        for key in ("success", "value", "result_task_code_int", "result_reading", "report", "result_states",
                    "landed_at"):
            assert result[key] == held[key], (fields, key)
    assert result["outputs_counted"] == 2 and result["output_head"] == _head(ROWS[:1]).hex()


def test_a_field_outside_its_form_is_none_and_a_count_outside_it_is_told(monkeypatch, caplog):
    w, _ = _result(monkeypatch, caplog, outputs="02", head=_head(ROWS).hex().upper(),
                   landed_at=str(2 ** 64))
    result = w.runner.get_result_from_order(0)
    assert [result[m] for m in MEMBERS] == [None, None, None] and result["success"]
    assert caplog.messages.count(OUTPUT_COVER.format(order=0, counted="02", head=_head(ROWS).hex().upper(),
                                                     outputs=2, session_head=_head(ROWS).hex())) == 1
    assert stored_result.output_rows(["v6t"] + ["0"] * 9 + [str(2 ** 32 - 1), "0f"])[0] == 2 ** 32 - 1
    assert stored_result.output_rows(["v6t"] + ["0"] * 9 + [str(2 ** 32), "0f"])[0] is None


def test_a_result_that_fails_a_test_gives_none_and_a_sessions_status_gives_its_rows_held_to_the_session(
        monkeypatch, caplog):
    """A result whose signer fails is not held to the session; a result of field 11 01, a session's status,
    gives its three members, and fields 10 and 9 are held to the session, which holds no row: one cover line."""
    w, _ = _result(monkeypatch, caplog, session_rows=[], key="0x" + "77" * 32)
    result = w.runner.get_result_from_order(0)
    assert [result[m] for m in MEMBERS] == [None, None, None]
    assert not [m for m in caplog.messages if "posted a cover" in m]
    caplog.clear()
    w, landed = _result(monkeypatch, caplog, session_rows=[], status="01")
    result = w.runner.get_result_from_order(0)
    assert result["result_reading"] is None
    assert [result[m] for m in MEMBERS] == [2, _head(ROWS).hex(), landed]
    told = OUTPUT_COVER.format(order=0, counted="2", head=_head(ROWS).hex(), outputs=0, session_head=_head([]).hex())
    assert [m for m in caplog.messages if "posted a cover" in m] == [told]


def test_a_39_over_the_answers_limit_on_a_plain_task_with_rows_is_its_row_and_not_sent_again(monkeypatch, caplog):
    texts = spec("result-fields.json")["v6"]["limits"]["texts"]
    assert texts["answerLate"]["text"] == ANSWER_LATE
    w, _ = _result(monkeypatch, caplog, code=39, text=ANSWER_LATE, fixed_text=True)
    result = w.runner.process_task()
    assert result["report"]["row"] == "answerLate" and result["report"]["sent_again"]
    assert w.runner._fault is None and SAVES_STAND in caplog.messages
    assert (result["outputs_counted"], result["output_head"]) == (2, _head(ROWS).hex())


def test_a_43_with_one_row_is_terminated_and_gives_its_row(monkeypatch, caplog):
    w, landed = _result(monkeypatch, caplog, rows=ROWS[:1], code=43, text="TERMINATED: the order was terminated.")
    result = w.runner.process_task()
    assert result["report"]["row"] == "terminated" and w.runner._fault is None
    assert [result[m] for m in MEMBERS] == [1, _head(ROWS[:1]).hex(), landed]


def test_the_agents_plain_result_is_read_by_position_and_its_call_covers_fields_10_8_9_and_7():
    vector = spec("agent-objects.json")["vectors"]["result"]["plain"]
    fields = vector["result"].split(":")
    counted, head, landed_at = stored_result.output_rows(fields)
    assert (counted, landed_at) == (0, 0) and head == fields[9] and fields[11] == "0f"
    _, order, outputs, inputs, call_head, input_head, _, _ = vector["call"].split(":")
    assert (int(outputs), call_head) == (counted, "0x" + head)
    assert (inputs, input_head) == (fields[8], "0x" + fields[7]) and fields[18:20] == ["0", "0"]
