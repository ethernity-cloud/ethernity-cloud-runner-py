"""The envelope ECE2 of a seal to an enclave's suite-2 key (spec
suite2-envelope.json), as the runner makes it for a request's challenge,
payload and input and for a session's inputs:

    magic "ECE2" (4) | format 0x01 | kem_id 0x0051 (2) | kdf_id 0x0002 (2)
    | aead_id 0x0002 (2) | mode 0x00 | kind | keyVersion (4) | orderId (8)
    | encLen 1,665 (2) | ctLen (4) | enc (encLen) | ct (ctLen)

HPKE's base mode with the KEM MLKEM1024-P384 of suite2_kem, the key schedule
of suite2_hpke over the info of seal_info, and AES-256-GCM (pyca/
cryptography's AESGCM). A challenge (kind 0x01) is one message, its
associated data the header. A payload (0x02), an input (0x03) and a session
input (0x04) are sealed in chunks of CHUNK_BYTES, the last of 1 to
CHUNK_BYTES bytes (an empty plaintext one empty chunk), chunk i under the
nonce base_nonce XOR i with the associated data of the header and one byte,
0x01 on the last chunk and 0x00 on every other.

A payload and an input are bound to the account that seals them and sends
the request, the chain and the PoX the request is sent to, and the request's
challenge (D304): their info carries the account and the SHA-256 digest the
request's challenge CID names. A challenge, a payload and an input name order
0; a session input names its order.
"""

import hashlib
import struct
from typing import NamedTuple, Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import suite2_hpke, suite2_kem
from .key_sets import KeySet

MAGIC = b"ECE2"
FORMAT = 0x01
HEADER_BYTES = 31
CHUNK_BYTES = 1048576
KIND_CHALLENGE = 0x01
KIND_PAYLOAD = 0x02
KIND_INPUT = 0x03
KIND_SESSION_INPUT = 0x04
CHUNKED_KINDS = (KIND_PAYLOAD, KIND_INPUT, KIND_SESSION_INPUT)
BOUND_KINDS = (KIND_PAYLOAD, KIND_INPUT)
# A challenge's plaintext is 1 to CHALLENGE_MAX_BYTES bytes.
CHALLENGE_MAX_BYTES = 4096
# The label of the info (spec proof-tags.json labels), with its 0x00.
SEAL_LABEL = b"ecld-s2-seal\x00"


def envelope_header(kind: int, key_version: int, order_id: int, ct_len: int) -> bytes:
    """The 31-byte header of an envelope of `kind` (mode 0x00)."""
    return MAGIC + struct.pack(">BHHHBBIQHI", FORMAT, suite2_kem.KEM_MLKEM1024_P384, suite2_hpke.KDF_HKDF_SHA384,
                               suite2_hpke.AEAD_AES_256_GCM, suite2_hpke.MODE_BASE, kind, key_version, order_id,
                               suite2_kem.HYBRID_ENC_BYTES, ct_len)


def seal_info(chain_id: int, pox: str, header: bytes, account: Optional[str] = None,
              challenge_digest: Optional[bytes] = None) -> bytes:
    """The info of a seal: the label, the chain id (32 bytes, unsigned
    big-endian), the PoX's address `pox` (20) and the header's bytes 0 to
    24: 90 bytes; for a payload and an input followed by the sealing account
    (20) and the digest of the request's challenge CID (32): 142 bytes."""
    info = SEAL_LABEL + int(chain_id).to_bytes(32, "big") + bytes.fromhex(pox[2:]) + bytes(header[:25])
    if account is not None:
        info += bytes.fromhex(account[2:]) + bytes(challenge_digest)
    return info


def seal(kind: int, plaintext: bytes, public_key: bytes, key_version: int, chain_id: int, pox: str,
         order_id: int = 0, account: Optional[str] = None, challenge_digest: Optional[bytes] = None,
         kem=suite2_kem.KEM) -> bytes:
    """The envelope of `plaintext` sealed as `kind` to the MLKEM1024-P384
    key `public_key` of key version `key_version`, for the PoX `pox` of chain
    `chain_id`: `order_id` the session's order for a session input and 0 for
    the other kinds, `account` and `challenge_digest` (32 bytes) given for a
    payload and an input alone. Raises ValueError for arguments of another
    form and for a challenge of no byte or above CHALLENGE_MAX_BYTES."""
    plaintext = bytes(plaintext)
    if kind not in (KIND_CHALLENGE,) + CHUNKED_KINDS:
        raise ValueError(f"the runner seals no envelope of kind {kind}")
    if (kind == KIND_SESSION_INPUT) != (order_id != 0):
        raise ValueError("a session input names its order, and an envelope of another kind order 0")
    if (kind in BOUND_KINDS) != (account is not None and challenge_digest is not None):
        raise ValueError("a payload and an input are bound to an account and a challenge digest, no other kind")
    if challenge_digest is not None and len(challenge_digest) != 32:
        raise ValueError("a challenge digest is 32 bytes")
    if kind == KIND_CHALLENGE and not 1 <= len(plaintext) <= CHALLENGE_MAX_BYTES:
        raise ValueError(f"a challenge is 1 to {CHALLENGE_MAX_BYTES} bytes")
    if kind in CHUNKED_KINDS:
        chunks = [plaintext[at:at + CHUNK_BYTES] for at in range(0, len(plaintext), CHUNK_BYTES)] or [b""]
    else:
        chunks = [plaintext]
    header = envelope_header(kind, key_version, order_id, len(plaintext) + suite2_hpke.NT * len(chunks))
    enc, shared_secret = kem.encapsulate_hybrid(public_key)
    key, base_nonce = suite2_hpke.key_schedule(
        suite2_kem.KEM_MLKEM1024_P384, shared_secret, seal_info(chain_id, pox, header, account, challenge_digest))
    aead = AESGCM(key)
    if kind not in CHUNKED_KINDS:
        return header + enc + aead.encrypt(base_nonce, plaintext, header)
    last = len(chunks) - 1
    return header + enc + b"".join(
        aead.encrypt(suite2_hpke.message_nonce(base_nonce, i), chunk, header + bytes([1 if i == last else 0]))
        for i, chunk in enumerate(chunks))


class SealOf(NamedTuple):
    """What an artefact of a request or of a session is sealed for: its kind
    (KIND_PAYLOAD, KIND_INPUT or KIND_SESSION_INPUT), the trustedzone's key
    set, the chain and the PoX, the order of a session input (0 for the
    other kinds), the sealing account of a payload and an input, and the
    digest of the request's challenge CID (None where the request's
    challenge is not known)."""
    kind: int
    key_set: KeySet
    chain_id: int
    pox: str
    order_id: int = 0
    account: Optional[str] = None
    challenge_digest: Optional[bytes] = None

    def envelope(self, plaintext: bytes, kem=suite2_kem.KEM) -> bytes:
        """`plaintext` sealed as this states (seal): bound to the account
        and the challenge digest for a payload and an input alone."""
        bound = self.kind in BOUND_KINDS
        return seal(self.kind, plaintext, self.key_set.public_key, self.key_set.key_version, self.chain_id,
                    self.pox, self.order_id, self.account if bound else None,
                    self.challenge_digest if bound else None, kem)

    def reuse_prefix(self, plaintext: bytes) -> str:
        """The first fields of held_key: the kind, the plaintext's SHA-256,
        the key's SHA-256, the account, the chain id and the PoX; a held
        artefact whose key begins so was sealed for the same enclave key,
        account, chain and PoX, for the challenge held with it."""
        return "|".join([str(self.kind), hashlib.sha256(plaintext).hexdigest(),
                         hashlib.sha256(self.key_set.public_key).hexdigest(), (self.account or "").lower(),
                         str(self.chain_id), self.pox.lower()]) + "|"

    def held_key(self, plaintext: bytes) -> str:
        """The held cache's key of `plaintext` sealed as this states
        (suite2-envelope.json binding.heldCache): reuse_prefix, then the
        challenge digest and the order."""
        digest = (self.challenge_digest or b"").hex()
        return f"{self.reuse_prefix(plaintext)}{digest}|{self.order_id}"
