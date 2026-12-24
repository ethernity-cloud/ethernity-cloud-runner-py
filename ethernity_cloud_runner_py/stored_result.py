"""The stored result of an order (spec result-fields.json storedGrammar, v6t
and v6): the bytes a node adds with _addResultToOrderV2 and the PoX logs in
its OrderResult, read as the validators' members read them, byte for byte,
nothing trimmed and no byte after the transaction decoded:

    stored = "v3:" "0x" 1*( hexdig hexdig ) [ ":" rest ]

The hex run, lower-case and of at most MAX_TRANSACTION_BYTES bytes, is one
canonical RLP list of the nine items of a legacy transaction signed by the
task wallet over the call _addResultToOrder(uint256 orderId, string result);
the rest is the CID of the result's stored object (result.txt) where the
order stores one.

read_result reads a stored result for an order in the members' order: the
grammar, the order, the PoX the transaction is sent to and its chain (0
beside the network's), the signer (the task wallet the client challenge and
the result's field 3 derive), the form of a suite-2 result and its tag over
the pointer of the CID after the transaction, its twenty-two fields, then the
task code. The fields
of the result string are read by position: closing_position its fields 18
and 19 and run_block its field 20, on a suite-2 result of twenty-two fields
or more with its tag, and output_rows its fields 10, 9 and 15 on a result
that holds field 11, a plain task's and a session's.
"""
import base64
import re
from typing import List, NamedTuple, Optional, Tuple, Union

from eth_keys import keys
from eth_utils import keccak

from . import proof_tags
from .utils import generate_wallet

# What the grammar reads (storedGrammar.statuses).
DECODED = "decoded"
NOT_V3 = "notV3"
NO_TRANSACTION = "noTransaction"
OTHER_ORDER = "otherOrder"
NO_CODE = "noCode"
# The tests of read_result, in their order.
READ_TESTS = (NOT_V3, NO_TRANSACTION, OTHER_ORDER, "pox", "chain", "signer", "form", "tag", "fields", NO_CODE)
# The fields of a suite-2 result string the runner reads, its tag the last:
# a shorter one holds no run's block (v6.run.members absent).
RESULT_FIELDS = 22
MAX_TRANSACTION_BYTES = 4096
UINT64_MAX = 2 ** 64 - 1
SECP256K1_HALF_ORDER = 0x7fffffffffffffffffffffffffffffff5d576e7357a4501ddfe92f46681b20a0
# The selector of _addResultToOrder(uint256,string).
ADD_RESULT_SELECTOR = bytes.fromhex("14e9f384")
HEX_DIGITS = frozenset(b"0123456789abcdef")
DIGITS = frozenset("0123456789")
# The CID after the transaction: a CIDv1 of codec raw (kind 2) or dag-pb
# (kind 3) over sha2-256 in lower-case base32, 59 characters
# (session-rows.json pointerKinds).
CID_TEXT = re.compile(r"b[a-z2-7]{58}")
POINTER_KINDS = {0x55: 2, 0x70: 3}
# Field 20, the run's block, read from a suite-2 result of twenty-two fields
# or more with its tag; fields 18 and 19, the closing position, from one of
# twenty or more; field 11 the session's status, 0f on a plain task.
RUN_FIELD = 20
CLOSE_FIELDS = (18, 19)
CLOSING_READ_FIELDS = 20
SESSION_STATUS_FIELD = 11
PLAIN_STATUS = "0f"
# An order's output rows, a plain task's (result-fields.json
# v6.plainTaskRows, fields) and a session's alike: field 10 the count of its
# output rows, a plain decimal of at most 2^32 - 1; field 9 their head, 64
# lower-case hex digits; field 15 the time the last landed, a plain decimal
# of at most 2^64 - 1.
OUTPUTS_FIELD, OUTPUT_HEAD_FIELD, LANDED_AT_FIELD = 10, 9, 15
UINT32_MAX = 2 ** 32 - 1
HEAD_TEXT = re.compile(r"[0-9a-f]{64}")


class StoredRead(NamedTuple):
    """What the grammar reads from a stored result for an order: its status;
    for a transaction its order, its signer and its `to` (lower case, 0x;
    None for an empty to), its chain id (0 for v 27 or 28) and its result
    string; the task code where decoded; `rest`, the bytes after the
    transaction's colon, None where no colon follows it."""
    status: str
    order_id: Optional[int] = None
    code: Optional[int] = None
    signer: Optional[str] = None
    to: Optional[str] = None
    chain_id: Optional[int] = None
    result: Optional[str] = None
    rest: Optional[bytes] = None


def _rlp_item(b: bytes, at: int) -> Optional[tuple]:
    """(is_list, offset, length) of the RLP item of `b` at `at` in canonical
    form, None otherwise: the short form below 56 bytes, the long form with
    no leading zero byte from 56 on, and a single byte below 0x80 written as
    itself, never as a one-byte string."""
    if at >= len(b):
        return None
    c = b[at]
    if c < 0x80:
        return False, at, 1
    is_list = c >= 0xc0
    short = c - 0xc0 if is_list else c - 0x80
    if short <= 55:
        off, length = at + 1, short
        if not is_list and length == 1 and (off >= len(b) or b[off] < 0x80):
            return None
    else:
        n = short - 55
        if at + 1 + n > len(b) or b[at + 1] == 0:
            return None
        length = int.from_bytes(b[at + 1:at + 1 + n], "big")
        if length < 56 or length > len(b):
            return None
        off = at + 1 + n
    if off + length > len(b):
        return None
    return is_list, off, length


def _rlp_list_header(length: int) -> bytes:
    if length <= 55:
        return bytes([0xc0 + length])
    size = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0xf7 + len(size)]) + size


def _rlp_integer(value: int) -> bytes:
    data = value.to_bytes((value.bit_length() + 7) // 8, "big") if value else b""
    if len(data) == 1 and data[0] < 0x80:
        return data
    return bytes([0x80 + len(data)]) + data


def read_stored(stored: bytes, order_id: int) -> StoredRead:
    """What the grammar reads from the stored result `stored` (its bytes as
    the OrderResult log holds them) for order `order_id`: notV3 for bytes
    that do not begin v3:; noTransaction for bytes outside the grammar, or
    whose run is not one canonical RLP list of the nine items of a legacy
    transaction (to empty or 20 bytes; v, r and s of at most 8, 32 and 32
    bytes; v 27, 28 or 35 and above; s at most half the curve's order)
    signed over items 0 to 5 (with the chain id, 0 and 0 for EIP-155) and
    calling exactly _addResultToOrder(an order below 2^64, a valid UTF-8
    string); else otherOrder for another order, noCode where field 1 of the
    result string is not a run of ASCII digits, and decoded with that task
    code (at most 2^64 - 1)."""
    s = bytes(stored)
    if s[:3] != b"v3:":
        return StoredRead(NOT_V3)
    none = StoredRead(NO_TRANSACTION)
    if s[3:5] != b"0x":
        return none
    end = s.find(b":", 5)
    run = s[5:] if end < 0 else s[5:end]
    if len(run) % 2 or len(run) // 2 > MAX_TRANSACTION_BYTES or any(c not in HEX_DIGITS for c in run):
        return none
    raw = bytes.fromhex(run.decode("ascii"))
    top = _rlp_item(raw, 0)
    if top is None or not top[0] or top[1] + top[2] != len(raw):
        return none
    items = []
    at = top[1]
    while at < len(raw):
        item = _rlp_item(raw, at)
        if len(items) == 9 or item is None or item[0]:
            return none
        items.append(item)
        at = item[1] + item[2]
    if len(items) != 9:
        return none

    def item_bytes(i: int) -> bytes:
        return raw[items[i][1]:items[i][1] + items[i][2]]

    if items[3][2] not in (0, 20) or items[6][2] > 8 or items[7][2] > 32 or items[8][2] > 32:
        return none
    v = int.from_bytes(item_bytes(6), "big")
    r = int.from_bytes(item_bytes(7), "big")
    sig_s = int.from_bytes(item_bytes(8), "big")
    if v >= 35:
        chain_id, recid = (v - 35) // 2, (v - 35) % 2
        suffix = _rlp_integer(chain_id) + b"\x80\x80"
    elif v in (27, 28):
        chain_id, recid, suffix = 0, v - 27, b""
    else:
        return none
    if sig_s > SECP256K1_HALF_ORDER:
        return none
    body = raw[top[1]:items[5][1] + items[5][2]] + suffix
    digest = keccak(_rlp_list_header(len(body)) + body)
    try:
        signer = keys.Signature(vrs=(recid, r, sig_s)).recover_public_key_from_msg_hash(digest).to_address().lower()
    except Exception:
        return none
    data = item_bytes(5)
    if len(data) < 100 or data[:4] != ADD_RESULT_SELECTOR:
        return none
    called = int.from_bytes(data[4:36], "big")
    length = int.from_bytes(data[68:100], "big")
    if called > UINT64_MAX or int.from_bytes(data[36:68], "big") != 0x40 or length > len(data):
        return none
    if len(data) != 100 + -(-length // 32) * 32 or any(data[100 + length:]):
        return none
    try:
        text = data[100:100 + length].decode("utf-8")
    except UnicodeDecodeError:
        return none
    to = "0x" + item_bytes(3).hex() if items[3][2] else None
    rest = None if end < 0 else s[end + 1:]
    read = dict(order_id=called, signer=signer, to=to, chain_id=chain_id, result=text, rest=rest)
    if called != int(order_id):
        return StoredRead(OTHER_ORDER, **read)
    fields = text.split(":")
    if len(fields) < 2 or not fields[1] or any(c not in DIGITS for c in fields[1]):
        return StoredRead(NO_CODE, **read)
    return StoredRead(DECODED, code=min(int(fields[1]), UINT64_MAX), **read)


def stored_cid(rest: Optional[bytes]) -> Optional[str]:
    """The CID the rest after the transaction names: a CIDv1 of codec raw or
    dag-pb over sha2-256 in its canonical lower-case base32 spelling of 59
    characters, the bytes it decodes to encoded again being the text; None
    for any other rest and for none."""
    if rest is None:
        return None
    try:
        text = rest.decode("ascii")
    except UnicodeDecodeError:
        return None
    if not CID_TEXT.fullmatch(text):
        return None
    try:
        decoded = base64.b32decode(text[1:].upper() + "=" * (-len(text[1:]) % 8))
    except ValueError:
        return None
    if (len(decoded) != 36 or decoded[0] != 0x01 or decoded[1] not in POINTER_KINDS or decoded[2:4] != b"\x12\x20"
            or "b" + base64.b32encode(decoded).decode("ascii").lower().rstrip("=") != text):
        return None
    return text


def pointer_of(cid: Optional[str]) -> bytes:
    """The 33 bytes of the pointer of `cid` (stored_cid's): its kind (2 for a
    raw block, 3 for a dag-pb root) and its digest; proof_tags.NO_POINTER
    for none."""
    if cid is None:
        return proof_tags.NO_POINTER
    decoded = base64.b32decode(cid[1:].upper() + "=" * (-len(cid[1:]) % 8))
    return bytes([POINTER_KINDS[decoded[1]]]) + decoded[4:36]


class StoredResult(NamedTuple):
    """read_result's reading: `why`, the first test of READ_TESTS that
    fails, None where every one stands; the grammar's reading; the task code
    where every test stands; the CID of the result's stored object the
    stored result names (None where it names none)."""
    why: Optional[str]
    read: StoredRead
    code: Optional[int]
    cid: Optional[str]


def read_result(stored: bytes, order_id: int, chain_id: int, pox: str, client_challenge: str) -> StoredResult:
    """The reading of the stored result `stored` of order `order_id` on the
    PoX `pox` of chain `chain_id`, whose request's client challenge is
    `client_challenge`, in the order of READ_TESTS: the grammar (notV3,
    noTransaction); the order (otherOrder); the transaction's `to` the PoX,
    compared without case (pox); its chain id 0 or `chain_id` (chain); its
    signer the task wallet the client challenge and the result's field 3
    derive (signer); the result's form and its tag under the order's proof
    key over the pointer of the CID after the transaction (form, tag); at
    least RESULT_FIELDS fields (fields); its task code (noCode)."""
    read = read_stored(stored, order_id)
    cid = stored_cid(read.rest)
    if read.status in (NOT_V3, NO_TRANSACTION, OTHER_ORDER):
        return StoredResult(read.status, read, None, cid)
    if read.to is None or read.to != pox.lower():
        return StoredResult("pox", read, None, cid)
    if read.chain_id not in (0, int(chain_id)):
        return StoredResult("chain", read, None, cid)
    fields = read.result.split(":")
    wallet = generate_wallet(client_challenge, fields[3]) if len(fields) > 3 else None
    if not wallet or wallet.lower() != read.signer:
        return StoredResult("signer", read, None, cid)
    order = proof_tags.OrderOf(int(chain_id), pox, int(order_id), read.signer)
    why = proof_tags.v6t_check(read.result, proof_tags.proof_key(client_challenge), order, pointer_of(cid))
    if why is not None:
        return StoredResult(why, read, None, cid)
    if len(fields) < RESULT_FIELDS:
        return StoredResult("fields", read, None, cid)
    if read.status == NO_CODE:
        return StoredResult(NO_CODE, read, None, cid)
    return StoredResult(None, read, read.code, cid)


class FieldRefused(NamedTuple):
    """A field of the result string outside its form: its index and the
    test it fails (empty, leadingZero, notDigit, aboveMax; absent for a
    result too short to hold it; rowsWithoutBlock, sessionDisagrees,
    pairWithoutSession of the closing position)."""
    field: int
    why: str


def field_refusal(text: str, maximum: int = UINT64_MAX) -> Optional[str]:
    """The test plain decimal field `text` fails, None where it is one of at
    most `maximum`: empty; leadingZero (a 0 followed by anything); notDigit
    (a character other than 0 to 9); aboveMax."""
    if not text:
        return "empty"
    if text[0] == "0" and len(text) > 1:
        return "leadingZero"
    if any(c not in DIGITS for c in text):
        return "notDigit"
    if int(text) > maximum:
        return "aboveMax"
    return None


def closing_position(fields: List[str], session_request: bool) -> Union[None, tuple, FieldRefused]:
    """The closing position (closeBlock, closeRows) of the result whose
    fields are `fields`, on a session request or not (its metadata3 names a
    session): None for fewer than twenty fields and for the pair 0 and 0;
    else fields 18 and 19 plain decimal at most 2^64 - 1, field 11 a session
    status on a session request and 0f on another, closeBlock 0 only with
    closeRows 0, and no pair under 0f; FieldRefused for an invalid form."""
    if len(fields) < CLOSING_READ_FIELDS:
        return None
    for index in CLOSE_FIELDS:
        why = field_refusal(fields[index])
        if why:
            return FieldRefused(index, why)
    status = fields[SESSION_STATUS_FIELD]
    if (status == PLAIN_STATUS) == session_request:
        return FieldRefused(SESSION_STATUS_FIELD, "sessionDisagrees")
    close_block, close_rows = int(fields[18]), int(fields[19])
    if close_block == 0 and close_rows != 0:
        return FieldRefused(18, "rowsWithoutBlock")
    if status == PLAIN_STATUS and close_block != 0:
        return FieldRefused(SESSION_STATUS_FIELD, "pairWithoutSession")
    if close_block == 0:
        return None
    return close_block, close_rows


def output_rows(fields: List[str]) -> Optional[Tuple[Optional[int], Optional[str], Optional[int]]]:
    """(outputs counted, output head, landed at) of the result whose fields
    are `fields`, of every result that holds field 11, a plain task's (0f)
    and a session's status alike: fields 10, 9 and 15, each None where it is
    absent or outside its form; None for a result without field 11."""
    if len(fields) <= SESSION_STATUS_FIELD:
        return None

    def plain(index: int, maximum: int) -> Optional[int]:
        if len(fields) <= index or field_refusal(fields[index], maximum) is not None:
            return None
        return int(fields[index])

    head = fields[OUTPUT_HEAD_FIELD]
    return (plain(OUTPUTS_FIELD, UINT32_MAX), head if HEAD_TEXT.fullmatch(head) else None,
            plain(LANDED_AT_FIELD, UINT64_MAX))


def run_block(body: List[str]) -> Union[int, FieldRefused]:
    """Field 20, the number of the run's block, of the result whose body (the
    fields before a suite-2 result's tag) is `body`: 0 for no run;
    FieldRefused for a body of twenty fields or fewer, a suite-2 result of
    fewer than twenty-two (absent), and for a field outside the form of
    fields 15 to 19."""
    if len(body) <= RUN_FIELD:
        return FieldRefused(RUN_FIELD, "absent")
    why = field_refusal(body[RUN_FIELD])
    return FieldRefused(RUN_FIELD, why) if why else int(body[RUN_FIELD])
