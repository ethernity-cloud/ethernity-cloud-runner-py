"""The client challenge of a task and the envelope it is sealed in.

The challenge is CLIENT_CHALLENGE_BYTES bytes from the operating system's
CSPRNG (secrets), written as lowercase hex; the trustedzone derives the task
wallet's key from it and its enclave challenge. The envelope crypto.encrypt
seals it in opens with the trustedzones' algorithm (etny-pynithy
etny_crypto.py encrypted_data_from_base64_json and decrypt_ecc, etny-nodenithy
etny_crypto.js decrypt_ecc), reimplemented here over PyCryptodome's P-384
arithmetic: the ephemeral point (x, y) read as hex and refused off the curve,
the shared point the ephemeral point times the enclave's scalar, the AES-256
key the SHA-256 of the shared point's decimal x and y, AES-GCM with the
envelope's nonce and tag.

No chain and no intake: the contract and the receipt are stand-ins
(test_pending_blobs._runner) and the seal of create_task is a recorder."""
import base64
import binascii
import datetime
import hashlib
import json
import random
import re
import secrets

import pytest
from Crypto.Cipher import AES
from Crypto.PublicKey import ECC
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from eth_account import Account

from ethernity_cloud_runner_py import runner as runner_module
from ethernity_cloud_runner_py import utils as utils_module
from ethernity_cloud_runner_py.crypto import encrypt
from ethernity_cloud_runner_py.errors import FeeCeilingError
from ethernity_cloud_runner_py.utils import CLIENT_CHALLENGE_BYTES, generate_client_challenge, generate_wallet

from test_ipfs_client import post_answering
from test_pending_blobs import _refused, _runner

CHALLENGE = re.compile(r"[0-9a-f]{64}")


# ---- the challenge ----

def test_the_challenge_is_32_bytes_written_as_64_lowercase_hex_characters():
    assert CLIENT_CHALLENGE_BYTES == 32
    challenge = generate_client_challenge()
    assert CHALLENGE.fullmatch(challenge), challenge


def test_two_challenges_differ():
    assert generate_client_challenge() != generate_client_challenge()


def test_the_challenge_is_drawn_from_secrets(monkeypatch):
    monkeypatch.setattr(secrets, "token_hex", lambda nbytes: "ab" * nbytes)
    assert generate_client_challenge() == "ab" * 32


def test_the_challenge_does_not_follow_the_random_module(monkeypatch):
    """Every draw of the random module is a constant: the challenges still differ, and neither the
    utils nor the runner module holds the random module."""
    for name, constant in [("random", lambda: 0.0), ("getrandbits", lambda k: 0),
                           ("randrange", lambda *a, **kw: 0), ("randint", lambda a, b: a),
                           ("choice", lambda seq: seq[0]), ("choices", lambda population, *a, k=1, **kw: [population[0]] * k),
                           ("sample", lambda population, k, **kw: list(population)[:k]),
                           ("randbytes", lambda n: bytes(n))]:
        monkeypatch.setattr(random, name, constant)
    first, second = generate_client_challenge(), generate_client_challenge()
    assert CHALLENGE.fullmatch(first) and CHALLENGE.fullmatch(second)
    assert first != second
    assert not hasattr(utils_module, "random")
    assert not hasattr(runner_module, "random")


def test_each_task_seals_a_challenge_of_its_own_of_64_lowercase_hex_characters(monkeypatch, tmp_path):
    """create_task seals the challenge it holds first; the request is refused, so nothing is posted."""
    sealed = []
    monkeypatch.setattr(runner_module, "encrypt",
                        lambda plaintext, certificate: sealed.append(plaintext) or b"sealed:" + plaintext)
    monkeypatch.setenv("ETHERNITY_CLOUD_HELD_DIR", str(tmp_path / "held"))
    calls = post_answering(monkeypatch)
    runner = _runner(_refused)
    challenges = []
    for _ in range(2):
        sealed.clear()
        with pytest.raises(FeeCeilingError):
            runner.create_task("code")
        assert sealed[0] == runner.challenge_hash
        challenges.append(runner.challenge_hash)
    assert all(re.fullmatch(rb"[0-9a-f]{64}", challenge) for challenge in challenges), challenges
    assert challenges[0] != challenges[1]
    assert calls == []


def test_the_task_wallet_of_a_64_character_challenge_is_the_trustedzones():
    """generate_wallet derives the address etny-pynithy's get_wallet_address derives: the key is the
    SHA-256 of the lowercase hex SHA-256 of the challenge followed by the enclave challenge."""
    challenge, enclave_challenge = generate_client_challenge(), "abcdefghijklmnopqrst"
    inner = hashlib.sha256((challenge + enclave_challenge).encode()).hexdigest()
    key = hashlib.sha256(inner.encode()).hexdigest()
    assert generate_wallet(challenge, enclave_challenge) == Account.from_key(key).address


# ---- the envelope ----

def _trustedzone_key():
    """The scalar of a P-384 key and a self-signed certificate over it, the form in which the image
    registry publishes a trustedzone's key."""
    key = ec.generate_private_key(ec.SECP384R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "trustedzone")])
    start = datetime.datetime(2025, 1, 1, tzinfo=datetime.timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                   .public_key(key.public_key()).serial_number(1)
                   .not_valid_before(start).not_valid_after(start + datetime.timedelta(days=3650))
                   .sign(key, hashes.SHA256()))
    return key.private_numbers().private_value, certificate.public_bytes(serialization.Encoding.PEM).decode()


def _members(envelope: bytes) -> dict:
    return json.loads(base64.b64decode(envelope, validate=True).decode("utf-8"))


def _open(envelope: bytes, scalar: int) -> bytes:
    """The trustedzones' opening of `envelope` with the enclave's `scalar`."""
    members = _members(envelope)
    point = ECC.EccPoint(int(members["x"], 16), int(members["y"], 16), curve="P-384")
    shared = point * scalar
    key = hashlib.sha256((str(int(shared.x)) + str(int(shared.y))).encode()).digest()
    cipher = AES.new(key, AES.MODE_GCM, nonce=binascii.unhexlify(members["nonce"]))
    return cipher.decrypt_and_verify(binascii.unhexlify(members["ciphertext"]),
                                     binascii.unhexlify(members["authTag"]))


def test_an_envelope_the_runner_seals_opens_with_the_trustedzones_algorithm():
    scalar, certificate = _trustedzone_key()
    challenge = generate_client_challenge().encode("utf-8")
    envelope = encrypt(challenge, certificate)
    assert _open(envelope, scalar) == challenge


def test_the_envelope_keeps_its_form():
    """Base64 over the JSON of ciphertext, nonce, authTag, x and y: the ciphertext as long as the
    challenge, a 16-byte nonce (the width the validators' open_with takes besides 12) and a 16-byte
    tag in lowercase hex, the ephemeral point's coordinates as 0x-prefixed hex on P-384."""
    _, certificate = _trustedzone_key()
    challenge = generate_client_challenge().encode("utf-8")
    members = _members(encrypt(challenge, certificate))
    assert list(members) == ["ciphertext", "nonce", "authTag", "x", "y"]
    assert re.fullmatch(r"[0-9a-f]{128}", members["ciphertext"]), members["ciphertext"]
    assert re.fullmatch(r"[0-9a-f]{32}", members["nonce"]), members["nonce"]
    assert re.fullmatch(r"[0-9a-f]{32}", members["authTag"]), members["authTag"]
    for coordinate in ("x", "y"):
        assert re.fullmatch(r"0x[0-9a-f]{1,96}", members[coordinate]), members[coordinate]
    ECC.EccPoint(int(members["x"], 16), int(members["y"], 16), curve="P-384")


def test_a_tampered_envelope_does_not_open():
    scalar, certificate = _trustedzone_key()
    members = _members(encrypt(generate_client_challenge().encode("utf-8"), certificate))
    members["ciphertext"] = ("0" if members["ciphertext"][0] != "0" else "1") + members["ciphertext"][1:]
    with pytest.raises(ValueError):
        _open(base64.b64encode(json.dumps(members).encode("utf-8")), scalar)
