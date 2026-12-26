"""The stored object an output row of a suite-2 session points to, against
pox-smart-contract-litvm spec/output-seal.json (with the result key of
challenge-blob.json): the reader's tests and the bound of an object, the
rows' envelopes (their header, info, shared secret, key, base nonce and
pointer) and fields, every reading of vectors.readings through the runner's
row and object readers (test l the output row's digest of the plaintext at
the row's position under the order's proof key), an output's object read as
result.txt, and the names of an error row's code with the notice of a
program that ended before its session opened. Each object a vector gives by
its length and SHA-256 is
built as the file's generator builds it and held to that SHA-256 before it
is read."""
import hashlib

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ethernity_cloud_runner_py import proof_tags, session_rows, suite2_hpke, task_digest
from ethernity_cloud_runner_py.ipfs import cid_pointer, unixfs_cid
from ethernity_cloud_runner_py.output_seal import (OUTPUT_HEADER_BYTES, OUTPUT_OBJECT_MAX_BYTES, output_seal_info,
                                                   read_output_object)
from ethernity_cloud_runner_py.result_seal import BACK_MAX_BYTES, ResultRefused, open_result
from ethernity_cloud_runner_py.session import (PROGRAM_ENDED_TEXT, SESSION_ERROR_CODE_NAMES, program_ended,
                                               session_code_name)
from ethernity_cloud_runner_py.suite2_kem import KEM, KEM_MLKEM768_X25519, XWING_ENC_BYTES
from suite2_reference import encapsulate_xwing, hexbytes, labelled_bytes, spec


def _sha256(data: bytes) -> str:
    return "0x" + hashlib.sha256(data).hexdigest()


def _fixtures():
    """(output-seal.json, the result key's seed, its public key)."""
    os_ = spec("output-seal.json")
    result_key = spec("challenge-blob.json")["vectors"]["resultKey"]
    return os_, hexbytes(result_key["seed"]), hexbytes(result_key["publicKey"])


def _stored_of(vector, public_key, pox):
    """The stored object of a row of vectors.rows: its stored text, or the hex of its envelope sealed again from
    its plaintext's label and its randomness, held to the envelope's SHA-256."""
    if vector.get("storedObject"):
        return vector["storedObject"].encode("ascii")
    plaintext = labelled_bytes(vector["plaintextLabel"], vector["plaintextBytes"])
    header = hexbytes(vector["header"])
    enc, shared_secret = encapsulate_xwing(public_key, hexbytes(vector["randomness"]))
    key, base_nonce = suite2_hpke.key_schedule(KEM_MLKEM768_X25519, shared_secret,
                                               output_seal_info(31337, pox, header))
    envelope = header + enc + AESGCM(key).encrypt(base_nonce, plaintext, header)
    assert _sha256(envelope) == vector["envelopeSha256"], vector["name"]
    return envelope.hex().encode("ascii")


def _order(v, chain_id=None, order_id=None):
    return proof_tags.OrderOf(v["chainId"] if chain_id is None else chain_id, v["pox"],
                              v["orderId"] if order_id is None else order_id, v["session"]["taskWallet"])


def test_every_row_its_envelopes_header_info_shared_secret_key_base_nonce_pointer_and_the_row():
    os_, seed, public_key = _fixtures()
    v = os_["vectors"]
    key = proof_tags.proof_key(spec("session-rows.json")["suite2Session"]["challenge"])
    assert "0x" + key.hex() == v["session"]["proofKey"]
    private_key, _ = KEM.result_key_pair(seed)
    head = hexbytes(v["session"]["startHead"])
    for vector in v["rows"]:
        if vector.get("header"):
            stored = _stored_of(vector, public_key, v["pox"])
            assert len(stored) == vector["storedBytes"], vector["name"]
            if vector.get("storedSha256"):
                assert _sha256(stored) == vector["storedSha256"], vector["name"]
            envelope = bytes.fromhex(stored.decode("ascii"))
            header = envelope[:OUTPUT_HEADER_BYTES]
            assert "0x" + header.hex() == vector["header"], vector["name"]
            info = output_seal_info(v["chainId"], v["pox"], header)
            assert "0x" + info.hex() == vector["info"] and len(info) == 100, vector["name"]
            shared_secret = KEM.decapsulate_xwing(private_key,
                                                  envelope[OUTPUT_HEADER_BYTES:OUTPUT_HEADER_BYTES + XWING_ENC_BYTES])
            assert "0x" + shared_secret.hex() == vector["sharedSecret"], vector["name"]
            sealed_key, base_nonce = suite2_hpke.key_schedule(KEM_MLKEM768_X25519, shared_secret, info)
            assert ("0x" + sealed_key.hex(), "0x" + base_nonce.hex()) == (vector["key"], vector["baseNonce"])
            assert unixfs_cid(stored) == vector["pointer"]["cid"], vector["name"]
            assert "0x" + cid_pointer(vector["pointer"]["cid"])[1].hex() == vector["pointer"]["digest"]
        row = hexbytes(vector["row"]["row"])
        assert "0x" + proof_tags.output_tag_message(_order(v), vector["position"], row).hex() == \
            vector["row"]["tagMessage"], vector["name"]
        read = session_rows.read_output_row(row, vector["position"], key, _order(v))
        assert read.why is None, vector["name"]
        assert (str(read.ack), read.status, read.code, read.block) == (vector["ack"], vector["status"],
                                                                       vector["code"], vector["block"])
        assert "0x" + read.sha256.hex() == vector["sha256"], vector["name"]
        assert (read.kind, "0x" + read.digest.hex()) == (vector["pointer"]["kind"], vector["pointer"]["digest"])
        assert "0x" + head.hex() == vector["row"]["previousHead"], vector["name"]
        head = session_rows.fold_head(head, row)
        assert "0x" + head.hex() == vector["row"]["headAfter"], vector["name"]
    assert "0x" + head.hex() == v["session"]["outputHead"]


def test_the_pointer_of_an_object_one_raw_block_up_to_262144_bytes_and_a_balanced_tree_above():
    """vectors.pointers: each object made from its label, held to its SHA-256, named by its CID's kind and
    digest."""
    os_, _, _ = _fixtures()
    pointers = os_["vectors"]["pointers"]
    assert [vector["name"] for vector in pointers] == ["one-block", "two-leaves", "two-levels"]
    for vector in pointers:
        data = labelled_bytes(vector["label"], vector["bytes"])
        assert _sha256(data) == vector["sha256"], vector["name"]
        cid = unixfs_cid(data)
        assert cid == vector["pointer"]["cid"], vector["name"]
        kind, digest = cid_pointer(cid)
        assert (kind, "0x" + digest.hex()) == (vector["pointer"]["kind"], vector["pointer"]["digest"]), vector["name"]


def _edited(envelope: bytes, edit) -> bytes:
    """The hex of `envelope` after `edit` changed its bytes."""
    changed = bytearray(envelope)
    edit(changed)
    return bytes(changed).hex().encode("ascii")


def _readings():
    """Each case of vectors.readings, accepted and refused, read by the runner: (case, its stored object, the
    row's reading, the object's reading or None where the row is not used)."""
    os_, seed, public_key = _fixtures()
    v = os_["vectors"]
    key = proof_tags.proof_key(spec("session-rows.json")["suite2Session"]["challenge"])
    hello = spec("result-seal.json")["vectors"]["hello"]["resultTxt"]
    by_name = {vector["name"]: vector for vector in v["rows"]}
    first = by_name["output-0"]
    stored0 = first["storedObject"].encode("ascii")
    envelope0 = bytes.fromhex(first["storedObject"])
    changed = bytearray(stored0)
    changed[100] = 0x31 if changed[100] == 0x30 else 0x30

    def ct_bit(b):
        b[OUTPUT_HEADER_BYTES + XWING_ENC_BYTES + 3] ^= 0x01

    objects = {
        "row-at-position-1": stored0, "pointer-kind-1": stored0, "object-changed": bytes(changed),
        "upper-case": first["storedObject"].upper().encode("ascii"), "result-object": hello.encode("ascii"),
        "read-for-order-8": stored0, "read-at-position-1": stored0,
        "ct-length": _edited(envelope0, lambda b: b.__setitem__(slice(30, 34),
                                                                (first["plaintextBytes"] + 17).to_bytes(4, "big"))),
        "one-byte-after": (envelope0 + b"\x00").hex().encode("ascii"),
        "header-position-1": _edited(envelope0, lambda b: b.__setitem__(slice(20, 28), (1).to_bytes(8, "big"))),
        "header-order-8": _edited(envelope0, lambda b: b.__setitem__(slice(12, 20), (8).to_bytes(8, "big"))),
        "chain-31338": stored0, "ct-bit": _edited(envelope0, ct_bit), "other-checksum": stored0,
        "plaintext-sha256": stored0,
    }
    for vector in v["rows"]:
        if vector["name"] not in objects:
            objects[vector["name"]] = _stored_of(vector, public_key, v["pox"]) if vector.get("header") else None
    assert (len(v["readings"]["accepted"]), len(v["readings"]["refused"])) == (8, 15)
    read_each = []
    for case in v["readings"]["accepted"] + v["readings"]["refused"]:
        stored = objects[case["name"]]
        read = session_rows.read_output_row(hexbytes(case["row"]), case["position"], key,
                                            _order(v, case["chainId"], case["orderId"]))
        opened = None if read.why is not None else read_output_object(
            read, stored, case["orderId"], case["position"], case["chainId"], v["pox"], seed, key,
            v["session"]["taskWallet"])
        read_each.append((case, stored, read, opened))
    return read_each


def test_every_reading_of_vectors_readings_accepted_and_refused_in_the_readers_order():
    """plaintext-sha256 and other-checksum, output-0's row with another sha256 over output-0's object, fail
    checksum."""
    for case, stored, read, opened in _readings():
        if case["object"] is None:
            assert stored is None, case["name"]
        else:
            assert _sha256(stored) == case["object"]["sha256"], case["name"]
        if read.why is not None:
            assert {"why": "row", "end": "the row is not used"} == case["expected"], case["name"]
            continue
        expected = case["expected"]
        assert {"ack": str(read.ack), "status": read.status, "code": read.code} == expected["gives"], case["name"]
        assert opened.why == expected["why"], case["name"]
        if expected["end"] == "opens":
            assert len(opened.plaintext) == expected["plaintextBytes"], case["name"]
            assert _sha256(opened.plaintext) == expected["plaintextSha256"], case["name"]
        if expected["end"] == "no object":
            assert opened.plaintext is None, case["name"]
    whys = {case["name"]: opened.why for case, _, read, opened in _readings() if read.why is None}
    assert whys["plaintext-sha256"] == whys["other-checksum"] == "checksum"


def test_an_outputs_object_read_as_result_txt_fails_its_form():
    os_, seed, _ = _fixtures()
    first = next(vector for vector in os_["vectors"]["rows"] if vector["name"] == "output-0")
    stored = first["storedObject"].encode("ascii")
    challenge = spec("session-rows.json")["suite2Session"]["challenge"]
    try:
        open_result(stored, unixfs_cid(stored), 7, KEM.result_key_pair(seed)[0], 31337, os_["vectors"]["pox"],
                    first["sha256"][2:], task_digest.result_digest_key(challenge),
                    os_["vectors"]["session"]["taskWallet"], 0)
    except ResultRefused as refused:
        assert {"why": refused.why} == os_["vectors"]["readings"]["asResult"]["expected"]
    else:
        raise AssertionError("an output's object opened as result.txt")


def test_every_why_the_reader_gives_is_a_name_of_reader_tests_and_an_object_is_at_most_twice_an_envelope():
    os_, _, _ = _fixtures()
    names = {test["why"] for test in os_["reader"]["tests"]}
    assert [test["test"] for test in os_["reader"]["tests"]] == list("abcdefghijkl")
    # A row the session's reading refuses is the reader's test "row", as the readings state it.
    whys = {"row" if read.why is not None else opened.why for _, _, read, opened in _readings()} - {None}
    assert whys and whys <= names, whys - names
    assert BACK_MAX_BYTES == spec("handover.json")["objects"]["backMaxBytes"]
    assert OUTPUT_OBJECT_MAX_BYTES == 2 * (BACK_MAX_BYTES + os_["bounds"]["envelopeOverheadBytes"]) == 16_779_556
    assert os_["headerBytes"] == OUTPUT_HEADER_BYTES


def test_an_error_rows_code_is_named_by_the_notices_table_else_by_the_task_codes_and_the_program_ended_notice():
    """The notice of a program that ended before its session opened is told by the row's bytes 47 to 78, the
    output row's digest of its text at the row's position (notices.programEnded.vectors); a row whose bytes are
    the SHA-256 of the text, or the digest at another position, is named by its code."""
    os_, _, _ = _fixtures()
    handover = spec("handover.json")
    notice_codes = sorted(row["code"] for row in os_["notices"]["table"]
                          if isinstance(row["code"], int) and row["code"] != 0)
    assert notice_codes == [5, 7, 50, 51, 52, 53, 54, 61]
    for code in notice_codes + [os_["writer"]["outsideCode"], handover["texts"]["notAnswered"]["code"]]:
        assert code in SESSION_ERROR_CODE_NAMES, code
    assert set(SESSION_ERROR_CODE_NAMES) == set(notice_codes) | {os_["writer"]["outsideCode"],
                                                                 handover["texts"]["notAnswered"]["code"]}
    assert SESSION_ERROR_CODE_NAMES[handover["texts"]["tooLarge"]["code"]] == "output-too-large"
    assert SESSION_ERROR_CODE_NAMES[os_["writer"]["outsideCode"]] == "output-malformed"
    assert SESSION_ERROR_CODE_NAMES[handover["texts"]["notAnswered"]["code"]] == \
        "not answered before the session ended"
    notice = os_["notices"]["programEnded"]
    assert PROGRAM_ENDED_TEXT == notice["text"] and "sha256" not in notice
    key = proof_tags.proof_key(spec("session-rows.json")["suite2Session"]["challenge"])
    order = _order(os_["vectors"])
    assert [vector["position"] for vector in notice["vectors"]] == [0, 1, 8]
    for vector in notice["vectors"]:
        position = vector["position"]
        ended = session_rows.OutputRead(None, status="error", code=4, sha256=hexbytes(vector["digest"]))
        assert ended.sha256 == task_digest.output_row_digest(key, order, position, PROGRAM_ENDED_TEXT.encode("utf-8"))
        assert program_ended(ended, position, key, order) is True
        assert session_code_name(ended, position, key, order) == "program-ended"
        assert program_ended(ended, position + 1, key, order) is False
        assert session_code_name(ended, position + 1, key, order) == "BASE_EXCEPTION"
        assert program_ended(ended._replace(status="ok"), position, key, order) is False
        assert session_code_name(ended._replace(status="ok", code=0), position, key, order) is None
    ended = session_rows.OutputRead(None, status="error", code=4,
                                    sha256=hashlib.sha256(PROGRAM_ENDED_TEXT.encode("utf-8")).digest())
    assert program_ended(ended, 0, key, order) is False
    assert session_code_name(ended, 0, key, order) == "BASE_EXCEPTION"
    assert session_code_name(ended._replace(code=50, sha256=bytes(32)), 0, key, order) == "input-malformed"
    assert session_code_name(ended._replace(code=1, sha256=bytes(32)), 0, key, order) == "SYSTEM_ERROR"
