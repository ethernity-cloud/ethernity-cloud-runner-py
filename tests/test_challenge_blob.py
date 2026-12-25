"""challenge_blob against pox-smart-contract-litvm spec/ at SPEC_COMMIT: the
blob the runner builds of a client challenge and a result key
(challenge-blob.json vectors.blob), the grammar's readings
(suite2_reference.read_blob, the reader the tests open a challenge with)
with the client challenge's bytes and the task wallet utils.generate_wallet
derives from them (vectors.readings), the result key's bytes the
MLKEM768-X25519 public key's, and the stored line of an envelope
(suite2-envelope.json vectors.challenge, challenge-blob.json vectors.sealed,
challenge-line.json)."""
import base64
import hashlib

import pytest

from ethernity_cloud_runner_py.challenge_blob import LINE_MAX_BYTES, RESULT_KEY_BYTES, challenge_line, make_blob
from ethernity_cloud_runner_py.suite2_kem import KEM
from ethernity_cloud_runner_py.utils import generate_wallet

from suite2_reference import hexbytes, labelled_bytes, read_blob, spec


def vectors():
    return spec("challenge-blob.json")["vectors"]


def test_the_blob_of_the_vectors_challenge_and_result_key_is_the_vectors_blob():
    fixture = spec("challenge-blob.json")
    blob = make_blob(fixture["vectors"]["challenge"], hexbytes(fixture["vectors"]["resultKey"]["publicKey"]))
    assert blob == fixture["vectors"]["blob"]
    assert len(blob.encode("utf-8")) == fixture["grammar"]["bytes"]


def test_each_reading_gives_its_fields_its_client_challenges_bytes_and_its_wallet():
    v = vectors()
    for reading in v["readings"]:
        challenge, key = read_blob(reading["text"])
        expected = reading["expected"]
        assert (1 if key is None else 2) == expected["fields"], reading["name"]
        assert len(challenge.encode("utf-8")) == expected["clientChallengeBytes"], reading["name"]
        assert generate_wallet(challenge, v["enclaveChallenge"]).lower() == expected["wallet"], reading["name"]
    challenge, key = read_blob(v["blob"])
    assert (challenge, key) == (v["challenge"], hexbytes(v["resultKey"]["publicKey"]))


def test_a_result_key_is_the_mlkem768_x25519_public_key_of_its_seed():
    v = vectors()
    public_key = KEM.result_key_pair(hexbytes(v["resultKey"]["seed"]))[1]
    assert public_key == hexbytes(v["resultKey"]["publicKey"])
    assert RESULT_KEY_BYTES == len(public_key) == 1216


def test_a_challenge_or_a_key_of_another_form_makes_no_blob():
    v = vectors()
    key = hexbytes(v["resultKey"]["publicKey"])
    for challenge in (v["challenge"].upper(), v["challenge"][:-1], v["challenge"] + "0", ""):
        with pytest.raises(ValueError):
            make_blob(challenge, key)
    for wrong in (key[:-1], key + b"\x00"):
        with pytest.raises(ValueError):
            make_blob(v["challenge"], wrong)


def test_a_result_key_that_is_not_canonical_base64_reads_as_one_field():
    blob = vectors()["blob"]
    # 1,216 bytes end in one byte encoded by two characters and "==": the
    # second of them carries four pad bits, so another character that differs
    # in its lowest bit decodes to the same bytes and is not canonical.
    assert blob.endswith("==")
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    altered = blob[:-3] + alphabet[alphabet.index(blob[-3]) ^ 1] + "=="
    assert base64.b64decode(altered.split(":")[-1]) == base64.b64decode(blob.split(":")[-1])
    assert read_blob(altered) == (altered, None)


def test_the_line_of_an_envelope_is_the_vectors_line():
    challenge = spec("suite2-envelope.json")["vectors"]["challenge"]
    line = challenge_line(hexbytes(challenge["envelope"]))
    assert line == challenge["line"] and len(line) == challenge["lineChars"]
    sealed = vectors()["sealed"]
    assert challenge_line(hexbytes(sealed["envelope"])) == sealed["line"]
    assert len(sealed["line"]) == sealed["lineChars"]


def test_every_line_the_line_rule_takes_is_the_line_of_its_bytes():
    fixture = spec("challenge-line.json")
    assert fixture["rule"]["maxBytes"] == LINE_MAX_BYTES
    for accepted in fixture["accepted"]:
        if "line" in accepted:
            data = hexbytes(accepted["decodedHex"])
            assert challenge_line(data) == accepted["line"], accepted["name"]
        else:
            data = labelled_bytes(accepted["label"], accepted["decodedBytes"])
            line = challenge_line(data)
            assert hashlib.sha256(line.encode("ascii")).hexdigest() == accepted["lineSha256"].replace("0x", "")
        assert len(challenge_line(data)) == accepted["lineBytes"], accepted["name"]


def test_a_line_above_the_bound_is_refused():
    for refused in spec("challenge-line.json")["refused"]:
        if refused["refusal"] == "tooLong":
            with pytest.raises(ValueError):
                challenge_line(labelled_bytes(refused["label"], refused["decodedBytes"]))
            break
    else:
        pytest.fail("challenge-line.json holds no tooLong line")
