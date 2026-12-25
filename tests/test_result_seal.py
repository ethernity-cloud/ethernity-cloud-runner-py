"""result_seal against pox-smart-contract-litvm spec/ at SPEC_COMMIT
(result-seal.json, with the result key of challenge-blob.json): the runner
opens each sealed result of the vectors to its text, builds the seal's info,
and refuses each case of vectors.cases with the reader's test the case names,
read where the stored result names the case's CID. The altered results of
the cases are made here as the file's rules state them, each held to the
SHA-256 the file gives it. The bound of a result.txt is the one of the
plaintext the trustedzone takes (handover.json objects.backMaxBytes)."""
import hashlib

import pytest

from ethernity_cloud_runner_py.ipfs import unixfs_cid
from ethernity_cloud_runner_py.result_seal import (BACK_MAX_BYTES, HEADER_BYTES, RESULT_TXT_MAX_BYTES, ResultRefused,
                                                   open_result, result_info)
from ethernity_cloud_runner_py.suite2_kem import KEM, XWING_ENC_BYTES

from suite2_reference import hexbytes, spec


def fixture():
    return spec("result-seal.json")


def private_key():
    return KEM.result_key_pair(hexbytes(spec("challenge-blob.json")["vectors"]["resultKey"]["seed"]))[0]


def opened(result_txt, order_id, field2, cid=None):
    v = fixture()["vectors"]
    data = result_txt.encode("ascii")
    return open_result(data, unixfs_cid(data) if cid is None else cid, order_id, private_key(), v["chainId"],
                       v["pox"], field2)


def test_every_why_the_reader_gives_over_the_files_cases_is_a_name_of_reader_tests():
    names = {test["why"] for test in fixture()["reader"]["tests"]}
    v = fixture()["vectors"]
    whys = set()
    for case in v["cases"]:
        try:
            opened(case_text(case, v), case.get("orderId", v["orderId"]), case.get("field2", v["hello"]["field2"]),
                   case["cid"])
        except ResultRefused as refused:
            whys.add(refused.why)
    assert whys and whys <= names, whys - names


def test_the_bound_of_a_result_txt_is_twice_the_envelope_of_the_largest_plaintext():
    assert BACK_MAX_BYTES == spec("handover.json")["objects"]["backMaxBytes"]
    assert RESULT_TXT_MAX_BYTES == 2 * (26 + 1120 + BACK_MAX_BYTES + 16) == 16_779_540


def test_the_hello_and_the_empty_results_open_to_their_text():
    v = fixture()["vectors"]
    for name in ("hello", "empty"):
        vector = v[name]
        assert opened(vector["resultTxt"], v["orderId"], vector["field2"]) == vector["result"]


def test_the_info_is_the_vectors_info():
    v = fixture()["vectors"]
    header = bytes.fromhex(v["hello"]["resultTxt"])[:HEADER_BYTES]
    info = result_info(v["chainId"], v["pox"], header)
    assert info == hexbytes(v["hello"]["info"]) and len(info) == 92


def case_text(case, v):
    """The result.txt of a case of vectors.cases, as its rule states it."""
    name = case["name"]
    hello_txt = v["hello"]["resultTxt"]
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
        return v["empty"]["resultTxt"]
    if name == "not-utf8":
        return v["notUtf8"]["resultTxt"]
    return hello_txt


def test_each_case_reads_as_the_file_states():
    v = fixture()["vectors"]
    hello = v["hello"]
    assert len(v["cases"]) == 9
    for case in v["cases"]:
        text = case_text(case, v)
        assert "0x" + hashlib.sha256(text.encode("ascii")).hexdigest() == case["resultTxtSha256"], case["name"]
        order_id = case.get("orderId", v["orderId"])
        field2 = case.get("field2", hello["field2"])
        expected = case["expected"]
        if expected["why"] is None:
            assert opened(text, order_id, field2, case["cid"]) == expected["result"], case["name"]
        else:
            with pytest.raises(ResultRefused) as refused:
                opened(text, order_id, field2, case["cid"])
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


def test_an_odd_count_of_hex_digits_is_refused_as_hex():
    v = fixture()["vectors"]
    with pytest.raises(ResultRefused) as refused:
        opened(v["hello"]["resultTxt"] + "0", v["orderId"], v["hello"]["field2"])
    assert refused.value.why == "hex"
