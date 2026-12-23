"""The envelope of a task's result against pox-smart-contract-litvm spec/ at
SPEC_COMMIT (handover.json objects.plaintexts.result, objects.resultVectors):
which text is an envelope, which envelope is bound to its order, as both
trustedzones read them; each case's end under code 0 is the file's. The three
cases the file gives by their length and SHA-256 alone are made here from the
envelope the file names."""
import hashlib

import pytest

from ethernity_cloud_runner_py.state_cache import (ENVELOPE_MAX_DEPTH, envelope_bound, envelope_members,
                                                   parse_result_envelope)

from suite2_reference import spec

ORDER, CHALLENGE = 4101, "c" * 20
# The cases that are no envelope by the rule: no object, nested deeper than 512, ecld no number of value 1, a
# byte order mark, NaN.
NO_ENVELOPE = {"plain text", "5", "deep 900", "deep 3000", "ecld true", "NaN data", "BOM", "ecld twice", "array",
               "esr, deep 3000"}
ESR = '"esr":{"wallet":"0x' + "ab" * 20 + '","entries":[],"commits":[{"a":1}]}'


def _made(name):
    """The text of a case the file gives by its length and SHA-256 alone."""
    head = '{"ecld":1,"order_id":4101,"challenge":"cccccccccccccccccccc","ok":true,"data":'
    deep = "[" * 3000 + "]" * 3000
    return {"deep 3000": head + deep + "}", "esr, deep 3000": head + deep + "," + ESR + "}",
            "esr, 5000 digits": head + "9" * 5000 + "," + ESR + "}"}[name]


def _cases():
    cases = spec("handover.json")["objects"]["resultVectors"]["cases"]
    assert len(cases) == 18
    out = []
    for case in cases:
        text = case["text"] if "text" in case else _made(case["name"])
        data = text.encode("utf-8")
        assert hashlib.sha256(data).hexdigest() == case["sha256"], case["name"]
        assert "bytes" not in case or len(data) == case["bytes"], case["name"]
        out.append((case, text))
    return out


def test_each_case_is_an_envelope_by_the_rule_and_ends_as_the_file_states():
    for case, text in _cases():
        members = envelope_members(text)
        assert (members is None) == (case["name"] in NO_ENVELOPE), case["name"]
        ends = 20 if members is not None and not envelope_bound(members, ORDER, CHALLENGE) else 0
        assert ends == case["ends"] and case["code"] == 0, case["name"]


def test_a_bound_envelope_is_read_and_every_other_text_passes_through_as_it_stands():
    for case, text in _cases():
        parsed = parse_result_envelope(text, ORDER, CHALLENGE)
        bound = case["name"] not in NO_ENVELOPE and case["ends"] == 0
        assert parsed["is_envelope"] == bound, case["name"]
        if not bound:
            assert parsed["legacy"] == parsed["raw"] == text and parsed["data"] == text
    text = _made("esr, 5000 digits")
    parsed = parse_result_envelope(text, ORDER, CHALLENGE)
    assert parsed["is_envelope"] and parsed["esr"]["wallet"] == "0x" + "ab" * 20
    # A whole number of 5,000 digits Python does not write as text: the text view is the envelope's.
    assert parsed["data"] == parsed["legacy"] == text
    typed = parse_result_envelope(text.replace('"ok":true', '"type":"json"'), ORDER, CHALLENGE)
    assert typed["data"] == 10 ** 5000 - 1 and typed["legacy"] == text.replace('"ok":true', '"type":"json"')


def test_the_depth_bound_holds_at_512_and_a_string_of_brackets_counts_nothing():
    head = '{"ecld":1,"order_id":4101,"challenge":"cccccccccccccccccccc","data":'
    at_bound = head + "[" * (ENVELOPE_MAX_DEPTH - 1) + "]" * (ENVELOPE_MAX_DEPTH - 1) + "}"
    assert envelope_members(at_bound) is not None
    assert envelope_members(head + "[" * ENVELOPE_MAX_DEPTH + "]" * ENVELOPE_MAX_DEPTH + "}") is None
    assert envelope_members(head + '"' + "[" * 600 + '\\"[[" }') is not None


@pytest.mark.parametrize("member, bound", [
    ('"order_id":4101,"challenge":"cccccccccccccccccccc"', True),
    ('"order_id":4.101e3,"challenge":"cccccccccccccccccccc"', True),
    ('"order_id":4101,"challenge":"cccccccccccccccccccd"', False),
    ('"order_id":4100,"challenge":"cccccccccccccccccccc"', False),
    ('"challenge":"cccccccccccccccccccc"', False),
    ('"order_id":4101', False),
    ('"order_id":4101,"challenge":1', False),
])
def test_an_envelope_is_bound_by_its_order_ids_value_and_its_challenges_string(member, bound):
    members = envelope_members('{"ecld":1e0,' + member + "}")
    assert members is not None and envelope_bound(members, ORDER, CHALLENGE) == bound
