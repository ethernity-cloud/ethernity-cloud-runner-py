"""result_seal against pox-smart-contract-litvm spec/ at SPEC_COMMIT
(result-seal.json, with the result key of challenge-blob.json): the runner
opens each sealed result of the vectors to its text, builds the seal's info,
and refuses each case of vectors.cases with the reader's test the case names.
The altered results of the cases are made here as the file's rules state them,
each held to the SHA-256 the file gives it."""
import hashlib

import pytest

from ethernity_cloud_runner_py.result_seal import (HEADER_BYTES, READER_TESTS, ResultRefused, open_result,
                                                   result_info, result_text)
from ethernity_cloud_runner_py.suite2_kem import KEM, XWING_ENC_BYTES

from suite2_reference import hexbytes, spec


def fixture():
    return spec("result-seal.json")


def private_key():
    return KEM.result_key_pair(hexbytes(spec("challenge-blob.json")["vectors"]["resultKey"]["seed"]))[0]


def opened(result_txt, order_id, field2):
    v = fixture()["vectors"]
    return open_result(result_txt, order_id, private_key(), v["chainId"], v["pox"], field2)


def test_the_readers_tests_are_the_files_in_their_order():
    assert READER_TESTS == tuple(test["why"] for test in fixture()["reader"]["tests"])


def test_the_hello_and_the_empty_results_open_to_their_text():
    v = fixture()["vectors"]
    for name in ("hello", "empty"):
        vector = v[name]
        plaintext = opened(vector["resultTxt"], v["orderId"], vector["field2"])
        assert result_text(plaintext) == vector["result"]


def test_the_info_is_the_vectors_info():
    v = fixture()["vectors"]
    header = bytes.fromhex(v["hello"]["resultTxt"])[:HEADER_BYTES]
    info = result_info(v["chainId"], v["pox"], header)
    assert info == hexbytes(v["hello"]["info"]) and len(info) == 92


def case_text(case, hello_txt):
    """The result.txt of a case of vectors.cases, as its rule states it."""
    name = case["name"]
    if name == "header-order-8":
        altered = bytearray.fromhex(hello_txt)
        altered[12:20] = (8).to_bytes(8, "big")
        return altered.hex()
    if name == "ct-bit":
        altered = bytearray.fromhex(hello_txt)
        altered[HEADER_BYTES + XWING_ENC_BYTES + 3] ^= 0x01
        return altered.hex()
    if name == "upper-case":
        return hello_txt.upper()
    if name == "empty":
        return fixture()["vectors"]["empty"]["resultTxt"]
    return hello_txt


def test_each_case_reads_as_the_file_states():
    v = fixture()["vectors"]
    hello = v["hello"]
    assert len(v["cases"]) == 7
    for case in v["cases"]:
        text = case_text(case, hello["resultTxt"])
        assert "0x" + hashlib.sha256(text.encode("ascii")).hexdigest() == case["resultTxtSha256"], case["name"]
        order_id = case.get("orderId", v["orderId"])
        field2 = case.get("field2", hello["field2"])
        expected = case["expected"]
        if expected["why"] is None:
            assert result_text(opened(text, order_id, field2)) == expected["result"], case["name"]
        else:
            with pytest.raises(ResultRefused) as refused:
                opened(text, order_id, field2)
            assert refused.value.why == expected["why"], case["name"]


@pytest.mark.parametrize("change,why", [
    (lambda b: b"ECR3" + b[4:], "form"),
    (lambda b: b[:4] + b"\x02" + b[5:], "form"),
    (lambda b: b[:5] + b"\x00\x51" + b[7:], "form"),
    (lambda b: b[:11] + b"\x01" + b[12:], "form"),
    (lambda b: b[:20] + (1119).to_bytes(2, "big") + b[22:], "lengths"),
    (lambda b: b[:-1], "lengths"),
    (lambda b: b + b"\x00", "lengths"),
    (lambda b: b[:22] + (15).to_bytes(4, "big") + b[26:26 + 1120 + 15], "lengths"),
    (lambda b: b[:10], "form"),
])
def test_an_envelope_of_another_form_or_length_is_refused_before_any_key_is_used(change, why):
    v = fixture()["vectors"]
    altered = change(bytes.fromhex(v["hello"]["resultTxt"])).hex()
    with pytest.raises(ResultRefused) as refused:
        opened(altered, v["orderId"], v["hello"]["field2"])
    assert refused.value.why == why


def test_a_result_text_that_is_not_utf8_is_refused():
    assert result_text("Hello, World!".encode("utf-8")) == "Hello, World!"
    with pytest.raises(ResultRefused) as refused:
        result_text(b"\xff\xfe")
    assert refused.value.why == "utf8"
