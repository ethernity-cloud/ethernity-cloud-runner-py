"""The rows of a suite-2 session (pox-smart-contract-litvm spec/session-rows.json,
spec/matching.md section 20): the start's attestation, read by its DER
signature, its length and its tag; output rows of version 2 (119 bytes),
read by their length, their version and their tag at their position; the
order's input rows, read as the trustedzone reads them; the runner's input
rows of version 2 (114 bytes, 0x03 first) with their checksum, the input
row's digest of the input's plaintext (task_digest.input_row_digest), and
their tag, and its close row. No reader tests a row's signature: the PoX took
it over the row and the fold of the commits the row carries, which the
OutputRow log does not hold (signature.digestRule).

The order of a tag and of a row's digest is proof_tags.OrderOf (the chain,
the PoX, the order and the task wallet of the session's start); the heads are
bytes of 32."""
from typing import NamedTuple, Optional

from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from eth_abi import encode
from eth_utils import keccak, to_checksum_address

from . import proof_tags, task_digest

OUTPUT_ROW_BYTES = 119
# An output row's bytes 0 to 86, its fields, which its tag covers
# (layouts.outputTagRule).
OUTPUT_BODY_BYTES = proof_tags.OUTPUT_TAGGED_BYTES
INPUT_ROW_BYTES = 114
# An input row's bytes 0 to 81, which its tag covers (suite2Inputs.tagRule).
INPUT_BODY_BYTES = proof_tags.INPUT_TAGGED_BYTES
OUTPUT_ROW_VERSION = 0x02
INPUT_ROW_VERSION = 0x03
CLOSE_ROW_VERSION = 0x02
CLOSE_ROW_BYTES = (9, 13)
TAG_BYTES = 32
# session-rows.json outputStatus.
OUTPUT_STATUS = {0: "ok", 1: "late", 2: "error", 3: "save"}
# The statement form of a trustedzone's own statements
# (spec/reserved-prefixes.json statementForm): 0xFF, "ecld-stmt-1", 0x00.
STATEMENT_FORM = b"\xff" + b"ecld-stmt-1" + b"\x00"
# The label of a session's start head (session-rows.json heads.startRule).
START_HEAD_LABEL = "PoxSessions.start"


class OutputRead(NamedTuple):
    """The reading of an output row: `why`, the first test it fails
    (length, version, tag), or None and its fields: the ack and the block,
    ints of their 8 bytes; the status by OUTPUT_STATUS (status-<n> for
    another byte); the code; the pointer's kind and digest; its bytes 47 to
    78 (sha256): the output row's digest of its object's plaintext at its
    position (task_digest.output_row_digest), 32 zero bytes for a row with no
    object, on a save row the SHA-256 of its .commits object."""
    why: Optional[str]
    ack: Optional[int] = None
    status: Optional[str] = None
    code: Optional[int] = None
    kind: Optional[int] = None
    digest: Optional[bytes] = None
    sha256: Optional[bytes] = None
    block: Optional[int] = None


class InputRead(NamedTuple):
    """The reading of an input row: `kind` "input" (with seq, checksum,
    pointer_kind and digest), "close" (with depth, None in a row of 9
    bytes), or None with `why` (length, version, otherOrder, pointerKind,
    tag)."""
    kind: Optional[str]
    why: Optional[str] = None
    seq: Optional[int] = None
    checksum: Optional[bytes] = None
    pointer_kind: Optional[int] = None
    digest: Optional[bytes] = None
    depth: Optional[int] = None


def start_statement_bytes(order_id: int, task_wallet: str) -> bytes:
    """The statement of a start: STATEMENT_FORM and the UTF-8 of
    etny-sw|<order>|<task wallet in lower case>."""
    return STATEMENT_FORM + f"etny-sw|{int(order_id)}|{task_wallet.lower()}".encode("utf-8")


def _public_key(key_pem: str):
    """The public key of `key_pem`: a certificate's, else a public key's in
    PEM. ValueError where it gives none."""
    data = key_pem.encode("ascii")
    try:
        return x509.load_pem_x509_certificate(data).public_key()
    except ValueError:
        return serialization.load_pem_public_key(data)


def _der_verifies(key_pem: str, message: bytes, der: bytes) -> bool:
    """Whether `der` is an ECDSA signature (SHA-256, DER) over `message`
    under the key of `key_pem`, a certificate or a public key in PEM."""
    try:
        public = _public_key(key_pem)
        if not isinstance(public, ec.EllipticCurvePublicKey):
            return False
        public.verify(bytes(der), message, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, UnsupportedAlgorithm, ValueError, TypeError, AttributeError):
        return False


def start_check(attestation: bytes, key_pem: str, key: bytes, order: proof_tags.OrderOf) -> Optional[str]:
    """The first test a suite-2 start's attestation fails (session-rows.json
    suite2Starts), or None: der, the first 2 + DER[1] bytes verify as the
    trustedzone's signature of the start's statement under `key_pem` (an
    attestation of fewer than two bytes, a first byte other than 0x30, fewer
    bytes than 2 + DER[1] and a PEM that gives no key fail it); length, the
    attestation is exactly those bytes and TAG_BYTES; tag, those bytes are
    the start's tag under the proof key `key`."""
    attestation = bytes(attestation)
    der_bytes = 2 + attestation[1] if len(attestation) >= 2 and attestation[0] == 0x30 else 0
    if der_bytes == 0 or len(attestation) < der_bytes or not _der_verifies(
            key_pem, start_statement_bytes(order.order_id, order.task_wallet), attestation[:der_bytes]):
        return "der"
    if len(attestation) != der_bytes + TAG_BYTES:
        return "length"
    if not proof_tags.tag_verifies(key, proof_tags.start_tag_message(order), attestation[der_bytes:]):
        return "tag"
    return None


def read_output_row(row: bytes, position: int, key: bytes, order: proof_tags.OrderOf) -> OutputRead:
    """The reading of an output row of a suite-2 session at `position`
    (session-rows.json suite2Outputs, layouts.outputV2): its length, its
    version and its tag under `key` over the head of `order`, the position
    and its bytes 0 to 86, in that order."""
    row = bytes(row)
    if len(row) != OUTPUT_ROW_BYTES:
        return OutputRead("length")
    if row[0] != OUTPUT_ROW_VERSION:
        return OutputRead("version")
    if not proof_tags.tag_verifies(key, proof_tags.output_tag_message(order, position, row),
                                   row[OUTPUT_BODY_BYTES:]):
        return OutputRead("tag")
    return OutputRead(None, ack=int.from_bytes(row[1:9], "big"), status=OUTPUT_STATUS.get(row[9], f"status-{row[9]}"),
                      code=int.from_bytes(row[10:14], "big"), kind=row[14], digest=row[15:47], sha256=row[47:79],
                      block=int.from_bytes(row[79:87], "big"))


def read_input_row(row: bytes, key: bytes, order: proof_tags.OrderOf) -> InputRead:
    """The reading of an input row of a suite-2 session of `order`
    (session-rows.json suite2Inputs.readingRule): its first byte first, then
    its length, the order, the pointer kind (1 to 3) and the tag under `key`
    over the head of `order`."""
    row = bytes(row)
    order_id = int(order.order_id)
    if row[:1] == bytes([INPUT_ROW_VERSION]):
        if len(row) != INPUT_ROW_BYTES:
            return InputRead(None, "length")
        if int.from_bytes(row[9:17], "big") != order_id:
            return InputRead(None, "otherOrder")
        pointer_kind = row[49]
        if not 1 <= pointer_kind <= 3:
            return InputRead(None, "pointerKind")
        if not proof_tags.tag_verifies(key, proof_tags.input_tag_message(order, row), row[INPUT_BODY_BYTES:]):
            return InputRead(None, "tag")
        return InputRead("input", seq=int.from_bytes(row[1:9], "big"), checksum=row[17:49],
                         pointer_kind=pointer_kind, digest=row[50:82])
    if row[:1] == bytes([CLOSE_ROW_VERSION]):
        if len(row) not in CLOSE_ROW_BYTES:
            return InputRead(None, "length")
        if int.from_bytes(row[1:9], "big") != order_id:
            return InputRead(None, "otherOrder")
        return InputRead("close", depth=int.from_bytes(row[9:13], "big") if len(row) == 13 else None)
    return InputRead(None, "version")


def start_head(order: proof_tags.OrderOf, attestation: bytes) -> bytes:
    """The output head at a session's start: keccak256(abi.encode(
    "PoxSessions.start", chainId, pox, orderId, taskWallet,
    keccak256(attestation)))."""
    return keccak(encode(["string", "uint256", "address", "uint256", "address", "bytes32"],
                         [START_HEAD_LABEL, int(order.chain_id), to_checksum_address(order.pox), int(order.order_id),
                          to_checksum_address(order.task_wallet), keccak(bytes(attestation))]))


def fold_head(head: bytes, row: bytes) -> bytes:
    """A direction's head after `row`: keccak256(head || keccak256(row))."""
    return keccak(bytes(head) + keccak(bytes(row)))


def input_checksum(plaintext: bytes, seq: int, key: bytes, order: proof_tags.OrderOf) -> bytes:
    """The checksum of an input row of the runner, its bytes 17 to 48: the
    input row's digest of the input's plaintext at the row's seq under the
    order's proof key `key` with the head of `order`
    (task_digest.input_row_digest; session-rows.json layouts.inputV2). It is
    made here alone."""
    return task_digest.input_row_digest(key, order, seq, plaintext)


def input_row(seq: int, checksum: bytes, kind: int, digest: bytes, key: bytes, order: proof_tags.OrderOf) -> bytes:
    """The runner's input row of version 2: 0x03, seq (8), the order (8),
    the checksum of the input's plaintext at `seq` (32, input_checksum), the
    pointer kind and digest of its sealed object (1 and 32), and the row's
    tag under `key` (32): 114 bytes."""
    fields = (bytes([INPUT_ROW_VERSION]) + int(seq).to_bytes(8, "big") + int(order.order_id).to_bytes(8, "big")
              + bytes(checksum) + bytes([kind]) + bytes(digest))
    return fields + proof_tags.tag(key, proof_tags.input_tag_message(order, fields))


def close_row(order_id: int, depth: Optional[int] = None) -> bytes:
    """The close row: 0x02 and the order (8), followed by the landing depth
    (4) where one is named."""
    row = bytes([CLOSE_ROW_VERSION]) + int(order_id).to_bytes(8, "big")
    return row if depth is None else row + int(depth).to_bytes(4, "big")
