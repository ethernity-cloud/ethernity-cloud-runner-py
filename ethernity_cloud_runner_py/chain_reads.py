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

request_of is the effect of an add: whether the request of a wallet that
names a challenge stands on chain at B.
"""
import time
from typing import Any, Callable, NamedTuple, Optional

from web3.exceptions import BadFunctionCallOutput, BlockNotFound, TransactionNotFound

from .errors import provider_message

# The texts of an RPC's answer for a block a replica does not hold, in lower
# case: geth's and bor's "header not found", Nethermind's and others'.
NOT_HELD_TEXTS = ("header not found", "unknown block", "block cannot be found", "block not found")
AT_BLOCK_ATTEMPTS = 5
AT_BLOCK_RETRY_SECONDS = 2
# A field of metadata1 counted from 0 at v3: field 4 is the challenge's CID.
CHALLENGE_FIELD = 4


class NotHeld(Exception):
    """No answer at the block asked: a replica that does not hold it, an empty
    answer, no log or more than one where one is named."""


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
    made for has ended, after which nothing is read again."""

    def __init__(self, w3, clock: Optional[Clock] = None, ended: Callable[[], bool] = lambda: False) -> None:
        self.w3 = w3
        self.clock = clock or Clock()
        self.ended = ended

    def block(self, tag: Any = "latest") -> Block:
        """The block `tag` names (a number, "latest" or "finalized");
        NotHeld where the replica does not hold it."""
        try:
            block = self.w3.eth.get_block(tag)
        except Exception as error:
            if not_held(error):
                raise NotHeld(provider_message(error)) from error
            raise
        if block is None:
            raise NotHeld(f"no block {tag}")
        return Block(int(block["number"]), int(block["timestamp"]), block.get("baseFeePerGas"))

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
        raised as it is."""
        for attempt in range(1, AT_BLOCK_ATTEMPTS + 1):
            try:
                return read(block)
            except Exception as error:
                if not not_held(error):
                    raise
                if attempt == AT_BLOCK_ATTEMPTS or self.ended():
                    raise NotHeld(f"block {block}: {provider_message(error)}") from error
            self.clock.sleep(AT_BLOCK_RETRY_SECONDS)

    def call_at(self, block: int, function) -> Any:
        """The call of a contract function at `block` (at)."""
        return self.at(block, lambda number: function.call(block_identifier=number))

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
