"""The form of an entry of the runner's key store: the keys of one request (its
client challenge and its result key's seed), sealed under a key made from the
wallet's signature over a fixed text, or not sealed.

The text (seal_text), LF line ends and none at its end, the account in lower
case, is signed by the wallet with EIP-191's personal_sign; a signature is 65
bytes, r, s and v (27, 28, 0 or 1), and recovers to the account. The entry's
key is HKDF-SHA-256 (RFC 5869) of r || s, s the lower of s and n - s, under
the entry's salt and the info "ecld-result-key-file-1", 0x00 and the
account's 20 bytes: 32 bytes.

An entry is the lower-case hex, with no line end, of:

    offset  bytes
    0       4   "ECRK"
    4       1   the form, 0x01
    5       1   0x01 sealed by a wallet's signature, 0x00 not sealed
    6       20  the account
    26      32  the salt (sealed alone)
    58      12  the nonce (sealed alone)
    70      80  AES-256-GCM of the client challenge (its 64 hex digits as 32
                bytes) and the seed (32), the tag behind; associated data the
                bytes 0 to 69 and the digest of the request's challenge CID

150 bytes sealed. Not sealed, the bytes 0 to 25, then the challenge and the
seed: 90 bytes. A reader takes one line end behind the hex (a text an editor
saved) and nothing else.
"""
import re
import secrets
from typing import NamedTuple, Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from eth_account import Account
from eth_account.messages import encode_defunct

from .proof_tags import hkdf_sha256

MAGIC = b"ECRK"
FORM = 0x01
SEALED, NOT_SEALED = 0x01, 0x00
INFO_LABEL = b"ecld-result-key-file-1\x00"
HEADER_BYTES = 70
SEALED_BYTES = 150
NOT_SEALED_BYTES = 90
SIGNATURE_BYTES = 65
SIGNATURE_V = (27, 28, 0, 1)
SECP256K1_ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
ENTRY_TEXT = re.compile(r"(?:[0-9a-f]{2})+")
OTHER_ACCOUNT = "This entry is sealed for the wallet {entry}; this runner holds {runner}."
NOT_OPENED = "The wallet's signature does not open this entry."


class EntryRefused(ValueError):
    """An entry that does not open: why, in the words the customer is told."""


class EntryKeys(NamedTuple):
    """What an entry holds: its account (0x and lower case), the client
    challenge (64 lower-case hex digits) and the result key's 32-byte seed,
    and whether it is sealed."""
    account: str
    client_challenge: str
    result_key_seed: bytes
    sealed: bool


def seal_text(account: str) -> str:
    """The text the wallet `account` signs, its signature the secret of its
    entries."""
    return ("Ethernity Cloud result keys, version 1\n\nThis signature unlocks the keys that open your task results. "
            "It sends no transaction and costs no gas. Give it only to an application you trust with your results."
            f"\n\nAccount: {account.lower()}")


def signature_secret(signature: bytes, account: str) -> bytes:
    """r || s of a signature of seal_text(account), s the lower of s and n -
    s: 64 bytes. EntryRefused for a signature of another length, of another
    v, or that recovers to another account."""
    signature = bytes(signature)
    if len(signature) != SIGNATURE_BYTES or signature[64] not in SIGNATURE_V:
        raise EntryRefused(f"The wallet's signature is not 65 bytes of r, s and v: {len(signature)} bytes.")
    v = signature[64] if signature[64] >= 27 else signature[64] + 27
    try:
        signer = Account.recover_message(encode_defunct(text=seal_text(account)),
                                         signature=signature[:64] + bytes([v]))
    except Exception as error:
        raise EntryRefused(f"The wallet's signature recovers to no account ({error}).") from error
    if signer.lower() != account.lower():
        raise EntryRefused(f"The wallet's signature is of the account {signer.lower()}, not {account.lower()}.")
    s = int.from_bytes(signature[32:64], "big")
    return signature[:32] + min(s, SECP256K1_ORDER - s).to_bytes(32, "big")


def entry_key(secret: bytes, salt: bytes, account: str) -> bytes:
    """The key of an entry: HKDF-SHA-256 of `secret` (signature_secret)
    under `salt`, the info INFO_LABEL and the account's 20 bytes, 32 bytes."""
    return hkdf_sha256(bytes(secret), bytes(salt), INFO_LABEL + bytes.fromhex(account[2:]), 32)[1]


def _header(account: str, sealed: bool) -> bytes:
    return MAGIC + bytes([FORM, SEALED if sealed else NOT_SEALED]) + bytes.fromhex(account[2:])


def sealed_entry(account: str, client_challenge: str, seed: bytes, digest: bytes, secret: bytes,
                 salt: Optional[bytes] = None, nonce: Optional[bytes] = None) -> str:
    """The text of the entry of `client_challenge` and `seed` sealed for
    `account` under `secret`, bound to `digest` (the digest of the
    request's challenge CID); `salt` and `nonce` random where not given."""
    salt = secrets.token_bytes(32) if salt is None else bytes(salt)
    nonce = secrets.token_bytes(12) if nonce is None else bytes(nonce)
    header = _header(account, True) + salt + nonce
    sealed = AESGCM(entry_key(secret, salt, account)).encrypt(
        nonce, bytes.fromhex(client_challenge) + bytes(seed), header + bytes(digest))
    return (header + sealed).hex()


def plain_entry(account: str, client_challenge: str, seed: bytes) -> str:
    """The text of the entry of `client_challenge` and `seed` of `account`,
    not sealed."""
    return (_header(account, False) + bytes.fromhex(client_challenge) + bytes(seed)).hex()


def entry_account(text: str) -> Optional[str]:
    """The account an entry's text names, None for a text of no entry's
    form."""
    data = _entry_bytes(text)
    return None if data is None else "0x" + data[6:26].hex()


def entry_sealed(text: str) -> Optional[bool]:
    """Whether an entry's text is sealed, None for a text of no entry's
    form."""
    data = _entry_bytes(text)
    return None if data is None else data[5] == SEALED


def _entry_bytes(text: str) -> Optional[bytes]:
    if text.endswith("\r\n"):
        text = text[:-2]
    elif text.endswith("\n"):
        text = text[:-1]
    if not ENTRY_TEXT.fullmatch(text):
        return None
    data = bytes.fromhex(text)
    if len(data) not in (SEALED_BYTES, NOT_SEALED_BYTES) or data[:5] != MAGIC + bytes([FORM]):
        return None
    if (data[5], len(data)) not in ((SEALED, SEALED_BYTES), (NOT_SEALED, NOT_SEALED_BYTES)):
        return None
    return data


def open_entry(text: str, account: str, digest: bytes, secret: Optional[bytes]) -> EntryKeys:
    """The keys of the entry `text` of `account`, bound to `digest`, opened
    under `secret` where it is sealed. EntryRefused for a text of no entry's
    form, an entry of another account (OTHER_ACCOUNT), and a sealed entry the
    secret does not open (NOT_OPENED) or none is given for."""
    data = _entry_bytes(text)
    if data is None:
        raise EntryRefused("The entry is of no form of the key store.")
    named = "0x" + data[6:26].hex()
    if named != account.lower():
        raise EntryRefused(OTHER_ACCOUNT.format(entry=named, runner=account.lower()))
    if data[5] == NOT_SEALED:
        return EntryKeys(named, data[26:58].hex(), data[58:90], False)
    if secret is None:
        raise EntryRefused(NOT_OPENED)
    salt, nonce = data[26:58], data[58:70]
    try:
        plain = AESGCM(entry_key(secret, salt, named)).decrypt(nonce, data[HEADER_BYTES:], data[:HEADER_BYTES]
                                                              + bytes(digest))
    except InvalidTag:
        raise EntryRefused(NOT_OPENED) from None
    return EntryKeys(named, plain[:32].hex(), plain[32:64], True)
