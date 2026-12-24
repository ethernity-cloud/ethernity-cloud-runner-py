"""What a task's result carries of states, and where each stands on the
chain.

A result's esr is the program's text (session-commits.json envelope.rules):
{"wallet", "entries"}, each entry {"key", "version", "cid"} and, where the
program attached it, "state". An entry is a state only in this form
(entry_refusal): key a string; version a whole number of 0 to 2^64 - 1, a
boolean, a text and a fraction none; cid a CID of a pointer kind in its
canonical spelling (ipfs.cid_pointer), and None at version 0 alone; the
wallet 0x and 40 hex digits (wallet_refusal), the address the state registry
keys the entry's state under. The entry's state is the program's word, which
nothing outside the enclave holds to its cid.

Of one result the first MAX_ENTRIES entries are held to the chain, each at
one block at or above the result's block (standing_of), its standing one of:

- SAVED: the registry's pointer of (wallet, key) is the entry's cid; for an
  entry of version 0, the registry answers version 0. Only such an entry
  enters the state cache.
- REPLACED: the pointer is another, and the key's own chain, walked back from
  getState's committedBlock by each commit's previousKeyBlock, holds a commit
  of the entry's version with the entry's pointer: the state stood, and a
  later save took its place.
- REFUSED: a CommitRefused of the order names the wallet and the key: the PoX
  passed the save over, in the output row the log names.
- UNSAVED: none of the three. The walk reads KEY_CHAIN_COMMITS commits at
  most: an entry it does not reach by then is UNSAVED.
"""
import re
from typing import Any, Callable, NamedTuple, Optional, Sequence, Tuple

from .chain_reads import NotHeld
from .ipfs import cid_pointer
from .state_registry import State, StateRegistry

SAVED, REPLACED, REFUSED, UNSAVED = "saved", "replaced", "refused", "unsaved"
# The entries of one result held to the chain: the most saves one run of a
# securelock makes.
MAX_ENTRIES = 256
# The commits of a key's chain one entry's walk reads at most.
KEY_CHAIN_COMMITS = 256
VERSION_MAX = 2 ** 64 - 1
WALLET = re.compile(r"0x[0-9a-fA-F]{40}")


def wallet_refusal(esr: Any) -> Optional[str]:
    """Why the esr member `esr` keys no state, None where its wallet is 0x
    and 40 hex digits."""
    if not isinstance(esr, dict):
        return "the esr member is no object"
    wallet = esr.get("wallet")
    if not isinstance(wallet, str) or not WALLET.fullmatch(wallet):
        return "its wallet is not 0x and 40 hex digits"
    return None


def entry_refusal(entry: Any) -> Optional[str]:
    """Why `entry` is no state, None where it is one (module docstring)."""
    if not isinstance(entry, dict):
        return "the entry is no object"
    if not isinstance(entry.get("key"), str):
        return "its key is no string"
    version = entry.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or not 0 <= version <= VERSION_MAX:
        return "its version is no whole number of 0 to 2^64 - 1"
    if "cid" not in entry:
        return "it holds no cid"
    cid = entry["cid"]
    if cid is None:
        return None if version == 0 else "its cid is none at a version above 0"
    if version == 0:
        return "its cid stands at version 0"
    try:
        cid_pointer(cid)
    except ValueError:
        return "its cid is no CID of a pointer kind in its canonical spelling"
    return None


class Standing(NamedTuple):
    """Where an entry stands: its standing, the registry's state of its key
    at the block read, the output rows of the order whose CommitRefused names
    its key (REFUSED), the commits of the key's chain the walk read and the
    lowest version among them (None where it read none)."""
    standing: str
    registry: State
    rows: Tuple[int, ...]
    walked: int
    lowest: Optional[int]


def _walk(registry: StateRegistry, wallet: str, key: str, state: State, version: int,
          pointer: Tuple[int, bytes]) -> Tuple[bool, int, Optional[int]]:
    """(whether the key's chain holds a commit of `version` with `pointer`,
    the commits read, the lowest version read), from the commit of
    state.committed_block back, one block at a time, KEY_CHAIN_COMMITS
    commits at most. A block whose commits are not the next versions down is
    no answer (NotHeld)."""
    block, expected, walked, lowest = state.committed_block, state.version, 0, None
    while block and walked < KEY_CHAIN_COMMITS:
        commits = registry.commits(block, wallet, key)
        for commit in commits:
            if commit.version != expected:
                raise NotHeld(f"block {block} holds version {commit.version} of the key, not {expected}")
            walked, lowest, expected = walked + 1, commit.version, expected - 1
            if commit.version == version:
                return (commit.kind, commit.digest) == pointer, walked, lowest
            if walked == KEY_CHAIN_COMMITS:
                return False, walked, lowest
        block = commits[-1].previous_key_block
    return False, walked, lowest


def standing_of(registry: StateRegistry, block: int, wallet: str, entry: dict,
                refused: Callable[[str], Sequence[int]]) -> Standing:
    """The standing of the state `entry` of `wallet` (module docstring), the
    registry read at `block`; `refused(key)` gives the output rows of the
    order whose CommitRefused names the wallet and the key."""
    key, version, cid = entry["key"], entry["version"], entry["cid"]
    state = registry.state(block, wallet, key)
    if (state.version == 0 if cid is None else state.cid == cid):
        return Standing(SAVED, state, (), 0, None)
    walked, lowest = 0, None
    if cid is not None and version <= state.version:
        found, walked, lowest = _walk(registry, wallet, key, state, version, cid_pointer(cid))
        if found:
            return Standing(REPLACED, state, (), walked, lowest)
        if lowest is None or lowest > version:
            return Standing(UNSAVED, state, (), walked, lowest)
    rows = tuple(refused(key))
    if rows:
        return Standing(REFUSED, state, rows, walked, lowest)
    return Standing(UNSAVED, state, (), walked, lowest)
