"""The opener of a suite-2 order's result (spec result-seal.json). The
trustedzone stores result.txt, the lower-case hex of the envelope ECR2, sealed
to the result key the runner put into the order's challenge
(challenge_blob):

    magic "ECR2" (4) | format 0x01 | kem_id 0x647a (2) | kdf_id 0x0002 (2)
    | aead_id 0x0002 (2) | mode 0x00 | orderId (8) | encLen 1,120 (2)
    | ctLen (4) | enc (encLen) | ct (ctLen)

HPKE's base mode, one message: the KEM MLKEM768-X25519 of suite2_kem, the key
schedule of suite2_hpke over the 92-byte info of result_info, AES-256-GCM
(pyca/cryptography's AESGCM) under the base nonce with the associated data of
the envelope's bytes 0 to 25. The plaintext is the UTF-8 bytes of the task's
result, the bytes field 2 of the result string is made over (result-fields.json
v6t.field2): their digest under the result digest key with the order's head
(task_digest.result_digest), or, of a text of result_report.FIXED_TEXTS the
trustedzone itself ended the order over, their SHA-256. The trustedzone takes
at most BACK_MAX_BYTES bytes of result from the securelock (handover.json
objects.backMaxBytes), so a result.txt holds at most RESULT_TXT_MAX_BYTES.
"""

import hashlib
import hmac
import re
import struct
from typing import Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import suite2_hpke, suite2_kem
from .ipfs import unixfs_cid
from .proof_tags import OrderOf
from .result_report import is_fixed_text
from .task_digest import DIGEST_HEX, result_digest

MAGIC = b"ECR2"
FORMAT = 0x01
HEADER_BYTES = 26
# The label of the info (spec proof-tags.json labels), with its 0x00.
LABEL = b"ecld-s2-result-seal\x00"
LOWER_HEX = re.compile(rb"[0-9a-f]*")
BACK_MAX_BYTES = 8388608
RESULT_TXT_MAX_BYTES = 2 * (HEADER_BYTES + suite2_kem.XWING_ENC_BYTES + BACK_MAX_BYTES + suite2_hpke.NT)


class ResultRefused(ValueError):
    """A result.txt that does not open for its order; `why` is the first
    test of open_result it fails (spec result-seal.json reader.tests), a
    failure of pointer no answer yet."""

    def __init__(self, why: str) -> None:
        super().__init__(f"the result does not open ({why})")
        self.why = why


def result_info(chain_id: int, pox: str, header: bytes) -> bytes:
    """The info of the seal: the label, the chain id (32 bytes, unsigned
    big-endian), the PoX's address `pox` (20 bytes) and the envelope's bytes
    0 to 19: 92 bytes."""
    return LABEL + int(chain_id).to_bytes(32, "big") + bytes.fromhex(pox[2:]) + bytes(header[:20])


def _field2_holds(plaintext: bytes, field2: str, result_digest_key: bytes, order: OrderOf,
                  code: Optional[int]) -> bool:
    """The test checksum of open_result."""
    if not isinstance(field2, str) or not DIGEST_HEX.fullmatch(field2):
        return False
    given = bytes.fromhex(field2)
    if hmac.compare_digest(result_digest(result_digest_key, order, plaintext), given):
        return True
    if code is None:
        return False
    try:
        text = plaintext.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return is_fixed_text(text, code) and hmac.compare_digest(hashlib.sha256(plaintext).digest(), given)


def open_result(result_txt: bytes, cid: str, order_id: int, private_key, chain_id: int, pox: str, field2: str,
                result_digest_key: bytes, task_wallet: str, code: Optional[int], kem=suite2_kem.KEM) -> str:
    """The text of the bytes `result_txt` read where the stored result of
    order `order_id` on the PoX `pox` of chain `chain_id` names the CID
    `cid`, opened under `private_key`, a key of kem.result_key_pair, by its
    tests in this order (pointer, hex, form, orderId, lengths, aead,
    checksum, utf8): the bytes give `cid` by the pointer rule
    (ipfs.unixfs_cid); lower-case hex of whole bytes; the magic, the format,
    kem_id, kdf_id, aead_id and mode; the order; encLen 1,120, ctLen at least
    16 and the envelope's length; decapsulation, the key schedule and the
    AEAD; `field2` is 64 lower-case hex digits whose 32 bytes are the
    result's digest of the plaintext under `result_digest_key` with the
    order's head, `task_wallet` its task wallet (task_digest.result_digest),
    compared in constant time, or, where `code` (the stored result's task
    code, None where its reading holds none) is not None, the plaintext is
    the text of an entry of result_report.FIXED_TEXTS under `code`
    (result_report.is_fixed_text) and `field2` its SHA-256; the plaintext
    UTF-8, a byte order mark a character of it. Raises ResultRefused at the
    first test that fails."""
    result_txt = bytes(result_txt)
    if unixfs_cid(result_txt) != cid:
        raise ResultRefused("pointer")
    if len(result_txt) % 2 or not LOWER_HEX.fullmatch(result_txt):
        raise ResultRefused("hex")
    envelope = bytes.fromhex(result_txt.decode("ascii"))
    if len(envelope) < HEADER_BYTES or envelope[:4] != MAGIC or envelope[4] != FORMAT:
        raise ResultRefused("form")
    kem_id, kdf_id, aead_id, mode = struct.unpack(">HHHB", envelope[5:12])
    if (kem_id != suite2_kem.KEM_MLKEM768_X25519 or kdf_id != suite2_hpke.KDF_HKDF_SHA384
            or aead_id != suite2_hpke.AEAD_AES_256_GCM or mode != suite2_hpke.MODE_BASE):
        raise ResultRefused("form")
    if int.from_bytes(envelope[12:20], "big") != int(order_id):
        raise ResultRefused("orderId")
    enc_len, ct_len = struct.unpack(">HI", envelope[20:26])
    if (enc_len != suite2_kem.XWING_ENC_BYTES or ct_len < suite2_hpke.NT
            or len(envelope) != HEADER_BYTES + enc_len + ct_len):
        raise ResultRefused("lengths")
    header = envelope[:HEADER_BYTES]
    try:
        shared_secret = kem.decapsulate_xwing(private_key, envelope[HEADER_BYTES:HEADER_BYTES + enc_len])
        key, base_nonce = suite2_hpke.key_schedule(
            suite2_kem.KEM_MLKEM768_X25519, shared_secret, result_info(chain_id, pox, header))
        plaintext = AESGCM(key).decrypt(base_nonce, envelope[HEADER_BYTES + enc_len:], header)
    except (InvalidTag, ValueError):
        raise ResultRefused("aead") from None
    if not _field2_holds(plaintext, field2, result_digest_key, OrderOf(chain_id, pox, order_id, task_wallet), code):
        raise ResultRefused("checksum")
    try:
        return plaintext.decode("utf-8")
    except UnicodeDecodeError:
        raise ResultRefused("utf8") from None
