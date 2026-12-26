"""The customer's keys of a suite-2 request, and the store that keeps them.

For every request the runner draws a client challenge and a result key pair
of its own (new_request_keys): the challenge, 32 bytes from the operating
system's CSPRNG as 64 lower-case hex digits, and the result key's 32-byte
MLKEM768-X25519 seed (suite2_kem). Nothing of either is derived from the
account. The public half of the result key rides in the sealed challenge
(challenge_blob); the trustedzone seals the order's result to it
(result_seal), and the client challenge gives the task wallet the result's
signer is checked against and the order's proof key. Both are named by the
request's challenge CID, field 4 of the request's image string: one request
one entry, and every order whose request carries that challenge opens with
it.

A ResultKeyStore keeps the entries' texts by name (the challenge CID) and
never sees a key: put, get, delete, names and location, and its `seal`,
"wallet" or "none". FileKeyStore is the store of one file an entry,
`<challenge CID>.key`. KeyRing keeps and finds a wallet's keys in a store:
an entry sealed under a key made from the wallet's signature over a fixed
text (entry_seal) where the store's seal is "wallet", the default; not
sealed where the caller chose "none" by its name. The signature is asked of
the wallet before the first entry is written or read, twice, and held in
memory alone; a wallet that signs the text differently twice keeps no entry
and the runner sends no request (KeyStoreError, SIGNS_DIFFERENTLY). A
written entry is read back, opened and compared before its request is sent.
An entry that is lost cannot be made again: the results sealed to its key do
not open for anyone.
"""

import ctypes
import os
import secrets
import sys
from typing import Callable, List, NamedTuple, Optional, Protocol

from . import entry_seal
from .request_strings import raw_cid_digest
from .suite2_kem import SEED_BYTES
from .utils import generate_client_challenge

SEALS = ("wallet", "none")
ENTRY_SUFFIX = ".key"
MOVEFILE_REPLACE_EXISTING = 0x1
MOVEFILE_WRITE_THROUGH = 0x8
SIGNS_DIFFERENTLY = ("The wallet {account} signs the text of the result keys differently each time it is asked, so "
                     "its entries could not be opened again: no request is sent. FileKeyStore(seal=\"none\") keeps "
                     "the keys of requests not sealed.")
OTHER_SIGNATURE = ("{count} entries of the wallet {account} in {location} do not open with its signature: the wallet "
                   "signs the text differently than it did when they were written. They are left as they are.")


class KeyStoreError(RuntimeError):
    """The store could not keep or give back a request's keys."""


class RequestKeys(NamedTuple):
    """The keys of one request: its client challenge (64 lower-case hex
    digits) and the 32-byte seed of its MLKEM768-X25519 result key."""
    client_challenge: str
    result_key_seed: bytes


def new_request_keys() -> RequestKeys:
    """A request's keys: a client challenge (utils.generate_client_challenge)
    and a result key seed of SEED_BYTES bytes, each from the operating
    system's CSPRNG."""
    return RequestKeys(generate_client_challenge(), secrets.token_bytes(SEED_BYTES))


class ResultKeyStore(Protocol):
    """Where a runner keeps the entries of its requests, by challenge CID,
    as their texts; `seal` is "wallet" or "none"."""
    seal: str

    def put(self, name: str, text: str) -> None:
        """Keeps `text` under `name`, on lasting storage before it returns;
        raises KeyStoreError when it cannot."""

    def get(self, name: str) -> Optional[str]:
        """The text kept under `name`, or None."""

    def delete(self, name: str) -> None:
        """Forgets the text kept under `name`."""

    def names(self) -> List[str]:
        """The names of the texts kept."""

    def location(self) -> str:
        """Where the texts are kept, in words the customer is told."""


def default_directory() -> str:
    return os.environ.get("ETHERNITY_CLOUD_KEY_DIR") or os.path.join(
        os.path.expanduser("~"), ".ethernity-cloud", "keys")


def _challenge_cid(name: str) -> str:
    """`name` where it is a challenge CID in its canonical spelling, else
    ValueError."""
    if not isinstance(name, str) or raw_cid_digest(name) is None:
        raise ValueError(f"not a challenge CID: {name!r}")
    return name


class FileKeyStore:
    """A ResultKeyStore of one file an entry in a directory of the
    customer's machine (~/.ethernity-cloud/keys, or ETHERNITY_CLOUD_KEY_DIR,
    or the directory given): `<challenge CID>.key`, the entry's text, written
    to a file of its own, readable and writable by its owner alone, flushed
    to the disk, and renamed into place with the directory's entry flushed
    (replace_flushed) before put returns. `seal`, "wallet" (the default) or
    "none", is what KeyRing seals its entries with. A copy of the directory
    opens the results of its requests on another machine, for the same
    wallet."""

    def __init__(self, directory: Optional[str] = None, seal: str = "wallet") -> None:
        if seal not in SEALS:
            raise ValueError(f"seal is one of {SEALS}, not {seal!r}")
        self.directory = directory or default_directory()
        self.seal = seal

    def location(self) -> str:
        return self.directory

    def path(self, name: str) -> str:
        return os.path.join(self.directory, _challenge_cid(name) + ENTRY_SUFFIX)

    def put(self, name: str, text: str) -> None:
        path = self.path(name)
        try:
            os.makedirs(self.directory, mode=0o700, exist_ok=True)
            fd = os.open(f"{path}.tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="ascii", newline="") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            replace_flushed(f"{path}.tmp", path)
        except OSError as e:
            raise KeyStoreError(f"{self.directory} cannot keep the keys of the request of {name}: {e}")

    def get(self, name: str) -> Optional[str]:
        path = self.path(name)
        try:
            with open(path, encoding="ascii", newline="") as fh:
                return fh.read()
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            raise KeyStoreError(f"the keys of the request of {name} cannot be read: {e}")

    def delete(self, name: str) -> None:
        try:
            os.remove(self.path(name))
        except FileNotFoundError:
            pass

    def names(self) -> List[str]:
        try:
            listed = os.listdir(self.directory)
        except FileNotFoundError:
            return []
        return sorted(name[:-len(ENTRY_SUFFIX)] for name in listed
                      if name.endswith(ENTRY_SUFFIX) and raw_cid_digest(name[:-len(ENTRY_SUFFIX)]) is not None)


def replace_flushed(source: str, target: str) -> None:
    """Renames the file `source` to `target`, replacing it, and returns once
    the directory's entry is on the disk: on Windows by MoveFileExW with
    MOVEFILE_WRITE_THROUGH, which returns once the move is flushed; elsewhere
    by os.replace and an fsync of the directory. OSError where either
    fails."""
    if sys.platform == "win32":
        _move_file_ex(source, target, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)
        return
    os.replace(source, target)
    fd = os.open(os.path.dirname(target) or ".", os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _move_file_ex(source: str, target: str, flags: int) -> None:
    """kernel32's MoveFileExW of `source` to `target` with `flags`
    (Windows); OSError with the system's error where it fails."""
    move = ctypes.WinDLL("kernel32", use_last_error=True).MoveFileExW
    move.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32)
    move.restype = ctypes.c_int
    if not move(source, target, flags):
        raise ctypes.WinError(ctypes.get_last_error())


class KeyRing:
    """The keys of the requests of the wallet `account` in `store`, sealed
    by the wallet's signature of entry_seal.seal_text where the store's seal
    is "wallet". `sign(text)` is the wallet's EIP-191 signature of a text,
    65 bytes."""

    def __init__(self, store: ResultKeyStore, account: str, sign: Callable[[str], bytes],
                 told: Callable[[str], None] = lambda text: None) -> None:
        self.store = store
        self.account = account.lower()
        self.sign = sign
        self.told = told
        self._secret: Optional[bytes] = None
        self._refused: Optional[str] = None

    def secret(self) -> bytes:
        """The secret of the wallet's entries: r || s of its signature of
        the fixed text, asked twice the first time and held in memory.
        KeyStoreError (SIGNS_DIFFERENTLY) where the two differ, and for a
        signature of another length, v or account; that answer is the ring's
        from then on, and the wallet is not asked again. A wallet that does
        not sign is asked again the next time. Where entries of the account
        stand in the store and none opens with it, OTHER_SIGNATURE is
        told."""
        if self._secret is not None:
            return self._secret
        if self._refused is not None:
            raise KeyStoreError(self._refused)
        text = entry_seal.seal_text(self.account)
        try:
            first, second = bytes(self.sign(text)), bytes(self.sign(text))
        except Exception as error:
            raise KeyStoreError(f"The wallet {self.account} did not sign the text of the result keys ({error}): no "
                                "request is sent.") from error
        if first != second:
            self._refused = SIGNS_DIFFERENTLY.format(account=self.account)
            raise KeyStoreError(self._refused)
        try:
            secret = entry_seal.signature_secret(first, self.account)
        except entry_seal.EntryRefused as refused:
            self._refused = f"{refused} No request is sent."
            raise KeyStoreError(self._refused) from refused
        self._secret = secret
        self._tell_unopened(secret)
        return secret

    def _tell_unopened(self, secret: bytes) -> None:
        sealed, opened = 0, 0
        for name in self.store.names():
            text = self.store.get(name) or ""
            if entry_seal.entry_account(text) != self.account or not entry_seal.entry_sealed(text):
                continue
            sealed += 1
            try:
                entry_seal.open_entry(text, self.account, raw_cid_digest(name), secret)
                opened += 1
            except entry_seal.EntryRefused:
                continue
        if sealed and not opened:
            self.told(OTHER_SIGNATURE.format(count=sealed, account=self.account, location=self.store.location()))

    def keep(self, challenge_cid: str, keys: RequestKeys) -> None:
        """Keeps `keys` under `challenge_cid`, sealed where the store's seal
        is "wallet", read back, opened and compared before it returns;
        KeyStoreError where they do not come back."""
        _challenge_cid(challenge_cid)
        if self.store.seal == "wallet":
            text = entry_seal.sealed_entry(self.account, keys.client_challenge, keys.result_key_seed,
                                           raw_cid_digest(challenge_cid), self.secret())
        else:
            text = entry_seal.plain_entry(self.account, keys.client_challenge, keys.result_key_seed)
        self.store.put(challenge_cid, text)
        if self.find(challenge_cid) != keys:
            raise KeyStoreError(f"The keys of the request of {challenge_cid} do not come back from "
                                f"{self.store.location()}: no request is sent.")

    def find(self, challenge_cid: str) -> Optional[RequestKeys]:
        """The keys kept under `challenge_cid`, or None where none is kept.
        KeyStoreError for an entry that does not open, with the reason:
        another account's, or one the wallet's signature does not open."""
        text = self.store.get(_challenge_cid(challenge_cid))
        if text is None:
            return None
        try:
            opened = entry_seal.open_entry(text, self.account, raw_cid_digest(challenge_cid),
                                           self.secret() if entry_seal.entry_sealed(text) else None)
        except entry_seal.EntryRefused as refused:
            raise KeyStoreError(str(refused)) from refused
        return RequestKeys(opened.client_challenge, opened.result_key_seed)

    def kept(self, challenge_cid: str) -> RequestKeys:
        """The keys kept under `challenge_cid` (find). KeyStoreError where
        none is kept or the entry does not open; ValueError for a text that
        is no challenge CID."""
        keys = self.find(challenge_cid)
        if keys is None:
            raise KeyStoreError(f"{self.store.location()} holds no keys of the request of {challenge_cid}.")
        return keys

    def export(self, challenge_cid: str) -> str:
        """The not-sealed text of the entry kept under `challenge_cid`, for a
        copy the customer keeps where it chooses; any store of either runner
        reads it as it reads an entry. KeyStoreError where none is kept or
        it does not open (kept)."""
        keys = self.kept(challenge_cid)
        return entry_seal.plain_entry(self.account, keys.client_challenge, keys.result_key_seed)
