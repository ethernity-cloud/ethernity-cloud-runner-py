"""result_report against pox-smart-contract-litvm spec/ at SPEC_COMMIT
(verdict-word.json ends, result-fields.json v6.run.texts and v6.limits.texts):
each row of the table, the rows paid on every class held to the codes of
ends[0], 20 and 62 on both classes, field 20 of 0 under each kind of code,
the texts of a 62, a 39 and a 47 (an input named among the first
v6.membersChecks.rowBound input rows alone), the readings of a stored result, and what
an -unsafe network changes. Then the runner over the stand-in chain: an end
whose row sends the task again is kept as the run's fault only for an order
whose session holds no row."""
import hashlib
import logging
import re

import pytest

from ethernity_cloud_runner_py import result_report
from ethernity_cloud_runner_py.result_report import (BEFORE_PROGRAM_CODES, REFUNDED, ROWS, ROWS_BY_NAME, RUN_TEXTS,
                                                     row_of, told)
from ethernity_cloud_runner_py.runner import SAVES_STAND, STARTED_LATE, STARTED_NO_PROGRAM
from ethernity_cloud_runner_py.stored_result import READ_TESTS, FieldRefused

from suite2_reference import spec
import test_result_wait as wait

RUN = 30001190
CODES = sorted({code for row in ROWS for code in row.codes})
REFUND, BOUNDED = 0x1, 0x40


def _row(code, sl_class=0, run=RUN, field2="", inputs=0, reading=None, unsafe=False):
    return row_of(reading, code, sl_class, run, field2, inputs, unsafe)


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def test_each_row_rests_on_ends_whose_words_say_what_it_pays():
    ends = spec("verdict-word.json")["ends"]
    assert len(ends) == 38 and len({row.name for row in ROWS}) == len(ROWS)
    for row in ROWS:
        words = [int(ends[i]["word"], 16) for i in row.ends if ends[i]["word"] is not None]
        assert all(0 <= i < len(ends) and i != 9 for i in row.ends), row.name
        if row.paid:
            assert all(not word & REFUND for word in words), row.name
        elif row.pays.startswith(REFUNDED) and row.name not in ("noRun", "runForm"):
            assert words and words[0] & REFUND, row.name
        elif row.pays.startswith("billed"):
            assert words and words[0] & BOUNDED and not words[0] & REFUND, row.name
    assert "under any other code the word is 0x1" in ends[0]["end"]
    assert "task code 37: no end" in ends[9]["end"]


def test_the_rows_paid_on_every_class_are_the_codes_of_ends_0():
    text = spec("verdict-word.json")["ends"][0]["end"]
    listed = re.search(r"\(codes ([^)]*)\)", text).group(1)
    codes = set()
    for part in listed.split(", "):
        low, _, high = part.partition(" to ")
        codes.update(range(int(low), int(high or low) + 1))
    paid = {code for code in range(256)
            if all((_row(code, sl_class) or ROWS_BY_NAME["ended"]).paid for sl_class in (0, 1))}
    assert paid == codes == {0, 1, 2, 3, 4, 5, 6, 7, 8, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 34, 35, 36,
                             38, 41, 42, 43, 60, 61}


def test_20_and_62_on_both_classes():
    assert (_row(20, 0).name, _row(20, 0).paid, _row(20, 0).sent_again) == ("signatureCustom", True, False)
    assert (_row(20, 1).name, _row(20, 1).paid, _row(20, 1).sent_again) == ("signatureDefault", False, True)
    assert (_row(62, 0).name, _row(62, 0).paid, _row(62, 0).sent_again) == ("silentCustom", True, False)
    assert (_row(62, 1).name, _row(62, 1).paid, _row(62, 1).sent_again) == ("silentDefault", False, False)
    assert _row(20, None).name == "signatureCustom" and _row(33, 1).name == "timeoutDefault"
    for row in (_row(62, 0), _row(62, 1)):
        assert "without the mark" in row.pays


def test_a_field_20_of_0_is_no_program_started_but_under_the_ends_before_a_program():
    assert BEFORE_PROGRAM_CODES == {6, 7, 32, 43, 47}
    for code in CODES:
        row = _row(code, run=0)
        if code in BEFORE_PROGRAM_CODES:
            assert row is _row(code), code
        else:
            assert (row.name, row.sent_again, row.sentence) == ("noRun", True, "No program was started: refunded."), code
        assert _row(code, run=0, unsafe=True) is _row(code, unsafe=True), code
    assert _row(0, run=FieldRefused(20, "absent")).name == "runForm"
    assert _row(0, run=FieldRefused(20, "leadingZero")).name == "runForm"


def test_a_62_over_a_text_of_a_late_start_is_refunded_on_both_classes_and_not_sent_again():
    texts = spec("result-fields.json")["v6"]["run"]["texts"]
    assert [texts[k]["text"] for k in ("noReady", "noMark", "late")] == list(RUN_TEXTS)
    for name in ("noReady", "noMark", "late"):
        assert _sha(texts[name]["text"]) == texts[name]["sha256"]
        for sl_class in (0, 1):
            row = _row(62, sl_class, field2=texts[name]["sha256"])
            assert (row.name, row.paid, row.sent_again) == ("lateStart", False, False)
            assert row.sentence == "The program did not begin in time: refunded."
    assert _row(62, 1, run=0, field2=texts["noMark"]["sha256"]).name == "noRun"


def test_a_39_and_a_47_are_read_by_the_text_of_their_limit():
    limits = spec("result-fields.json")["v6"]["limits"]["texts"]
    assert limits["answerLate"]["text"] == result_report.ANSWER_LATE
    assert limits["answerUnread"]["text"] == result_report.ANSWER_UNREAD
    assert limits["inputLate"]["form"] == result_report.INPUT_LATE
    assert limits["inputUnread"]["form"] == result_report.INPUT_UNREAD
    for vector in limits["inputLate"]["vectors"]:
        assert _sha(result_report.INPUT_LATE.replace("<p>", str(vector["position"]))) == vector["sha256"]
        assert _row(39, field2=vector["sha256"], inputs=vector["position"] + 1).name == "inputLate"
        assert _row(39, field2=vector["sha256"], inputs=vector["position"]).name == "relay"
    for vector in limits["inputUnread"]["vectors"]:
        assert _row(47, field2=vector["sha256"], inputs=vector["position"] + 1).name == "limitUnread"
    assert _row(39, field2=limits["answerLate"]["sha256"]).name == "answerLate"
    assert _row(47, field2=limits["answerUnread"]["sha256"]).name == "limitUnread"
    assert _row(39, field2=_sha("SESSION_RELAY_FAULT: another text")).name == "relay"
    assert _row(47, field2=_sha("CHAIN_UNAVAILABLE: another text")).name == "chain"
    for code in (39, 40, 44, 45, 46):
        assert _row(code).sent_again and not _row(code).paid, code
    for code in (47, 59, 63):
        assert not _row(code).sent_again and not _row(code).paid, code


def test_the_table_of_fixed_texts_is_the_files_entry_for_entry_and_holds_no_other():
    """result-fields.json v6t.field2.fixedTexts: each entry's code and its text or its form, in the file's
    order, each source's text the module's constant."""
    fixed = spec("result-fields.json")["v6t"]["field2"]["fixedTexts"]
    assert len(fixed) == 9
    assert [(entry.code, entry.text, entry.form) for entry in result_report.FIXED_TEXTS] == [
        (entry["code"], entry.get("text"), entry.get("form")) for entry in fixed]
    assert all(set(entry) <= {"code", "text", "form", "source"} for entry in fixed)
    ends = spec("key-set.json")["readers"]["trustedzone"]["ends"]
    assert (ends[4]["code"], ends[4]["text"]) == (47, result_report.READ_UNANSWERED)
    assert spec("challenge-blob.json")["trustedzone"]["texts"]["noResultKey"] == result_report.NO_RESULT_KEY_TEXT
    for entry in result_report.FIXED_TEXTS:
        text = entry.text if entry.text is not None else entry.form.replace("<p>", "0")
        assert result_report.is_fixed_text(text, entry.code), entry
        assert not any(result_report.is_fixed_text(text, code) for code in (0, 32, 39, 47, 62) if code != entry.code)
    assert not result_report.is_fixed_text("SESSION_RELAY_FAULT: another text", 39)
    assert not result_report.is_fixed_text(result_report.INPUT_LATE, 39)


def test_an_input_is_named_among_the_first_input_rows_the_members_read_and_no_further():
    """Each position of the vectors under a field 8 above it, of 1,024 and of 2^64 - 1; the form at position
    1,024 names no input under any field 8, nor does a text that is no form's."""
    v6 = spec("result-fields.json")["v6"]
    assert result_report.INPUT_ROW_BOUND == v6["membersChecks"]["rowBound"] == 1024
    limits = v6["limits"]["texts"]
    for name, code, found, none in (("inputLate", 39, "inputLate", "relay"),
                                    ("inputUnread", 47, "limitUnread", "chain")):
        for vector in limits[name]["vectors"]:
            for inputs in (vector["position"] + 1, 1024, 2 ** 64 - 1):
                assert _row(code, field2=vector["sha256"], inputs=inputs).name == found, (name, vector, inputs)
        beyond = _sha(limits[name]["form"].replace("<p>", "1024"))
        assert _row(code, field2=beyond, inputs=2 ** 64 - 1).name == none
        assert _row(code, field2=beyond, inputs=1025).name == none
        assert _row(code, field2=_sha(limits[name]["form"]), inputs=4096).name == none
    assert result_report.limit_text(_sha(result_report.INPUT_LATE.replace("<p>", "1023")),
                                    (result_report.ANSWER_LATE, result_report.INPUT_LATE), 1024) == "input"
    assert result_report.limit_text(_sha(result_report.INPUT_LATE.replace("<p>", "1024")),
                                    (result_report.ANSWER_LATE, result_report.INPUT_LATE), 2 ** 64 - 1) is None


@pytest.mark.parametrize("reading", READ_TESTS)
def test_a_stored_result_that_fails_a_test_is_refunded_and_on_an_unsafe_network_not_sent_again(reading):
    row = _row(None, reading=reading)
    assert row.name == {"notV3": "noTransaction", "noTransaction": "noTransaction", "fields": "runForm",
                        "noCode": "noCode"}.get(reading, "invalid")
    assert not row.paid and row.sent_again
    unsafe = _row(None, reading=reading, unsafe=True)
    if reading in ("signer", "form", "tag", "fields"):
        assert (unsafe.name, unsafe.sent_again) == ("waived", False)
    else:
        assert unsafe is row


def test_each_code_of_the_table_has_its_row_and_37_none():
    for code in CODES:
        assert _row(code) is not None and _row(code, 1) is not None, code
    assert _row(37) is None and _row(37, 1) is None
    assert "holds no row of the code" in told(None, 7, 37, "UNKNOWN_37")


def test_what_is_told_names_the_row_and_the_verdict_and_never_a_refund_in_full():
    for row in ROWS:
        text = told(row, 7, 40, "CAS_ATTESTATION_FAULT")
        assert row.sentence in text and row.lies_with in text and "settlement(7) reads it" in text
        assert "refunded in full" not in text
        assert ("sent again as a new request" in text) == row.sent_again
        if not row.paid and row.pays.startswith("refunded"):
            assert "less the whole hours the order's rows on the chain prove" in text


# ---- the runner ----

def _ended(monkeypatch, code, last_output_at=0, unsafe=False, **kwargs):
    w, endpoints, keys = wait._order(monkeypatch)
    stored, result_txt, cid = wait._posts(w, keys, code=code, **kwargs)
    endpoints.served[wait.API] = {cid: (200, result_txt)} if cid else {}
    w.pox.orders[0]["last_output_at"] = last_output_at
    if unsafe:
        monkeypatch.setattr(w.runner, "is_unsafe", lambda: True)
    return w


def test_a_node_fault_of_an_order_whose_session_holds_no_row_is_kept_to_send_the_task_again(monkeypatch):
    w = _ended(monkeypatch, 40)
    assert w.runner.process_task() is None
    assert w.runner._fault.startswith("Order 0, task code 40 (CAS_ATTESTATION_FAULT): ")


def test_a_node_fault_of_an_order_whose_session_holds_a_row_stands_with_its_saves(monkeypatch, caplog):
    w = _ended(monkeypatch, 40, last_output_at=1)
    caplog.set_level(logging.WARNING, logger="ethernity_cloud_runner_py.runner")
    result = w.runner.process_task()
    assert result["report"]["row"] == "cas" and w.runner._fault is None
    assert SAVES_STAND in caplog.text


def test_a_result_another_wallet_signed_on_an_unsafe_network_is_not_sent_again(monkeypatch):
    w = _ended(monkeypatch, 0, unsafe=True, key="0x" + "77" * 32)
    result = w.runner.process_task()
    assert result["result_reading"] == "signer" and result["report"]["row"] == "waived"
    assert w.runner._fault is None
    w = _ended(monkeypatch, 0, key="0x" + "77" * 32)
    assert w.runner.process_task() is None and "is not the enclave's result" in w.runner._fault


def test_a_paid_code_stands_and_its_run_is_told_by_its_block(monkeypatch, caplog):
    w = _ended(monkeypatch, 4, text="BASE_EXCEPTION: boom", run_block=str(5))
    result = w.runner.process_task()
    order = w.pox.orders[0]
    assert result["report"]["row"] == "program" and w.runner._fault is None
    assert result["run_block"] == 5 and result["run_started_at"] == w.chain.blocks[5]["timestamp"]
    assert result["start_recorded_at"] == order["started_at"]
    w = _ended(monkeypatch, 4, run_block="0")
    caplog.set_level(logging.WARNING, logger="ethernity_cloud_runner_py.runner")
    assert w.runner.process_task() is None and STARTED_NO_PROGRAM in caplog.text
    assert w.runner._fault.startswith("Order 0, task code 4 (BASE_EXCEPTION): No program was started: refunded.")


def test_a_run_whose_block_is_past_the_allowance_is_told_and_its_result_stands(monkeypatch, caplog):
    """The order starts some 15 s on, a block every 5 s: block 150 lies some 725 s and 145 blocks after the
    start, past the network's allowance of 600 s and 10 blocks where no parameter set names one."""
    w = _ended(monkeypatch, 0, run_block="150", after=1200)
    caplog.set_level(logging.WARNING, logger="ethernity_cloud_runner_py.runner")
    assert w.runner.network_config.RUN_ALLOWANCE == (600, 10)
    result = w.runner.process_task()
    assert result["success"] and result["run_block"] == 150 and w.runner._fault is None
    assert result["run_started_at"] - result["start_recorded_at"] > 600
    assert STARTED_LATE.format(s=result["run_started_at"] - result["start_recorded_at"]) in caplog.text
