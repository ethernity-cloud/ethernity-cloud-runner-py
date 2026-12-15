"""The client challenge of a suite-2 order and the line it is stored as.

- The blob (spec challenge-blob.json): the plaintext the runner seals as the
  challenge's envelope, `challenge=<64 lower-case hex digits>;resultkey=647a:
  <the canonical padded base64 of the 1,216-byte result key>`, 1,714 bytes.
  The challenge field is the runner's client challenge, the text the task
  wallet's derivation hashes first and whose bytes are the order's proof
  key's input; the result key is the public key of the MLKEM768-X25519 key
  pair the runner made for the request (suite2_kem), to which the
  trustedzone seals the order's result. read_blob is the grammar every reader
  applies to an opened challenge: a text that is exactly the grammar is a
  blob of two fields, any other text a challenge of one field, read whole.
- The line (spec challenge-line.json): the stored challenge is the envelope
  in the base64 of RFC 4648 section 4, padded and canonical, one line of at
  most LINE_MAX_BYTES bytes; field 4 of the request's image string names its
  CID.
"""

import base64
import re
from typing import Optional, Tuple

# HPKE's identifier of MLKEM768-X25519, the kem field of a result key.
RESULT_KEY_KEM = "647a"
RESULT_KEY_BYTES = 1216
CHALLENGE_FORM = re.compile(r"[0-9a-f]{64}")
BLOB_FORM = re.compile(r"challenge=([0-9a-f]{64});resultkey=" + RESULT_KEY_KEM + r":([A-Za-z0-9+/=]{1624})")
# The one bound of a stored challenge.
LINE_MAX_BYTES = 65536


def make_blob(client_challenge: str, result_key: bytes) -> str:
    """The two-field blob of `client_challenge` (64 lower-case hex digits) and
    the 1,216-byte result key `result_key`. Raises ValueError for a challenge
    or a key of another form."""
    if not CHALLENGE_FORM.fullmatch(client_challenge):
        raise ValueError("a client challenge of a blob is 64 lower-case hex digits")
    if len(result_key) != RESULT_KEY_BYTES:
        raise ValueError(f"a result key is {RESULT_KEY_BYTES} bytes")
    encoded = base64.b64encode(bytes(result_key)).decode("ascii")
    return f"challenge={client_challenge};resultkey={RESULT_KEY_KEM}:{encoded}"


def read_blob(text: str) -> Tuple[str, Optional[bytes]]:
    """(client challenge, result key) of an opened challenge's text: the 64
    digits and the 1,216 bytes of a two-field blob, whose key is the
    canonical padded base64 of 1,216 bytes; for any other text the whole
    text and None."""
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


def challenge_line(envelope: bytes) -> str:
    """The stored line of the challenge's envelope: its padded base64 of RFC
    4648 section 4. Raises ValueError for a line above LINE_MAX_BYTES."""
    line = base64.b64encode(bytes(envelope)).decode("ascii")
    if len(line) > LINE_MAX_BYTES:
        raise ValueError(f"a stored challenge is at most {LINE_MAX_BYTES} bytes, and this line is {len(line)}")
    return line
