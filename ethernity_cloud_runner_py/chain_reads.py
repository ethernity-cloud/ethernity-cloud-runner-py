"""Reading the chain behind an RPC whose replicas lag one another.

- One block: a judgement takes all its values at one block B. The head is
  read, then every call names B. A replica that does not hold B raises or
  answers nothing; that is no answer, and the read is made again at the same
  B, up to AT_BLOCK_ATTEMPTS times AT_BLOCK_RETRY_SECONDS apart (ChainReads.at),
  and then NotHeld is raised for the caller to read again at a new head. An
  absence is concluded from calls at B alone, never from a log query that
  finds nothing: a replica behind answers such a query with an empty list.
- An event is read in the block the state names, in that block alone: a
  request's strings in getDORequestStamp(id).createdBlock. No log, or more
  than one, is no answer (ChainReads.log_at raises NotHeld).
- What was read stays: a count or an order's status below one already read
  is a replica behind and is dropped (Highest).
- Time is the chain's: the timestamp of B.
- A node's error answer to a call or to a block, other than one of a block
  not held and other than a revert, is NodeError, which names the read and
  the node's message. A call that reverts raises web3's ContractLogicError
  with the block it was read at (`read_block`); it is the contract's answer
  (ReadReverted, ChainReads.reverted) where it carries a reason and its
  block is not below the highest head the reads read.

request_of is the effect of an add: whether the request of a wallet that
names a challenge stands on chain at B.
"""
import time
from typing import Any, Callable, NamedTuple, Optional

from eth_abi import decode as abi_decode
from web3.exceptions import BadFunctionCallOutput, BlockNotFound, ContractLogicError, TransactionNotFound, Web3RPCError

from .errors import provider_message, raw_rpc_error_message

# The texts of an RPC's answer for a block a replica does not hold, in lower
# case: geth's and bor's "header not found", Nethermind's and others'.
NOT_HELD_TEXTS = ("header not found", "unknown block", "block cannot be found", "block not found")
AT_BLOCK_ATTEMPTS = 5
AT_BLOCK_RETRY_SECONDS = 2
# A field of metadata1 counted from 0 at v3: field 4 is the challenge's CID.
CHALLENGE_FIELD = 4
# The selector of Error(string), the revert data of a call that reverts with a reason.
ERROR_STRING_SELECTOR = "0x08c379a0"


class NotHeld(Exception):
    """No answer at the block asked: a replica that does not hold it, an empty
    answer, no log or more than one where one is named."""


class NodeError(Exception):
    """A node's error answer to a read, other than one of a block not held
    and other than a revert: `read`, the read (a contract's function with
    its arguments, or the block asked), and `message`, the node's."""

    def __init__(self, read: str, message: str) -> None:
        super().__init__(f"The read of {read} met the node's error ({message})")
        self.read = read
        self.message = message


class ReadReverted(Exception):
    """The contract's answer to a read of an id the caller passed: a call
    that reverts with the contract's reason at a block not below the highest
    head the reads read (ChainReads.reverted). It ends the call that made the
    read."""

    def __init__(self, reason: str, block: int) -> None:
        super().__init__(f"The contract reverts the read at block {block}: {reason}. Nothing was sent.")
        self.reason = reason
        self.block = block


def revert_reason(error: BaseException) -> Optional[str]:
    """The reason of a call that reverted with Error(string): web3's
    ContractLogicError whose data is ERROR_STRING_SELECTOR and the encoded
    string; None for any other error and for an empty reason."""
    data = getattr(error, "data", None) if isinstance(error, ContractLogicError) else None
    if not isinstance(data, str):
        return None
    data = data[len("Reverted "):] if data.startswith("Reverted ") else data
    if not data.startswith(ERROR_STRING_SELECTOR):
        return None
    try:
        reason = abi_decode(["string"], bytes.fromhex(data[len(ERROR_STRING_SELECTOR):]))[0]
    except Exception:
        return None
    return reason or None


def read_name(function) -> str:
    """A contract function's call as a read is named: its name and its
    arguments, bytes as 0x and their hex."""
    def shown(value: Any) -> str:
        if isinstance(value, (bytes, bytearray)):
            return "0x" + bytes(value).hex()
        if isinstance(value, (list, tuple)):
            return "(" + ", ".join(shown(v) for v in value) + ")"
        return str(value)

    return f"{getattr(function, 'fn_name', '')}({', '.join(shown(a) for a in getattr(function, 'args', ()) or ())})"


class Block(NamedTuple):
    """A block's number, timestamp and base fee (None on a chain without one)."""
    number: int
    timestamp: int
    base_fee: Optional[int]


def not_held(error: BaseException) -> bool:
    """Whether `error` is the answer of a replica that does not hold the
    block asked: web3's BlockNotFound, an empty answer to a call
    (BadFunctionCallOutput), NotHeld (a read of this module that
    had no answer, such as a block without the log its state names), or a
    text of NOT_HELD_TEXTS."""
    if isinstance(error, (NotHeld, BlockNotFound, BadFunctionCallOutput)):
        return True
    message = provider_message(error).lower()
    return any(text in message for text in NOT_HELD_TEXTS)


class Clock:
    """The machine's steady clock and its sleep; tests give one of their own."""

    @staticmethod
    def monotonic() -> float:
        return time.monotonic()

    @staticmethod
    def sleep(seconds: float) -> None:
        time.sleep(seconds)


class ChainReads:
    """The reads of one chain through the web3 instance `w3`, with `clock`
    for the waits between tries; `ended()` answers whether the run they are
    made for has ended, after which nothing is read again. `highest` is the
    number of the highest head they read, None before one."""

    def __init__(self, w3, clock: Optional[Clock] = None, ended: Callable[[], bool] = lambda: False) -> None:
        self.w3 = w3
        self.clock = clock or Clock()
        self.ended = ended
        self.highest: Optional[int] = None

    def block(self, tag: Any = "latest") -> Block:
        """The block `tag` names (a number, "latest" or "finalized");
        NotHeld where the replica does not hold it, NodeError for another
        error the node answers."""
        try:
            block = self.w3.eth.get_block(tag)
        except Exception as error:
            if not_held(error):
                raise NotHeld(provider_message(error)) from error
            if isinstance(error, Web3RPCError):
                raise NodeError(f"the block {tag}", raw_rpc_error_message(error)) from error
            raise
        if block is None:
            raise NotHeld(f"no block {tag}")
        number = int(block["number"])
        if tag == "latest" and (self.highest is None or number > self.highest):
            self.highest = number
        return Block(number, int(block["timestamp"]), block.get("baseFeePerGas"))

    def head(self) -> Block:
        return self.block("latest")

    def judged(self, depth: Any) -> int:
        """The block a lost send is judged at: `depth` blocks below the
        head, or the finalized block for the depth "finalized"."""
        if depth == "finalized":
            return self.block("finalized").number
        return max(0, self.head().number - int(depth))

    def at(self, block: int, read: Callable[[int], Any]) -> Any:
        """`read(block)`, made again at the same block while the replica that
        answers does not hold it, AT_BLOCK_ATTEMPTS times
        AT_BLOCK_RETRY_SECONDS apart; then NotHeld. Any other error is
        raised as it is, at its first try, with `read_block` the block it
        was read at."""
        for attempt in range(1, AT_BLOCK_ATTEMPTS + 1):
            try:
                return read(block)
            except Exception as error:
                if not not_held(error):
                    error.read_block = block
                    raise
                if attempt == AT_BLOCK_ATTEMPTS or self.ended():
                    raise NotHeld(f"block {block}: {provider_message(error)}") from error
            self.clock.sleep(AT_BLOCK_RETRY_SECONDS)

    def call_at(self, block: int, function) -> Any:
        """The call of a contract function at `block` (at); NodeError, naming
        the call, for an error the node answers that is no revert."""
        try:
            return self.at(block, lambda number: function.call(block_identifier=number))
        except Web3RPCError as error:
            raise NodeError(read_name(function), raw_rpc_error_message(error)) from error

    def reverted(self, error: BaseException) -> Optional[ReadReverted]:
        """ReadReverted of `error` where it is a call that reverts with the
        contract's reason (revert_reason), read at a block not below the
        highest head these reads read; else None: a read at a head a replica
        behind answered is made again."""
        reason, block = revert_reason(error), getattr(error, "read_block", None)
        if reason is None or block is None or (self.highest is not None and block < self.highest):
            return None
        return ReadReverted(reason, block)

    def logs_at(self, block: int, address: str, topics: list) -> list:
        """The logs of `address` whose topics are `topics` in block `block`
        alone, as the RPC answers eth_getLogs, made again at the block where
        the replica does not hold it (at). A replica behind answers an empty
        list: the caller holds the logs to what the state names."""
        return self.at(block, lambda number: self.w3.eth.get_logs(
            {"address": address, "fromBlock": number, "toBlock": number, "topics": topics}))

    def log_at(self, block: int, event, argument_filters: dict) -> Any:
        """The one log of `event` (a contract's event class) whose indexed
        arguments are `argument_filters` in block `block`, decoded; NotHeld
        where the block holds none of it or more than one."""
        logs = event.get_logs(from_block=block, to_block=block, argument_filters=argument_filters)
        if len(logs) != 1:
            raise NotHeld(f"{len(logs)} logs of {event.event_name} in block {block}")
        return logs[0]

    def receipt(self, transaction_hash: str) -> Optional[dict]:
        """The receipt of `transaction_hash`, None where the replica holds none."""
        try:
            return self.w3.eth.get_transaction_receipt(transaction_hash)
        except TransactionNotFound:
            return None


class Highest:
    """The highest value read of a count or a status that does not fall: a
    value below it is a replica behind, and the highest stands."""

    def __init__(self) -> None:
        self.value: Optional[int] = None

    def keep(self, value: int) -> int:
        if self.value is None or value > self.value:
            self.value = value
        return self.value


def request_strings(reads: ChainReads, pox, request_id: int, block: int) -> tuple:
    """(metadata1, metadata2, metadata3, metadata4) of request `request_id`:
    its DORequestData log in getDORequestStamp(id).createdBlock as read at
    `block`. NotHeld where the stamp or the log is no answer."""
    stamp = reads.call_at(block, pox.functions.getDORequestStamp(request_id))
    created = int(stamp[7])
    if created == 0 or created > block:
        raise NotHeld(f"request {request_id} names block {created}")
    log = reads.log_at(created, pox.events.DORequestData, {"doRequestId": request_id})
    args = log["args"]
    return args["metadata1"], args["metadata2"], args["metadata3"], args["metadata4"]


def challenge_of(metadata1: str) -> Optional[str]:
    """Field 4 of an image string, or None where it has none."""
    fields = metadata1.split(":")
    return fields[CHALLENGE_FIELD] if len(fields) > CHALLENGE_FIELD else None


def request_of(reads: ChainReads, pox, wallet: str, challenge_cid: str, from_id: int, block: int):
    """The effect of an add, at `block`: the id of the request, among those
    from `from_id` (the count read before the add) to the count at `block`,
    whose owner is `wallet` and whose image string names `challenge_cid`;
    False once every request of `wallet` among them was read and names
    another. NotHeld where a read is no answer: nothing is decided."""
    count = int(reads.call_at(block, pox.functions._getDORequestsCount()))
    for request_id in range(from_id, count):
        owner = reads.call_at(block, pox.functions._getDORequest(request_id))[0]
        if str(owner).lower() != wallet.lower():
            continue
        if challenge_of(request_strings(reads, pox, request_id, block)[0]) == challenge_cid:
            return request_id
    return False
