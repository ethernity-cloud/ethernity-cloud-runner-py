"""The key exchange of suite 2 the runner uses: two hybrid KEMs of
draft-ietf-hpke-pq-05, by the CG framework of draft-irtf-cfrg-hybrid-kems-12
with draft-irtf-cfrg-concrete-hybrid-kems.

- MLKEM1024-P384 (HPKE kem_id 0x0051), an enclave's suite-2 key, whose public
  key is the ML-KEM-1024 encapsulation key (1,568 bytes) and the uncompressed
  P-384 point (97). The runner encapsulates to it for every seal
  (encapsulate_hybrid): the ciphertext is the ML-KEM-1024 ciphertext (1,568
  bytes) and the sender's uncompressed P-384 point (97); the shared secret is
  SHA3-256 of the ML-KEM shared secret, the x-coordinate of the ECDH point,
  the sender's point, the recipient's point and the label "MLKEM1024-P384".
- MLKEM768-X25519 (kem_id 0x647a, X-Wing), the customer's result key, whose
  decapsulation key is a 32-byte seed: SHAKE-256 of the seed gives 96 bytes,
  d and z of ML-KEM-768's KeyGen_internal, then the X25519 private key. The
  public key is the ML-KEM-768 encapsulation key (1,184 bytes) and the X25519
  public key (32); a ciphertext is the ML-KEM-768 ciphertext (1,088 bytes) and
  the sender's X25519 share (32); the shared secret is SHA3-256 of the ML-KEM
  shared secret, the X25519 shared secret, the sender's share, the
  recipient's X25519 key and the label 0x5c2e2f2f5e5c.

The runner reaches both through the interface Suite2Kem:
encapsulate_hybrid(public_key), result_key_pair(seed) and
decapsulate_xwing(private_key, enc). PycaKem implements it over
pyca/cryptography (ML-KEM-1024 and ML-KEM-768 from 47.0.0, P-384 ECDH,
X25519); SHAKE-256 and SHA3-256 are hashlib's. The keyless tests of a P-384
point and of an ML-KEM encapsulation key (p384_point_valid,
mlkem_modulus_valid) are this module's own arithmetic.
"""

import hashlib
from typing import NamedTuple, Protocol, Tuple

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, mlkem, x25519

KEM_MLKEM1024_P384 = 0x0051
KEM_MLKEM768_X25519 = 0x647A

SEED_BYTES = 32
MLKEM1024_KEY_BYTES = 1568
MLKEM1024_CIPHERTEXT_BYTES = 1568
MLKEM768_KEY_BYTES = 1184
MLKEM768_CIPHERTEXT_BYTES = 1088
P384_POINT_BYTES = 97
X25519_BYTES = 32
# The public key and the ciphertext (enc) of each KEM.
HYBRID_PUBLIC_KEY_BYTES = MLKEM1024_KEY_BYTES + P384_POINT_BYTES
HYBRID_ENC_BYTES = MLKEM1024_CIPHERTEXT_BYTES + P384_POINT_BYTES
XWING_PUBLIC_KEY_BYTES = MLKEM768_KEY_BYTES + X25519_BYTES
XWING_ENC_BYTES = MLKEM768_CIPHERTEXT_BYTES + X25519_BYTES

HYBRID_LABEL = b"MLKEM1024-P384"
XWING_LABEL = bytes.fromhex("5c2e2f2f5e5c")

# P-384 (FIPS 186-5; SEC 2 secp384r1): the field prime and the coefficient b
# (a is -3).
P384_P = 2 ** 384 - 2 ** 128 - 2 ** 96 + 2 ** 32 - 1
P384_B = int("b3312fa7e23ee7e4988e056be3f82d19181d9c6efe8141120314088f5013875a"
             "c656398d8a2ed19d2a85c8edd3ec2aef", 16)
MLKEM_Q = 3329


def p384_point_valid(point: bytes) -> bool:
    """True when `point` is 97 bytes: 0x04 and two coordinates below the
    field prime of a point on P-384."""
    if len(point) != P384_POINT_BYTES or point[0] != 0x04:
        return False
    x = int.from_bytes(point[1:49], "big")
    y = int.from_bytes(point[49:], "big")
    if x >= P384_P or y >= P384_P:
        return False
    return (y * y - (x * x * x - 3 * x + P384_B)) % P384_P == 0


def mlkem_modulus_valid(key: bytes, k: int) -> bool:
    """FIPS 203 section 7.2's modulus check of an ML-KEM encapsulation key of
    rank `k` (3 for ML-KEM-768, 4 for ML-KEM-1024): ByteEncode12(ByteDecode12(
    key[0:384k])) is key[0:384k], every 12-bit coefficient below q = 3,329.
    The 32 bytes after them are not tested."""
    if len(key) < 384 * k:
        return False
    for i in range(0, 384 * k, 3):
        first = key[i] | ((key[i + 1] & 0x0F) << 8)
        second = (key[i + 1] >> 4) | (key[i + 2] << 4)
        if first >= MLKEM_Q or second >= MLKEM_Q:
            return False
    return True


def hybrid_shared_secret(pq_secret: bytes, ecdh_x: bytes, sender_point: bytes, recipient_point: bytes) -> bytes:
    """The MLKEM1024-P384 shared secret from its parts (the CG combiner)."""
    return hashlib.sha3_256(pq_secret + ecdh_x + sender_point + recipient_point + HYBRID_LABEL).digest()


def xwing_shared_secret(pq_secret: bytes, x25519_secret: bytes, sender_share: bytes, recipient_key: bytes) -> bytes:
    """The MLKEM768-X25519 shared secret from its parts (X-Wing's combiner)."""
    return hashlib.sha3_256(pq_secret + x25519_secret + sender_share + recipient_key + XWING_LABEL).digest()


def expand_xwing_seed(seed: bytes) -> Tuple[bytes, bytes]:
    """(the ML-KEM-768 seed d || z, the X25519 private key) of a 32-byte
    MLKEM768-X25519 decapsulation key: SHAKE-256 of the seed, 96 bytes.
    Raises ValueError for a seed of another length."""
    if len(seed) != SEED_BYTES:
        raise ValueError(f"an MLKEM768-X25519 decapsulation key is {SEED_BYTES} bytes")
    expanded = hashlib.shake_256(seed).digest(96)
    return expanded[:64], expanded[64:]


class Suite2Kem(Protocol):
    """The interface the runner's code reaches the KEMs through."""

    def encapsulate_hybrid(self, public_key: bytes) -> Tuple[bytes, bytes]:
        """(enc, shared secret) of an encapsulation to the 1,665-byte
        MLKEM1024-P384 public key `public_key`, its randomness from the
        platform's cryptographic source."""

    def result_key_pair(self, seed: bytes):
        """(private key, 1,216-byte public key) of the MLKEM768-X25519
        decapsulation key `seed`, 32 bytes."""

    def decapsulate_xwing(self, private_key, enc: bytes) -> bytes:
        """The 32-byte shared secret of the 1,120-byte MLKEM768-X25519
        ciphertext `enc` for `private_key`."""


class XWingPrivateKey(NamedTuple):
    """An MLKEM768-X25519 decapsulation key as PycaKem holds it: the
    ML-KEM-768 key, the X25519 key and the X25519 public key."""
    mlkem: object
    x25519: object
    x25519_public: bytes


class PycaKem:
    """Suite2Kem over pyca/cryptography."""

    def encapsulate_hybrid(self, public_key: bytes) -> Tuple[bytes, bytes]:
        public_key = bytes(public_key)
        if len(public_key) != HYBRID_PUBLIC_KEY_BYTES:
            raise ValueError(f"an MLKEM1024-P384 public key is {HYBRID_PUBLIC_KEY_BYTES} bytes")
        recipient_point = public_key[MLKEM1024_KEY_BYTES:]
        recipient = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP384R1(), recipient_point)
        pq_secret, pq_ciphertext = mlkem.MLKEM1024PublicKey.from_public_bytes(
            public_key[:MLKEM1024_KEY_BYTES]).encapsulate()
        ephemeral = ec.generate_private_key(ec.SECP384R1())
        sender_point = ephemeral.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        ecdh_x = ephemeral.exchange(ec.ECDH(), recipient)
        return (pq_ciphertext + sender_point,
                hybrid_shared_secret(pq_secret, ecdh_x, sender_point, recipient_point))

    def result_key_pair(self, seed: bytes):
        mlkem_seed, x25519_private = expand_xwing_seed(bytes(seed))
        mlkem_key = mlkem.MLKEM768PrivateKey.from_seed_bytes(mlkem_seed)
        x25519_key = x25519.X25519PrivateKey.from_private_bytes(x25519_private)
        x25519_public = x25519_key.public_key().public_bytes_raw()
        return (XWingPrivateKey(mlkem_key, x25519_key, x25519_public),
                mlkem_key.public_key().public_bytes_raw() + x25519_public)

    def decapsulate_xwing(self, private_key: XWingPrivateKey, enc: bytes) -> bytes:
        enc = bytes(enc)
        if len(enc) != XWING_ENC_BYTES:
            raise ValueError(f"an MLKEM768-X25519 ciphertext is {XWING_ENC_BYTES} bytes")
        sender_share = enc[MLKEM768_CIPHERTEXT_BYTES:]
        pq_secret = private_key.mlkem.decapsulate(enc[:MLKEM768_CIPHERTEXT_BYTES])
        x25519_secret = private_key.x25519.exchange(x25519.X25519PublicKey.from_public_bytes(sender_share))
        return xwing_shared_secret(pq_secret, x25519_secret, sender_share, private_key.x25519_public)


# The implementation the runner runs.
KEM = PycaKem()
