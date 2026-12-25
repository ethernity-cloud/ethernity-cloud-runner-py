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
- encapsulate_hybrid(public_key, randomness): an encapsulation with given
  randomness over mlkem_reference (FIPS 203 in pure Python, a byte copy of
  etny-pynithy ca1e78d v3/build/trustedzone/test/mlkem_reference.py), and
  GivenKem, the runner's KEM interface answering a given encapsulation, so a
  vector's envelope is sealed again by the runner's code;
  encapsulate_xwing(public_key, randomness) the same for MLKEM768-X25519, so
  a vector's output object is sealed again from its randomness.
- open_envelope: an enclave's opening of an ECE2 envelope the runner seals;
  read_blob: the grammar every reader applies to an opened challenge's text
  (spec challenge-blob.json); seal_result: a trustedzone's seal of an
  order's result to the result key.
"""
import base64
import hashlib
import re
from typing import NamedTuple, Optional, Tuple

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, mlkem, x25519
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from eth_utils import keccak

import mlkem_reference
from ethernity_cloud_runner_py import suite2_hpke
from ethernity_cloud_runner_py.challenge_blob import RESULT_KEY_BYTES, RESULT_KEY_KEM
from litvm_spec import SPEC_COMMIT, spec_or_skip

# The grammar of a two-field blob: the client challenge and the canonical padded base64 of the result key.
BLOB_FORM = re.compile(r"challenge=([0-9a-f]{64});resultkey=" + RESULT_KEY_KEM + r":([A-Za-z0-9+/=]{1624})")


def spec(name):
    """The parsed JSON of spec/<name> at SPEC_COMMIT; the test skips where
    neither a local copy nor a checkout holds the commit."""
    return spec_or_skip(name, SPEC_COMMIT)


def hexbytes(text: str) -> bytes:
    """The bytes of hex text, with or without 0x."""
    return bytes.fromhex(text[2:] if text.startswith("0x") else text)


def labelled_bytes(label: str, count: int) -> bytes:
    blocks, block, held = [], keccak(text=label), 0
    while held < count:
        blocks.append(block)
        held += len(block)
        block = keccak(block)
    return b"".join(blocks)[:count]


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


def encapsulate_hybrid(public_key: bytes, randomness: bytes):
    """(enc, shared secret) of MLKEM1024-P384 to `public_key` with the 80
    bytes `randomness`: the ML-KEM part's 32 (mlkem_reference), then the
    P-384 scalar's 48, unsigned big-endian."""
    recipient_point = bytes(public_key[1568:])
    pq_secret, pq_ciphertext = mlkem_reference.encaps(1024, bytes(public_key[:1568]), randomness[:32])
    ephemeral = ec.derive_private_key(int.from_bytes(randomness[32:80], "big"), ec.SECP384R1())
    sender_point = ephemeral.public_key().public_bytes(serialization.Encoding.X962,
                                                       serialization.PublicFormat.UncompressedPoint)
    ecdh_x = ephemeral.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP384R1(),
                                                                                       recipient_point))
    return (pq_ciphertext + sender_point,
            hashlib.sha3_256(pq_secret + ecdh_x + sender_point + recipient_point + b"MLKEM1024-P384").digest())


def encapsulate_xwing(public_key: bytes, randomness: bytes):
    """(enc, shared secret) of MLKEM768-X25519 to the 1,216-byte
    `public_key` with the 64 bytes `randomness`: the ML-KEM part's 32
    (mlkem_reference), then the X25519 private key's 32."""
    recipient = bytes(public_key[1184:])
    pq_secret, pq_ciphertext = mlkem_reference.encaps(768, bytes(public_key[:1184]), randomness[:32])
    ephemeral = x25519.X25519PrivateKey.from_private_bytes(bytes(randomness[32:64]))
    share = ephemeral.public_key().public_bytes_raw()
    x_secret = ephemeral.exchange(x25519.X25519PublicKey.from_public_bytes(recipient))
    return (pq_ciphertext + share,
            hashlib.sha3_256(pq_secret + x_secret + share + recipient + bytes.fromhex("5c2e2f2f5e5c")).digest())


class GivenKem:
    """The runner's KEM interface whose encapsulation gives `encapsulation`
    (enc, shared secret), so a seal of the runner's is made again with an
    envelope's own."""

    def __init__(self, encapsulation):
        self.encapsulation = encapsulation

    def encapsulate_hybrid(self, public_key):
        return self.encapsulation


def seal_result(plaintext: bytes, result_key: bytes, order_id: int, chain_id: int, pox: str) -> str:
    """result.txt as a trustedzone stores it: the lower-case hex of the ECR2
    envelope of `plaintext` sealed to the 1,216-byte MLKEM768-X25519 key
    `result_key` for `order_id`, over pyca/cryptography's ML-KEM-768 and
    X25519 with the X-Wing combiner written here from its text."""
    recipient = bytes(result_key[1184:])
    pq_secret, pq_ciphertext = mlkem.MLKEM768PublicKey.from_public_bytes(bytes(result_key[:1184])).encapsulate()
    ephemeral = x25519.X25519PrivateKey.generate()
    share = ephemeral.public_key().public_bytes_raw()
    x_secret = ephemeral.exchange(x25519.X25519PublicKey.from_public_bytes(recipient))
    shared_secret = hashlib.sha3_256(pq_secret + x_secret + share + recipient + bytes.fromhex("5c2e2f2f5e5c")).digest()
    enc = pq_ciphertext + share
    header = (b"ECR2\x01\x64\x7a\x00\x02\x00\x02\x00" + order_id.to_bytes(8, "big") + len(enc).to_bytes(2, "big")
              + (len(plaintext) + 16).to_bytes(4, "big"))
    info = b"ecld-s2-result-seal\x00" + chain_id.to_bytes(32, "big") + bytes.fromhex(pox[2:]) + header[:20]
    key, base_nonce = suite2_hpke.key_schedule(0x647A, shared_secret, info)
    return (header + enc + AESGCM(key).encrypt(base_nonce, plaintext, header)).hex()


def read_blob(text: str) -> Tuple[str, Optional[bytes]]:
    """(client challenge, result key) of an opened challenge's text: the 64 digits and the 1,216 bytes of a
    two-field blob, whose key is the canonical padded base64 of 1,216 bytes; for any other text the whole
    text and None, a challenge of one field read whole."""
    match = BLOB_FORM.fullmatch(text)
    if match is not None:
        encoded = match.group(2)
        try:
            key = base64.b64decode(encoded, validate=True)
        except ValueError:
            key = None
        if key is not None and len(key) == RESULT_KEY_BYTES and base64.b64encode(key).decode("ascii") == encoded:
            return match.group(1), key
    return text, None


def open_envelope(envelope: bytes, private: HybridPrivateKey, chain_id: int, pox: str, account=None,
                  challenge_digest=None) -> bytes:
    """The plaintext of an ECE2 envelope under `private`, with the info of
    the chain, the PoX and, for a payload and an input, the account and the
    challenge digest: one message for a challenge, chunk by chunk for the
    other kinds. Raises cryptography's InvalidTag where it does not open."""
    header, enc, body = envelope[:31], envelope[31:31 + 1665], envelope[31 + 1665:]
    info = (b"ecld-s2-seal\x00" + chain_id.to_bytes(32, "big") + bytes.fromhex(pox[2:]) + header[:25]
            + (bytes.fromhex(account[2:]) + challenge_digest if account is not None else b""))
    key, base_nonce = suite2_hpke.key_schedule(0x0051, hybrid_decapsulate(private, enc), info)
    aead = AESGCM(key)
    if header[12] == 0x01:
        return aead.decrypt(base_nonce, body, header)
    out, at, seq = b"", 0, 0
    while at < len(body):
        size = min(1048576 + 16, len(body) - at)
        last = at + size == len(body)
        out += aead.decrypt(suite2_hpke.message_nonce(base_nonce, seq), body[at:at + size],
                            header + bytes([1 if last else 0]))
        at, seq = at + size, seq + 1
    return out
