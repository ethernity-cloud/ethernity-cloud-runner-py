"""The tags of a suite-2 order (spec proof-tags.json): HMAC-SHA-256 under the
order's proof key, HKDF-SHA-256 of RFC 5869 over the client challenge's bytes
with a salt of 32 zero bytes. Each tag's message begins with the order's
head: its label and 0x00, the chain id (32 bytes, unsigned big-endian), the
PoX (20 raw bytes), the order (8 bytes) and the task wallet the order's start
names (20 raw bytes). The messages:

- the start's, the head of ecld-s2-start: 94 bytes (session-rows.json
  suite2Session.startTagRule);
- an input row's, the head of ecld-s2-input and the row's bytes 0 to 81: 176
  bytes (suite2Inputs.tagRule);
- an output row's, the head of ecld-s2-output, the row's position (8 bytes)
  and the row's bytes 0 to 86, its block among them, of a row of 119 bytes:
  190 bytes (layouts.outputTagRule);
- the result's, the head of ecld-s2-result, the SHA-256 of the result
  string's body (the string up to and without its last colon) and the
  pointer of the result's stored object (its kind, 1 byte, and its digest, 32
  bytes; NO_POINTER where none is stored): 160 bytes (result-fields.json
  v6t.tagRule).
"""
import hashlib
import hmac
import re
from typing import NamedTuple, Optional, Tuple

HASH_BYTES = 32
PROOF_KEY_LABEL = "ecld-s2-proof-key"
START_LABEL = "ecld-s2-start"
OUTPUT_LABEL = "ecld-s2-output"
RESULT_LABEL = "ecld-s2-result"
INPUT_LABEL = "ecld-s2-input"
# The pointer of a result that stores no object: 33 zero bytes.
NO_POINTER = bytes(33)
# The bytes of an output row (of 119) and of an input row (of 114) its tag
# covers.
OUTPUT_TAGGED_BYTES = 87
INPUT_TAGGED_BYTES = 82
TAG_HEX = re.compile(r"[0-9a-f]{64}")


class OrderOf(NamedTuple):
    """What the head of an order's tags names: the chain, the PoX the order's
    transactions are sent to, the order and the task wallet of its start."""
    chain_id: int
    pox: str
    order_id: int
    task_wallet: str


def label_bytes(label: str) -> bytes:
    """A label's ASCII bytes and 0x00."""
    return label.encode("ascii") + b"\x00"


def hkdf_sha256(ikm: bytes, salt: bytes, info: bytes, length: int) -> Tuple[bytes, bytes]:
    """(PRK, OKM) of HKDF-SHA-256 (RFC 5869): `length` bytes from `ikm`
    under `salt` and `info`."""
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    okm, block, counter = b"", b"", 1
    while len(okm) < length:
        block = hmac.new(prk, block + info + bytes([counter]), hashlib.sha256).digest()
        okm += block
        counter += 1
    return prk, okm[:length]


def proof_key(client_challenge: str) -> bytes:
    """The proof key of an order: 32 bytes of HKDF-SHA-256 over the client
    challenge's ASCII bytes (its 64 hex digits as they stand), a salt of 32
    zero bytes and the info ecld-s2-proof-key and 0x00."""
    return hkdf_sha256(client_challenge.encode("ascii"), bytes(HASH_BYTES), label_bytes(PROOF_KEY_LABEL),
                       HASH_BYTES)[1]


def _address(address: str) -> bytes:
    return bytes.fromhex(address[2:] if address.startswith(("0x", "0X")) else address)


def order_head(label: str, order: OrderOf) -> bytes:
    """The head of an order's tag message for `label`."""
    return (label_bytes(label) + int(order.chain_id).to_bytes(32, "big") + _address(order.pox)
            + int(order.order_id).to_bytes(8, "big") + _address(order.task_wallet))


def tag(key: bytes, message: bytes) -> bytes:
    """HMAC-SHA-256 of `message` under `key`, all 32 bytes."""
    return hmac.new(key, message, hashlib.sha256).digest()


def tag_verifies(key: bytes, message: bytes, given: bytes) -> bool:
    """Whether `given` is the tag of `message` under `key`, the 32 bytes
    compared in constant time."""
    return hmac.compare_digest(tag(key, message), bytes(given))


def start_tag_message(order: OrderOf) -> bytes:
    """The start's message: the head of ecld-s2-start, 94 bytes."""
    return order_head(START_LABEL, order)


def input_tag_message(order: OrderOf, row: bytes) -> bytes:
    """An input row's message: the head of ecld-s2-input and the row's bytes
    0 to 81, 176 bytes."""
    return order_head(INPUT_LABEL, order) + bytes(row[:INPUT_TAGGED_BYTES])


def output_tag_message(order: OrderOf, position: int, row: bytes) -> bytes:
    """An output row's message: the head of ecld-s2-output, the row's
    position (8 bytes) and its bytes 0 to 86, 190 bytes."""
    return order_head(OUTPUT_LABEL, order) + int(position).to_bytes(8, "big") + bytes(row[:OUTPUT_TAGGED_BYTES])


def result_tag_message(order: OrderOf, body: bytes, pointer: bytes) -> bytes:
    """The result's message: the head of ecld-s2-result, the SHA-256 of the
    body's bytes `body` and the 33 bytes of the stored object's pointer, 160
    bytes."""
    return order_head(RESULT_LABEL, order) + hashlib.sha256(body).digest() + bytes(pointer)


def v6t_check(result: str, key: bytes, order: OrderOf, pointer: bytes) -> Optional[str]:
    """The reading of a suite-2 result string (result-fields.json v6t
    readers): the first test that fails, "form" (field 0 does not end in t,
    or the last field is not 64 lower-case hex digits) or "tag" (the last
    field is not the tag of the body's UTF-8 bytes and `pointer` under
    `key`), or None."""
    fields = result.split(":")
    if len(fields) < 2 or not fields[0].endswith("t") or not TAG_HEX.fullmatch(fields[-1]):
        return "form"
    body = result[:result.rindex(":")].encode("utf-8")
    return None if tag_verifies(key, result_tag_message(order, body, pointer), bytes.fromhex(fields[-1])) else "tag"
