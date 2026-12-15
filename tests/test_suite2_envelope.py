"""suite2_envelope and request_strings against pox-smart-contract-litvm spec/
at SPEC_COMMIT (suite2-envelope.json, challenge-blob.json, key-set.json,
session-rows.json, reserved-prefixes.json): the runner's seal of each vector
it can make again, byte for byte (the challenge and the sealed blob from the
randomness the file gives, through suite2_reference.encapsulate_hybrid; the
payload, the empty payload and the session input from the encapsulation the
vector carries, through GivenKem), the info and the key schedule of a bound
payload, the line, its CID and the challenge's digest, the seal of the bodies
the file gives by their length alone, the refusals of the seal's arguments,
the held cache's key, and the suite and session the prefixes of the runner's
strings name."""
import hashlib
import re

import pytest
from cryptography.exceptions import InvalidTag

from ethernity_cloud_runner_py import suite2_envelope, suite2_hpke, suite2_kem
from ethernity_cloud_runner_py.challenge_blob import challenge_line
from ethernity_cloud_runner_py.ipfs import cidv1_raw
from ethernity_cloud_runner_py.key_sets import KeySet
from ethernity_cloud_runner_py.request_strings import (image_string, input_string, payload_string, raw_cid_digest,
                                                       suite_of)
from ethernity_cloud_runner_py.suite2_envelope import (KIND_CHALLENGE, KIND_INPUT, KIND_PAYLOAD, KIND_SESSION_INPUT,
                                                       SealOf, seal, seal_info)

from suite2_reference import (GivenKem, encapsulate_hybrid, hexbytes, hybrid_decapsulate, hybrid_key_pair,
                              labelled_bytes, open_envelope, spec)

HEADER = 31
ENC = suite2_kem.HYBRID_ENC_BYTES


class RandomnessKem:
    """The runner's KEM interface with the encapsulation randomness a vector gives."""

    def __init__(self, randomness):
        self.randomness = randomness

    def encapsulate_hybrid(self, public_key):
        return encapsulate_hybrid(public_key, self.randomness)


def fixture():
    return spec("suite2-envelope.json")


def trustedzone():
    """(private key, public key, key version) of the vectors' recipient, key-set.json's trustedzone."""
    image = spec("key-set.json")["vectors"]["images"]["trustedzone"]
    private_key, public_key = hybrid_key_pair(hexbytes(image["seed"]))
    assert public_key == hexbytes(image["publicKey"])
    return private_key, public_key, fixture()["vectors"]["recipient"]["keyVersion"]


def given_encapsulation(envelope, private_key):
    """The encapsulation an envelope carries, and its shared secret under the recipient's key."""
    enc = envelope[HEADER:HEADER + ENC]
    return enc, hybrid_decapsulate(private_key, enc)


def test_the_challenge_is_sealed_again_byte_for_byte_with_its_info_line_cid_and_digest():
    v = fixture()["vectors"]
    challenge = v["challenge"]
    _, public_key, key_version = trustedzone()
    envelope = seal(KIND_CHALLENGE, challenge["plaintext"].encode("utf-8"), public_key, key_version, v["chainId"],
                    v["pox"], kem=RandomnessKem(hexbytes(challenge["randomness"])))
    assert envelope == hexbytes(challenge["envelope"])
    assert seal_info(v["chainId"], v["pox"], envelope[:HEADER]) == hexbytes(challenge["info"])
    line = challenge_line(envelope)
    assert line == challenge["line"]
    cid = cidv1_raw(line.encode("ascii"))
    assert cid == challenge["cid"]
    assert raw_cid_digest(cid) == hashlib.sha256(line.encode("ascii")).digest() == hexbytes(challenge["challengeDigest"])


def test_the_sealed_blob_is_sealed_again_byte_for_byte():
    blob = spec("challenge-blob.json")["vectors"]
    v = fixture()["vectors"]
    _, public_key, key_version = trustedzone()
    envelope = seal(KIND_CHALLENGE, blob["blob"].encode("utf-8"), public_key, key_version, v["chainId"], v["pox"],
                    kem=RandomnessKem(hexbytes(blob["sealed"]["randomness"])))
    assert envelope == hexbytes(blob["sealed"]["envelope"])
    assert challenge_line(envelope) == blob["sealed"]["line"]


@pytest.mark.parametrize("name", ["payload", "payload-empty"])
def test_a_payload_bound_to_its_account_chain_pox_and_challenge_is_sealed_again_byte_for_byte(name):
    v = fixture()["vectors"]
    private_key, public_key, key_version = trustedzone()
    body = next(b for b in v["bodies"] if b["name"] == name)
    vector = hexbytes(body["hex"])
    plaintext = hexbytes(body["plaintext"]["hex"]) if "plaintext" in body else b""
    assert len(plaintext) == body["expected"]["plaintextBytes"]
    account, digest = v["accounts"]["customer"], hexbytes(v["challenge"]["challengeDigest"])
    enc, shared_secret = given_encapsulation(vector, private_key)
    envelope = seal(KIND_PAYLOAD, plaintext, public_key, key_version, v["chainId"], v["pox"], account=account,
                    challenge_digest=digest, kem=GivenKem((enc, shared_secret)))
    assert envelope == vector and len(envelope) == body["envelopeBytes"]


def test_a_payloads_info_and_key_schedule_are_the_vectors():
    v = fixture()["vectors"]
    private_key, _, _ = trustedzone()
    body = next(b for b in v["bodies"] if b["name"] == "payload")
    vector = hexbytes(body["hex"])
    info = seal_info(v["chainId"], v["pox"], vector[:HEADER], v["accounts"]["customer"],
                     hexbytes(v["challenge"]["challengeDigest"]))
    assert info == hexbytes(v["payload"]["info"]) and len(info) == v["payload"]["infoBytes"]
    _, shared_secret = given_encapsulation(vector, private_key)
    assert suite2_hpke.key_schedule(suite2_kem.KEM_MLKEM1024_P384, shared_secret, info) == (
        hexbytes(v["payload"]["key"]), hexbytes(v["payload"]["baseNonce"]))


def test_a_session_input_of_its_order_is_sealed_again_byte_for_byte():
    v = fixture()["vectors"]
    private_key, public_key, key_version = trustedzone()
    vector_case = next(s for s in v["sessionInputs"] if s["name"] == "session-input")
    vector = hexbytes(vector_case["hex"])
    content = spec("session-rows.json")["session"]["inputs"][0]["content"].encode("utf-8")
    order_id = int.from_bytes(vector[17:25], "big")
    assert order_id == spec("session-rows.json")["orderId"]
    envelope = seal(KIND_SESSION_INPUT, content, public_key, key_version, v["chainId"], v["pox"], order_id,
                    kem=GivenKem(given_encapsulation(vector, private_key)))
    assert envelope == vector and len(envelope) == vector_case["envelopeBytes"]


@pytest.mark.parametrize("name,kind", [("input-two-chunks", KIND_INPUT), ("payload-one-full-chunk", KIND_PAYLOAD)])
def test_a_body_the_file_gives_by_its_length_is_sealed_to_that_length_in_its_chunks_and_opens(name, kind):
    """Its randomness is named in the generator alone: the runner's seal of its plaintext, with the
    platform's randomness, has the vector's length and opens under the recipient's key and the binding."""
    v = fixture()["vectors"]
    private_key, public_key, key_version = trustedzone()
    body = next(b for b in v["bodies"] if b["name"] == name)
    label = re.search(r'"([^"]+)"', body["plaintext"]["rule"]).group(1)
    plaintext = labelled_bytes(label, body["plaintext"]["bytes"])
    assert "0x" + hashlib.sha256(plaintext).hexdigest() == body["plaintext"]["sha256"]
    account, digest = v["accounts"]["customer"], hexbytes(v["challenge"]["challengeDigest"])
    envelope = seal(kind, plaintext, public_key, key_version, v["chainId"], v["pox"], account=account,
                    challenge_digest=digest)
    assert len(envelope) == body["envelopeBytes"]
    assert open_envelope(envelope, private_key, v["chainId"], v["pox"], account, digest) == plaintext


def test_a_seal_opens_for_its_account_alone():
    v = fixture()["vectors"]
    private_key, public_key, key_version = trustedzone()
    digest = hexbytes(v["challenge"]["challengeDigest"])
    envelope = seal(KIND_PAYLOAD, b"code", public_key, key_version, v["chainId"], v["pox"],
                    account=v["accounts"]["customer"], challenge_digest=digest)
    assert open_envelope(envelope, private_key, v["chainId"], v["pox"], v["accounts"]["customer"], digest) == b"code"
    for account, chain_id, pox, other_digest in (
            (v["accounts"]["other"], v["chainId"], v["pox"], digest),
            (v["accounts"]["customer"], v["chainId"] + 1, v["pox"], digest),
            (v["accounts"]["customer"], v["chainId"], "0x" + "00" * 20, digest),
            (v["accounts"]["customer"], v["chainId"], v["pox"], hashlib.sha256(b"another line").digest())):
        with pytest.raises(InvalidTag):
            open_envelope(envelope, private_key, chain_id, pox, account, other_digest)


def test_the_seals_arguments_of_another_form_are_refused():
    _, public_key, _ = trustedzone()
    pox, account, digest = "0x" + "5f" * 20, "0x" + "b8" * 20, b"\x01" * 32
    for kind, plaintext, order_id, bound in (
            (0x05, b"x", 7, None), (KIND_CHALLENGE, b"", 0, None), (KIND_CHALLENGE, b"x" * 4097, 0, None),
            (KIND_CHALLENGE, b"x", 0, (account, digest)), (KIND_PAYLOAD, b"x", 0, None),
            (KIND_PAYLOAD, b"x", 0, (account, b"\x01" * 31)), (KIND_PAYLOAD, b"x", 7, (account, digest)),
            (KIND_SESSION_INPUT, b"x", 0, None), (KIND_SESSION_INPUT, b"x", 7, (account, digest))):
        with pytest.raises(ValueError):
            seal(kind, plaintext, public_key, 1, 31337, pox, order_id, *(bound or (None, None)))
    assert len(seal(KIND_CHALLENGE, b"x" * 4096, public_key, 1, 31337, pox)) == HEADER + ENC + 4096 + 16


def test_the_held_cache_key_holds_the_kind_the_key_the_account_the_chain_the_pox_the_challenge_and_the_order():
    _, public_key, _ = trustedzone()
    base = SealOf(KIND_PAYLOAD, KeySet(1, public_key), 31337, "0x" + "5f" * 20, 0, "0x" + "b8" * 20, b"\x01" * 32)
    key = base.held_key(b"code")
    others = [base._replace(kind=KIND_INPUT), base._replace(key_set=KeySet(1, public_key[:-1] + b"\x00")),
              base._replace(account="0x" + "b9" * 20), base._replace(chain_id=31338),
              base._replace(pox="0x" + "60" * 20), base._replace(challenge_digest=b"\x02" * 32),
              base._replace(kind=KIND_SESSION_INPUT, order_id=7)]
    assert len({key} | {other.held_key(b"code") for other in others}) == len(others) + 1
    assert base.held_key(b"other code") != key
    assert key.startswith(base.reuse_prefix(b"code"))
    assert base._replace(challenge_digest=b"\x02" * 32).held_key(b"code").startswith(base.reuse_prefix(b"code"))


def test_the_prefixes_of_the_files_vectors_name_their_suite_and_session():
    vectors = spec("reserved-prefixes.json")["suitePrefix"]["vectors"]
    assert vectors
    for vector in vectors:
        assert suite_of(vector["text"]) == (vector["suite"], vector["session"]), vector["name"]


def test_the_runners_strings_name_suite_2_and_the_image_string_holds_no_key():
    assert suite_of(payload_string("bafkreicode", "00")) == (2, False)
    assert suite_of(input_string("bafkreiinput", "00", False)) == (2, False)
    assert suite_of(input_string("", "00", True)) == (2, True)
    assert payload_string("cid", "sum") == "v4:cid:sum" and input_string("", "sum", True) == "v4s::sum"
    image = image_string("QmImage", "etny-pynithy-testnet", "QmCompose", "bafkreichallenge")
    assert image == "v3:QmImage:etny-pynithy-testnet:QmCompose:bafkreichallenge:"
    assert image.split(":")[5] == ""


def test_the_digest_of_a_raw_cid_is_the_sha256_it_names():
    assert raw_cid_digest(cidv1_raw(b"a line")) == hashlib.sha256(b"a line").digest()
    for refused in ("", "QmImage", "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi",
                    cidv1_raw(b"a line").upper()):
        assert raw_cid_digest(refused) is None
