"""proof_tags against pox-smart-contract-litvm spec/ at SPEC_COMMIT: the HKDF
and the proof key of proof-tags.json's vectors, the labels, and each tag
message the files of the tagged forms give: the start's of 94 bytes, the
output rows' of 190 and the input rows' of 176 (session-rows.json
suite2Session, suite2Inputs) and the result's of 160 (result-fields.json
v6t.vectors), each tag in its row or its result under the vectors' proof
key."""
import pytest

from ethernity_cloud_runner_py import proof_tags
from ethernity_cloud_runner_py.proof_tags import OrderOf
from ethernity_cloud_runner_py.stored_result import pointer_of

from suite2_reference import hexbytes, spec


def test_the_hkdf_gives_rfc_5869s_first_case():
    v = spec("proof-tags.json")["vectors"]["rfc5869"]
    prk, okm = proof_tags.hkdf_sha256(hexbytes(v["ikm"]), hexbytes(v["salt"]), hexbytes(v["info"]), v["length"])
    assert prk == hexbytes(v["prk"]) and okm == hexbytes(v["okm"])


def test_the_proof_key_is_the_vectors_of_the_challenges_bytes():
    v = spec("proof-tags.json")["vectors"]["proofKey"]
    assert v["challenge"].encode("ascii") == hexbytes(v["challengeBytesHex"])
    assert proof_tags.label_bytes(proof_tags.PROOF_KEY_LABEL) == hexbytes(v["info"])
    prk, _ = proof_tags.hkdf_sha256(v["challenge"].encode("ascii"), hexbytes(v["salt"]), hexbytes(v["info"]), 32)
    assert prk == hexbytes(v["prk"])
    assert proof_tags.proof_key(v["challenge"]) == hexbytes(v["proofKey"])


def test_each_label_the_module_uses_is_the_files_bytes():
    listed = {entry["label"]: hexbytes(entry["bytesHex"]) for entry in spec("proof-tags.json")["labels"]["list"]}
    for label in (proof_tags.PROOF_KEY_LABEL, proof_tags.START_LABEL, proof_tags.OUTPUT_LABEL,
                  proof_tags.RESULT_LABEL, proof_tags.INPUT_LABEL):
        assert proof_tags.label_bytes(label) == listed[label]


def _session_order():
    rows = spec("session-rows.json")
    return OrderOf(rows["chainId"], rows["pox"], rows["orderId"], rows["session"]["taskWallet"]), rows


def test_the_starts_message_is_94_bytes_and_its_tag_the_files():
    order, rows = _session_order()
    start = rows["suite2Session"]["start"]
    key = hexbytes(rows["suite2Session"]["proofKey"])
    assert proof_tags.proof_key(rows["suite2Session"]["challenge"]) == key
    message = proof_tags.start_tag_message(order)
    assert len(message) == 94 and message == hexbytes(start["tagMessage"])
    assert proof_tags.tag(key, message) == hexbytes(start["tag"])
    assert hexbytes(start["attestation"])[start["derBytes"]:] == hexbytes(start["tag"])


def test_each_output_rows_message_is_190_bytes_over_its_position_and_block_and_its_tag_the_rows():
    order, rows = _session_order()
    key = hexbytes(rows["suite2Session"]["proofKey"])
    outputs = rows["suite2Session"]["outputs"]
    assert len(outputs) == 2
    for output in outputs:
        row = hexbytes(output["row"])
        assert len(row) == 119 and int.from_bytes(row[79:87], "big") == output["block"]
        message = proof_tags.output_tag_message(order, output["position"], row)
        assert len(message) == 190 and message == hexbytes(output["tagMessage"])
        assert message[95:103] == output["position"].to_bytes(8, "big") and message[103:] == row[:87]
        assert proof_tags.tag(key, message) == hexbytes(output["tag"]) == row[87:]
        assert proof_tags.tag_verifies(key, message, row[87:])
        assert not proof_tags.tag_verifies(key, proof_tags.output_tag_message(order, output["position"] + 1, row),
                                           row[87:])


def test_each_input_rows_message_is_176_bytes_and_its_tag_the_rows():
    order, rows = _session_order()
    key = hexbytes(rows["suite2Session"]["proofKey"])
    tagged = [case for case in rows["suite2Inputs"]["accepted"] if "tagMessage" in case]
    assert tagged
    for case in tagged:
        row = hexbytes(case["row"])
        message = proof_tags.input_tag_message(order, row)
        assert len(message) == 176 and message == hexbytes(case["tagMessage"])
        assert proof_tags.tag_verifies(key, message, row[82:114])


def test_each_v6t_vectors_message_is_160_bytes_over_the_pointer_of_its_object():
    f = spec("result-fields.json")
    v6t = f["v6t"]
    key = proof_tags.proof_key(v6t["proofKeyChallenge"])
    order = OrderOf(f["transaction"]["chainId"], v6t["pox"], f["transaction"]["orderId"], v6t["taskWallet"])
    assert len(v6t["vectors"]) == 19
    for vector in v6t["vectors"]:
        message = proof_tags.result_tag_message(order, vector["body"].encode("utf-8"), pointer_of(vector["object"]))
        assert len(message) == 160 and message == hexbytes(vector["tagMessage"]), vector["name"]
        assert vector["result"].startswith(vector["body"] + ":")
        if vector["suite"] == 2:
            why = proof_tags.v6t_check(vector["result"], key, order, pointer_of(vector["object"]))
            assert why == (None if vector["expected"]["tag"] else vector["expected"]["why"]), vector["name"]


@pytest.mark.parametrize("pointer", [proof_tags.NO_POINTER, b"\x02" + b"\x11" * 32])
def test_the_result_messages_pointer_stands_at_127_and_128(pointer):
    order = OrderOf(8995, "0x" + "ab" * 20, 7, "0x" + "cd" * 20)
    message = proof_tags.result_tag_message(order, b"v6t:0", pointer)
    assert message[:15] == b"ecld-s2-result\x00" and message[15:47] == (8995).to_bytes(32, "big")
    assert message[47:67] == b"\xab" * 20 and message[67:75] == (7).to_bytes(8, "big")
    assert message[75:95] == b"\xcd" * 20 and message[127:] == pointer
