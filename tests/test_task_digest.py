"""task_digest against pox-smart-contract-litvm spec/proof-tags.json at
SPEC_COMMIT: the seven labels of the digests and of their keys (labels.list
16 to 22), the two digest keys of the vectors' client challenge, each whole
(its info, its PRK and its key), and each of vectors.digests whole: the
message the module makes and its digest under the key the vector names.
Then text_is_field2 over vectors.digests[3] to [6]: each result's text held
to its digest under the result digest key with the vector's head."""
import hashlib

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


def _results():
    """(the result digest key of the vectors, vectors.digests[3] to [6]: the results' digests)."""
    vectors = _vectors()
    results = vectors["digests"][3:7]
    assert [vector["label"] for vector in results] == [task_digest.RESULT_DIGEST_LABEL] * 4
    return hexbytes(vectors["resultDigestKey"]["key"]), results


def _head(vector):
    return vector["chainId"], vector["pox"], vector["orderId"], vector["taskWallet"]


def test_text_is_field2_holds_each_result_of_the_vectors_to_its_digest_with_the_key_in_each_form():
    key, results = _results()
    for vector in results:
        plaintext = vector["plaintext"]
        for text in (plaintext, plaintext.encode("utf-8")):
            for given in (key, key.hex(), "0x" + key.hex(), key.hex().upper()):
                assert task_digest.text_is_field2(text, vector["digest"], given, *_head(vector)), vector["name"]


def test_text_is_field2_answers_false_for_another_text_order_or_form_and_for_a_texts_sha256():
    key, results = _results()
    by_name = {vector["name"]: vector for vector in results}
    seven, eight = by_name["result-order-7"], by_name["result-order-8"]
    assert seven["plaintext"] == eight["plaintext"]
    assert not task_digest.text_is_field2(seven["plaintext"], eight["digest"], key, *_head(seven))
    assert not task_digest.text_is_field2(eight["plaintext"], seven["digest"], key, *_head(eight))
    for vector in results:
        head = _head(vector)
        plaintext = vector["plaintext"]
        sha256 = hashlib.sha256(plaintext.encode("utf-8")).hexdigest()
        assert not task_digest.text_is_field2(plaintext, sha256, key, *head), vector["name"]
        assert not task_digest.text_is_field2(plaintext, vector["digest"].upper(), key, *head), vector["name"]
        assert not task_digest.text_is_field2(plaintext, "0x" + vector["digest"], key, *head), vector["name"]
        assert not task_digest.text_is_field2(plaintext + " ", vector["digest"], key, *head), vector["name"]
        assert not task_digest.text_is_field2(plaintext, vector["digest"], bytes(32), *head), vector["name"]


def test_text_is_field2_refuses_a_key_an_address_or_an_id_outside_its_form():
    key, results = _results()
    vector = results[0]
    chain_id, pox, order_id, wallet = _head(vector)
    for given in (key[:31], key.hex()[:63], "0x" + key.hex() + "00", "zz" * 32, None):
        with pytest.raises(ValueError):
            task_digest.text_is_field2(vector["plaintext"], vector["digest"], given, chain_id, pox, order_id, wallet)
    for address in (pox[2:], pox + "00", "0x" + "g" * 40):
        with pytest.raises(ValueError):
            task_digest.text_is_field2(vector["plaintext"], vector["digest"], key, chain_id, address, order_id, wallet)
        with pytest.raises(ValueError):
            task_digest.text_is_field2(vector["plaintext"], vector["digest"], key, chain_id, pox, order_id, address)
    for chain, order in ((-1, order_id), (2 ** 256, order_id), (chain_id, 2 ** 64), (chain_id, True)):
        with pytest.raises(ValueError):
            task_digest.text_is_field2(vector["plaintext"], vector["digest"], key, chain, pox, order, wallet)
    with pytest.raises(TypeError):
        task_digest.text_is_field2(7, vector["digest"], key, chain_id, pox, order_id, wallet)
