"""The reading of the stored object an output row of a suite-2 session points
to (pox-smart-contract-litvm spec/output-seal.json): the lower-case hex of
an envelope ECO2 to the result key of the order's challenge blob, sealed for
the order and the row's position:

    magic "ECO2" (4) | format 0x01 | kem_id 0x647a (2) | kdf_id 0x0002 (2)
    | aead_id 0x0002 (2) | mode 0x00 | orderId (8) | position (8)
    | encLen 1,120 (2) | ctLen (4) | enc (encLen) | ct (ctLen)

HPKE's base mode, one message: the KEM MLKEM768-X25519, the key schedule
over the 100-byte info of output_seal_info and AES-256-GCM with the
associated data of the header's 34 bytes, as result_seal.open_result opens
a result. The row's pointer names the object by the CID Kubo's add gives
its bytes (ipfs.unixfs_cid: one raw block up to 262,144 bytes, else a
balanced UnixFS tree)."""
import hmac
import struct
from typing import NamedTuple, Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import suite2_hpke, suite2_kem
from .ipfs import KIND_CIDV1_DAG_PB, KIND_CIDV1_RAW, cid_pointer, unixfs_cid
from .proof_tags import OrderOf
from .result_seal import BACK_MAX_BYTES, LOWER_HEX
from .task_digest import output_row_digest

OUTPUT_MAGIC = b"ECO2"
OUTPUT_FORMAT = 0x01
OUTPUT_HEADER_BYTES = 34
# The label of the info (spec proof-tags.json labels), with its 0x00.
OUTPUT_LABEL = b"ecld-s2-output-seal\x00"
# The most bytes of a stored object an output row names: the lower-case hex
# of an envelope of at most BACK_MAX_BYTES of plaintext (output-seal.json
# bounds).
OUTPUT_OBJECT_MAX_BYTES = 2 * (OUTPUT_HEADER_BYTES + suite2_kem.XWING_ENC_BYTES + BACK_MAX_BYTES + suite2_hpke.NT)
# The pointer kinds an output row's object is named by: a raw block, a
# UnixFS tree.
OBJECT_KINDS = (KIND_CIDV1_RAW, KIND_CIDV1_DAG_PB)


class ObjectRead(NamedTuple):
    """The reading of an output row's object: `why`, the first test it
    fails, or None; `plaintext`, the bytes of an object that opens, None for
    a row with no object."""
    why: Optional[str]
    plaintext: Optional[bytes] = None


def output_seal_info(chain_id: int, pox: str, header: bytes) -> bytes:
    """The info of the seal: the label, the chain id (32 bytes, unsigned
    big-endian), the PoX's address `pox` (20 bytes) and the envelope's bytes
    0 to 27: 100 bytes."""
    return OUTPUT_LABEL + int(chain_id).to_bytes(32, "big") + bytes.fromhex(pox[2:]) + bytes(header[:28])


def _form_stands(envelope: bytes) -> bool:
    if len(envelope) < OUTPUT_HEADER_BYTES or envelope[:4] != OUTPUT_MAGIC or envelope[4] != OUTPUT_FORMAT:
        return False
    kem_id, kdf_id, aead_id, mode = struct.unpack(">HHHB", envelope[5:12])
    return (kem_id == suite2_kem.KEM_MLKEM768_X25519 and kdf_id == suite2_hpke.KDF_HKDF_SHA384
            and aead_id == suite2_hpke.AEAD_AES_256_GCM and mode == suite2_hpke.MODE_BASE)


def read_output_object(row, stored: Optional[bytes], order_id: int, position: int, chain_id: int, pox: str,
                       seed: bytes, key: bytes, task_wallet: str) -> ObjectRead:
    """The reading of an output row's object (output-seal.json reader.tests
    c to l), after the row's own tests: `row` the row's reading
    (session_rows.read_output_row), `stored` the bytes served under its
    pointer (None where none were served), the order, the row's position,
    the chain and the PoX, the result key's `seed`
    (result_keys.RequestKeys.result_key_seed), the order's proof key `key`
    and the task wallet of the session's start. In the reader's order: a row
    whose digest is 32 zero bytes holds no object (no failure, no
    plaintext); pointerKind, a pointer kind other than 2 and 3; pointer,
    bytes that do not give the row's kind and digest by the pointer rule,
    none served among them (no answer yet); hex; form; orderId; position;
    lengths; aead, under the private key of `seed`
    (suite2_kem.KEM.result_key_pair); checksum, the output row's digest of
    the plaintext at `position` under `key` with the order's head
    (task_digest.output_row_digest) is the row's bytes 47 to 78, compared in
    constant time."""
    if not any(row.digest):
        return ObjectRead(None)
    if row.kind not in OBJECT_KINDS:
        return ObjectRead("pointerKind")
    if stored is None or cid_pointer(unixfs_cid(stored)) != (row.kind, bytes(row.digest)):
        return ObjectRead("pointer")
    stored = bytes(stored)
    if len(stored) % 2 or not LOWER_HEX.fullmatch(stored):
        return ObjectRead("hex")
    envelope = bytes.fromhex(stored.decode("ascii"))
    if not _form_stands(envelope):
        return ObjectRead("form")
    if int.from_bytes(envelope[12:20], "big") != int(order_id):
        return ObjectRead("orderId")
    if int.from_bytes(envelope[20:28], "big") != int(position):
        return ObjectRead("position")
    enc_len, ct_len = struct.unpack(">HI", envelope[28:34])
    if (enc_len != suite2_kem.XWING_ENC_BYTES or ct_len < suite2_hpke.NT
            or len(envelope) != OUTPUT_HEADER_BYTES + enc_len + ct_len):
        return ObjectRead("lengths")
    header = envelope[:OUTPUT_HEADER_BYTES]
    try:
        private_key, _ = suite2_kem.KEM.result_key_pair(seed)
        shared_secret = suite2_kem.KEM.decapsulate_xwing(
            private_key, envelope[OUTPUT_HEADER_BYTES:OUTPUT_HEADER_BYTES + enc_len])
        sealed_key, base_nonce = suite2_hpke.key_schedule(suite2_kem.KEM_MLKEM768_X25519, shared_secret,
                                                          output_seal_info(chain_id, pox, header))
        plaintext = AESGCM(sealed_key).decrypt(base_nonce, envelope[OUTPUT_HEADER_BYTES + enc_len:], header)
    except (InvalidTag, ValueError):
        return ObjectRead("aead")
    order = OrderOf(chain_id, pox, order_id, task_wallet)
    if not hmac.compare_digest(output_row_digest(key, order, position, plaintext), bytes(row.sha256)):
        return ObjectRead("checksum")
    return ObjectRead(None, plaintext)
