"""Interactive session handle for the Ethernity Cloud runner.

Created by EthernityCloudRunner.run_session() / attach_session(). Wraps one
running session order of suite 2 on the PoX 2.0 (pox-smart-contract-litvm
spec/session-rows.json):

    session = runner.run_session(resources, enclave, version, code)
    handle = session.send_input("hello")        # an input row of version 2
    answer = session.wait_output(handle)        # the output row answering it
    final = session.close()                     # the close row -> summary

The session is read at one block, its rows walked back from the blocks
sessionOf names (read). The session's start (SessionStarted) names the task
wallet; its attestation is the trustedzone's DER signature of the start's
statement, verified against the certificate of a build of the trustedzone's
name, followed by the start's tag under the order's proof key. No row and no
result of a session whose start fails is used. Each output row (OutputRow)
is used only once it is 119 bytes of version 2 and its tag verifies at its
position; no reader tests its signature. Each input the runner writes is a
row of version 2 (addInput) that names the sealed input's pointer and carries
its tag. Every wait counts the chain's time and sleeps on the runner's clock.

A handle works through what the runner held when it was made, whatever the
runner holds later: the protocol contract (its network, its PoX and its
signer), on whose provider its reads are made and through which its rows are
sent; the keys and the fields of its request; of its request's images the
securelock image's hash, the trustedzone's name and, on the handle of
run_session(), the trustedzone build its request was sealed to. The runner's
close() detaches the handle: from then on every call that reads or sends
raises SessionError before anything, and is_running() answers False.
"""

import hmac
import threading
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterator, List, NamedTuple, Optional

from eth_utils import event_abi_to_log_topic
from web3.logs import DISCARD

from .chain_reads import ChainReads, NotHeld
from .contract.abi.poxAbi import POX_ABI
from .enums import task_status_name
from .errors import RunEndedError, provider_message
from .ipfs import ETHERNITY_GATEWAY, cid_pointer, pointer_cid
from .key_sets import KeySet
from .output_seal import OBJECT_KINDS, OUTPUT_OBJECT_MAX_BYTES, read_output_object
from .proof_tags import OrderOf, proof_key
from .request_terms import (ORDER_PROCESSING, SET_ALLOWANCE_SECONDS, SET_INPUT_SECONDS, SET_LIMIT_SECONDS,
                            SET_MESSAGE_MAX_BYTES, set_in_force)
from .runner import CHAIN_POLL_SECONDS, _FailedReads
from .sends import Send, SendRefused, SendReverted, Sender
from .session_rows import (close_row, fold_head, input_checksum, input_row, read_input_row, read_output_row,
                           start_check, start_head)
from .suite2_envelope import KIND_SESSION_INPUT, seal
from .task_digest import output_row_digest

# The chain time from the read that first finds the bytes served under an
# output row's pointer not to be its object (output-seal.json reader.tests
# e) to the read at which the output is given as not served; the rows after
# it wait with it. The figure is this runner's: the node pins the object in
# the background, and the gateways may lag the row.
OBJECT_WAIT_SECONDS = 600
# The most messages of a session: its own inputs in their sequence and its
# replays (session-rows.json times.figures maxMessages); the trustedzone ends
# a session past them as flooded.
MAX_SESSION_MESSAGES = 256
# The seconds before the order's end from which an input row is answered
# with a late notice (session-rows.json times.figures inputCutoff): from
# then on no input is sent.
SEND_CUTOFF_SECONDS = 600
# The bound of a message where no parameter set is in force at the order's
# approval, and of a session's inputs together, which the validators check
# (verdict-word.json memberRecords.sessionFiles, session-rows.json
# suite2Inputs.served): above them an input is at its requester's risk.
DEFAULT_MESSAGE_MAX_BYTES = 20971520
SESSION_BYTES = 1073741824
# What a session's input is refused with where no IPFS API of the caller's
# own is set.
NO_INPUT_STORAGE = ("No IPFS API of the caller's own is set: a session's inputs are added to a Kubo RPC API the "
                    "caller names with set_storage_ipfs(url, token), and no payload intake serves a network of this "
                    "release. Nothing was sent.")
# What a send of a handle whose order waits for its approval raises
# (attach_session with approve=False): nothing was sent.
WAITS_FOR_APPROVAL = "Order {order} waits for its approval: nothing was sent. attach_session({order}) approves it."
# What a session's order is billed (spec/runner-terms.json rules.close): a
# spot order whose session its data owner closes with a close row and does
# not terminate is billed by a paying verdict without a bound from its
# placement to the latest of the close row's block time, the time of the
# session's last output row and the time of its result, in whole hours
# rounded up, one hour at least and the booked hours at most, and the verdict
# refunds the rest of the escrow; one that holds a result, no close row and
# no termination is billed the same to the time of its result, and no hours
# where its session never started; one that holds no result, no close row and
# no termination its booked hours; one its data owner terminates to its
# termination, whatever close row it holds. Told by run_session() once its
# handle is made, by attach_session() once it has made the handle of an order
# that is PROCESSING, and by close() before its close row where 3,600 s or
# more of the order are left.
CLOSE_BILLS = ("A paying verdict without a bound bills order {order}: closed by its close row and not terminated, "
               "from its placement to the latest of that row, its session's last output row and its result, in "
               "whole hours rounded up, one at least and its {hours} booked hours at most; with a result, no close "
               "row and no termination, the same to the time of its result, and no hours where its session never "
               "started; with no result, no close row and no termination, its {hours} booked hours; terminated, to "
               "its termination, whatever close row it holds; and it refunds the rest of the escrow. terminate() ends "
               "the bill at the termination, and so does terminate_order({order}).")
# What close(wait=True) tells once of an order whose session its close row
# closed and that holds no result `seconds` after the close row's block time,
# once the limit of a final result has passed with 3,600 s or more of the
# order left (_close_guard): a paying verdict without a bound bills it to the
# latest of the close row's time, the session's last output row's and the
# result's, the booked hours at most. `so_far` is CLOSE_SO_FAR or nothing.
CLOSE_AWAITS = ("Order {order} holds no result {seconds} s after its close row. A paying verdict without a bound bills "
                "it to the latest of that row, its session's last output row and its result, its {hours} booked hours "
                "at most{so_far}. terminate() ends the bill at the termination, and so does terminate_order({order}).")
# The hours the reader's settlementOf answers at `block` of an order whose
# session its close row closed, with no result and no termination: from its
# placement to the later of the close row's time and the last output row's,
# rounded up, one at least and the booked hours at most, which each output
# row that lands and then the result move.
CLOSE_SO_FAR = ("; at block {block} the reader's settlementOf answers hoursBilled {billed}, the hours to the later of "
                "the two rows, which each output row that lands and then the result move")
# What terminate() tells before the termination is sent, of an order it reads
# PROCESSING and not terminated; and of the lowest
# input no output answers, on its way for `seconds` of `limit`, the seconds
# past which it is late at a termination. The seconds count from the later of
# its input row's block time and the session's start time plus the run's
# allowance (allowanceSeconds of the parameter set in force at the order's
# approval, else the network's RUN_ALLOWANCE), 0 before that time, as
# result-fields.json v6.limits.input.termination states a runner's count on
# an order that is not reserved: a runner reads no run's block before the
# order's result.
TERMINATE_PAYS = ("You pay the hours served so far. Where an answer or a message is past its limit you pay the "
                  "whole hours up to the last answer on the chain.")
ON_ITS_WAY = ("Message {position} has been on its way for {seconds} s. Cancelled after {limit} s you pay up to the "
              "last answer alone; cancelled now, up to now.")
# What is told of the result of an order terminated, `n` the output rows it
# counts.
COUNTED = "The result counts the {n} answers that reached the chain."
# The text of the end of a wait for an answer where the output rows number
# the rows the purchase admits and none answers the input.
ROWS_USED = "the rows of this purchase are used: this input gets no answer"
# A seconds' figure of an hour.
HOUR_SECONDS = 3600
# The acks of an output row that name an input row of the session: below
# 2^32, a position's.
LOW_ACKS = 2 ** 32

# The names of the code of an error row by the notices' table
# (spec/output-seal.json notices.table: 5 a payload with no input handler, 7
# an input that begins with a reserved prefix, 50 a row outside the layouts,
# 51 an input whose seq is not the next, 52 an input that does not open, 53 a
# securelock without sessions, 54 a replay not served, 61 an output above
# the bound of what the trustedzone takes back; writer.outsideCode
# 4,294,967,295, a step whose envelope is outside its form); every other
# code is a step's task code, named by the task codes' table, 33 by the text
# of an input the session ended before the program answered (handover.json
# texts.notAnswered). Both SDKs' securelocks also answer an input that is no
# UTF-8 under 7; the output's text tells the two apart.
SESSION_ERROR_CODE_NAMES = {
    5: "handler-not-defined",
    7: "input-reserved-prefix",
    33: "not answered before the session ended",
    50: "input-malformed",
    51: "input-out-of-order",
    52: "input-undecryptable",
    53: "unsupported-securelock",
    54: "session-replay-unavailable",
    61: "output-too-large",
    4294967295: "output-malformed",
}

# The text of the notice of a program that ended before its session opened,
# whose code is the program's: a reader tells it by its row's bytes 47 to
# 78, the output row's digest of this text at the row's position
# (spec/output-seal.json notices.programEnded).
PROGRAM_ENDED_TEXT = "SESSION_PROGRAM_ENDED: the program ended before its session opened; its code is this row's."


def program_ended(read, position: int, key: bytes, order: OrderOf) -> bool:
    """Whether the row read `read` (session_rows.read_output_row) at
    `position` is the notice of a program that ended before its session
    opened: an error row whose bytes 47 to 78 are the output row's digest of
    PROGRAM_ENDED_TEXT at `position` under the order's proof key `key` with
    the head of `order` (task_digest.output_row_digest)."""
    return read.status == "error" and hmac.compare_digest(
        output_row_digest(key, order, position, PROGRAM_ENDED_TEXT.encode("utf-8")), bytes(read.sha256))


def session_code_name(read, position: int, key: bytes, order: OrderOf) -> Optional[str]:
    """The name of the code of an error row read `read` at `position`:
    program-ended for the notice of a program that ended before its session
    opened (program_ended, under the order's proof key `key` with the head of
    `order`), else by SESSION_ERROR_CODE_NAMES, else by the task codes' table
    (enums.task_status_name); None for a row of another status."""
    if read.status != "error":
        return None
    if program_ended(read, position, key, order):
        return "program-ended"
    return SESSION_ERROR_CODE_NAMES.get(read.code) or task_status_name(read.code)


def size_text(size: int, message_max: int, left: int) -> Optional[str]:
    """What is told of a sealed input of `size` bytes before it is sent, None
    where the validators check it whole: above `message_max`, the bound of a
    message, or above `left`, what SESSION_BYTES leaves of the session's
    inputs (0 at least)."""
    if size > message_max:
        bound = message_max
    elif size > left:
        bound = max(0, left)
    else:
        return None
    return (f"This message of {size} bytes is above the {bound} bytes the validators check: if it does not reach "
            "the program, the session is paid for up to its end.")


def _event_topic(name: str) -> str:
    fragment = next(f for f in POX_ABI if f["type"] == "event" and f["name"] == name)
    return "0x" + event_abi_to_log_topic(fragment).hex()


# The topic of each event of a session the handle reads.
TOPICS = {name: _event_topic(name) for name in ("SessionStarted", "OutputRow", "InputRow")}


class SessionError(Exception):
    """A session's refusal, or the end of a wait for an answer that cannot
    come: `reason` rows-used, terminated, closed or program-ended where it
    has one, None otherwise; `code` the program's task code where it ended
    before its session opened."""

    def __init__(self, message: str, reason: Optional[str] = None, code: Optional[int] = None) -> None:
        super().__init__(message)
        self.reason = reason
        self.code = code


class Build(NamedTuple):
    """A trustedzone build: its image's hash, its certificate, and its
    suite-2 key set (key_sets.KeySet, None until it is read)."""
    hash: str
    certificate: str
    key_set: Optional[KeySet] = None


class State(NamedTuple):
    """The session's state at one block: sessionOf's values, the block's
    number and time, and orderTerminatedAt."""
    task_wallet: str
    started_at: int
    start_block: int
    status: int
    outputs: int
    inputs: int
    last_output_block: int
    last_input_block: int
    last_output_at: int
    admitted: int
    output_head: bytes
    input_head: bytes
    block: int
    timestamp: int
    terminated_at: int


class Start(NamedTuple):
    """The verified start: its task wallet, its attestation and the output
    head it starts."""
    task_wallet: str
    attestation: bytes
    head: bytes


class Row:
    """A row held: its position, its bytes, the block its log lies in, the
    block its log names as the one before, and its reading
    (session_rows.read_output_row, read_input_row)."""

    def __init__(self, position: int, row: bytes, block: int, previous_block: int) -> None:
        self.position = position
        self.row = row
        self.block = block
        self.previous_block = previous_block
        self.read = None


class EthernityCloudSession:
    def __init__(self, runner, order_id: int, keys=None, request: Optional[Dict[str, Any]] = None,
                 securelock_hash: Optional[str] = None, trustedzone: Optional[str] = None,
                 build: Optional[Build] = None, securelock: Optional[str] = None):
        """The handle of session order `order_id` of `runner`: `keys` the keys
        of its request (result_keys.RequestKeys; where None, those the key
        store gives under request["challenge_cid"]); `request` the result
        fields of that request (EthernityCloudRunner._request_fields, or the
        challenge's CID alone); `securelock_hash` the securelock image's hash
        and `securelock` its name where known; `trustedzone` the
        trustedzone's name; `build` the trustedzone build the request was
        sealed to, None where none is known. The order's hours, its end
        (orderPlacedAt and its request's seconds) and its start deadline
        (orderApprovedAt, its start time-out and a second) are read at one
        block, the head read first, and made again while a read fails.
        SessionError where no keys of its request are held."""
        self.runner = runner
        self.order_id = int(order_id)
        self._request = dict(request or {})
        self._contract = runner.contract
        self._pox = self._contract.pox_contract
        self._pox_address = self._contract.get_protocol_address()
        self._chain_id = runner.network_config.CHAIN_ID
        self._securelock_hash = securelock_hash
        self._securelock = securelock
        self._trustedzone = trustedzone
        self._build = build
        # The message of the SessionError the handle raises once the runner's
        # close() has detached it (_detach); None while it serves.
        self._detached: Optional[str] = None
        self._reads = ChainReads(self._contract.get_provider(), runner._clock, lambda: self._detached is not None)
        self._order_topic = "0x" + self.order_id.to_bytes(32, "big").hex()
        keys = keys or runner._found_keys(self._request.get("challenge_cid"))
        if keys is None:
            raise SessionError(f"The keys of the request of order {self.order_id} are not in "
                               f"{runner.key_store.location()}: no row and no result of its session is read.")
        self._keys = keys
        self._proof_key = proof_key(keys.client_challenge)
        stamp, placed_at, approved_at, declared, request_id = runner._polled(self._figures)
        seconds = int(stamp[4])
        self.request_id = request_id
        self.duration_hours = seconds // HOUR_SECONDS if seconds % HOUR_SECONDS == 0 else seconds / HOUR_SECONDS
        self.end = placed_at + seconds
        self.approved_at = approved_at
        self.start_deadline = approved_at + int(declared[2]) + 1
        # Whether the order is terminated once its program ended before its
        # session opened (set_terminate_ended), and whether that was done.
        self._terminate_ended = True
        self._ended_terminated = False
        # The verified start, None until SessionStarted has been read and
        # verified; start_refusal names the test a start failed.
        self.start: Optional[Start] = None
        self.start_refusal: Optional[str] = None
        # The session's state at the block of the last read that stood, None
        # before one; a read whose status, counts or block fall below it is a
        # replica behind and is passed over.
        self.state: Optional[State] = None
        # The rows held of each direction, in position order, and the head
        # they fold to.
        self.output_rows: List[Row] = []
        self._output_head: Optional[bytes] = None
        self.input_rows: List[Row] = []
        self._input_head = bytes(32)
        # The outputs given, in their rows' order; the rows whose output is
        # given or that give none; the row whose object is waited for,
        # (position, the chain time of the read that first found it not
        # served); the outputs poll_outputs gave.
        self.outputs: List[Dict[str, Any]] = []
        self._given = 0
        self._object_wait = None
        self._polled = 0
        # Held by a read: one read at a time; by poll_outputs while it takes
        # the outputs given since its last call; by send_input, close and
        # terminate: each waits for the one before.
        self._read_lock = threading.Lock()
        self._poll_lock = threading.Lock()
        self._send_lock = threading.Lock()
        # The bytes of the sealed inputs this handle sent, the bound of a
        # message (_message_max), read once, and the terms' reads it is read
        # through.
        self._sent_bytes = 0
        self._message_max_bytes: Optional[int] = None
        self._terms = None
        # The summary close(wait=True) or terminate(wait=True) answered, once
        # one has (_summarized): the handle is then out of the runner's
        # handles.
        self._summary: Optional[Dict[str, Any]] = None
        self._summarized = False
        # The guard of close(wait=True) (_close_guard): the block time of the
        # session's close row once orderCloseRowAt answered it, the limit of a
        # final result in seconds once read, and whether CLOSE_AWAITS was told.
        self._close_row_at: Optional[int] = None
        self._result_limit: Optional[int] = None
        self._awaits_told = False
        # The handle's reads that fail, across the reads of its waits: told
        # at WARNING once they have failed for READS_FAILING_SECONDS with
        # none answering between, and once more when a read answers
        # (runner._FailedReads).
        self._failed_reads = _FailedReads(runner.logger, runner._clock, f"session {self.order_id}")

    def _figures(self) -> tuple:
        """(getDORequestStamp of the order's request, orderPlacedAt,
        orderApprovedAt, orderDeclared, the request's id) at one block, the
        head read first."""
        functions = self._pox.functions
        block = self._reads.head().number
        request_id = int(self._reads.call_at(block, functions._getOrder(self.order_id))[2])
        return (self._reads.call_at(block, functions.getDORequestStamp(request_id)),
                int(self._reads.call_at(block, functions.orderPlacedAt(self.order_id))),
                int(self._reads.call_at(block, functions.orderApprovedAt(self.order_id))),
                self._reads.call_at(block, functions.orderDeclared(self.order_id)), request_id)

    # ----------------------------------------------------------------- helpers

    def _detach(self, reason: str) -> None:
        """Ends the handle's work; the runner's close() calls it. `reason` is
        the message of the SessionError every call that reads or sends raises
        from then on; is_running answers False."""
        self._detached = reason

    def _require_attached(self) -> None:
        """Raises SessionError on a handle the runner's close() detached."""
        if self._detached is not None:
            raise SessionError(self._detached)

    @contextmanager
    def _working(self, guard: Optional[Callable[[int, int, int], None]] = None) -> Iterator[None]:
        """Within it the calling thread works for this handle: the runner's
        reads and waits made meanwhile (EthernityCloudRunner._polled,
        _ended_run) end once the runner's close() has detached the handle,
        and the errors.RunEndedError they then raise is raised as the
        handle's SessionError. `guard` is what the runner's wait for the
        order's end (EthernityCloudRunner._order_end) runs at each of its
        reads meanwhile, None for nothing (runner._calling.guard)."""
        calling = self.runner._calling
        held = getattr(calling, "session", None), getattr(calling, "guard", None)
        calling.session, calling.guard = self, guard
        try:
            yield
        except RunEndedError:
            self._require_attached()
            raise
        finally:
            calling.session, calling.guard = held

    def _pause(self) -> None:
        """The pause between two reads of a wait: CHAIN_POLL_SECONDS of the
        runner's clock, the handle attached before and after."""
        self._require_attached()
        self.runner._clock.sleep(CHAIN_POLL_SECONDS)
        self._require_attached()

    def _order(self, task_wallet: str) -> OrderOf:
        """The order the session's tags name, with the task wallet of its
        start."""
        return OrderOf(self._chain_id, self._pox_address, self.order_id, task_wallet)

    def _sender(self) -> Sender:
        """The sends of the handle: through the contract it was made with,
        told through the runner's log, ended where the handle is detached,
        on the runner's clock."""
        return Sender(self._contract, self.runner.logger.warning, lambda: self._detached is not None,
                      self.runner._clock)

    # ----------------------------------------------------------------- reading

    def read(self) -> None:
        """Reads the session at one block, one read at a time: the head, then
        sessionOf and orderTerminatedAt at its block; the start once the
        state names one (in its startBlock, verified); the rows of each
        direction the state names past those held (_walk); then the outputs
        of the rows held (_give). A read that fails, or that a replica
        answers for a block it does not hold, keeps what is held, and the
        next read is made again; reads that fail for READS_FAILING_SECONDS
        with none answering between are told once at WARNING, and once more
        when a read answers (_failed_reads). SessionError on a detached
        handle."""
        self._require_attached()
        with self._read_lock, self._working():
            self._read()
        self._require_attached()

    def _read(self) -> None:
        functions, reads, order_id = self._pox.functions, self._reads, self.order_id
        try:
            head = reads.head()
            s = reads.call_at(head.number, functions.sessionOf(order_id))
            terminated = int(reads.call_at(head.number, functions.orderTerminatedAt(order_id)))
        except RunEndedError:
            raise
        except Exception as error:
            self._read_failed(provider_message(error))
            self._failed_reads.failed(error)
            return
        state = State(str(s[0]), int(s[1]), int(s[2]), int(s[3]), int(s[4]), int(s[5]), int(s[6]), int(s[7]),
                      int(s[8]), int(s[9]), bytes(s[10]), bytes(s[11]), head.number, head.timestamp, terminated)
        held = self.state
        if held is not None and (state.status < held.status or state.outputs < held.outputs
                                 or state.inputs < held.inputs or state.block < held.block):
            self._failed_reads.answered()
            return
        self.state = state
        if state.status == 0:
            self._failed_reads.answered()
            return
        try:
            if self.start is None and self.start_refusal is None:
                self._take_start(state)
            if self.start is not None:
                order = self._order(self.start.task_wallet)
                for row in self._walk("OutputRow", len(self.output_rows), self._output_head, state.outputs,
                                      state.last_output_block, state.output_head):
                    row.read = read_output_row(row.row, row.position, self._proof_key, order)
                    self.output_rows.append(row)
                    self._output_head = fold_head(self._output_head, row.row)
                for row in self._walk("InputRow", len(self.input_rows), self._input_head, state.inputs,
                                      state.last_input_block, state.input_head):
                    row.read = read_input_row(row.row, self._proof_key, order)
                    self.input_rows.append(row)
                    self._input_head = fold_head(self._input_head, row.row)
        except RunEndedError:
            raise
        except Exception as error:
            self.runner.logger.debug(f"Session {order_id}: its rows were not read at block {state.block} "
                                     f"({provider_message(error)}); they are read again")
            self._failed_reads.failed(error)
        else:
            self._failed_reads.answered()
        if self.start is None:
            return
        self._give(state)

    def _read_failed(self, message: str) -> None:
        """Tells at DEBUG a read of the handle that failed with `message`,
        which is made again."""
        self.runner.logger.debug(f"Session {self.order_id}: a read failed ({message}); it is made again")

    def _walk(self, event: str, held: int, head: bytes, count: int, last_block: int, state_head: bytes) -> List[Row]:
        """The rows of the order of `event` (OutputRow or InputRow) at the
        positions from `held` to `count` - 1, read by walking the chain back
        from `last_block`, the block of the last row the state names: all rows
        of a block in one query of that block alone (ChainReads.logs_at), then
        the block the lowest of them names as its previousBlock, until the
        row at `held` is read; in position order. NotHeld where the rows are
        not all read, or where the head they fold `head` (the one after the
        rows held) to is not `state_head`: a replica behind answers a block's
        query with fewer logs, and the walk is made again."""
        if count <= held:
            return []
        decode = getattr(self._pox.events, event)()
        order_id, rows, block = self.order_id, {}, last_block
        while True:
            found = []
            for log in self._reads.logs_at(block, self._pox_address, [TOPICS[event], self._order_topic]):
                args = decode.process_log(log)["args"]
                position = int(args["position"])
                if position < held or position >= count:
                    continue
                found.append(position)
                rows[position] = Row(position, bytes(args["row"]), block, int(args["previousBlock"]))
            if not found:
                raise NotHeld(f"no {event} of order {order_id} at or past position {held} in block {block}")
            lowest = min(found)
            if lowest == held:
                break
            previous = rows[lowest].previous_block
            if previous >= block:
                raise NotHeld(f"the {event} of position {lowest - 1} of order {order_id} is not in block {block}")
            block = previous
        ordered, folded = [], head
        for position in range(held, count):
            row = rows.get(position)
            if row is None:
                raise NotHeld(f"the {event} of position {position} of order {order_id} was not read")
            folded = fold_head(folded, row.row)
            ordered.append(row)
        if folded != bytes(state_head):
            raise NotHeld(f"the {event} rows of order {order_id} do not fold to the head of its state")
        return ordered

    def _take_start(self, state: State) -> None:
        """The start of the session `state` names: its one SessionStarted
        log in the state's startBlock, of the state's task wallet, verified
        by its DER signature, its length and its tag (session_rows.start_check)
        under the certificate of the first build of the trustedzone under
        which its DER signature verifies (_builds, at the state's block);
        that build is the handle's trustedzone from then on, and a key set of
        another build is read again for the next input. A start that fails a
        test is refused, and no row and no result of the session is used.
        NotHeld where the block holds no such log, or more than one."""
        logs = self._reads.logs_at(state.start_block, self._pox_address,
                                   [TOPICS["SessionStarted"], self._order_topic])
        if len(logs) != 1:
            raise NotHeld(f"{len(logs)} SessionStarted logs of order {self.order_id} in block {state.start_block}")
        args = self._pox.events.SessionStarted().process_log(logs[0])["args"]
        task_wallet, attestation = str(args["taskWallet"]), bytes(args["attestation"])
        if task_wallet.lower() != state.task_wallet.lower():
            raise NotHeld(f"the SessionStarted log of order {self.order_id} names another task wallet")
        order = self._order(task_wallet)
        why, build = "der", None
        for candidate in self._builds(state.block):
            why = start_check(attestation, candidate.certificate, self._proof_key, order)
            if why != "der":
                build = candidate
                break
        if why is not None:
            self.start_refusal = why
            self.runner.logger.error(f"Session {self.order_id}: the start fails its {why} test; no row and no "
                                     "result of this session is used")
            return
        if self._build is None or build.hash != self._build.hash:
            self._build = Build(build.hash, build.certificate)
        self.start = Start(task_wallet, attestation, start_head(order, attestation))
        self._output_head = self.start.head
        self.runner.logger.info(f"Session: task wallet attested by the trustedzone {self._trustedzone} build "
                                f"{build.hash}: {task_wallet}")

    def _builds(self, block: int) -> Iterator[Build]:
        """The builds a start is verified under, each once: the handle's
        build where it holds one with a certificate, then the builds of the
        trustedzone's name at `block` (EthernityCloudRunner._trustedzone_builds)."""
        seen = set()
        if self._build is not None and self._build.certificate:
            seen.add(self._build.hash)
            yield self._build
        if self._trustedzone:
            for hash_, certificate in self.runner._trustedzone_builds(self._contract, self._trustedzone, block, seen):
                yield Build(hash_, certificate)

    def _give(self, state: State) -> None:
        """The outputs of the output rows held past those given, in their
        order, at the chain time of `state`: a row that fails its test is not
        used and a row of status save gives no output; a used row's stored
        object is read by output-seal.json's reader (read_output_object)
        through the runner's storage (_fetch_object). While the bytes served
        under a row's pointer are not its object, that row and the rows after
        it wait, until OBJECT_WAIT_SECONDS of chain time after the read that
        first found it so, after which its output is given as not served
        (why pointer). An object and the notice of a program that ended
        before its session opened are held to the row's bytes 47 to 78 under
        the order's proof key with the task wallet of the start."""
        order = self._order(self.start.task_wallet)
        while self._given < len(self.output_rows):
            row = self.output_rows[self._given]
            position, read = row.position, row.read
            if read.why is not None:
                self.runner.logger.warning(f"Session output {position}: the row fails its {read.why} test -- not used")
                self._given += 1
                continue
            if read.status == "save":
                self._given += 1
                continue
            cid = pointer_cid(read.kind, read.digest) if any(read.digest) and read.kind in OBJECT_KINDS else None
            stored = self._fetch_object(cid) if cid is not None else None
            opened = read_output_object(read, stored, self.order_id, position, self._chain_id, self._pox_address,
                                        self._keys.result_key_seed, self._proof_key, self.start.task_wallet)
            if opened.why == "pointer":
                if self._object_wait is None or self._object_wait[0] != position:
                    self._object_wait = (position, state.timestamp)
                if state.timestamp < self._object_wait[1] + OBJECT_WAIT_SECONDS:
                    return
            self._object_wait = None
            output = {
                "position": position,
                "ack": read.ack if read.ack < LOW_ACKS else -1,
                "row_ack": str(read.ack),
                "status": read.status,
                "code": read.code,
                "name": session_code_name(read, position, self._proof_key, order),
                "cid": cid,
                "data": None if opened.plaintext is None else opened.plaintext.decode("utf-8", errors="replace"),
                "block": read.block,
                "why": opened.why,
            }
            if opened.why is not None:
                told = "was not served" if opened.why == "pointer" else f"does not open ({opened.why})"
                self.runner.logger.warning(f"Session output {position}: its object {told}")
            self.outputs.append(output)
            self._given += 1

    def _fetch_object(self, cid: str) -> Optional[bytes]:
        """The bytes served under `cid` in one round over the endpoints of
        the runner's storage (IPFSClient.get_file_content: the caller's own
        API, the network's gateway, the public one), held to the CID and to
        OUTPUT_OBJECT_MAX_BYTES, or None where none served them."""
        gateway = getattr(self.runner.network_config, "IPFS_GATEWAY", None) or ETHERNITY_GATEWAY
        return self.runner.storage().get_file_content(cid, gateway, OUTPUT_OBJECT_MAX_BYTES)

    def _answer(self, position: int) -> Optional[Dict[str, Any]]:
        """The output given that answers the input row at `position`, None
        where none is given yet."""
        return next((output for output in self.outputs if output["ack"] == position), None)

    def _ended_text(self, code: int) -> str:
        return (f"The program of order {self.order_id} ended before its session opened, under "
                f"{task_status_name(code)} ({code}): this input gets no answer.")

    def _no_answer(self, position: int) -> Optional[SessionError]:
        """Why no output can answer the input row at `position`, read at the
        block of the last read, as a SessionError: a row of the notice of a
        program that ended before its session opened (program-ended, its
        code); the rows of the session all held and none of them that answers
        it, where they number the rows the purchase admits (rows-used), and
        where the session is closed, by a termination (terminated) or
        otherwise (closed). None where an answer can come, or one held waits
        for its object."""
        state = self.state
        if state is None or self.start is None:
            return None
        order = self._order(self.start.task_wallet)
        ended = next((row for row in self.output_rows
                      if row.read.why is None and program_ended(row.read, row.position, self._proof_key, order)), None)
        if ended is not None:
            return SessionError(self._ended_text(ended.read.code), "program-ended", ended.read.code)
        if len(self.output_rows) < state.outputs:
            return None
        if any(row.read.why is None and row.read.status != "save" and row.read.ack == position
               for row in self.output_rows):
            return None
        if state.outputs >= state.admitted:
            return SessionError(f"Session {self.order_id}: {ROWS_USED}.", "rows-used")
        if state.status != 3:
            return None
        if state.terminated_at:
            return SessionError(f"Order {self.order_id} is terminated: this input gets no answer.", "terminated")
        return SessionError(f"The session of order {self.order_id} is closed: this input gets no answer.", "closed")

    def _held(self) -> bool:
        """Whether the last read holds every row of the session: as many of
        each direction as its state names, the start verified."""
        state = self.state
        return bool(state is not None and self.start is not None and len(self.input_rows) == state.inputs
                    and len(self.output_rows) == state.outputs)

    def _never_started(self, ended_at: int) -> bool:
        """Whether the last read, at a block not below `ended_at`, the block
        the order's end was read at, holds the session at status 0: the PoX
        leaves a session that never started at status 0 after its order's
        end, and closes a session from status 1 or 2 alone."""
        state = self.state
        return bool(state is not None and state.block >= ended_at and state.status == 0)

    def _next_seq(self) -> int:
        """The seq the enclave expects of the next input: over the order's
        input rows in their order, one more for each that reads as an input
        (suite2Inputs.readingRule) and carries the seq expected then; a row
        outside the layouts and an input of another seq take none."""
        expected = 0
        for row in self.input_rows:
            if row.read.kind == "input" and row.read.seq == expected:
                expected += 1
        return expected

    def _unanswered(self) -> List[int]:
        """The positions of the order's input rows, the close row's but, that
        no output row held answers: a row that passes its tests, is no save
        row and whose ack is below 2^32."""
        answered = {row.read.ack for row in self.output_rows
                    if row.read.why is None and row.read.status != "save" and row.read.ack < LOW_ACKS}
        return [row.position for row in self.input_rows
                if row.read.kind != "close" and row.position not in answered]

    # ------------------------------------------------------------------ status

    def remaining_seconds(self) -> Optional[int]:
        """The chain seconds left to the order's end at the block of one
        read, 0 at or past it; None where no read has stood."""
        self.read()
        return None if self.state is None else max(0, self.end - self.state.timestamp)

    def is_running(self) -> bool:
        """Whether the session runs at the block of one read: started, its
        status 1 or 2, its order not terminated, before its end. False on a
        detached handle."""
        if self._detached is not None:
            return False
        self.read()
        state = self.state
        return bool(state is not None and self.start is not None and state.status in (1, 2)
                    and not state.terminated_at and state.timestamp < self.end)

    def handles(self) -> List[Dict[str, int]]:
        """The handles of the order's input rows but its close row,
        {"order_id", "position"}, in their order, once a read holds every row
        of the session, read every CHAIN_POLL_SECONDS of the runner's clock;
        the empty list at status 0 and for a start that fails its test."""
        reads = 0
        while True:
            if reads:
                self._pause()
            self.read()
            reads += 1
            if self.start_refusal is not None or (self.state is not None and self.state.status == 0):
                return []
            if self._held():
                return [{"order_id": self.order_id, "position": row.position} for row in self.input_rows
                        if row.read.kind != "close"]

    def get_status(self) -> Dict[str, Any]:
        """The session as one read finds it at one block: order_id, running,
        session_status, terminated, remaining_seconds, admitted, inputs and
        outputs (each None where no read has stood), unanswered (the
        positions of the input rows no output answers) and outputs_given."""
        running = self.is_running()
        self._require_attached()
        state = self.state
        if state is None:
            figures = dict.fromkeys(("session_status", "terminated", "remaining_seconds", "admitted", "inputs",
                                     "outputs"))
        else:
            figures = {"session_status": state.status, "terminated": bool(state.terminated_at),
                       "remaining_seconds": max(0, self.end - state.timestamp), "admitted": state.admitted,
                       "inputs": state.inputs, "outputs": state.outputs}
        return dict({"order_id": self.order_id, "running": running}, **figures, unanswered=self._unanswered(),
                    outputs_given=len(self.outputs))

    # ------------------------------------------------------------------- input

    def send_input(self, data: Any) -> Dict[str, int]:
        """Sends `data` (made a string) as the session's next input, and
        answers its handle, {"order_id", "position"}: the order and the
        position of its input row. It waits for this handle's sends before
        it, for the session's start (to its start deadline) and for a read
        that holds every row of the session (_ready, which first refuses a
        send of a handle whose order waits for its approval with
        WAITS_FOR_APPROVAL); then it refuses with a
        SessionError, sending nothing: an order terminated (terminated) or a
        session that takes no input (closed); from SEND_CUTOFF_SECONDS before
        the order's end on, by the read's block time; at MAX_SESSION_MESSAGES
        messages (the seq the enclave expects, _next_seq, at it); where no
        output row is left for an answer, or only the close row's place among
        the inputs (rows-used). Without an IPFS API of the caller's own
        nothing is sealed or sent (NO_INPUT_STORAGE). The input is sealed to
        the suite-2 key of the trustedzone build the start verifies under
        (its key set read through the gate where the handle holds none) as an
        envelope of kind 0x04 naming the order, and added to the caller's own
        API, which answers the CID the runner gives its bytes, before any row
        names it (ipfs.StorageRefused otherwise). A sealed input above the
        bound of a message, or past SESSION_BYTES of this handle's inputs
        together, is told (size_text) and sent. Its row of version 2 (the
        seq, the order, its checksum, the pointer of its object and its tag)
        goes through the handle's sender, its effect an InputRow of the order
        with equal bytes, found by the walk; the handle is the position of
        the InputRow in its receipt, or of the row the effect found."""
        self._require_attached()
        with self._send_lock, self._working():
            return self._send(str(data))

    def _ready(self) -> State:
        """The state of a read at which the session is started and every row
        of it is held, read every CHAIN_POLL_SECONDS of the runner's clock. A
        handle that holds no approval time (attach_session's with
        approve=False of an order that waited for its approval) reads the
        order's approval first (_approval). A start that fails its test, an
        order terminated before its start and one with no start at its start
        deadline end the wait with a SessionError."""
        if not self.approved_at:
            self._approval()
        reads = 0
        while True:
            if reads:
                self._pause()
            self.read()
            reads += 1
            if self.start_refusal is not None:
                raise SessionError(f"The session's start fails its {self.start_refusal} test: nothing was sent.")
            state = self.state
            if self._held():
                return state
            if state is not None and self.start is None and state.terminated_at:
                raise SessionError(f"Order {self.order_id} is terminated: nothing was sent.", "terminated")
            if state is not None and self.start is None and state.timestamp >= self.start_deadline:
                raise SessionError(f"Order {self.order_id} has no start at its start deadline "
                                   f"{self.start_deadline}: nothing was sent.")

    def _approval(self) -> None:
        """The order's orderApprovedAt and its start time-out (orderDeclared),
        read at one block, the head read first, and made again while a read
        fails: once the order is approved they are the handle's approval
        time and start deadline; while it is not, SessionError
        (WAITS_FOR_APPROVAL) and nothing is sent."""
        functions = self._pox.functions

        def read() -> tuple:
            block = self._reads.head().number
            return (int(self._reads.call_at(block, functions.orderApprovedAt(self.order_id))),
                    self._reads.call_at(block, functions.orderDeclared(self.order_id)))

        approved_at, declared = self.runner._polled(read)
        if not approved_at:
            raise SessionError(WAITS_FOR_APPROVAL.format(order=self.order_id))
        self.approved_at = approved_at
        self.start_deadline = approved_at + int(declared[2]) + 1

    def _terms_reads(self):
        """The reads of the terms through the handle's contract
        (EthernityCloudRunner._terms_reads), made once."""
        if self._terms is None:
            self._terms = self.runner._terms_reads(self._contract)
        return self._terms

    def _message_max(self, block: int) -> int:
        """The bound of a message of the session: messageMaxBytes of the
        parameter set in force at the order's approval, else
        DEFAULT_MESSAGE_MAX_BYTES; read once, at `block`."""
        if self._message_max_bytes is None:
            held = self.runner._set_in_force(self._terms_reads(), block, self.approved_at)
            self._message_max_bytes = DEFAULT_MESSAGE_MAX_BYTES if held is None else int(held[SET_MESSAGE_MAX_BYTES])
        return self._message_max_bytes

    def _send(self, text: str) -> Dict[str, int]:
        storage = self.runner._own_storage()
        if storage is None:
            raise SessionError(NO_INPUT_STORAGE)
        state = self._ready()
        order_id = self.order_id
        if state.terminated_at:
            raise SessionError(f"Order {order_id} is terminated: no input is sent.", "terminated")
        if state.status != 1:
            raise SessionError(f"The session of order {order_id} takes no input (its status is {state.status}): "
                               "nothing was sent.", "closed")
        if state.timestamp >= self.end - SEND_CUTOFF_SECONDS:
            raise SessionError(f"Order {order_id} ends at {self.end}: an input from {self.end - SEND_CUTOFF_SECONDS} "
                               "on gets a late notice, and nothing was sent.")
        seq = self._next_seq()
        if seq >= MAX_SESSION_MESSAGES:
            raise SessionError(f"The session of order {order_id} holds its {MAX_SESSION_MESSAGES} messages: nothing "
                               "was sent.")
        if state.admitted - state.outputs - len(self._unanswered()) <= 0 or state.admitted - state.inputs <= 1:
            raise SessionError(f"Session {order_id}: the rows of this purchase are used; nothing was sent.",
                               "rows-used")
        plaintext = text.encode("utf-8")
        key_set = self._key_set()
        envelope = seal(KIND_SESSION_INPUT, plaintext, key_set.public_key, key_set.key_version, self._chain_id,
                        self._pox_address, order_id)
        told = size_text(len(envelope), self._message_max(state.block), SESSION_BYTES - self._sent_bytes)
        if told is not None:
            self.runner.logger.warning(told)
        cid = storage.upload_to_ipfs(envelope)
        kind, digest = cid_pointer(cid)
        order = self._order(self.start.task_wallet)
        row = input_row(seq, input_checksum(plaintext, seq, self._proof_key, order), kind, digest, self._proof_key,
                        order)
        before = (state.inputs, self._input_head)
        pox = self._pox
        landed = self._sender().send(Send(f"The input row of session {order_id}",
                                          lambda: pox.functions.addInput(order_id, row),
                                          lambda block: self._input_landed(block, row, before)))
        position = self._landed_position(landed, row)
        self._sent_bytes += len(envelope)
        self.runner.logger.info(f"Session input {seq} of order {order_id} is its input row {position} ({cid}).")
        return {"order_id": order_id, "position": position}

    def _key_set(self) -> KeySet:
        """The suite-2 key set of the trustedzone build the start verified
        under: the one the handle holds, else read through the gate of the
        key sets (EthernityCloudRunner._key_set_of) with the securelock
        image's hash and that build's, and held from then on."""
        if self._build.key_set is None:
            names = (self._securelock or self._securelock_hash, self._trustedzone)
            key_set = self.runner._key_set_of(self._contract, self._securelock_hash, self._build.hash, names,
                                              lambda: self._detached is not None)
            self._build = self._build._replace(key_set=key_set)
        return self._build.key_set

    def _input_landed(self, block: int, row: bytes, before: tuple) -> Any:
        """The effect of an input row `row` sent when the session held the
        input rows `before` (their count and head), at `block`: the position
        of an InputRow of the order with equal bytes among the rows from that
        count to the state's count at `block`, False where they hold none;
        NotHeld where they are not all read (_walk)."""
        s = self._reads.call_at(block, self._pox.functions.sessionOf(self.order_id))
        rows = self._walk("InputRow", before[0], before[1], int(s[5]), int(s[7]), bytes(s[11]))
        return next((held.position for held in rows if held.row == row), False)

    def _landed_position(self, landed, row: bytes) -> int:
        """The position of the input row `row` the send `landed` stands for:
        the InputRow of the order with equal bytes in its receipt, else its
        effect."""
        if landed.receipt is not None:
            for log in self._pox.events.InputRow().process_receipt(landed.receipt, errors=DISCARD):
                args = log["args"]
                if int(args["orderId"]) == self.order_id and bytes(args["row"]) == row:
                    return int(args["position"])
        return landed.effect

    # ------------------------------------------------------------------ output

    def poll_outputs(self) -> List[Dict[str, Any]]:
        """The outputs given since the last call, after one read: every
        output once, in its row's order, across the threads that call it. An
        output is {position, ack, row_ack, status, code, name, cid, data,
        block, why}: position its row's; ack the position of the input row it
        answers, -1 where it answers no input of this session (row_ack the
        row's ack, its 8 bytes as a decimal string: 2^64 - 1 a row that
        answers no input, 2^63 + p the answer of a predecessor's replay p);
        status ok, late, error, or status-<n> for a byte outside the table;
        code the row's; name the name of an error row's code
        (session_code_name, None on a row of another status); cid the CID of
        its object, None for none; data the object's text, opened with the
        request's result key (the empty string for an object of no bytes),
        None without one; block the newest block the trustedzone had taken
        when it made the row; why the reader's test the object fails (pointer:
        not served within OBJECT_WAIT_SECONDS), None where none fails. Where
        one is the notice of a program that ended before its session opened,
        the order is terminated (_end_ended)."""
        self.read()
        with self._poll_lock:
            fresh = self.outputs[self._polled:]
            self._polled = len(self.outputs)
        if any(output["name"] == "program-ended" for output in fresh):
            self._end_ended()
        return fresh

    def wait_output(self, handle: Any, timeout: float = 300) -> Optional[Dict[str, Any]]:
        """The output that answers input `handle` ({"order_id", "position"},
        the order and the position of its input row: send_input's): the
        output whose ack is that position, at any position of the session,
        found among the outputs given or by a read made every
        CHAIN_POLL_SECONDS of the runner's clock; None once `timeout` seconds
        of chain time have passed since the first read. An answer that cannot
        come ends the wait with a SessionError whose reason is program-ended,
        rows-used, terminated or closed (_no_answer), read at one block; at
        program-ended the order is terminated first (_end_ended). TypeError
        for a handle of another order, of no position or of a negative one."""
        position = handle.get("position") if isinstance(handle, dict) else None
        if (not isinstance(handle, dict) or handle.get("order_id") != self.order_id or isinstance(position, bool)
                or not isinstance(position, int) or position < 0):
            raise TypeError(f'wait_output takes the handle of an input of order {self.order_id}, '
                            f'{{"order_id", "position"}}, not {handle!r}')
        self._require_attached()
        until, reads = None, 0
        while True:
            answer = self._answer(position)
            if answer is not None and answer["name"] != "program-ended":
                return answer
            if answer is not None:
                ended = SessionError(self._ended_text(answer["code"]), "program-ended", answer["code"])
            else:
                ended = self._no_answer(position)
            if ended is not None:
                if ended.reason == "program-ended":
                    self._end_ended()
                raise ended
            if reads and self.state is not None:
                if until is None:
                    until = self.state.timestamp + timeout
                elif self.state.timestamp >= until:
                    return None
            if reads:
                self._pause()
            self.read()
            reads += 1

    def wait_outputs(self, count: int = 1, timeout: float = 300) -> List[Dict[str, Any]]:
        """The outputs poll_outputs gives until `count` of them are given, or
        for `timeout` seconds of chain time from the first read."""
        collected: List[Dict[str, Any]] = []
        until = None
        while True:
            collected.extend(self.poll_outputs())
            if len(collected) >= count:
                return collected
            if self.state is not None:
                if until is None:
                    until = self.state.timestamp + timeout
                elif self.state.timestamp >= until:
                    return collected
            self._pause()

    def on_output(self, callback: Callable[[Dict[str, Any]], None]) -> Callable[[], None]:
        """Gives `callback` each output as poll_outputs gives it, every
        CHAIN_POLL_SECONDS of the runner's clock, from a thread of its own,
        until the session is closed (status 3) and every output of its rows
        is given, the handle is detached, or the function it answers is
        called. A callback that raises is told."""
        stopped = threading.Event()

        def loop():
            while not stopped.is_set() and self._detached is None:
                try:
                    fresh = self.poll_outputs()
                except SessionError:
                    return
                for output in fresh:
                    try:
                        callback(output)
                    except Exception as error:
                        self.runner.logger.warning(f"Session output callback failed: {error}")
                state = self.state
                if state is not None and state.status == 3 and self._given == state.outputs:
                    return
                self.runner._clock.sleep(CHAIN_POLL_SECONDS)

        threading.Thread(target=loop, daemon=True).start()
        return stopped.set

    # -------------------------------------------------------------------- ends

    def set_terminate_ended(self, on: bool) -> None:
        """Whether the handle terminates the order once its program ended
        before its session opened (an output of the notice of it): on by
        default."""
        self._terminate_ended = bool(on)

    def _end_ended(self) -> None:
        """The order's termination (EthernityCloudRunner.terminate_order) once
        its program ended before its session opened, once, unless
        set_terminate_ended(False) or the order is terminated already; a
        termination refused is told, and the error of a run the runner's
        close() ended is raised, as the handle's SessionError where close()
        detached the handle (_working)."""
        if not self._terminate_ended or self._ended_terminated:
            return
        self._ended_terminated = True
        if self.state is not None and self.state.terminated_at:
            return
        try:
            with self._working():
                self.runner.terminate_order(self.order_id)
        except (RunEndedError, SessionError):
            raise
        except Exception as error:
            self.runner.logger.warning(f"The order {self.order_id} of a program that ended before its session opened "
                                       f"is not terminated ({error}).")

    def close(self, wait: bool = True) -> Optional[Dict[str, Any]]:
        """Closes the session's inputs once this handle's sends before it
        have ended and a read holds every row (_ready, whose ends it shares):
        nothing is sent to a session of status 2 or 3; where the rows bought
        leave no place for the close row among the inputs the order is
        terminated instead (EthernityCloudRunner.terminate_order); else
        CLOSE_BILLS is told where 3,600 s or more of the order are left at
        the block of that read, and the close row goes through the handle's
        sender (_send_close_row). With `wait` it answers the order's result
        as the handle sums it up (_summarize), the guard of the close row
        (_close_guard) run at each read of its wait for the order's end, else
        None. Once a summary was answered, a later call answers the same and
        reads nothing."""
        self._require_attached()
        if self._summarized:
            return self._summary if wait else None
        with self._send_lock, self._working():
            state = self._ready()
            order_id = self.order_id
            if state.status in (2, 3):
                self.runner.logger.info(f"The session of order {order_id} takes no close row (its status is "
                                        f"{state.status}): nothing was sent.")
            elif state.admitted - state.inputs < 1:
                self.runner.logger.warning(f"Session {order_id}: the rows of this purchase leave no place for the "
                                           "close row, and the order is terminated.")
                self.runner.terminate_order(order_id)
            else:
                if self.end - state.timestamp >= HOUR_SECONDS:
                    self.runner.logger.warning(CLOSE_BILLS.format(order=order_id, hours=self.duration_hours))
                self._send_close_row()
        return self._summarize(guarded=True) if wait else None

    def _send_close_row(self) -> None:
        """The close row (session_rows.close_row: 0x02 and the order) through
        the handle's sender, its effect orderCloseRowAt not 0 at the block it
        is judged at; a send that landed is told. A close row refused
        (sends.SendRefused) or mined reverted (sends.SendReverted) decides
        nothing by itself: the session is read again as before a send
        (_ready), and where that read holds it at status 2 or 3 (its inputs
        closed, or the session closed by the order's end) the error's message
        is told in the place of the line of a session that takes no close
        row, and close() goes on as for such a session; where it holds status
        1 the error is raised."""
        pox, reads, order_id = self._pox, self._reads, self.order_id
        row = close_row(order_id)
        try:
            self._sender().send(Send(
                f"The close row of session {order_id}", lambda: pox.functions.addInput(order_id, row),
                lambda block: int(reads.call_at(block, pox.functions.orderCloseRowAt(order_id))) != 0))
        except (SendRefused, SendReverted) as refused:
            if self._ready().status not in (2, 3):
                raise
            self.runner.logger.warning(str(refused))
            return
        self.runner.logger.info(f"The close row of session {order_id} is on the chain.")

    def _close_guard(self, block: int, timestamp: int, status: int) -> None:
        """The guard of close(wait=True), run at each read of the wait for
        the order's end (EthernityCloudRunner._order_end) with that read's
        block `block`, its time `timestamp` and the session's status there;
        it waits for nothing and holds the wait back at no read. At a read
        that holds the session at status 2 (its inputs closed by its close
        row, no result, no termination) with 3,600 s or more of the order
        left (the handle's end less `timestamp`), before CLOSE_AWAITS is
        told: orderCloseRowAt is read at `block` and its answer, the close
        row's block time, kept from then on, an answer of 0 being a read that
        failed; the limit of a final result is read once, at the block of the
        first read that holds that time (_result_limit_at); at the first read
        at or past the close row's time plus the limit, CLOSE_AWAITS is told,
        once a handle, its seconds `timestamp` less the close row's time and
        its clause the hours the reader answers at `block` (_so_far). A read
        of the guard that fails is told at DEBUG as the handle's own failed
        read is, counted with no failed reads, and made again at the wait's
        next read. Nothing is told at any other read."""
        if self._awaits_told or status != 2 or self.end - timestamp < HOUR_SECONDS:
            return
        try:
            if self._close_row_at is None:
                at = int(self._reads.call_at(block, self._pox.functions.orderCloseRowAt(self.order_id)))
                if at == 0:
                    self._read_failed(f"orderCloseRowAt answers 0 at block {block}")
                    return
                self._close_row_at = at
            if self._result_limit is None:
                self._result_limit = self._result_limit_at(block)
        except RunEndedError:
            raise
        except Exception as error:
            self._read_failed(provider_message(error))
            return
        seconds = timestamp - self._close_row_at
        if seconds < self._result_limit:
            return
        self._awaits_told = True
        self.runner.logger.warning(CLOSE_AWAITS.format(order=self.order_id, seconds=seconds, hours=self.duration_hours,
                                                       so_far=self._so_far(block)))

    def _result_limit_at(self, block: int) -> int:
        """The limit of a final result in seconds: limitSeconds of the
        parameter set in force at the order's approval (the newest whose
        effectAt is at or before the handle's approval time,
        request_terms.set_in_force), its sets read at `block` through the
        handle's terms reads; else the seconds of the network's run allowance
        (RUN_ALLOWANCE), which result-fields.json v6.limits.networksRule
        states equal to the network's limitSeconds."""
        held = set_in_force(self._terms_reads().parameter_sets(block), self.approved_at)
        return self.runner.network_config.RUN_ALLOWANCE[0] if held is None else int(held[SET_LIMIT_SECONDS])

    def _so_far(self, block: int) -> str:
        """CLOSE_SO_FAR with the hoursBilled the reader's settlementOf answers
        of the order at `block`; the empty string where that read fails, or
        where it answers hoursBilled 0 or an outcome other than 0 (zeros are
        the reader's answer of an order the PoX does not hold), told at
        DEBUG."""
        order_id = self.order_id
        try:
            answer = self._reads.call_at(block, self._terms_reads().reader.functions.settlementOf(order_id))
        except RunEndedError:
            raise
        except Exception as error:
            message = provider_message(error)
        else:
            billed, outcome = int(answer[0]), int(answer[5])
            if billed != 0 and outcome == 0:
                return CLOSE_SO_FAR.format(block=block, billed=billed)
            message = f"the reader answers hoursBilled {billed} and outcome {outcome} at block {block}"
        self.runner.logger.debug(f"The settlement of order {order_id} was not read ({message})")
        return ""

    def terminate(self, wait: bool = True) -> Optional[Dict[str, Any]]:
        """Terminates the order (EthernityCloudRunner.terminate_order) once
        this handle's sends before it have ended, after one read. Of an order
        that read holds PROCESSING and not terminated (_runs_unterminated)
        it tells first TERMINATE_PAYS and, where the lowest input of the
        session that no output answers (_open_input) has been on its way for
        fewer seconds than its limit at a termination, ON_ITS_WAY with those
        seconds and the limit's, the seconds counted from the later of its
        row's block time and the session's start time plus the run's
        allowance, 0 before that time; of any other order it tells neither,
        and terminate_order's answer or refusal stands. With `wait` it
        answers the order's result as the handle sums it up (_summarize),
        else None; for a session that never started, once the order has
        ended. Once a summary was answered, a later call answers the same and
        reads nothing."""
        self._require_attached()
        if self._summarized:
            return self._summary if wait else None
        with self._send_lock, self._working():
            self.read()
            if self._runs_unterminated():
                self.runner.logger.warning(TERMINATE_PAYS)
                held = self._open_input()
                if held is not None and held[1] < held[2]:
                    self.runner.logger.warning(ON_ITS_WAY.format(position=held[0], seconds=held[1], limit=held[2]))
            self.runner.terminate_order(self.order_id)
        return self._summarize() if wait else None

    def _runs_unterminated(self) -> bool:
        """Whether the last read that stood holds the order not terminated
        (orderTerminatedAt) and PROCESSING (getOrderStatus, read at the
        read's block and made again while it fails); False where no read
        has stood."""
        state = self.state
        if state is None or state.terminated_at:
            return False
        status = self.runner._polled(lambda: int(self._reads.call_at(
            state.block, self._pox.functions.getOrderStatus(self.order_id))))
        return status == ORDER_PROCESSING

    def _termination_seconds(self, block: int) -> tuple:
        """(the seconds of an own input's limit at a termination, the seconds
        of the run's allowance): inputSeconds and allowanceSeconds of the
        parameter set in force at the order's approval, read once at `block`
        through the handle's own terms reads and approval time, else the
        network's (the entry's INPUT_LIMIT and RUN_ALLOWANCE)."""
        held = self.runner._set_in_force(self._terms_reads(), block, self.approved_at)
        entry = self.runner.network_config
        if held is None:
            return entry.INPUT_LIMIT[0], entry.RUN_ALLOWANCE[0]
        return int(held[SET_INPUT_SECONDS]), int(held[SET_ALLOWANCE_SECONDS])

    def _open_input(self) -> Optional[tuple]:
        """The lowest input row of the session read as an input that no
        output row answers and that landed before the input cutoff, where an
        output row of the rows bought is left for it, at the block of the
        last read: (its position, the chain seconds it has been on its way,
        the seconds of its limit at a termination); None for none. The
        seconds are the read's time less the later of the row's block time
        and the session's start time (sessionOf's startedAt) plus the run's
        allowance (_termination_seconds), 0 where that time is not past yet:
        the count result-fields.json v6.limits.input.termination states for a
        runner, which reads no run's block before the order's result."""
        state = self.state
        if state is None or self.start is None or state.outputs >= state.admitted:
            return None
        unanswered = set(self._unanswered())
        for row in self.input_rows:
            if row.read.kind != "input" or row.position not in unanswered:
                continue
            landed = self.runner._polled(lambda: self._reads.block(row.block)).timestamp
            if landed >= self.end - SEND_CUTOFF_SECONDS:
                return None
            limit, allowance = self._termination_seconds(state.block)
            return row.position, max(0, state.timestamp - max(landed, state.started_at + allowance)), limit
        return None

    def _summarize(self, guarded: bool = False) -> Optional[Dict[str, Any]]:
        """The order's result as the handle sums it up, once the order has
        ended and a read holds every row of its session: the result's dict as
        get_result_from_order reads it with the keys and the fields of the
        handle's request (EthernityCloudRunner._order_result, whose wait for
        the order's end runs _close_guard at each of its reads where
        `guarded`, close(wait=True)'s summary), with
        `unanswered`, the handles of the input rows no output row answers, and
        `fold_matches`: None where outputs_counted is None, else whether that
        many rows at the least are held and field 9 is the start head folded
        over the first outputs_counted rows held. The rows held fold to
        sessionOf's outputHead, so a field 9 of another fold is told once, by
        the cover line of the result's read (EthernityCloudRunner._output_rows);
        after a termination COUNTED is told. `session_started` says whether
        the session started: once the order has ended, a read at a block not
        below the one its end was read at that holds the session at status 0
        (which a session that never started keeps after its order's end)
        ends the wait, and the summary is the result's dict with
        `unanswered` the empty list, `fold_matches` None and
        `session_started` False; it is True on every other summary. None,
        told, for a session whose start fails its test. The handle is then
        out of the runner's handles. An error the result's read raises is
        raised and the handle is kept; a read the runner's close() ended
        raises the handle's SessionError."""
        with self._working(self._close_guard if guarded else None):
            read = self.runner._order_result(self.order_id, self._keys, dict(self._request))
        if read is None:
            self._require_attached()
            raise SessionError(f"The result of order {self.order_id} was not read: its runner holds no run.")
        answer, fields, ended_at = read
        reads = 0
        while True:
            if reads:
                self._pause()
            self.read()
            reads += 1
            if self.start_refusal is not None or self._held() or self._never_started(ended_at):
                break
        order_id = self.order_id
        if self.start_refusal is not None:
            self.runner.logger.warning(f"The result of order {order_id} is not used: the session's start fails its "
                                       f"{self.start_refusal} test.")
            summary = None
        elif self._never_started(ended_at):
            summary = dict(answer, unanswered=[], fold_matches=None, session_started=False)
        else:
            counted = answer["outputs_counted"]
            summary = dict(answer, unanswered=[{"order_id": order_id, "position": position}
                                               for position in self._unanswered()], fold_matches=None,
                           session_started=True)
            if counted is not None:
                head = self.start.head
                for row in self.output_rows[:counted]:
                    head = fold_head(head, row.row)
                summary["fold_matches"] = counted <= len(self.output_rows) and fields[9] == head.hex()
            if self.state.terminated_at and counted is not None:
                self.runner.logger.warning(COUNTED.format(n=counted))
        self._summary, self._summarized = summary, True
        self.runner._release_session(self)
        return summary
