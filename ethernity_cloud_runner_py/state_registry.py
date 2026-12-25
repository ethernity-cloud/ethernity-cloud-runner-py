"""The state registry of a PoX 2.0 network: the EnclaveStateRegistry its PoX
names (stateRegistryAddress()), one registry a PoX, read on the runner's own
provider through chain_reads.ChainReads, every read at one block.

A state of a wallet (a securelock's ESR wallet) and a key is the kind and the
digest of its pointer, its version and the block of its last commit
(getState): a key never committed answers kind 0, a zero digest, version 0
and block 0. The pointer's CID is rebuilt from its kind and digest
(ipfs.pointer_cid). A key is keccak256 of its UTF-8 text, a surrogate that
stands in no pair written as U+FFFD (key_hash). Each commit of a key
logs StateCommitted with the version it leaves and the block of the key's
commit before it (previousKeyBlock, 0 for the key's first), so the key's
commits are read back one block at a time from getState's committedBlock: a
block a state or a commit names holds a commit of the key, and an answer that
holds none is no answer (chain_reads.NotHeld), never an absence.

A key a caller gives is read with its pairs of surrogates joined
(joined_key), and a key is shown, in the payload of a state read and in a
sentence, as the string literal JSON.stringify writes of it (key_literal)."""
import json
import re
from typing import List, NamedTuple, Optional

from eth_abi import decode as abi_decode
from eth_utils import keccak
from web3 import Web3

from .chain_reads import ChainReads, NotHeld
from .contract.abi.poxAbi import STATE_REGISTRY_ABI
from .ipfs import pointer_cid

STATE_COMMITTED_TOPIC = keccak(text="StateCommitted(address,bytes32,uint8,bytes32,uint64,uint256,uint64,uint64)")
# The values of a StateCommitted log that are not indexed, in their order.
_COMMITTED_DATA = ["uint8", "bytes32", "uint64", "uint256", "uint64", "uint64"]
# Why a PoX that names no state registry is not read for a state.
NO_STATE_REGISTRY = ("The PoX {pox} names no state registry: its stateRegistryAddress() is the zero address until "
                     "setStateRegistry links one. No state is read.")


class NoStateRegistry(RuntimeError):
    """A PoX whose stateRegistryAddress() is the zero address: no state is
    read, and the read is not made again."""


class State(NamedTuple):
    """A key's state at a block: its pointer's kind and digest, its version,
    the block of its last commit and its pointer's CID (None for a key never
    committed)."""
    kind: int
    digest: bytes
    version: int
    committed_block: int
    cid: Optional[str]


class Commit(NamedTuple):
    """A StateCommitted log of a key: the pointer it left (kind, digest, CID),
    the version it left, the block of the key's commit before it and the
    block it is in."""
    kind: int
    digest: bytes
    cid: str
    version: int
    previous_key_block: int
    block: int


def key_hash(key: str) -> bytes:
    """The bytes32 the registry keys a state of `key` under: keccak256 of
    its UTF-8 text as the JavaScript runner's TextEncoder writes it: the key
    read by its UTF-16 units, a high surrogate directly followed by a low one
    their code point, and every other surrogate U+FFFD (EF BF BD), so that no
    key ends a read."""
    return keccak(key.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace").encode("utf-8"))


def joined_key(key: str) -> str:
    """`key` with each high surrogate directly followed by a low one joined
    into their code point, as json.loads joins a pair it reads; a surrogate
    in no pair stays as it stands."""
    return key.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass")


# A surrogate, which a key holds after joined_key only where it stands in no
# pair.
_SURROGATE = re.compile("[\ud800-\udfff]")


def key_literal(key: str) -> str:
    """The string literal JSON.stringify writes of `key`: json.dumps(key,
    ensure_ascii=False) of the key with its pairs joined, each surrogate in
    no pair as its \\uXXXX escape in lower-case hex digits ("\\ud800"), so the
    literal encodes as UTF-8 and reads back as the key in a Python and in a
    JavaScript securelock."""
    return _SURROGATE.sub(lambda found: f"\\u{ord(found.group()):04x}",
                          json.dumps(joined_key(key), ensure_ascii=False))


def registry_address(named: dict, pox: str) -> str:
    """The state registry of the contracts a PoX names (the runner's
    release_contracts): NoStateRegistry where it is the zero address."""
    address = named["state_registry"]
    if int(address, 16) == 0:
        raise NoStateRegistry(NO_STATE_REGISTRY.format(pox=pox))
    return address


class StateRegistry:
    """The reads of the state registry at `address` through `reads`."""

    def __init__(self, reads: ChainReads, address: str) -> None:
        self.reads = reads
        self.address = Web3.to_checksum_address(address)
        self.contract = reads.w3.eth.contract(address=self.address, abi=STATE_REGISTRY_ABI)

    def state(self, block: int, wallet: str, key: str) -> State:
        """The state of (`wallet`, `key`) at `block`."""
        kind, digest, version, committed = self.reads.call_at(
            block, self.contract.functions.getState(Web3.to_checksum_address(wallet), key_hash(key)))
        kind, digest = int(kind), bytes(digest)
        return State(kind, digest, int(version), int(committed), pointer_cid(kind, digest) if kind else None)

    def at_head(self, wallet: str, key: str) -> State:
        """The state of (`wallet`, `key`) at the head, read first."""
        return self.state(self.reads.head().number, wallet, key)

    def commits(self, block: int, wallet: str, key: str) -> List[Commit]:
        """The commits of (`wallet`, `key`) in `block`, the highest version
        first; NotHeld where the answer holds none of them."""
        topics = ["0x" + STATE_COMMITTED_TOPIC.hex(), "0x" + bytes(12).hex() + wallet[2:].lower(),
                  "0x" + key_hash(key).hex()]

        def read(number: int) -> list:
            logs = self.reads.w3.eth.get_logs({"address": self.address, "fromBlock": number, "toBlock": number,
                                               "topics": topics})
            if not logs:
                raise NotHeld(f"no StateCommitted log of the key in block {number}")
            return logs

        commits = []
        for log in self.reads.at(block, read):
            kind, digest, version, _, previous, _ = abi_decode(_COMMITTED_DATA, bytes(log["data"]))
            commits.append(Commit(int(kind), bytes(digest), pointer_cid(int(kind), digest), int(version),
                                  int(previous), int(log["blockNumber"])))
        return sorted(commits, key=lambda commit: -commit.version)
