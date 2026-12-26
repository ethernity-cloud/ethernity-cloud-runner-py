"""The rows of a suite-2 session against pox-smart-contract-litvm
spec/session-rows.json: the start (its statement, its tag's message, its tag,
its head; suite2Starts accepted and refused through the runner's start check
under capability-record.json's trustedzone key), the output rows (their tags
over 190 bytes, their fields with their block, their heads; suite2Outputs
refused), the order's input rows read as the trustedzone reads them
(suite2Inputs accepted, refused and list), the runner's input row of version
2 with its checksum and its close rows, and the pointer of a sealed session
input (suite2Inputs.pointerHoldVectors.runnerPointers). An output row's bytes
47 to 78 and an input row's checksum are the output row's and the input row's
digest under the order's proof key (layouts.outputV2, layouts.inputV2)."""
import hashlib

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from eth_utils import keccak, to_checksum_address

from ethernity_cloud_runner_py import proof_tags, session_rows, task_digest
from ethernity_cloud_runner_py.ipfs import cid_pointer, unixfs_cid
from ethernity_cloud_runner_py.suite2_envelope import KIND_SESSION_INPUT, seal
from session_world import NO_INPUT_ACK
from suite2_reference import GivenKem, encapsulate_hybrid, hexbytes, hybrid_key_pair, labelled_bytes, spec


def _session():
    """(session-rows.json, the trustedzone's key of the vectors' starts, the order of the vectors' session, its
    proof key)."""
    sr = spec("session-rows.json")
    key_pem = spec("capability-record.json")["trustedzoneKey"]["publicKeyPem"]
    order = proof_tags.OrderOf(sr["chainId"], sr["pox"], sr["orderId"], sr["session"]["taskWallet"])
    return sr, key_pem, order, proof_tags.proof_key(sr["suite2Session"]["challenge"])


def test_the_statement_of_a_start_is_its_form_and_the_text_of_the_order_and_the_task_wallet():
    sr, _, order, _ = _session()
    statement = session_rows.start_statement_bytes(order.order_id, to_checksum_address(order.task_wallet))
    assert statement[:13] == b"\xff" + b"ecld-stmt-1" + b"\x00"
    assert statement[13:].decode("utf-8") == sr["session"]["start"]["statement"]


def test_the_start_of_suite2_session_its_tag_its_head_and_the_runners_start_check():
    sr, key_pem, order, key = _session()
    assert "0x" + key.hex() == sr["suite2Session"]["proofKey"]
    start = sr["suite2Session"]["start"]
    assert "0x" + proof_tags.start_tag_message(order).hex() == start["tagMessage"]
    assert "0x" + proof_tags.tag(key, proof_tags.start_tag_message(order)).hex() == start["tag"]
    attestation = hexbytes(start["attestation"])
    assert len(attestation) == start["attestationBytes"]
    assert "0x" + session_rows.start_head(order, attestation).hex() == start["startHead"]
    assert session_rows.start_check(attestation, key_pem, key, order) is None


def test_every_start_of_suite2_starts_is_read_in_the_order_der_length_tag():
    sr, key_pem, order, key = _session()
    assert sr["suite2Starts"]["order"] == ["der", "length", "tag"]
    assert (len(sr["suite2Starts"]["accepted"]), len(sr["suite2Starts"]["refused"])) == (2, 5)
    for case in sr["suite2Starts"]["accepted"]:
        attestation = hexbytes(case["attestation"])
        assert session_rows.start_check(attestation, key_pem, key, order) is None, case["name"]
        assert "0x" + session_rows.start_head(order, attestation).hex() == case["expected"]["startHead"], case["name"]
    for case in sr["suite2Starts"]["refused"]:
        assert session_rows.start_check(hexbytes(case["attestation"]), key_pem, key, order) == \
            case["expected"]["why"], case["name"]


def test_a_start_under_another_key_and_attestations_outside_the_der_form_fail_der():
    sr, key_pem, order, key = _session()
    other = ec.generate_private_key(ec.SECP384R1()).public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode("ascii")
    attestation = hexbytes(sr["suite2Session"]["start"]["attestation"])
    assert session_rows.start_check(attestation, other, key, order) == "der"
    assert session_rows.start_check(attestation, "no key", key, order) == "der"
    for given in (b"", b"\x30", b"\x31" + attestation[1:], attestation[:2 + attestation[1] - 1]):
        assert session_rows.start_check(given, key_pem, key, order) == "der", given.hex()


def test_the_statuses_of_an_output_row_are_output_status_save_among_them():
    sr, _, _, _ = _session()
    assert {name: number for number, name in session_rows.OUTPUT_STATUS.items()} == sr["outputStatus"]


def test_every_output_row_of_suite2_session_its_tag_over_190_bytes_its_fields_with_its_block_and_the_heads():
    sr, _, order, key = _session()
    head = hexbytes(sr["suite2Session"]["start"]["startHead"])
    for vector in sr["suite2Session"]["outputs"]:
        row = hexbytes(vector["row"])
        assert len(row) == vector["rowBytes"] == session_rows.OUTPUT_ROW_BYTES
        message = proof_tags.output_tag_message(order, vector["position"], row)
        assert len(message) == 190
        assert "0x" + message.hex() == vector["tagMessage"]
        assert "0x" + proof_tags.tag(key, message).hex() == vector["tag"]
        read = session_rows.read_output_row(row, vector["position"], key, order)
        assert read.why is None
        assert (read.ack, read.status, read.code, read.block) == (vector["ack"], vector["status"], vector["code"],
                                                                  vector["block"])
        if vector["content"]:
            assert read.sha256 == task_digest.output_row_digest(key, order, vector["position"],
                                                                vector["content"].encode("utf-8"))
            assert read.sha256 != hashlib.sha256(vector["content"].encode("utf-8")).digest()
        else:
            assert read.sha256 == bytes(32)
        assert session_rows.read_output_row(row, vector["position"] + 1, key, order).why == "tag"
        assert "0x" + head.hex() == vector["previousHead"]
        head = session_rows.fold_head(head, row)
        assert "0x" + head.hex() == vector["headAfter"]
    assert "0x" + head.hex() == sr["suite2Session"]["outputHead"]


def test_every_output_row_of_suite2_outputs_refused_fails_its_test():
    sr, _, order, key = _session()
    assert sr["suite2Outputs"]["order"] == ["length", "version", "tag"]
    assert len(sr["suite2Outputs"]["refused"]) == 7
    for case in sr["suite2Outputs"]["refused"]:
        assert session_rows.read_output_row(hexbytes(case["row"]), case["position"], key, order).why == \
            case["expected"], case["name"]


def _reading(read):
    """The reading of an input row in the form of the file's expected values."""
    if read.kind == "input":
        return {"kind": "input", "seq": str(read.seq)}
    if read.kind == "close":
        return {"kind": "close", "depth": read.depth}
    return {"kind": None, "why": read.why}


def test_every_input_row_of_suite2_inputs_accepted_and_refused_reads_as_the_trustedzone_reads_it():
    sr, _, order, key = _session()
    assert sr["suite2Inputs"]["whys"] == ["length", "version", "otherOrder", "pointerKind", "tag"]
    assert (len(sr["suite2Inputs"]["accepted"]), len(sr["suite2Inputs"]["refused"])) == (4, 8)
    for case in sr["suite2Inputs"]["accepted"] + sr["suite2Inputs"]["refused"]:
        assert _reading(session_rows.read_input_row(hexbytes(case["row"]), key, order)) == case["expected"], \
            case["name"]
    assert session_rows.read_input_row(b"", key, order) == session_rows.InputRead(None, "version")


def test_the_rows_of_suite2_inputs_list_an_input_one_outside_the_layouts_by_its_tag_the_close_and_their_head():
    sr, _, order, key = _session()
    listed = sr["suite2Inputs"]["list"]
    head = bytes(32)
    for text, want in zip(listed["rows"], listed["outcome"]):
        row = hexbytes(text)
        read = session_rows.read_input_row(row, key, order)
        if want["read"] == "taken":
            assert (read.kind, str(read.seq)) == ("input", want["seq"])
        elif want["read"] == "outsideLayout":
            assert (read.kind, read.why) == (None, want["why"])
        else:
            assert (want["read"], read.kind, read.depth) == ("close", "close", want["depth"])
        head = session_rows.fold_head(head, row)
    assert "0x" + head.hex() == listed["head"]


def test_the_runners_input_row_of_version_2_its_checksum_and_its_tag_are_suite2_inputs_accepted_input_v2():
    sr, _, order, key = _session()
    first = sr["session"]["inputs"][0]
    vector = next(case for case in sr["suite2Inputs"]["accepted"] if case["name"] == "input-v2")
    content = first["content"].encode("utf-8")
    checksum = session_rows.input_checksum(content, 0, key, order)
    assert checksum == hexbytes(vector["row"])[17:49] == task_digest.input_row_digest(key, order, 0, content)
    assert hashlib.sha256(content).digest() != checksum
    earlier = hexbytes(first["row"])
    row = session_rows.input_row(0, checksum, earlier[49], earlier[50:82], key, order)
    assert "0x" + row.hex() == vector["row"]
    assert len(row) == vector["rowBytes"] == session_rows.INPUT_ROW_BYTES


def test_the_close_rows_of_suite2_inputs_accepted_close_and_close_with_depth():
    sr, _, _, _ = _session()
    by_name = {case["name"]: case for case in sr["suite2Inputs"]["accepted"]}
    assert "0x" + session_rows.close_row(sr["orderId"]).hex() == by_name["close"]["row"]
    assert "0x" + session_rows.close_row(sr["orderId"], 1).hex() == by_name["close-with-depth"]["row"]
    assert session_rows.CLOSE_ROW_BYTES == (by_name["close"]["rowBytes"], by_name["close-with-depth"]["rowBytes"])


def test_a_sealed_session_input_is_one_raw_block_up_to_an_envelope_of_262144_bytes_and_kind_3_above():
    """pointerHoldVectors.runnerPointers: the envelopes sealed as kind 0x04 with the vectors' randomness."""
    sr, _, _, _ = _session()
    _, public_key = hybrid_key_pair(keccak(text="session-rows pointer hold key"))
    pointers = sr["suite2Inputs"]["pointerHoldVectors"]["runnerPointers"]
    assert [case["name"] for case in pointers] == ["one-block", "two-leaves"]
    for case in pointers:
        label = case["name"].replace("-", " ")
        plaintext = labelled_bytes(f"session-rows pointer hold {label}", case["plaintextBytes"])
        randomness = labelled_bytes(f"session-rows {label} randomness", 80)
        envelope = seal(KIND_SESSION_INPUT, plaintext, public_key, 1, sr["chainId"], sr["pox"], sr["orderId"],
                        kem=GivenKem(encapsulate_hybrid(public_key, randomness)))
        assert len(envelope) == case["envelopeBytes"], case["name"]
        cid = unixfs_cid(envelope)
        assert cid == case["pointer"]["cid"], case["name"]
        kind, digest = cid_pointer(cid)
        assert (kind, "0x" + digest.hex()) == (case["pointer"]["kind"], case["pointer"]["digest"]), case["name"]


def test_the_checksum_of_the_case_of_two_leaves_is_the_runners_input_checksum_of_its_plaintext_at_its_seq():
    """pointerHoldVectors.cases[2], kind-3-two-leaves: the plaintext of runnerPointers' two-leaves, the input row's
    digest at the case's seq under the proof key of the file's challenge and the head of its order."""
    sr, _, order, key = _session()
    vectors = sr["suite2Inputs"]["pointerHoldVectors"]
    case = vectors["cases"][2]
    assert case["name"] == "kind-3-two-leaves"
    [pointer] = [entry for entry in vectors["runnerPointers"] if entry["name"] == "two-leaves"]
    plaintext = labelled_bytes("session-rows pointer hold two leaves", pointer["plaintextBytes"])
    checksum = session_rows.input_checksum(plaintext, case["seq"], key, order)
    assert "0x" + checksum.hex() == case["checksum"]
    assert session_rows.input_checksum(plaintext, case["seq"] + 1, key, order) != checksum
    assert hashlib.sha256(plaintext).digest() != checksum


def test_the_figures_of_the_rows_are_the_layouts_of_version_2():
    sr, _, _, _ = _session()
    layouts = sr["layouts"]

    def at(layout, name):
        return next((start, length) for field, start, length, _ in layouts[layout]["fields"] if field == name)

    assert (session_rows.OUTPUT_ROW_BYTES, session_rows.INPUT_ROW_BYTES) == (layouts["outputV2"]["bytes"],
                                                                             layouts["inputV2"]["bytes"])
    assert (session_rows.OUTPUT_BODY_BYTES, session_rows.TAG_BYTES) == at("outputV2", "tag")
    assert (session_rows.INPUT_BODY_BYTES, session_rows.TAG_BYTES) == at("inputV2", "tag")
    assert session_rows.CLOSE_ROW_BYTES == tuple(layouts["close"]["bytes"])
    assert NO_INPUT_ACK == int(spec("output-seal.json")["rows"]["noInputAck"])
