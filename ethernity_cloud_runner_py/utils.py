import secrets
import time
from typing import Any
from eth_account import Account
from eth_utils.address import to_checksum_address

from .crypto import sha256


def delay(seconds: int) -> None:
    return time.sleep(seconds)


def get_retry_delay(retry_count: int, base_delay: int = 1) -> int:
    return base_delay * 2**retry_count


# The bytes of a task's client challenge. The trustedzone derives the task
# wallet's key from the challenge and its own enclave challenge, which the
# result publishes: sha256(sha256(client_challenge + enclave_challenge)).
CLIENT_CHALLENGE_BYTES = 32


def generate_client_challenge() -> str:
    """A task's client challenge: CLIENT_CHALLENGE_BYTES bytes from the
    operating system's CSPRNG (secrets.token_hex), as lowercase hex."""
    return secrets.token_hex(CLIENT_CHALLENGE_BYTES)


def is_null_or_empty(value: str) -> bool:
    return value is None or value == ""


def generate_wallet(client_challenge: str, enclave_challenge: str) -> Any:
    try:
        encoded = client_challenge + enclave_challenge
        hash = sha256(sha256(encoded, True), True)
        wallet = Account.from_key(hash)
        return wallet.address
    except Exception as e:
        print(e)
        return False


def is_address(address: str) -> bool:
    try:
        checksum_address = to_checksum_address(address)
    except Exception as e:
        return False
    return True


def normalize_node_address(node_address: str) -> str:
    """The node a DO request is pinned to, or "" for an unpinned request.

    The zero address means "any node". Written into Metadata4 it would pin the
    request to 0x0, which no node can place: the protocol contract takes any
    non-empty Metadata4 as the address of the node the request is pinned to."""
    address = (node_address or "").strip()
    if address == "" or (is_address(address) and int(address, 16) == 0):
        return ""
    return address
