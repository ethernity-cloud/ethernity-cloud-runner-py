"""result_seal against pox-smart-contract-litvm spec/ at SPEC_COMMIT
(result-seal.json, with the result key of challenge-blob.json): the runner
opens each sealed result of the vectors to its text, builds the seal's info,
and reads each case of vectors.cases as the case states it, read where the
stored result names the case's CID and under the task code the case names.
Field 2 is held to the result's digest under the result digest key of the
vectors' client challenge with the order's head and the vectors' task wallet
(proof-tags.json resultDigestKey), or, under the result's task code, to the
SHA-256 of a text of result-fields.json v6t.field2.fixedTexts. The altered
results of the cases are made here as the file's rules state them, each held
to the SHA-256 the file gives it. The bound of a result.txt is the one of the
plaintext the trustedzone takes (handover.json objects.backMaxBytes)."""
import hashlib

import pytest

from ethernity_cloud_runner_py import task_digest
from ethernity_cloud_runner_py.ipfs import unixfs_cid
from ethernity_cloud_runner_py.result_report import INPUT_LATE
from ethernity_cloud_runner_py.result_seal import (BACK_MAX_BYTES, HEADER_BYTES, RESULT_TXT_MAX_BYTES, ResultRefused,
                                                   open_result, result_info)
from ethernity_cloud_runner_py.suite2_kem import KEM, XWING_ENC_BYTES

from suite2_reference import hexbytes, seal_result, spec


def fixture():
    return spec("result-seal.json")


def _seed():
    return hexbytes(spec("challenge-blob.json")["vectors"]["resultKey"]["seed"])


def private_key():
    return KEM.result_key_pair(_seed())[0]


def opened(result_txt, order_id, field2, cid=None, code=None):
    """The text open_result gives of `result_txt` for `order_id`, the reader's key and task wallet those of the
    vectors' challenge and task wallet."""
    v = fixture()["vectors"]
    data = result_txt.encode("ascii")
    return open_result(data, unixfs_cid(data) if cid is None else cid, order_id, private_key(), v["chainId"],
                       v["pox"], field2, task_digest.result_digest_key(v["challenge"]), v["taskWallet"], code)


def test_every_why_the_reader_gives_over_the_files_cases_is_a_name_of_reader_tests():
    names = {test["why"] for test in fixture()["reader"]["tests"]}
    v = fixture()["vectors"]
    whys = set()
    for case in v["cases"]:
        try:
            opened(case_text(case, v), case.get("orderId", v["orderId"]), case.get("field2", v["hello"]["field2"]),
                   case["cid"], case.get("code"))
        except ResultRefused as refused:
            whys.add(refused.why)
    assert whys and whys <= names, whys - names


def test_the_bound_of_a_result_txt_is_twice_the_envelope_of_the_largest_plaintext():
    assert BACK_MAX_BYTES == spec("handover.json")["objects"]["backMaxBytes"]
    assert RESULT_TXT_MAX_BYTES == 2 * (26 + 1120 + BACK_MAX_BYTES + 16) == 16_779_540


def test_the_hello_the_empty_and_the_fixed_text_results_open_to_their_text_and_not_utf8_fails_utf8():
    v = fixture()["vectors"]
    for name in ("hello", "empty"):
        vector = v[name]
        assert opened(vector["resultTxt"], v["orderId"], vector["field2"]) == vector["result"]
    fixed = v["fixedText"]
    assert opened(fixed["resultTxt"], v["orderId"], fixed["field2"], code=fixed["code"]) == fixed["result"]
    with pytest.raises(ResultRefused) as refused:
        opened(v["notUtf8"]["resultTxt"], v["orderId"], v["notUtf8"]["field2"])
    assert refused.value.why == "utf8"


def test_the_readers_key_is_the_result_digest_key_of_the_vectors_challenge():
    """result-seal.json's challenge is proof-tags.json's, whose result digest key the vectors state."""
    v = fixture()["vectors"]
    proof_tags_vectors = spec("proof-tags.json")["vectors"]
    assert v["challenge"] == proof_tags_vectors["proofKey"]["challenge"]
    assert task_digest.result_digest_key(v["challenge"]) == hexbytes(proof_tags_vectors["resultDigestKey"]["key"])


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
    if name in ("fixed-text-under-its-code", "fixed-text-under-another-code"):
        return v["fixedText"]["resultTxt"]
    return hello_txt


def test_each_case_reads_as_the_file_states():
    """Each case read with its code where it names one: fixed-text-under-its-code opens, and
    fixed-text-under-another-code and other-field-2 fail checksum."""
    v = fixture()["vectors"]
    hello = v["hello"]
    assert len(v["cases"]) == 11
    for case in v["cases"]:
        text = case_text(case, v)
        assert "0x" + hashlib.sha256(text.encode("ascii")).hexdigest() == case["resultTxtSha256"], case["name"]
        order_id = case.get("orderId", v["orderId"])
        field2 = case.get("field2", hello["field2"])
        expected = case["expected"]
        if expected["why"] is None:
            assert opened(text, order_id, field2, case["cid"], case.get("code")) == expected["result"], case["name"]
        else:
            with pytest.raises(ResultRefused) as refused:
                opened(text, order_id, field2, case["cid"], case.get("code"))
            assert refused.value.why == expected["why"], case["name"]
    by_name = {case["name"]: case["expected"] for case in v["cases"]}
    assert by_name["fixed-text-under-its-code"]["why"] is None
    assert by_name["fixed-text-under-another-code"]["why"] == by_name["other-field-2"]["why"] == "checksum"


def _sealed(text: str, order_id: int, chain_id: int, pox: str) -> bytes:
    """result.txt of `text` sealed by a trustedzone for the order, to the result key of challenge-blob.json."""
    return seal_result(text.encode("utf-8"), KEM.result_key_pair(_seed())[1], order_id, chain_id, pox).encode("ascii")


def _opened_for(result_txt: bytes, field2: str, code, key: bytes, chain_id: int, pox: str, order_id: int,
                task_wallet: str) -> str:
    return open_result(result_txt, unixfs_cid(result_txt), order_id, private_key(), chain_id, pox, field2, key,
                       task_wallet, code)


def test_a_fixed_text_a_program_gives_opens_under_its_digest_under_any_code_and_under_its_sha256_under_its_own():
    """proof-tags.json vectors.digests[6], fixed-text-as-a-result: the text of a 62 as a program's result."""
    vectors = spec("proof-tags.json")["vectors"]
    vector = vectors["digests"][6]
    assert vector["name"] == "fixed-text-as-a-result"
    key = hexbytes(vectors[vector["key"]]["key"])
    head = (vector["chainId"], vector["pox"], vector["orderId"], vector["taskWallet"])
    result_txt = _sealed(vector["plaintext"], vector["orderId"], vector["chainId"], vector["pox"])
    sha256 = hashlib.sha256(vector["plaintext"].encode("utf-8")).hexdigest()
    for code in (62, 0):
        assert _opened_for(result_txt, vector["digest"], code, key, *head) == vector["plaintext"], code
    assert _opened_for(result_txt, sha256, 62, key, *head) == vector["plaintext"]
    for code in (0, None):
        with pytest.raises(ResultRefused) as refused:
            _opened_for(result_txt, sha256, code, key, *head)
        assert refused.value.why == "checksum", code


def test_the_form_of_a_late_input_opens_under_39_at_a_plain_position_below_1024_alone():
    v = fixture()["vectors"]
    key = task_digest.result_digest_key(v["challenge"])
    head = (v["chainId"], v["pox"], v["orderId"], v["taskWallet"])
    for position, code, opens in (("7", 39, True), ("1023", 39, True), ("1024", 39, False), ("07", 39, False),
                                  ("7", 47, False), ("7", None, False)):
        text = INPUT_LATE.replace("<p>", position)
        result_txt = _sealed(text, v["orderId"], v["chainId"], v["pox"])
        sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if opens:
            assert _opened_for(result_txt, sha256, code, key, *head) == text, position
        else:
            with pytest.raises(ResultRefused) as refused:
                _opened_for(result_txt, sha256, code, key, *head)
            assert refused.value.why == "checksum", (position, code)


def test_a_field_2_in_upper_case_or_with_0x_fails_checksum():
    v = fixture()["vectors"]
    hello = v["hello"]
    for field2 in (hello["field2"].upper(), "0x" + hello["field2"], hello["field2"][:-1]):
        with pytest.raises(ResultRefused) as refused:
            opened(hello["resultTxt"], v["orderId"], field2)
        assert refused.value.why == "checksum", field2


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
