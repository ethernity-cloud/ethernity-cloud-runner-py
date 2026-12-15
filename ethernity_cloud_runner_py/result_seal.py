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
result, whose SHA-256 is field 2 of the result string.
"""

import hashlib
import re
import struct

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import suite2_hpke, suite2_kem

MAGIC = b"ECR2"
FORMAT = 0x01
HEADER_BYTES = 26
# The label of the info (spec proof-tags.json labels), with its 0x00.
LABEL = b"ecld-s2-result-seal\x00"
# The reader's tests in their order; the first that fails is the refusal.
READER_TESTS = ("hex", "form", "orderId", "lengths", "aead", "checksum")
HEX_FORM = re.compile(r"(?:[0-9a-f]{2})*")


class ResultRefused(ValueError):
    """A result.txt that does not open for its order; `why` is the first
    test of READER_TESTS it fails."""

    def __init__(self, why: str) -> None:
        super().__init__(f"the result does not open ({why})")
        self.why = why


def result_info(chain_id: int, pox: str, header: bytes) -> bytes:
    """The info of the seal: the label, the chain id (32 bytes, unsigned
    big-endian), the PoX's address `pox` (20 bytes) and the envelope's bytes
    0 to 19: 92 bytes."""
    return LABEL + int(chain_id).to_bytes(32, "big") + bytes.fromhex(pox[2:]) + bytes(header[:20])


def open_result(result_txt: str, order_id: int, private_key, chain_id: int, pox: str, field2: str,
                kem=suite2_kem.KEM) -> bytes:
    """The plaintext of `result_txt` for order `order_id` on the PoX `pox` of
    chain `chain_id`, opened under `private_key`, a key of
    kem.result_key_pair, in the order of READER_TESTS: lower-case hex of
    whole bytes; the magic, the format, kem_id, kdf_id, aead_id and mode; the
    order; encLen 1,120, ctLen at least 16 and the envelope's length;
    decapsulation, the key schedule and the AEAD; the plaintext's SHA-256 as
    lower-case hex equal to `field2`. Raises ResultRefused at the first test
    that fails."""
    if not HEX_FORM.fullmatch(result_txt):
        raise ResultRefused("hex")
    envelope = bytes.fromhex(result_txt)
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
    if hashlib.sha256(plaintext).hexdigest() != field2:
        raise ResultRefused("checksum")
    return plaintext


def result_text(plaintext: bytes) -> str:
    """The task's result as the runner gives it, from the opened plaintext:
    its UTF-8 text. A plaintext that is not UTF-8 raises ResultRefused
    ("utf8"): the specification states the plaintext as the UTF-8 bytes of
    the result and gives a reader no end for other bytes."""
    try:
        return plaintext.decode("utf-8")
    except UnicodeDecodeError:
        raise ResultRefused("utf8") from None
