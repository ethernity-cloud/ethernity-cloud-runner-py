"""task_digest against pox-smart-contract-litvm spec/proof-tags.json at
SPEC_COMMIT: the seven labels of the digests and of their keys (labels.list
16 to 22), the two digest keys of the vectors' client challenge, each whole
(its info, its PRK and its key), and each of vectors.digests whole: the
message the module makes and its digest under the key the vector names."""
import pytest

from ethernity_cloud_runner_py import proof_tags, task_digest
from ethernity_cloud_runner_py.proof_tags import OrderOf

from suite2_reference import hexbytes, spec

# The labels of labels.list 16 to 22, in the file's order.
LABELS = (task_digest.OUTPUT_DIGEST_LABEL, task_digest.INPUT_DIGEST_LABEL, task_digest.REQUEST_DIGEST_KEY_LABEL,
          task_digest.RESULT_DIGEST_KEY_LABEL, task_digest.REQUEST_PAYLOAD_LABEL, task_digest.REQUEST_INPUT_LABEL,
          task_digest.RESULT_DIGEST_LABEL)
KEYS = {"requestDigestKey": (task_digest.request_digest_key, task_digest.REQUEST_DIGEST_KEY_LABEL),
        "resultDigestKey": (task_digest.result_digest_key, task_digest.RESULT_DIGEST_KEY_LABEL)}


def _vectors():
    return spec("proof-tags.json")["vectors"]


def test_the_seven_labels_are_the_files_with_their_bytes():
    listed = spec("proof-tags.json")["labels"]["list"]
    assert tuple(entry["label"] for entry in listed[16:23]) == LABELS
    for entry in listed[16:23]:
        assert proof_tags.label_bytes(entry["label"]) == hexbytes(entry["bytesHex"]), entry["label"]


@pytest.mark.parametrize("name", sorted(KEYS))
def test_each_digest_key_is_its_vector_whole(name):
    vectors = _vectors()
    challenge = vectors["proofKey"]["challenge"]
    vector = vectors[name]
    made, label = KEYS[name]
    assert proof_tags.label_bytes(label) == hexbytes(vector["info"])
    assert hexbytes(vector["salt"]) == bytes(32)
    prk, key = proof_tags.hkdf_sha256(challenge.encode("ascii"), hexbytes(vector["salt"]), hexbytes(vector["info"]),
                                      32)
    assert prk == hexbytes(vector["prk"]) == hexbytes(vectors["proofKey"]["prk"])
    assert key == hexbytes(vector["key"])
    assert made(challenge) == hexbytes(vector["key"])


def test_neither_digest_key_is_the_other_or_the_proof_key():
    vectors = _vectors()
    challenge = vectors["proofKey"]["challenge"]
    request_key, result_key = task_digest.request_digest_key(challenge), task_digest.result_digest_key(challenge)
    assert len({request_key, result_key, proof_tags.proof_key(challenge)}) == 3
    assert proof_tags.proof_key(challenge) == hexbytes(vectors["proofKey"]["proofKey"])
    assert hexbytes(vectors["requestDigestKey"]["key"]) != hexbytes(vectors["resultDigestKey"]["key"])
    assert hexbytes(vectors["proofKey"]["proofKey"]) not in (request_key, result_key)


def _message(vector):
    """The message the module makes of a vector of vectors.digests."""
    plaintext = vector["plaintext"].encode("utf-8")
    if vector["label"] == task_digest.RESULT_DIGEST_LABEL:
        order = OrderOf(vector["chainId"], vector["pox"], vector["orderId"], vector["taskWallet"])
        return task_digest.result_digest_message(order, plaintext)
    role = {task_digest.REQUEST_PAYLOAD_LABEL: "payload", task_digest.REQUEST_INPUT_LABEL: "input"}[vector["label"]]
    return task_digest.request_digest_message(role, plaintext)


def _digest(vector, key):
    """The digest the module makes of a vector of vectors.digests under `key`."""
    plaintext = vector["plaintext"].encode("utf-8")
    if vector["label"] == task_digest.RESULT_DIGEST_LABEL:
        order = OrderOf(vector["chainId"], vector["pox"], vector["orderId"], vector["taskWallet"])
        return task_digest.result_digest(key, order, plaintext)
    role = {task_digest.REQUEST_PAYLOAD_LABEL: "payload", task_digest.REQUEST_INPUT_LABEL: "input"}[vector["label"]]
    return task_digest.request_digest(key, role, plaintext)


def test_each_vector_of_digests_its_message_and_its_digest_under_the_key_it_names():
    vectors = _vectors()
    digests = vectors["digests"]
    assert [vector["name"] for vector in digests] == ["payload", "input", "empty-input", "result-order-7",
                                                       "result-order-8", "empty-result", "fixed-text-as-a-result"]
    for vector in digests:
        assert vector["key"] in KEYS, vector["name"]
        key = hexbytes(vectors[vector["key"]]["key"])
        message = _message(vector)
        assert message == hexbytes(vector["message"]), vector["name"]
        assert message.startswith(proof_tags.label_bytes(vector["label"])), vector["name"]
        assert message.endswith(vector["plaintext"].encode("utf-8")), vector["name"]
        assert _digest(vector, key) == hexbytes(vector["digest"]), vector["name"]
        assert proof_tags.tag(key, message) == hexbytes(vector["digest"]), vector["name"]


def test_the_empty_plaintext_is_the_label_and_its_zero_byte_alone_and_a_result_the_head_alone():
    by_name = {vector["name"]: vector for vector in _vectors()["digests"]}
    assert task_digest.request_digest_message("input", b"") == proof_tags.label_bytes(task_digest.REQUEST_INPUT_LABEL)
    empty = by_name["empty-result"]
    order = OrderOf(empty["chainId"], empty["pox"], empty["orderId"], empty["taskWallet"])
    assert task_digest.result_digest_message(order, b"") == proof_tags.order_head(task_digest.RESULT_DIGEST_LABEL,
                                                                                  order)
    assert len(task_digest.result_digest_message(order, b"")) == 102


def test_a_request_digest_of_another_role_is_refused():
    with pytest.raises(ValueError):
        task_digest.request_digest(bytes(32), "result", b"text")
    with pytest.raises(ValueError):
        task_digest.request_digest_message("output", b"text")


def test_a_rows_digest_is_over_the_head_its_label_its_position_or_seq_and_the_plaintext():
    order = OrderOf(31337, "0x" + "92" * 20, 7, "0x" + "46" * 20)
    key = bytes(range(32))
    output = task_digest.output_row_digest_message(order, 3, b"answer")
    assert output == (proof_tags.order_head(task_digest.OUTPUT_DIGEST_LABEL, order) + (3).to_bytes(8, "big")
                      + b"answer")
    assert task_digest.output_row_digest(key, order, 3, b"answer") == proof_tags.tag(key, output)
    given = task_digest.input_row_digest_message(order, 5, b"question")
    assert given == (proof_tags.order_head(task_digest.INPUT_DIGEST_LABEL, order) + (5).to_bytes(8, "big")
                     + b"question")
    assert task_digest.input_row_digest(key, order, 5, b"question") == proof_tags.tag(key, given)
    assert task_digest.output_row_digest(key, order, 3, b"answer") != task_digest.output_row_digest(key, order, 4,
                                                                                                    b"answer")
