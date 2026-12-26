"""The keyed digests of a suite-2 order (spec proof-tags.json digest,
requestDigestKey, resultDigestKey): each the HMAC-SHA-256, all 32 bytes, of a
message that is its label and 0x00, its fields where it has any and the
plaintext's bytes, last; in a string, 64 lower-case hex digits.

- request_digest_key and result_digest_key: HKDF-SHA-256 of RFC 5869
  (proof_tags.hkdf_sha256) over the client challenge's bytes as
  proof_tags.proof_key takes them, a salt of 32 zero bytes and the info
  ecld-s2-request-digest-key or ecld-s2-result-digest-key and 0x00, 32 bytes.
  Neither digest key gives the other, the proof key or the client challenge.
- request_digest: the third field of a request's payload string and of its
  input string (reserved-prefixes.json requestStrings), under the request
  digest key over the role's label, 0x00 and the plaintext the envelope
  seals; no order and no request id stands in it.
- result_digest: field 2 of a result string (result-fields.json v6t.field2),
  under the result digest key over the order's head (proof_tags.order_head)
  with the label ecld-s2-result-digest and the result's bytes.
- output_row_digest and input_row_digest: an output row's bytes 47 to 78 and
  an input row's bytes 17 to 48 (session-rows.json layouts.outputV2,
  layouts.inputV2), under the order's proof key over the order's head with
  the label ecld-s2-output-digest or ecld-s2-input-digest, the row's position
  or seq (8 bytes, unsigned big-endian) and the plaintext.
- text_is_field2: whether a text is a result's field 2, for a party that holds
  the result digest key and the order's public values alone.
"""
import hmac
import re
from typing import Union

from .proof_tags import HASH_BYTES, OrderOf, hkdf_sha256, label_bytes, order_head, tag

REQUEST_DIGEST_KEY_LABEL = "ecld-s2-request-digest-key"
RESULT_DIGEST_KEY_LABEL = "ecld-s2-result-digest-key"
REQUEST_PAYLOAD_LABEL = "ecld-s2-request-payload-digest"
REQUEST_INPUT_LABEL = "ecld-s2-request-input-digest"
RESULT_DIGEST_LABEL = "ecld-s2-result-digest"
OUTPUT_DIGEST_LABEL = "ecld-s2-output-digest"
INPUT_DIGEST_LABEL = "ecld-s2-input-digest"
# The label of a request's digest by the role of its plaintext.
REQUEST_LABELS = {"payload": REQUEST_PAYLOAD_LABEL, "input": REQUEST_INPUT_LABEL}
# A digest in a string: 64 lower-case hex digits.
DIGEST_HEX = re.compile(r"[0-9a-f]{64}")
# A result digest key text_is_field2 takes as text, 64 hex digits with 0x
# before them or not, and an address it takes, 0x and 40 hex digits; the
# bounds of a chain id and of an order's id (32 and 8 bytes in a head).
KEY_HEX = re.compile(r"(?:0x)?([0-9a-fA-F]{64})")
ADDRESS_HEX = re.compile(r"0x[0-9a-fA-F]{40}")
CHAIN_ID_BOUND = 2 ** 256
ORDER_ID_BOUND = 2 ** 64


def _digest_key(client_challenge: str, label: str) -> bytes:
    return hkdf_sha256(client_challenge.encode("ascii"), bytes(HASH_BYTES), label_bytes(label), HASH_BYTES)[1]


def request_digest_key(client_challenge: str) -> bytes:
    """The request digest key of a request whose client challenge is
    `client_challenge` (its 64 hex digits as they stand)."""
    return _digest_key(client_challenge, REQUEST_DIGEST_KEY_LABEL)


def result_digest_key(client_challenge: str) -> bytes:
    """The result digest key of a request whose client challenge is
    `client_challenge` (its 64 hex digits as they stand)."""
    return _digest_key(client_challenge, RESULT_DIGEST_KEY_LABEL)


def request_digest_message(role: str, plaintext: bytes) -> bytes:
    """The message of a request's digest: the label of `role` ("payload" or
    "input"), 0x00 and the plaintext's bytes; the label and 0x00 alone for an
    empty plaintext. ValueError for another role."""
    label = REQUEST_LABELS.get(role)
    if label is None:
        raise ValueError(f"a request's digest is the payload's or the input's, not {role!r}'s")
    return label_bytes(label) + bytes(plaintext)


def request_digest(key: bytes, role: str, plaintext: bytes) -> bytes:
    """The digest of `plaintext` in a request's string under the request
    digest key `key`, `role` "payload" or "input" (request_digest_message)."""
    return tag(key, request_digest_message(role, plaintext))


def result_digest_message(order: OrderOf, plaintext: bytes) -> bytes:
    """The message of a result's digest: the head of `order` with the label
    ecld-s2-result-digest, 102 bytes, and the result's bytes."""
    return order_head(RESULT_DIGEST_LABEL, order) + bytes(plaintext)


def result_digest(key: bytes, order: OrderOf, plaintext: bytes) -> bytes:
    """The result's digest of `plaintext` under the result digest key `key`
    with the head of `order` (result_digest_message)."""
    return tag(key, result_digest_message(order, plaintext))


def output_row_digest_message(order: OrderOf, position: int, plaintext: bytes) -> bytes:
    """The message of an output row's digest: the head of `order` with the
    label ecld-s2-output-digest, the row's position (8 bytes) and the output's
    plaintext."""
    return order_head(OUTPUT_DIGEST_LABEL, order) + int(position).to_bytes(8, "big") + bytes(plaintext)


def output_row_digest(key: bytes, order: OrderOf, position: int, plaintext: bytes) -> bytes:
    """The output row's digest of `plaintext` at `position` under the order's
    proof key `key` (output_row_digest_message)."""
    return tag(key, output_row_digest_message(order, position, plaintext))


def input_row_digest_message(order: OrderOf, seq: int, plaintext: bytes) -> bytes:
    """The message of an input row's digest: the head of `order` with the
    label ecld-s2-input-digest, the row's seq (8 bytes) and the input's
    plaintext."""
    return order_head(INPUT_DIGEST_LABEL, order) + int(seq).to_bytes(8, "big") + bytes(plaintext)


def input_row_digest(key: bytes, order: OrderOf, seq: int, plaintext: bytes) -> bytes:
    """The input row's digest of `plaintext` at `seq` under the order's proof
    key `key` (input_row_digest_message)."""
    return tag(key, input_row_digest_message(order, seq, plaintext))


def _key_bytes(key: Union[str, bytes]) -> bytes:
    if isinstance(key, (bytes, bytearray)) and len(key) == HASH_BYTES:
        return bytes(key)
    match = KEY_HEX.fullmatch(key) if isinstance(key, str) else None
    if match is None:
        raise ValueError("a result digest key is 64 hex digits, 0x before them or not, or 32 bytes")
    return bytes.fromhex(match.group(1))


def _address(address: str, name: str) -> str:
    if not isinstance(address, str) or not ADDRESS_HEX.fullmatch(address):
        raise ValueError(f"{name} is an address, 0x and 40 hex digits, not {address!r}")
    return address


def _number(value: int, bound: int, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value < bound:
        raise ValueError(f"{name} is a whole number of 0 to {bound - 1}, not {value!r}")
    return value


def text_is_field2(text: Union[str, bytes], field2: str, result_digest_key: Union[str, bytes], chain_id: int,
                   pox: str, order_id: int, task_wallet: str) -> bool:
    """Whether `field2`, 64 lower-case hex digits, is the result's digest of
    `text` (a string's UTF-8 bytes, or bytes as they stand) under
    `result_digest_key` (64 hex digits, 0x before them or not, or 32 bytes)
    with the order's head: the chain id, the PoX, the order's id and the task
    wallet (sessionOf(orderId)'s, the signer of the stored transaction), each
    address 0x and 40 hex digits. The 32 bytes are compared in constant time.
    False for a field 2 of another form; ValueError for a key, an address or
    an id outside its form, TypeError for a text that is neither a string
    nor bytes. It needs no runner, no key ring and no chain, and answers the
    keyed form alone: a fixed text of result-fields.json v6t.field2.fixedTexts
    is told by its SHA-256, with no key."""
    key = _key_bytes(result_digest_key)
    order = OrderOf(_number(chain_id, CHAIN_ID_BOUND, "chain_id"), _address(pox, "pox"),
                    _number(order_id, ORDER_ID_BOUND, "order_id"), _address(task_wallet, "task_wallet"))
    if isinstance(text, str):
        data = text.encode("utf-8")
    elif isinstance(text, (bytes, bytearray)):
        data = bytes(text)
    else:
        raise TypeError(f"text_is_field2 takes a text as a string or bytes, not {type(text).__name__}")
    if not isinstance(field2, str) or not DIGEST_HEX.fullmatch(field2):
        return False
    return hmac.compare_digest(result_digest(key, order, data), bytes.fromhex(field2))
