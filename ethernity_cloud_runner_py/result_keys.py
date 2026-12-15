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
one record, and every order whose request carries that challenge opens with
it.

The runner keeps a record before the request is sent and finds it again by
the challenge CID: ResultKeyStore is the interface, FileKeyStore the store of
one file a request.
A record that is lost cannot be made again: the results sealed to its key do
not open for anyone.
"""

import json
import os
import re
import secrets
from typing import NamedTuple, Optional, Protocol

from .utils import generate_client_challenge
from .suite2_kem import SEED_BYTES

# A challenge CID as the runner writes it: a CIDv1 in lower-case base32.
CID_FORM = re.compile(r"b[a-z2-7]{20,120}")
CHALLENGE_FORM = re.compile(r"[0-9a-f]{64}")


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
    """Where a runner keeps the keys of its requests, by challenge CID."""

    def keep(self, challenge_cid: str, keys: RequestKeys) -> None:
        """Keeps `keys` under `challenge_cid`; raises KeyStoreError when it
        cannot."""

    def find(self, challenge_cid: str) -> Optional[RequestKeys]:
        """The keys kept under `challenge_cid`, or None."""


def default_directory() -> str:
    return os.environ.get("ETHERNITY_CLOUD_KEY_DIR") or os.path.join(
        os.path.expanduser("~"), ".ethernity-cloud", "keys")


class FileKeyStore:
    """A ResultKeyStore of one file a request in a directory of the
    customer's machine (~/.ethernity-cloud/keys, or ETHERNITY_CLOUD_KEY_DIR,
    or the directory given): `<challenge CID>.json`, the JSON object
    {"challenge": <64 hex digits>, "resultKeySeed": <64 hex digits>}, written
    to a file of its own, readable and writable by its owner alone, and then
    renamed into place. A copy of the directory opens the results of its
    requests on another machine."""

    def __init__(self, directory: Optional[str] = None) -> None:
        self.directory = directory or default_directory()

    def location(self) -> str:
        return self.directory

    def path(self, challenge_cid: str) -> str:
        if not CID_FORM.fullmatch(challenge_cid):
            raise ValueError(f"not a challenge CID: {challenge_cid!r}")
        return os.path.join(self.directory, f"{challenge_cid}.json")

    def keep(self, challenge_cid: str, keys: RequestKeys) -> None:
        path = self.path(challenge_cid)
        record = json.dumps({"challenge": keys.client_challenge, "resultKeySeed": keys.result_key_seed.hex()})
        try:
            os.makedirs(self.directory, mode=0o700, exist_ok=True)
            fd = os.open(f"{path}.tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as fh:
                fh.write(record)
            os.replace(f"{path}.tmp", path)
        except OSError as e:
            raise KeyStoreError(f"{self.directory} cannot keep the keys of the request of {challenge_cid}: {e}")

    def find(self, challenge_cid: str) -> Optional[RequestKeys]:
        path = self.path(challenge_cid)
        try:
            with open(path) as fh:
                record = json.load(fh)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            raise KeyStoreError(f"the keys of the request of {challenge_cid} cannot be read: {e}")
        challenge, seed = record.get("challenge"), record.get("resultKeySeed")
        if (not isinstance(challenge, str) or not CHALLENGE_FORM.fullmatch(challenge)
                or not isinstance(seed, str) or not CHALLENGE_FORM.fullmatch(seed)):
            raise KeyStoreError(f"the record of the request of {challenge_cid} is not of the store's form")
        return RequestKeys(challenge, bytes.fromhex(seed))
