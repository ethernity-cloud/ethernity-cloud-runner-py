"""The test side's half of suite 2: what an enclave does with its suite-2 key,
which the runner never does, so that what the runner seals can be opened in a
test, and the readings of the specification's values. The vectors themselves
are read from pox-smart-contract-litvm spec/ at SPEC_COMMIT
(tests/litvm_spec.py).

- hybrid_key_pair(seed): an enclave's MLKEM1024-P384 key pair of its 32-byte
  seed (SHAKE-256 of the seed, 112 bytes: d and z of ML-KEM-1024's
  KeyGen_internal, then the P-384 scalar, unsigned big-endian), over
  pyca/cryptography; hybrid_decapsulate(private, enc) its shared secret, with
  the combiner written here from its text.
- labelled_bytes(label, count): the specification's bytes of a label,
  keccak256 of its UTF-8 bytes, then keccak256 of the hash before, chained.
"""
import hashlib
from typing import NamedTuple

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, mlkem
from eth_utils import keccak

from litvm_spec import SPEC_COMMIT, spec_or_skip


def spec(name):
    """The parsed JSON of spec/<name> at SPEC_COMMIT; the test skips where
    neither a local copy nor a checkout holds the commit."""
    return spec_or_skip(name, SPEC_COMMIT)


def hexbytes(text: str) -> bytes:
    """The bytes of hex text, with or without 0x."""
    return bytes.fromhex(text[2:] if text.startswith("0x") else text)


def labelled_bytes(label: str, count: int) -> bytes:
    out = b""
    block = keccak(text=label)
    while len(out) < count:
        out += block
        block = keccak(block)
    return out[:count]


class HybridPrivateKey(NamedTuple):
    mlkem: object
    p384: object
    point: bytes


def hybrid_key_pair(seed: bytes):
    expanded = hashlib.shake_256(seed).digest(112)
    mlkem_key = mlkem.MLKEM1024PrivateKey.from_seed_bytes(expanded[:64])
    p384_key = ec.derive_private_key(int.from_bytes(expanded[64:], "big"), ec.SECP384R1())
    point = p384_key.public_key().public_bytes(serialization.Encoding.X962,
                                               serialization.PublicFormat.UncompressedPoint)
    return HybridPrivateKey(mlkem_key, p384_key, point), mlkem_key.public_key().public_bytes_raw() + point


def key_set_value(public_key: bytes, key_version: int = 1) -> bytes:
    """An image's suite-2 key set of `public_key` at `key_version`: ECKS, form
    1, suite 2, the key version, kem_id 0x0051 and the key."""
    return b"ECKS\x01\x02" + key_version.to_bytes(4, "big") + b"\x00\x51" + public_key


def hybrid_parts(private: HybridPrivateKey, enc: bytes):
    """(ML-KEM shared secret, ECDH x-coordinate, the sender's point) of the
    1,665-byte ciphertext `enc` for `private`."""
    sender_point = bytes(enc[1568:])
    pq_secret = private.mlkem.decapsulate(bytes(enc[:1568]))
    sender = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP384R1(), sender_point)
    return pq_secret, private.p384.exchange(ec.ECDH(), sender), sender_point


def hybrid_decapsulate(private: HybridPrivateKey, enc: bytes) -> bytes:
    pq_secret, ecdh_x, sender_point = hybrid_parts(private, enc)
    return hashlib.sha3_256(pq_secret + ecdh_x + sender_point + private.point + b"MLKEM1024-P384").digest()
