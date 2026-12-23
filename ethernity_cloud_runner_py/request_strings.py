"""The strings of a suite-2 request and the reading of their prefixes (spec
reserved-prefixes.json suitePrefix, challenge-blob.json; MATCHING-DESIGN.md
D306).

- The image string (metadata1) keeps the prefix v3 and its six fields:
  `v3:<image hash>:<trustedzone>:<compose hash>:<challenge CID>:`, field 5
  empty: no key of the customer's rides on chain in suite 2.
- The payload string (metadata2) and the input string (metadata3) name suite
  2 by their prefix: `v4:` for a task, `v4s:` for the input string of a
  session.
- suite_of reads a string's prefix: `v`, a digit 3 to 9, then `:` or `s:`
  name the suite of the digit less 2, a session with `s:`; any other first
  bytes name suite 1 and no session. The bytes are compared as they stand.
- raw_cid_digest gives the SHA-256 digest a CIDv1 of one raw block names (the
  challenge CID), the digest a payload's and an input's seal is bound to,
  for a CID in its canonical spelling alone (challenge-binding.json
  rule.cidForm).
"""

import base64
import re
from typing import Optional, Tuple

SUITE = 2
PREFIX = f"v{SUITE + 2}"
SESSION_PREFIX = f"{PREFIX}s"
IMAGE_PREFIX = "v3"
# A CIDv1 of one raw block with a SHA-256 digest in lower-case base32: b and
# the base32 of 0x01 0x55 0x12 0x20 and the 32-byte digest, 59 characters,
# the two bits of the last character beyond the 36 bytes 0.
RAW_CID_FORM = re.compile(r"bafkrei[a-z2-7]{51}[aeimquy4]")
RAW_CID_PREFIX = bytes([0x01, 0x55, 0x12, 0x20])


# The prefixes of the statements a trustedzone or a probe key signs
# (reserved-prefixes.json prefixes): client data whose bytes begin with one
# is refused, and an order of such a payload or input ends under 6 or 7.
RESERVED_PREFIXES = ("ecld-handover-v2:", "etny-cu|", "etny-sw|", "etny-pb|")


def reserved_prefix(data: bytes) -> Optional[str]:
    """The reserved prefix `data`'s first bytes are, compared byte for byte
    and case-sensitive, nothing trimmed or decoded; None for none."""
    return next((p for p in RESERVED_PREFIXES if bytes(data).startswith(p.encode("utf-8"))), None)


def suite_of(text: str) -> Tuple[int, bool]:
    """(suite, session) a request string names by its prefix."""
    if len(text) >= 3 and text[0] == "v" and text[1] in "3456789":
        if text[2] == ":":
            return int(text[1]) - 2, False
        if text[2:4] == "s:":
            return int(text[1]) - 2, True
    return 1, False


def image_string(image_hash: str, trustedzone: str, compose_hash: str, challenge_cid: str) -> str:
    return f"{IMAGE_PREFIX}:{image_hash}:{trustedzone}:{compose_hash}:{challenge_cid}:"


def payload_string(cid: str, checksum: str) -> str:
    return f"{PREFIX}:{cid}:{checksum}"


def input_string(cid: str, checksum: str, session: bool) -> str:
    return f"{SESSION_PREFIX if session else PREFIX}:{cid}:{checksum}"


def raw_cid_digest(cid: str) -> Optional[bytes]:
    """The SHA-256 digest the CIDv1 of one raw block `cid` names, or None for
    a text of another form or spelling: the bytes it decodes to, encoded
    again, are the text."""
    if not RAW_CID_FORM.fullmatch(cid):
        return None
    decoded = base64.b32decode(cid[1:].upper() + "=" * (-len(cid[1:]) % 8))
    if decoded[:4] != RAW_CID_PREFIX or "b" + base64.b32encode(decoded).decode("ascii").lower().rstrip("=") != cid:
        return None
    return decoded[4:36]
