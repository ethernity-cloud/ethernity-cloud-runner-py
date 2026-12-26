import os
import time
import threading
import weakref
from contextlib import contextmanager
from queue import Empty, Queue
from types import SimpleNamespace
from typing import Callable, Iterator, List, Optional, Dict, Any, Tuple
from eth_account import Account
from eth_account.messages import encode_defunct
from web3 import Web3
from web3.contract.contract import Contract
from eth_abi import decode as abi_decode
from eth_utils import keccak
from web3.exceptions import ContractLogicError, Web3RPCError
from web3.logs import DISCARD
from .errors import (FeeCeilingError, install_web3_rpc_error_filter, raw_rpc_error_message, provider_message,
                     RunEndedError)
from .contract.operation.imageRegistryContract import ImageRegistryContract
from .contract.operation.protocolContract import deployment, protocolContract
from .contract.abi.keySetAbi import APPROVALS_ABI, POX_APPROVALS_ABI
from .contract.abi.poxAbi import REGISTRY_ABI
from .chain_reads import (ChainReads, Clock, Highest, NodeError, NotHeld, challenge_of, request_of,
                          request_strings as request_strings_of)
from . import request_terms, result_report, stored_result, task_digest
from .sends import Send, SendRefused, SendReverted, Sender
from .key_sets import ChainKeySetReads, KeySet, runner_key_set
from .rpc import read_again, rpc_answers
from .state_cache import StateCache, parse_result_envelope
from .state_registry import (NoStateRegistry, State, StateRegistry, joined_key, key_hash, key_literal,
                             registry_address)
from .result_states import (MAX_ENTRIES, REFUSED, REPLACED, SAVED, entry_refusal, standing_of,
                            wallet_refusal)
from . import suite2_envelope
from .challenge_blob import challenge_line, make_blob
from .crypto import sha256
from .request_strings import image_string, input_string, payload_string, raw_cid_digest, reserved_prefix, suite_of
from .result_keys import FileKeyStore, KeyRing, KeyStoreError, RequestKeys, ResultKeyStore, new_request_keys
from .result_seal import RESULT_TXT_MAX_BYTES, ResultRefused, open_result
from .suite2_envelope import KIND_CHALLENGE, KIND_INPUT, KIND_PAYLOAD, SealOf
from .suite2_kem import KEM
from .enums import (
    ECNetwork,
    ECEvent,
    ECStatus,
    ECLog,
    UNSAFE_NETWORK_SUFFIX,
    UNSAFE_TRUSTEDZONE_SUFFIX,
    network_entry,
    task_status_name,
)
from .ipfs import ETHERNITY_GATEWAY, IPFSClient, PUBLIC_INTAKE, cidv1_raw
from .utils import normalize_node_address
import logging
TRUSTEDZONE_VERSION = "v3"
# The VERSION() of the PoX of this release (Ethernity20.sol).
RELEASE_VERSION = "2.0"
# The bit of suitesAdmitted() that admits suite 2: bit s - 1 for suite s.
SUITE2_BIT = 2
# How long, in chain time from the result's time (orderResultAt), its
# result.txt is asked for; after it the result is given with its code alone.
RESULT_READ_SECONDS = 7200
# The topic of the PoX's OrderResult(uint256 indexed orderId, string result).
ORDER_RESULT_TOPIC = keccak(text="OrderResult(uint256,string)")
# What the runner tells of a result under code 32 whose field 2 is the
# SHA-256 of result_report.NO_RESULT_KEY_TEXT, the trustedzone's end where the
# challenge holds no result key of the form; what it tells of another result
# that names no object.
NO_RESULT_KEY = "The challenge of this request holds no result key: a defect of the request."
NO_RESULT_TEXT = "the node stored no result text"
NOT_SERVED = ("its result.txt was not served within {s} s of chain time after the result: the result is given with "
              "its code, and attach_task({order}) reads it later")
STARTED = "The node's enclave has started."
# What ended an order CANCELED with no result, by its settlementOutcome.
ENDED_UNRESULTED = {2: "the validators refunded the order while it ran", 3: "it expired",
                    4: "it was rejected"}
STARTED_NO_PROGRAM = "No program was started."
STARTED_LATE = "The program started {s} s after the order's start was recorded."
OUTPUT_COVER = ("Order {order}: the result counts {counted} output rows with the head {head}, and the order's "
                "session holds {outputs} with the head {session_head}: its node posted a cover other than the "
                "result's. Nothing else of the result changes.")
SAVES_STAND = ("The order's session holds rows on the chain: its saves stand, and the task is not sent again.")
LARGE_FILES_KEPT = ("The order's files are above the bound the validators check, so a fault of their delivery is "
                    "the requester's: the task is not sent again.")
# What attach_task and attach_session tell of a request whose keys the key
# store does not give: `instead` names the call that serves its order, read
# at the call's head (_keys_not_held): KEYS_CANCEL for a request AVAILABLE or
# whose order is OPEN, KEYS_TERMINATE for an order that runs, nothing for an
# order that has ended or a request canceled.
KEYS_NOT_HELD = ("The keys of request {id} are not in {location}: its result could not be opened. Attach where "
                 "they are{instead}.")
KEYS_CANCEL = ", or cancel_request({id})"
KEYS_TERMINATE = ", or terminate_order({order})"
# What attach_session(order_id, approve=False) tells of an OPEN order.
NOT_APPROVED = ("Order {order} waits for its approval and was not approved: its handle sends nothing until the "
                "order is approved, which attach_session({order}) does.")
# What attach_session() and attach_task() raise of an OPEN order whose end
# lies too near to run (_too_late): the order rejected and its request
# cancelled, NoNodeError (TOO_NEAR_CANCELLED); the order rejected and a node's
# order placed on the request before its cancel, RequestError
# (TOO_NEAR_BOOKED), `call` the call that serves the order placed.
TOO_NEAR_CANCELLED = ("Order {order} ends too near to run: it is rejected, and request {id} was cancelled; its escrow "
                      "is in your balance inside the PoX.")
TOO_NEAR_BOOKED = ("Order {order} ends too near to run: it is rejected, and a node placed order {placed} on request "
                   "{id} before its cancel: {call}({placed}) serves that order.")
# What attach_session() raises (RequestError) where the OPEN order it was
# given ended unapproved: ENDED_UNAPPROVED, then what stands of its request at
# the block read, by the request's status (ENDED_STANDS).
ENDED_UNAPPROVED = ("Order {order} ended unapproved: attach_session() approves no other order and makes no handle. At "
                    "block {block} request {id} ")
ENDED_STANDS = {
    request_terms.REQUEST_AVAILABLE: ("is AVAILABLE with its escrow: list_requests() names the order a node places "
                                      "on it, and cancel_request({id}) returns the escrow."),
    request_terms.REQUEST_BOOKED: "is booked by order {placed}: attach_session({placed}) approves it and gives its handle.",
    request_terms.REQUEST_CANCELED: "is canceled: its escrow is in your balance inside the PoX.",
}
FILE_NOT_SERVED = ("The file {cid} of request {id} is served by no endpoint (the caller's IPFS API, the network's "
                   "gateway, the public one): nothing is approved. cancel_request({id}) returns its escrow.")
TERMINATED = ("Order {order} is terminated: its result counts the hours served, at least one once it started, "
              "and the rest of its escrow returns to your balance inside the PoX with the validators' verdict.")
# The end of a run whose result's row is terminated (task code 43), and the
# hours the reader's settlementOf answers where that read answers.
TERMINATED_END = ("Order {order} was terminated by its data owner: the hours it served are billed, at least one once "
                  "it started{hours}. settlement({order}) reads what the validators' verdict decides.")
TERMINATED_HOURS = "; at block {block} the reader's settlementOf answers hoursBilled {hours}"
MONEY_BACK = ("The unused escrow returns to your balance inside the PoX when the validators judged the order; the "
              "next request draws on it, withdraw() takes it out.")
# The settlement outcomes of an order (settlementOutcome, settlementOf).
OUTCOMES = {0: "not judged yet", 1: "validated", 2: "invalidated", 3: "expired", 4: "rejected", 5: "reclaimed"}
OUTCOME_RECLAIMED = 5
VALIDATORS_JUDGE = "The validators judge this order: it ended without a result."
VERDICT_HELD = "the approvals contract holds a sealed verdict of the order: it is waited for."
EXPIRY_OFF = ("Order {order} has no result at its deadline, and the setting expire_orders is off: the order stays "
              "live, and nothing was sent for it.")
EXPIRED = ("Order {order} has expired: it ended without a result, and its escrow, less the fixed pay of the notice "
           "and the expiry, is in the balance inside the PoX{refund}.")
RESENT_UNCOVERED = ("The task is sent again as a new request with an escrow of its own before the first order's "
                    "comes back with the validators' verdict, and the wallet does not cover it")
# What is told of a result's states that do not stand as it gives them
# (result_states; EthernityCloudRunner._hold_states), each once, the key
# shown as its literal (state_registry.key_literal).
STATE_REPLACED = ("Order {order}: the state of key {key} at version {version} stood on the chain, and a later save "
                  "of the key took its place: the state registry holds version {held}.")
STATE_REFUSED = ("Order {order}: the save of key {key} at version {version} did not stand: the PoX passed it over "
                 "(CommitRefused, output row {rows}), and the state registry holds version {held}.")
STATE_UNSAVED = ("Order {order}: the state of key {key} the result gives at version {version} is not the state "
                 "registry's, which holds version {held}.")
STATE_WALKED = " The key's chain was read back {walked} commits, to version {lowest}."
NO_STATE = "Order {order}: the result's esr entry {index} is no state ({why}): it is given as the program wrote it."
ESR_NO_STATE = ("Order {order}: the result's esr names no state ({why}): its entries are given as the program wrote "
                "them.")
PAST_ENTRIES = "it is past the entries held to the chain"
STATES_PAST = ("Order {order}: the result names {count} esr entries; the first {held} are held to the chain, and "
               "the rest are given as the program wrote them, with no standing.")
STATES_UNREAD = "Order {order}: {refusal} The states the result names are given with no standing."
LOCAL_STATES = "LOCAL mode reads no chain"
# The chain the state cache keeps the states of LOCAL mode under, which
# reads no chain and no registry (EthernityCloudRunner._cache_chain).
LOCAL_CHAIN = "LOCAL"
# The readings of a stored result under which its signer and its tag stand,
# and its result.txt is read.
TEXT_READ = (None, "fields", stored_result.NO_CODE)
# How long, in chain time from the request's createdAt or from a rejection,
# check_order_for_task waits for a node to place an order on the DO request
# before it cancels it; set_order_wait changes it.
DEFAULT_ORDER_WAIT_SECONDS = 1800
# The chain time past the first block read past a deadline at which the runner
# sends what it ends by time: the first block after a standstill carries the
# whole gap, and a node's send held in the pool meanwhile is mined first.
CANCEL_AFTER_SECONDS = 60
# How often the wait for a node is told.
ORDER_WAIT_TOLD_SECONDS = 60
# How long, on the runner's clock, the reads of a wait fail with none
# answering between before it is told at WARNING (WAIT_FAILING): the figure
# of ORDER_WAIT_TOLD_SECONDS. A read that answers after that is told once more
# (WAIT_ANSWERS). `wait` names the wait: "the wait" of _polled, "session <o>"
# of a session handle's reads.
READS_FAILING_SECONDS = ORDER_WAIT_TOLD_SECONDS
WAIT_FAILING = ("The reads of {wait} have failed for {seconds} s with none answering ({message}); they are made "
                "again.")
WAIT_ANSWERS = "The reads of {wait} answer again after {seconds} s of failed reads."
# The AVAILABLE offers the wait for a node reads with the PoX's reader
# (cheapestOffer), at one block: the newest OFFERS_READ DP requests at the
# most, OFFER_WINDOW a call, when the wait begins and at every OFFERS_EVERY-th
# line of it after.
OFFERS_READ = 1024
OFFER_WINDOW = 256
OFFERS_EVERY = 10
# What a line of the wait adds where no AVAILABLE offer covers the request.
NO_OFFER_WITHIN = (" No AVAILABLE offer {scope} covers it within its ceiling of {ceiling} GFLOPS; the cheapest "
                   "AVAILABLE offer that covers its resources holds {gflops} GFLOPS.")
NO_OFFER = " No AVAILABLE offer {scope} covers its resources."
OFFERS_AT = "at block {block}"
OFFERS_NEWEST = "among the newest {count:,} offers at block {block}"
# The time past the order's start time-out its end must lie ahead of the block
# for the order to be approved: the trustedzones' stop margin and start
# allowance (result-fields.json v6.run.networks startAllowanceSeconds).
APPROVAL_MARGIN_SECONDS = 600
# settlementOutcome of a rejected order.
OUTCOME_REJECTED = 4
# How many times an add refused or reverted is tried again once the escrow or
# the funds moved, and a cancel_request whose request a node booked.
ADD_ATTEMPTS = 3
CANCEL_ATTEMPTS = 3
# The chain time back from the head in which the wallet's open requests are
# told before an add (request_terms.STILL_OPEN).
OPEN_REQUESTS_SECONDS = 7200
# The hours list_requests looks back past the longest order where it is given
# none: a day.
LIST_REQUESTS_EXTRA_HOURS = 24
# The requests the runners of this process hold, by ((chain id, PoX), id).
_HELD_REQUESTS = set()
# The least rows a session's request buys in each direction (relays_per_hour
# x its hours): an input and the close row (session-rows.json bounds.admitted).
SESSION_ROWS_LEAST = 2
# What a run is refused with that names no IPFS API of the caller's own.
NO_STORAGE = ("No IPFS API of the caller's own is set: a run's files are added to a Kubo RPC API the caller names "
              "with set_storage_ipfs(url, token) before the run, and no payload intake serves a network of this "
              "release. Nothing was sent.")
# What payload_metadata() and input_metadata() raise on a runner that holds
# no keys of a request, whose digests are made under them.
NO_REQUEST_KEYS = ("The payload and input strings of a request hold digests under the keys of its challenge, and "
                   "this runner holds none: image_metadata() draws them. Nothing was sealed or added.")


class RequestError(RuntimeError):
    """A run's failure after its request was added: `do_request_id` and,
    once known, `order_id` name them."""

    def __init__(self, message: str, do_request_id: Optional[int], order_id: Optional[int]) -> None:
        super().__init__(message)
        self.do_request_id = do_request_id
        self.order_id = order_id


class NoNodeError(RequestError):
    """No node placed an order on the request in its wait: it is cancelled,
    and its escrow is in the wallet's balance inside the PoX."""
# How often the chain is read while the order a node places on the request
# (orderOfDORequest at one block), its approval, the order's end, a session's
# rows and the result's object are waited for: each is then seen
# within seconds of its block, and a wait costs the block time and nothing
# more.
CHAIN_POLL_SECONDS = 5
# The widest block range one eth_getLogs call asks for. The LitVM LiteForge
# RPC hosted by Zeeve (rpc.testnet.liteforge.zeeve.net) refuses a wider one:
# "eth_getLogs range exceeds 3000 blocks; split the range".
GET_LOGS_MAX_BLOCKS = 3000
# How many times a read a DO request depends on (the wallet's token balance,
# the PoX's order count, the wallet's allowance for the protocol) is tried,
# and the seconds between the tries, before the read's failure fails the
# request (_read_before_request): one RPC request the provider drops does not
# refuse a request the chain would accept.
PRE_REQUEST_READ_ATTEMPTS = 3
PRE_REQUEST_READ_RETRY_SECONDS = 2
# How long connect(), run(), run_session(), attach_session(), set_network()
# and set_private_key() wait for a run that close() ended while its thread
# was at work (in a request to the RPC or the storage, or in a wait between
# two), before they raise RuntimeError (_await_closed_run). It is above one
# RPC request at its longest (rpc.RPC_REQUEST_MAX_SECONDS, 20 s) followed by
# one poll interval (CHAIN_POLL_SECONDS).
RUN_END_WAIT_SECONDS = 30
# The message of the RuntimeError of connect(), run(), run_session(),
# attach_session(), set_network() and set_private_key() when close() was
# called while the call waited for the runner: the call does nothing.
CLOSED_WHILE_WAITING = ("The runner was closed with close() while {call} waited for it: {call} did nothing. A closed "
                        "runner takes a key with set_private_key() and connect() again; another "
                        "EthernityCloudRunner serves meanwhile.")
# The message of the errors.RunEndedError raised in the thread of a run or of
# a session submission once close() has ended it: for a transaction it would
# send (_sender) and for the handle it would return (_hold_session).
RUN_ENDED = ("The runner was closed with close() while this run or session submission was in progress: it has "
             "ended, and nothing more of it is sent.")
# What the errors.RunEndedError of a session submission close() ended adds
# when the submission's DO request was sent, which holds its escrow once
# mined: RUN_ENDED_REQUEST when its id was read from the receipt,
# RUN_ENDED_REQUEST_SENT when only its transaction was sent; RECOVER is how
# the escrow comes back.
RECOVER = ("on a connected runner of the same network and wallet, runner.cancel_request(id) returns "
           "the escrow while no order of the request runs; once a node has placed an order on it, "
           "list_requests() names the request with its order and the order's status, "
           "attach_session(order_id) approves the order and gives a handle that closes it, and list_sessions() "
           "names the order once it is approved and runs.")
RUN_ENDED_REQUEST = " Its DO request {request_id} was sent in transaction {request_hash} and holds its escrow: " + RECOVER
RUN_ENDED_REQUEST_SENT = (" Its DO request was sent in transaction {request_hash}: once mined, the request holds its "
                          "escrow and its id is the _rowNumber of the transaction's _addDORequestEV event; " + RECOVER)
# How the escrow of a task's request comes back, where its order goes on
# through attach_task().
RECOVER_TASK = ("on a connected runner of the same network and wallet, runner.cancel_request(id) returns the escrow "
                "while no order of the request runs; once a node has placed an order on it, list_requests() names "
                "the request with its order and the order's status, and attach_task(order_id) goes on with the task "
                "and answers its result.")
# What a failure after a request's add and before its order's approval adds
# where it names no request itself: the RequestError run_session() raises
# of a session's request (OPEN_REQUEST), and run()'s last_error of a task's
# (OPEN_TASK_REQUEST, _open_request_note).
OPEN_REQUEST = " Request {id} holds its escrow: " + RECOVER
OPEN_TASK_REQUEST = " Request {id} holds its escrow: " + RECOVER_TASK
# The message of the RuntimeError of run(), run_session() and attach_session()
# on a runner without a protocol contract: one never connected, or closed.
NOT_CONNECTED = ("{call} needs a connected runner: this one holds no protocol contract (it was not connected, or "
                 "it was closed with close()). Give it a key with set_private_key() and call connect() first.")


class OperatorFaultError(Exception):
    """An end whose row says the task is sent again (result_report), of an
    order its request can serve no more and whose session holds no row:
    the runner sends the task again as a new request, with an escrow of its
    own; the failed order's comes back with the validators' verdict."""


def _plain_field(fields: List[str], index: int) -> Optional[int]:
    """Field `index` of a result string as a plain decimal, None where it
    is absent or of another form."""
    if len(fields) <= index or stored_result.field_refusal(fields[index]) is not None:
        return None
    return int(fields[index])


def _refuse_key(call: str, key: Any) -> None:
    """TypeError, before anything is read, for a key of the state call
    `call` that is no string, or the empty string."""
    if not isinstance(key, str) or key == "":
        given = "the empty string" if isinstance(key, str) else type(key).__name__
        raise TypeError(f"{call} takes a key, a string of one character or more, not {given}")


class _FailedReads:
    """The failed reads of the wait `wait`, on `clock`: once they have failed
    for READS_FAILING_SECONDS with none answering between, WAIT_FAILING is
    told at WARNING with the last failure's message (provider_message), once;
    WAIT_ANSWERS is told once more when a read answers after that."""

    def __init__(self, logger: logging.Logger, clock: Clock, wait: str) -> None:
        self.logger = logger
        self.clock = clock
        self.wait = wait
        # The time of the first failed read with none answering since, None
        # while the reads answer; whether WAIT_FAILING was told of them.
        self.since: Optional[float] = None
        self.told = False

    def failed(self, error: BaseException) -> None:
        now = self.clock.monotonic()
        if self.since is None:
            self.since = now
        if not self.told and now - self.since >= READS_FAILING_SECONDS:
            self.told = True
            self.logger.warning(WAIT_FAILING.format(wait=self.wait, seconds=int(now - self.since),
                                                    message=provider_message(error)))

    def answered(self) -> None:
        if self.told:
            self.logger.warning(WAIT_ANSWERS.format(wait=self.wait, seconds=int(self.clock.monotonic() - self.since)))
        self.since, self.told = None, False


class _Run:
    """One run() of a runner, or one run_session() or attach_session() call.
    `contract` is the protocol contract the runner held when it began, the
    one its transactions go through (EthernityCloudRunner._sender); `ended`
    is set once the thread that works for it has left it. `request_hash` and
    `request_id` are the transaction hash and the id of the DO request it
    sent, once the add (_add_request) has them; None before."""

    def __init__(self, contract: Optional[protocolContract]) -> None:
        self.contract = contract
        self.ended = threading.Event()
        self.request_hash: Optional[str] = None
        self.request_id: Optional[int] = None
        # The requests the run added, as _HELD_REQUESTS keeps them, until the
        # run is over.
        self.held: set = set()

    def release(self) -> None:
        """Takes the run's requests out of those the runners of this process
        hold (_HELD_REQUESTS)."""
        _HELD_REQUESTS.difference_update(self.held)
        self.held.clear()


class EthernityCloudRunner:
    def __init__(self, network_name="BLOXBERG", network_type="TESTNET", contracts: Optional[Dict[str, str]] = None
                 ) -> None:
        """A runner of a PoX 2.0 network of the table (enums.ECNetwork), or
        of the SDK's local test API for the name LOCAL. `contracts`,
        {"pox": <address>, "token": <address>}, names the PoX and the token
        of a deployment of the network in place of the table's; a network
        whose entry records none takes a run only with them. ValueError for
        a name the table does not hold, naming the package that serves it
        for a network of the PoX 1.x contracts (enums.network_entry), and for
        contracts of another form."""
        install_web3_rpc_error_filter()
        self.logger = logging.getLogger(__name__)
        self.logger.setLevel(logging.ERROR)  # Default to ERROR; set via set_log_level
        # LOCAL mode: run tasks against the SDK's local test API (`ecld-test
        # serve`) instead of the blockchain. Same runner surface — run(),
        # get_state(), get_result() — no wallet, no gas, no SGX. The endpoint
        # can be overridden with ECLD_LOCAL_ENDPOINT.
        self.local_mode = network_name.upper() == "LOCAL"
        if self.local_mode:
            self.local_endpoint = os.environ.get(
                "ECLD_LOCAL_ENDPOINT", "http://127.0.0.1:8745"
            ).rstrip("/")
            self.network_config = None
        else:
            self.network_config = network_entry(network_name, network_type)
            if contracts is not None:
                deployment(network_name, network_type, contracts)
        # The PoX and the token the caller gave for the network, None for the
        # table's (protocolContract.deployment).
        self.contracts: Optional[Dict[str, str]] = dict(contracts) if contracts is not None else None
        # The contracts the runner's PoX names, read by verify_protocol at one
        # block: "image_registry", "state_registry", "approvals", "matching",
        # "pricing", "reader", "reservation_broker"; None before.
        self.release_contracts: Optional[Dict[str, str]] = None
        # The steady clock and the waits of the runner's reads and sends.
        self._clock = Clock()
        self.private_key: str = ""
        self.signer: Optional[Account] = None
        self.node_address: str = ""
        # The request in hand's keys, the CID of its challenge and the
        # challenge's stored line (image_metadata).
        self.request_keys: Optional[RequestKeys] = None
        self.challenge_ipfs_hash: str = ""
        self.challenge_line: str = ""
        # Where the keys of the runner's requests are kept (set_key_store),
        # and the wallet's keys in it (key_ring).
        self.key_store: ResultKeyStore = FileKeyStore()
        self._key_ring: Optional[KeyRing] = None
        self.do_hash: Optional[str] = None
        self.do_request: int = -1
        # The count of requests read before the add of the request in hand,
        # from which it is looked for again (_held_to_request).
        self.request_from_id: Optional[int] = None
        # (request id, ask, ceiling) of the request this runner added last,
        # what the wait for a node asks the PoX's reader of offers
        # (request_terms.offer_ask, _offers_note); None before an add and
        # after a move of the network or the wallet (_drop_order).
        self._offer_ask: Optional[Tuple[int, tuple, int]] = None
        self.order: Optional[Any] = None
        self.order_id: int = -1
        self.script_hash: str = ""
        self.file_set_hash: str = ""
        self.input_data: Optional[str] = None
        # Runner-managed ESR state cache. ON BY DEFAULT: esr_read serves
        # unchanged state after a free on-chain check, so repeat reads cost no
        # orders. The default backend is in-memory (no disk writes); call
        # enable_state_cache(file=...) for persistence, or disable_state_cache()
        # to turn it off entirely.
        self.state_cache: Optional[StateCache] = None
        self._state_cache_disabled: bool = False
        # enclave name -> ESR wallet, learned from result envelopes; lets
        # esr_read() resolve the wallet without an explicit argument and
        # self-heal across enclave identity rotation.
        self._esr_wallet_memo: Dict[str, str] = {}
        self.enclave_image_ipfs_hash: str = ""
        self.enclave_public_key: str = ""
        self.enclave_docker_compose_ipfs_hash: str = ""
        # The hash of the trustedzone image and its suite-2 key set the run's
        # objects are sealed to, read through the gate of
        # get_enclave_details; "" and None before. A session handle of
        # run_session() keeps them as the build its request was sealed to.
        self.trustedzone_image_hash: str = ""
        self.trustedzone_key_set: Optional[KeySet] = None
        self.securelock_enclave: Optional[str] = None
        self.event_queue: Queue = Queue()  # Queue to store events
        self.processed_events: List[str] = []  # List to store processed events
        self.task_thread: Optional[threading.Thread] = None
        self.status: ECStatus = ECStatus.RUNNING
        self.progress: ECEvent = ECEvent.INIT
        self.last_error: Optional[str] = None
        self.result: Optional[Any] = None
        self.log_level: ECLog = ECLog.ERROR
        self.running: bool = False
        self.network_name: str = network_name.upper()
        self.network_type: str = network_type.upper()
        self.trustedZoneImage: str = "local" if self.local_mode else self.network_config.TRUSTEDZONE_IMAGE
        self.block_time: int = 1 if self.local_mode else self.network_config.BLOCK_TIME
        self.ipfs_client: Optional[IPFSClient] = None
        self.contract: Optional[protocolContract] = None
        self.token_contract: Optional[Contract] = None
        self.protocol_contract: Optional[Contract] = None
        self.image_registry_contract: Optional[ImageRegistryContract] = None
        self.resources: Optional[Dict[str, int]] = None
        self.securelock_version: Optional[str] = None
        # The fee ceiling set_max_fee_per_gas gave, in gwei, which every
        # protocol contract the runner builds holds; None where it gave none.
        self.max_fee_per_gas: Optional[int] = None
        # Held by connect() and by run() while it starts its thread, by
        # run_session() and attach_session() for the whole call, and by
        # set_network() and set_private_key() while they build and assign.
        self._run_lock = threading.Lock()
        # Held by connect(), set_network() and set_private_key() while they
        # build and assign the runner's protocol contract, network and key,
        # and by close() while it retires the protocol contracts and drops the
        # contracts, the signer and the key: close() waits for a change in
        # progress and then ends what it left, and a change that waited for
        # close() does nothing (_closes).
        self._change_lock = threading.Lock()
        # How many times close() has dropped the runner's contracts and key,
        # counted as it lets the change lock go: a call that finds another
        # count than at its start began before a close() was done, and
        # raises CLOSED_WHILE_WAITING (_refuse_closed_since).
        self._closes = 0
        # The protocol contracts the runner built (_protocol_contract) that
        # are still referenced: close() retires each of them, and
        # set_max_fee_per_gas sets the ceiling of each.
        self._contracts = weakref.WeakSet()
        # Whether the task in hand's sealed payload or input is above the
        # bound of a file the validators check (_seal_artefact).
        self._large_files = False
        # Whether the runner expires an order of its own past its deadline
        # (set_expire_orders).
        self.expire_orders = True
        # The run in progress: the run() whose thread is at work, or the
        # run_session() or attach_session() call under way; None otherwise.
        self._run: Optional[_Run] = None
        # The run close() ended, until a later call has seen its thread leave
        # it (_await_closed_run).
        self._closed_run: Optional[_Run] = None
        # The session handles run_session() and attach_session() returned,
        # until close() detaches them.
        self._sessions: List[Any] = []
        # Held while a submission adds its handle to _sessions, while a
        # handle whose close(wait=True) returned is taken out of it, while
        # close() takes the run in progress and the handles, so a handle is
        # either added before close() and detached by it, or not added, and
        # while _contracts is changed or read.
        self._handles_lock = threading.Lock()
        # .run is the run the calling thread works for (_process_events,
        # _submission); unset in every other thread. .session is the session
        # handle it works for and .guard the test that handle's close() runs
        # at the reads of the wait for the order's end (_order_end), set by
        # EthernityCloudSession._working.
        self._calling = threading.local()
    def set_network(self, network_name: str, network_type: str, contracts: Optional[Dict[str, str]] = None) -> None:
        """Moves the runner to another network, whole. The names, the table
        entry, the default trustedzone and the block time become the
        network's, and its PoX and token those of `contracts` where given
        (as the constructor takes them), else the table's. On a connected
        runner the protocol and token contracts are
        built again for the network, as connect() builds them, so that every
        later read and transaction goes to the network's contracts at its
        RPC. The image registry contract, the order with its request's
        challenge and block, the node, the enclave details and the ESR
        wallets learned on the network left are dropped, and an intake client
        is rebuilt under the network's key. The protocol contract of the
        network left is retired (protocolContract.retire): it sends nothing
        more. The key, a storage of the runner's own, the fee ceiling
        set_max_fee_per_gas gave, the resources and the last run's outcome
        stay, and the ESR state cache keeps each network's entries under that
        network. A call that raises changes nothing: ValueError for a name
        the table does not hold, RuntimeError while a run or a session is in
        progress or the thread of a run close() ended is still at work
        (_while_idle), RuntimeError (CLOSED_WHILE_WAITING) when close() was
        called while the call waited, ConnectionError when the network's
        provider does not answer a connected runner. A close() called while
        the call builds and assigns waits for it, and then ends what it
        assigned."""
        closes = self._closes
        name, kind = network_name.upper(), network_type.upper()
        network_config = network_entry(name, kind)
        if contracts is not None:
            deployment(name, kind, contracts)
        with self._while_idle("set_network()", f"Use another EthernityCloudRunner for {name} {kind}.", closes):
            contract = None
            if self.contract is not None:
                contract = self._protocol_contract(name, kind, self.signer, contracts)
                if not rpc_answers(contract.get_provider()):
                    raise ConnectionError("Failed to connect to Web3 provider.")
            # A client of the intake holds the intake's key of its network,
            # so one built for the network left is built again for this one.
            ipfs_client = self.ipfs_client
            if ipfs_client is not None and ipfs_client.intake_url:
                ipfs_client = self._intake_client(ipfs_client.intake_url, f"{name.lower()}_{kind.lower()}")
            left = self.contract
            self.network_name, self.network_type, self.network_config = name, kind, network_config
            self.contracts = dict(contracts) if contracts is not None else None
            self.release_contracts = None
            self.trustedZoneImage = network_config.TRUSTEDZONE_IMAGE
            self.block_time = network_config.BLOCK_TIME
            self.ipfs_client = ipfs_client
            if contract is not None:
                self._hold_contract(contract)
                left.retire(f"The runner was moved to {name} {kind} with set_network()")
            self.image_registry_contract = None
            self._drop_order()
            self.enclave_image_ipfs_hash = ""
            self.enclave_public_key = ""
            self.enclave_docker_compose_ipfs_hash = ""
            self.trustedzone_image_hash = ""
            self.trustedzone_key_set = None
            self._esr_wallet_memo = {}
    def set_private_key(self, private_key: str) -> None:
        """Gives the runner another wallet, whole. `private_key` is 64 hex
        digits prefixed with 0x. The key and the signer become the wallet's,
        and on a connected runner the protocol contract is built again for
        the runner's network with that signer, as connect() builds it, so
        that every later transaction is signed by the wallet and every read
        is made for it. What the wallet left had in hand is dropped: the
        image registry contract built with its signer, and its order with
        its request's challenge and block and its node; the protocol contract
        built with its signer is retired (protocolContract.retire) and sends
        nothing more. The network, the storage, the fee ceiling
        set_max_fee_per_gas gave, the resources, the enclave details, the ESR
        state cache and the last run's outcome stay. A call that raises
        changes nothing: ValueError for a string of another form and for the
        key zero, the error eth_account raises for a key it does not take,
        RuntimeError while a run or a session is in progress or the thread of
        a run close() ended is still at work (_while_idle), RuntimeError
        (CLOSED_WHILE_WAITING) when close() was called while the call waited.
        A close() called while the call builds and assigns waits for it, and
        then ends what it assigned. No message of the call holds the key."""
        closes = self._closes
        if not private_key.startswith("0x") or len(private_key) != 66:
            raise ValueError("Invalid private key format. Must be 64 hex chars prefixed with 0x.")
        if not private_key[2:].strip("0"):
            raise ValueError("Invalid private key: it is zero, and a secp256k1 private key is from 1 to the order "
                             "of the curve less 1.")
        signer = Account.from_key(private_key)
        with self._while_idle("set_private_key()", "Use another EthernityCloudRunner for another wallet.", closes):
            contract = None
            if self.contract is not None:
                contract = self._protocol_contract(self.network_name, self.network_type, signer, self.contracts)
            left = self.contract
            self.private_key = private_key
            self.signer = signer
            if contract is not None:
                self._hold_contract(contract)
                left.retire("The runner was given another wallet with set_private_key()")
            self.image_registry_contract = None
            self._drop_order()
    @contextmanager
    def _while_idle(self, call: str, instead: str, closes: int):
        """The runner's lock and its change lock, held for a change of its
        network or its wallet. connect(), run(), run_session() and
        attach_session() work under the runner's lock, so one that is
        starting holds it before is_running() says so; close() takes the
        change lock to end what the change assigned. RuntimeError naming
        `call` and `instead` when the runner's lock is held or something of
        the runner is in progress: a run whose thread is at work or a session
        submission (_run), a session handle the runner holds (_sessions), or
        the running flag. RuntimeError from _await_closed_run while the
        thread of a run close() ended is still at work, and
        CLOSED_WHILE_WAITING when close() was called since the call began,
        whose count of close() calls was `closes`."""
        in_progress = (
            f"A run or a session of this runner is in progress on {self.network_name} {self.network_type}: "
            f"{call} is refused until the run has ended or, after a session, the session is closed with "
            f"session.close(wait=True) or the runner with close(). {instead}")
        if not self._run_lock.acquire(blocking=False):
            raise RuntimeError(in_progress)
        try:
            self._refuse_closed_since(closes, call)
            self._await_closed_run(call)
            if self._run is not None or self._sessions or self.running:
                raise RuntimeError(in_progress)
            with self._change_lock:
                self._refuse_closed_since(closes, call)
                yield
        finally:
            self._run_lock.release()
    def _refuse_closed_since(self, closes: int, call: str) -> None:
        """RuntimeError (CLOSED_WHILE_WAITING) naming `call` when close() was
        called since the call began, whose count of close() calls was
        `closes`."""
        if self._closes != closes:
            raise RuntimeError(CLOSED_WHILE_WAITING.format(call=call))
    def _await_closed_run(self, call: str) -> None:
        """Waits for the thread of the run close() ended to leave it, for up
        to RUN_END_WAIT_SECONDS, and raises RuntimeError naming `call` when
        it has not by then. That thread sends no transaction (_sender);
        until it has left the run the runner takes no new network, wallet,
        connection, run or session."""
        run = self._closed_run
        if run is None:
            return
        if not run.ended.wait(RUN_END_WAIT_SECONDS):
            raise RuntimeError(
                f"The run this runner was closed during is still at work in its thread, which was waited for "
                f"{RUN_END_WAIT_SECONDS} s: {call} is refused until that thread has ended. The thread sends "
                "no transaction. Call again later, or use another EthernityCloudRunner.")
        self._closed_run = None
    @contextmanager
    def _submission(self):
        """A run_session() or attach_session() call as the runner's run in
        progress, worked for by the calling thread: yields its _Run, which
        close() ends. What the call raises once close() has ended it is
        raised as errors.RunEndedError, with the error of the step the call
        was in as its cause: a read through a contract close() dropped, or a
        wait close() stopped, which reports its step as failed. When the call
        had sent its DO request, the RunEndedError names it (RUN_ENDED_REQUEST,
        RUN_ENDED_REQUEST_SENT, and its request_id and request_hash) and how
        its escrow comes back. When the call is over the runner has no run in
        progress."""
        run = _Run(self.contract)
        self._run = run
        self._calling.run = run
        try:
            yield run
        except Exception as error:
            if self._run is not run:
                if run.request_hash is None and isinstance(error, RunEndedError):
                    raise
                message = RUN_ENDED
                if run.request_id is not None:
                    message += RUN_ENDED_REQUEST.format(request_id=run.request_id, request_hash=run.request_hash)
                elif run.request_hash is not None:
                    message += RUN_ENDED_REQUEST_SENT.format(request_hash=run.request_hash)
                raise RunEndedError(message, run.request_id, run.request_hash) from error
            raise
        finally:
            if self._run is run:
                self._run = None
            del self._calling.run
            run.release()
            run.ended.set()
    def _hold_session(self, run: _Run, session: Any) -> None:
        """Adds the handle the run_session() or attach_session() call `run`
        made to the runner's handles. errors.RunEndedError when close() ended
        that call: the handle is not added and the call does not return it."""
        with self._handles_lock:
            if self._run is not run:
                raise RunEndedError(RUN_ENDED)
            self._sessions.append(session)
    def _begin_run(self) -> None:
        """The start of a run(), a run_session() or an attach_task(), once
        the call's refusals have passed and the run before it has ended: the
        last error, the result, processed_events and the event queue
        emptied, then the status RUNNING and the progress INIT, as a first
        run's. run() then fills the queue (_populate_event_queue)."""
        self.last_error = None
        self.result = None
        self.processed_events = []
        with self.event_queue.mutex:
            self.event_queue.queue.clear()
        self.status = ECStatus.RUNNING
        self.progress = ECEvent.INIT

    def _raised_past_start(self, run: _Run, error: BaseException) -> None:
        """The state a run_session() or an attach_task() leaves where it
        raises `error` once its start has run: the status ERROR with the
        error's text as the last error, unless close() ended the call `run`,
        which leaves them as close() set them."""
        if self._run is run:
            self.last_error = str(error)
            self.status = ECStatus.ERROR

    def _network_and_wallet(self) -> tuple:
        """(network name, network type, wallet address) of the runner; the
        address is None on a runner without a key."""
        signer = self.signer
        return self.network_name, self.network_type, signer.address if signer is not None else None
    def _ended_run(self) -> bool:
        """Whether the calling thread works for a run that is not the
        runner's run in progress (one close() ended), or for a session
        handle close() detached (EthernityCloudSession._working)."""
        run = getattr(self._calling, "run", None)
        session = getattr(self._calling, "session", None)
        return (run is not None and run is not self._run) or (session is not None and session._detached is not None)
    def _sender(self) -> protocolContract:
        """The protocol contract a transaction of the calling thread goes
        through. The thread of a run, and the thread inside run_session() or
        attach_session(), sends through the contract the runner held when
        that run began, and only while it is the runner's run in progress:
        once close() has ended it, errors.RunEndedError is raised and nothing
        is sent. Any other thread (a call of cancel_request, or a direct call
        of a step of a run) sends through the contract the runner holds."""
        run = getattr(self._calling, "run", None)
        if run is None:
            return self.contract
        if run is not self._run:
            raise RunEndedError(RUN_ENDED)
        return run.contract
    def _drop_order(self) -> None:
        """Forgets the order in hand: its ids and hashes (reset), its
        request's keys and challenge, the count of requests read before its
        add, the ask of the request the runner added (_offer_ask), and its
        node."""
        self.reset()
        self.request_keys = None
        self.challenge_ipfs_hash = ""
        self.challenge_line = ""
        self.request_from_id = None
        self._offer_ask = None
        self.node_address = ""
    def _protocol_contract(self, network_name: str, network_type: str, signer: Account,
                           contracts: Optional[Dict[str, str]]) -> protocolContract:
        """The protocol contract of a network's deployment for `signer` and
        the fee ceiling set_max_fee_per_gas gave: what connect() builds for
        the runner's network, contracts and key, set_network() for the
        network it moves a connected runner to and set_private_key() for the
        wallet it gives one. Its provider is rpc.rpc_provider's. ValueError
        (protocolContract.NO_POX) for a network of which neither the table
        nor `contracts` names a PoX. The contract is one of the runner's
        contracts (_contracts) from then on."""
        contract = protocolContract(signer, network_name, network_type, max_fee_per_gas=self.max_fee_per_gas,
                                    contracts=contracts)
        with self._handles_lock:
            self._contracts.add(contract)
            contract.max_fee_per_gas = self.max_fee_per_gas
        return contract
    def _hold_contract(self, contract: protocolContract) -> None:
        """Makes `contract` the one every read and transaction of the runner
        goes through, with its protocol and token contracts."""
        self.contract = contract
        self.token_contract = contract.token_contract
        self.protocol_contract = contract.protocol_contract
    def connect(self) -> None:
        """Connect to the protocol contract of the runner's network with its
        key. The contract is built and held under the runner's lock, so a
        set_network() or a set_private_key() of another thread is taken
        before the call or refused during it, never in between, and under
        its change lock, so a close() called meanwhile waits for the call and
        then retires the contract it held. RuntimeError from
        _await_closed_run while the thread of a run close() ended is still
        at work, and CLOSED_WHILE_WAITING when close() was called while the
        call waited."""
        closes = self._closes
        if self.local_mode:
            self.logger.info(f"LOCAL mode: no blockchain connection; using {self.local_endpoint}")
            return
        with self._run_lock:
            self._refuse_closed_since(closes, "connect()")
            self._await_closed_run("connect()")
            with self._change_lock:
                self._refuse_closed_since(closes, "connect()")
                if self.signer is None:
                    raise RuntimeError("Private key must be set before connecting.")
                self._hold_contract(self._protocol_contract(self.network_name, self.network_type, self.signer,
                                                            self.contracts))
                if not rpc_answers(self.contract.get_provider()):
                    raise ConnectionError("Failed to connect to Web3 provider.")
    def set_expire_orders(self, on: bool) -> None:
        """Whether a wait for a result expires the order past its deadline
        (on by default): with it off the wait ends there and names the order
        as live."""
        self.expire_orders = bool(on)
    def set_order_wait(self, seconds: float) -> None:
        """How long a task waits for a node to place an order on its DO
        request before the request is cancelled and its escrow returned
        (default DEFAULT_ORDER_WAIT_SECONDS)."""
        self.order_wait_seconds = float(seconds)
    def set_max_fee_per_gas(self, gwei: int) -> None:
        """The fee ceiling of this runner's transactions on a network whose
        table entry says EIP1559: `gwei`, a positive whole number of gwei,
        taken ahead of the environment variable ECLD_MAX_FEE_PER_GAS and of
        the network's default (the entry's MAX_FEE_PER_GAS). A transaction
        whose maxFeePerGas is above the ceiling in force is not sent and
        raises errors.FeeCeilingError (protocolContract.fee_ceiling). Callable
        before connect() and after it: the ceiling is that of every protocol
        contract of the runner from the next send on, the one the runner
        holds, the one a run in progress began with and the one each session
        handle was made with (_contracts), and of every contract it builds
        later. Raises ValueError naming `gwei` for anything but an int above
        zero."""
        if isinstance(gwei, bool) or not isinstance(gwei, int) or gwei <= 0:
            raise ValueError(f"The fee ceiling is a positive whole number of gwei, given as an int, not {gwei!r}.")
        with self._handles_lock:
            self.max_fee_per_gas = gwei
            for contract in list(self._contracts):
                contract.max_fee_per_gas = gwei
        if self.contract is not None:
            self.contract.max_fee_per_gas = gwei
    def set_log_level(self, level: str) -> None:
        """The level of the runner's logger: `level`, one of ECLog's names
        (ERROR, WARNING, INFO, DEBUG, in any case; KeyError for another),
        sets logging's level of the same name, so a record below it does not
        pass. The logger is one for the process, and each new runner sets it
        to ERROR."""
        self.log_level = ECLog[level.upper()]
        # ECLog names the level; its numbers are no level of logging's.
        self.logger.setLevel(getattr(logging, self.log_level.name))
    def is_unsafe(self) -> bool:
        """Whether this is an -unsafe network (a type ending in _UNSAFE): the
        chain and contracts of the network it is named after, with the
        trustedzones that run without a CAS."""
        return self.network_type.endswith(UNSAFE_NETWORK_SUFFIX)
    def _read_before_request(self, read: callable) -> Any:
        """A read a DO request depends on: `read` is tried
        PRE_REQUEST_READ_ATTEMPTS times, PRE_REQUEST_READ_RETRY_SECONDS apart,
        on any exception, and the last exception is raised after that."""
        return self.retry_operation(read, max_retries=PRE_REQUEST_READ_ATTEMPTS,
                                    delay=PRE_REQUEST_READ_RETRY_SECONDS, backoff_factor=1)
    def _resolve_trustedzone(self, trustedzone_enclave: Optional[str]) -> str:
        """The trustedzone a task runs on: `trustedzone_enclave` when given,
        else the network's. An -unsafe trustedzone runs without a CAS, and
        runs only on an -unsafe network, which runs no other. A trustedzone
        the network does not run raises ValueError; run() and run_session()
        ask before any read or transaction."""
        if self.local_mode:
            return "local"
        trustedzone = trustedzone_enclave or self.network_config.TRUSTEDZONE_IMAGE
        unsafe_zone = trustedzone.endswith(UNSAFE_TRUSTEDZONE_SUFFIX)
        if unsafe_zone and not self.is_unsafe():
            twin = f"{self.network_type}{UNSAFE_NETWORK_SUFFIX}"
            if getattr(getattr(ECNetwork, self.network_name), twin, None) is None:
                raise ValueError(
                    f"{trustedzone} runs without a CAS; {self.network_name} "
                    f"{self.network_type} has no -unsafe network")
            raise ValueError(
                f"{trustedzone} runs without a CAS: run it on the {self.network_name} "
                f"{twin} network")
        if self.is_unsafe() and not unsafe_zone:
            raise ValueError(
                f"{self.network_name} {self.network_type} runs only -unsafe trustedzones, "
                f"and {trustedzone} is provisioned by a CAS: run it on the "
                f"{self.network_name} {self.network_type[:-len(UNSAFE_NETWORK_SUFFIX)]} network")
        return trustedzone
    def get_enclave_details(self) -> bool:
        """Fetch enclave details from the registry: the securelock image's
        hash and compose and the trustedzone's certificate, then the key
        sets of both images (_read_key_set), which set
        trustedzone_key_set; a key set the gate refuses raises
        key_sets.KeySetRefused before anything is sealed or sent. The read
        of the details is asked again while the RPC does not serve it
        (rpc.read_again); a read that fails after that, or is refused (the
        registry's "Image not found" for a name without a certified image),
        raises RuntimeError naming both images and the read's message,
        chained from the read's error. False where the run stopped
        meanwhile."""
        if not self.is_running():
            self.logger.warning("Runner stopped before fetching enclave details.")
            return False
        if self.image_registry_contract is None:
            raise RuntimeError("Image registry contract not initialized.")
        try:
            details = read_again(
                lambda: self.image_registry_contract.get_enclave_details_v3(
                    self.securelock_enclave, self.trustedZoneImage), self._ended_run)
        except RunEndedError:
            raise
        except Exception as e:
            raise RuntimeError(
                f"The image registry {self.image_registry_contract.get_contract().address} did not give the "
                f"newest certified images of {self.securelock_enclave} and {self.trustedZoneImage} at "
                f"{TRUSTEDZONE_VERSION} ({provider_message(e)}). Nothing was sent.") from e
        if not self.is_running():
            self.logger.warning("Runner stopped during enclave details fetch.")
            return False
        (self.enclave_image_ipfs_hash, self.enclave_public_key, self.enclave_docker_compose_ipfs_hash,
         self.trustedzone_image_hash) = details
        self.logger.info(f"ENCLAVE_IMAGE_IPFS_HASH: {self.enclave_image_ipfs_hash}")
        self.logger.debug(f"ENCLAVE_PUBLIC_KEY:\n{self.enclave_public_key}")
        self.logger.info(f"ENCLAVE_DOCKER_COMPOSE_IPFS_HASH: {self.enclave_docker_compose_ipfs_hash}")
        self.trustedzone_key_set = self._read_key_set(self.enclave_image_ipfs_hash, self.trustedzone_image_hash)
        return True
    def _read_key_set(self, securelock_hash: str, trustedzone_hash: str) -> KeySet:
        """The trustedzone's suite-2 key set the run's objects are sealed to,
        through the gate of key_sets.runner_key_set: both images' key sets in
        the Image Registry of the run (image_registry_contract), their
        session names, and the validators' records in the key store the
        network's PoX names (approvalsAddress(), registry(), keyStore()), each
        read made again while the RPC does not serve it (rpc.read_again); on an
        -unsafe network the key sets alone, held to K1 to K5. Raises
        key_sets.KeySetRefused when either image's key set is absent or fails
        a check, and the read's own error when a read fails."""
        registry = self.image_registry_contract
        return self._gate(registry.get_provider(), registry.get_contract(), self.contract.get_protocol_address(),
                          securelock_hash, trustedzone_hash, (self.securelock_enclave, self.trustedZoneImage),
                          self._ended_run)

    def _key_set_of(self, contract: protocolContract, securelock_hash: str, trustedzone_hash: str, names: tuple,
                    ended: Callable[[], bool]) -> KeySet:
        """The trustedzone's suite-2 key set a session's input is sealed to,
        through the gate of key_sets.runner_key_set as _read_key_set reads it,
        on `contract`'s provider and the image registry its PoX names
        (imageRegistryAddress(), as verify_protocol keeps it, read where it
        was not): the key sets of the securelock image `securelock_hash` and
        the trustedzone image `trustedzone_hash`, named in a refusal by
        `names` (the securelock's, the trustedzone's); each read made again
        while the RPC does not serve it, and not once `ended()` holds."""
        w3 = contract.get_provider()
        named = self.release_contracts or self.verify_protocol()
        registry = w3.eth.contract(address=Web3.to_checksum_address(named["image_registry"]), abi=REGISTRY_ABI)
        return self._gate(w3, registry, contract.get_protocol_address(), securelock_hash, trustedzone_hash, names,
                          ended)

    def _gate(self, w3: Web3, registry: Contract, pox: str, securelock_hash: str, trustedzone_hash: str,
              names: tuple, ended: Callable[[], bool]) -> KeySet:
        """key_sets.runner_key_set over ChainKeySetReads of the image registry
        `registry` and the key store the PoX `pox` names, on `w3`."""
        def contract_at(address, abi):
            return w3.eth.contract(address=Web3.to_checksum_address(address), abi=abi)

        reads = ChainKeySetReads(registry, contract_at(pox, POX_APPROVALS_ABI), contract_at,
                                 lambda read: read_again(read, ended))
        key_set = runner_key_set(reads, securelock_hash, trustedzone_hash, self.is_unsafe(), names, registry.address)
        self.logger.info(f"The trustedzone's suite-2 key set: key version {key_set.key_version}")
        return key_set
    def check_web3_connection(self) -> bool:
        """Whether the RPC answers (rpc.rpc_answers, asked again while it does
        not, and not again in the thread of a run close() ended) and the
        contract holds a wallet."""
        try:
            provider = self.contract.get_provider() if self.contract else None
            if not provider or not rpc_answers(provider, self._ended_run):
                return False
            wallet_address = self.contract.get_current_wallet()
            return bool(wallet_address)
        except Web3RPCError as e:
            self.logger.error(f"Web3 connection check failed: {raw_rpc_error_message(e)}")
            return False
    def set_key_store(self, store: ResultKeyStore) -> None:
        """Keeps the keys of the runner's requests in `store`, a
        result_keys.ResultKeyStore, in place of the FileKeyStore a runner
        makes (~/.ethernity-cloud/keys, or ETHERNITY_CLOUD_KEY_DIR, its
        entries sealed by the wallet's signature); FileKeyStore(seal="none")
        keeps them not sealed."""
        self.key_store = store

    @property
    def key_ring(self) -> KeyRing:
        """The keys of this wallet's requests in the runner's key store
        (result_keys.KeyRing): its signature of the fixed text asked of the
        wallet once, before the first entry is written or read, and held in
        memory for the store and the wallet. RuntimeError on a runner
        without a key."""
        if self.signer is None:
            raise RuntimeError("The keys of requests are a wallet's: give the runner a key with set_private_key().")
        signer, store = self.signer, self.key_store
        ring = self._key_ring
        if ring is None or ring.store is not store or ring.account != signer.address.lower():
            ring = KeyRing(store, signer.address,
                           lambda text: bytes(signer.sign_message(encode_defunct(text=text)).signature),
                           self.logger.warning)
            self._key_ring = ring
        return ring

    def export_result_key(self, challenge_cid: str) -> str:
        """The not-sealed text of the entry of the request whose challenge
        CID is `challenge_cid` (result_keys.KeyRing.export), for a copy the
        customer keeps where it chooses: either runner's key store reads it
        as it reads an entry. result_keys.KeyStoreError where none is kept
        or it does not open."""
        return self.key_ring.export(challenge_cid)
    def export_result_digest_key(self, challenge_cid: str) -> str:
        """The result digest key of the request whose challenge CID is
        `challenge_cid`, 64 lower-case hex digits: task_digest.result_digest_key
        of the client challenge of the keys the key ring keeps under that CID
        (result_keys.KeyRing.kept). A customer gives it, with a result's text,
        to a party that is to hold the text to field 2 with the order's public
        values (task_digest.text_is_field2). Neither digest key gives the
        other, the proof key or the client challenge, and no call gives the
        request digest key. Nothing of the chain is read.
        result_keys.KeyStoreError where none is kept or the entry does not
        open, ValueError for a text that is no challenge CID, RuntimeError on
        a runner without a key (key_ring)."""
        return task_digest.result_digest_key(self.key_ring.kept(challenge_cid).client_challenge).hex()
    def _request_seal(self, kind: int, challenge_digest: Optional[bytes]) -> SealOf:
        """What an object of the request being made is sealed for: `kind`,
        the trustedzone's key set the gate took (trustedzone_key_set), the
        network's chain and PoX, and the runner's wallet, which sends the
        request, with the digest of the request's challenge CID."""
        return SealOf(kind, self.trustedzone_key_set, self.network_config.CHAIN_ID,
                      self.contract.get_protocol_address(), 0, self.signer.address, challenge_digest)
    def _request_challenge(self) -> tuple:
        """(keys, CID, line) of the challenge of the request being made: the
        runner draws a request's keys (result_keys.new_request_keys), seals
        the blob of the client challenge and the result key as a challenge
        (kind 0x01) to the trustedzone's key set and makes its stored line,
        whose CID is that of one raw block; the keys are kept under the CID
        (key_ring.keep: sealed, flushed, read back and compared) before
        anything else of the request is sealed, and a wallet that signs the
        text of the result keys differently twice sends no request
        (result_keys.SIGNS_DIFFERENTLY)."""
        keys = new_request_keys()
        _, result_key = KEM.result_key_pair(keys.result_key_seed)
        key_set = self.trustedzone_key_set
        envelope = suite2_envelope.seal(
            KIND_CHALLENGE, make_blob(keys.client_challenge, result_key).encode("utf-8"), key_set.public_key,
            key_set.key_version, self.network_config.CHAIN_ID, self.contract.get_protocol_address())
        line = challenge_line(envelope)
        cid = cidv1_raw(line.encode("ascii"))
        self.key_ring.keep(cid, keys)
        return keys, cid, line
    def image_metadata(self) -> str:
        """The image string of the request being made (metadata1): the
        securelock image, the trustedzone, the compose and the challenge's
        CID, field 5 empty (request_strings.image_string). The challenge
        (_request_challenge) is added to the storage, which is held to its
        CID, and its keys, CID and line are the runner's (request_keys,
        challenge_ipfs_hash, challenge_line)."""
        keys, cid, line = self._request_challenge()
        stored = self.storage().upload_to_ipfs(line.encode("ascii"))
        if stored != cid:
            raise ValueError(f"The storage named the challenge {stored}, not {cid}.")
        self.request_keys, self.challenge_ipfs_hash, self.challenge_line = keys, cid, line
        self.logger.info(f"Uploaded challenge to IPFS: {cid}")
        return image_string(self.enclave_image_ipfs_hash, self.trustedZoneImage or self.securelock_enclave,
                            self.enclave_docker_compose_ipfs_hash, cid)
    def _request_object(self, plaintext: bytes, kind: int) -> str:
        """The CID of the request's payload (kind 0x02) or input (0x03),
        sealed bound to the runner's wallet, the network's chain and PoX and
        the digest of the request's challenge CID (_seal_artefact)."""
        seal = self._request_seal(kind, raw_cid_digest(self.challenge_ipfs_hash))
        cid = self._seal_artefact(plaintext, seal)
        if cid is None:
            raise ValueError("Failed to upload the sealed object to IPFS.")
        return cid
    def _request_digest(self, role: str, plaintext: bytes) -> str:
        """The digest of `plaintext` in the string of `role` ("payload" or
        "input") of the request being made, as 64 lower-case hex digits:
        task_digest.request_digest under the request digest key of the client
        challenge of request_keys, the keys of the request in hand, made for
        this call and kept nowhere. RuntimeError (NO_REQUEST_KEYS) on a runner
        that holds no keys of a request."""
        if self.request_keys is None:
            raise RuntimeError(NO_REQUEST_KEYS)
        key = task_digest.request_digest_key(self.request_keys.client_challenge)
        return task_digest.request_digest(key, role, plaintext).hex()
    def payload_metadata(self, code: str) -> str:
        """The payload string of the request being made (metadata2),
        `v4:<cid>:<digest>`: the code sealed as kind 0x02 (_request_object),
        and the payload's digest of its UTF-8 bytes, the plaintext the
        envelope seals, under the request digest key of the request's client
        challenge (_request_digest). RuntimeError (NO_REQUEST_KEYS), before
        anything is sealed or added, on a runner that holds no keys of a
        request."""
        plaintext = code.encode("utf-8")
        digest = self._request_digest("payload", plaintext)
        self.script_hash = self._request_object(plaintext, KIND_PAYLOAD)
        self.logger.info(f"Uploaded sealed code to IPFS: {self.script_hash}")
        return payload_string(self.script_hash, digest)
    def input_metadata(self) -> str:
        """The input string of the request being made (metadata3):
        `v4:<cid>:<digest>` for the run's input dataset sealed as kind 0x03,
        `v4::<digest>` for a run without one and `v4s::<digest>` for a
        session's request, which carries no input: the input's digest of its
        UTF-8 bytes, the plaintext the envelope seals, of the empty plaintext
        where there is no input and on a session's request, under the request
        digest key of the request's client challenge (_request_digest). The
        node fetches the CID into the task's input.txt; the trustedzone opens
        it and holds it to the digest, then hands it to the securelock as
        ___etny_data_set___ / ecld.input. RuntimeError (NO_REQUEST_KEYS),
        before anything is sealed or added, on a runner that holds no keys of
        a request."""
        session = getattr(self, "_session_request", False)
        input_data = None if session else getattr(self, "input_data", None)
        plaintext = input_data.encode("utf-8") if input_data else b""
        digest = self._request_digest("input", plaintext)
        if not input_data:
            self.file_set_hash = ""
            return input_string("", digest, session)
        self.file_set_hash = self._request_object(plaintext, KIND_INPUT)
        self.logger.info(f"Uploaded sealed input to IPFS: {self.file_set_hash}")
        return input_string(self.file_set_hash, digest, False)
    # ---- the request on the PoX ----

    def _sends(self) -> Sender:
        """The sends of the calling thread's run, through the contract it
        sends with (_sender), told through the runner's log."""
        return Sender(self._sender(), self.logger.warning, self._ended_run, self._clock)

    def _check_terms(self, session: bool) -> None:
        """The reads of the request's terms at one block, the head read first,
        before anything of the request is sealed or sent (tried as the reads
        before a request are): claimsOn() of the PoxMatching the PoX names,
        the pricing's params(), the securelock image's records and EPC units,
        the matching's mark of the image, a pinned node's standing, the price
        of quote() and the parameter sets. What is read is told: the image's
        records, the bid where none was given, the settings passed over, a
        run whose settings declare no commits (request_terms.NO_COMMITS), and
        each request of this wallet of the last two hours that is still open
        (request_terms.STILL_OPEN).
        Refused before anything is sent (request_terms.TermsRefused, or
        RuntimeError where the network serves requests by claims): settings
        the add would revert on, an EPC above its bound, a marked image
        without allow_marked_image, a pinned node that gets no order. The
        terms are kept for create_task (_terms)."""
        terms = request_terms.settings(self.resources, session)
        reads = self._terms_reads()
        registry = self.image_registry_contract.get_contract()
        node = self.node_address

        def read() -> tuple:
            head = reads.reads.head()
            block = head.number
            return (head, reads.claims_on(block), reads.params(block),
                    reads.image(block, registry, self.enclave_image_ipfs_hash),
                    reads.marked(block, self.enclave_image_ipfs_hash),
                    reads.node_refusal(block, Web3.to_checksum_address(node), head.timestamp) if node else None,
                    reads.price(block), reads.parameter_sets(block))

        head, claims, params, (records, image_units), marked, node_refusal, price, sets = (
            self._read_before_request(read))
        if claims:
            raise RuntimeError(request_terms.CLAIMS_ON)
        self.logger.info(request_terms.records_text(self.enclave_image_ipfs_hash, records))
        memory = max(terms.memory, int(records[3]))
        epc = request_terms.epc_units(image_units, terms.epc_mib)
        if marked and not terms.allow_marked_image:
            raise request_terms.TermsRefused(
                f"the network's matching marks the image {self.enclave_image_ipfs_hash} (imageHealth); "
                "allow_marked_image=True takes it")
        if node_refusal is not None:
            raise request_terms.TermsRefused(node_refusal)
        bid = terms.bid
        if bid is None:
            bid = request_terms.bid_of_quote(price, terms.headroom)
            self.logger.warning(f"No bid was given: the bid is the quote's price of {price} wei a CU-hour and "
                                f"{terms.headroom} % of it, {bid} wei.")
        request_terms.add_terms(terms, epc, memory, bid, ["", "", "", ""], False, int(params[9]), int(params[11]))
        for key in terms.passed_over:
            if key == "validators" and terms.instances != 1:
                continue
            self.logger.warning(f"The setting {key} is passed over: a request of this release takes neither a task "
                                "price nor validators of its own.")
        if terms.commits == 0:
            self.logger.warning(request_terms.NO_COMMITS)
        self._terms = SimpleNamespace(settings=terms, memory=memory, epc=epc, bid=bid, reads=reads,
                                      gflops_max=int(params[9]), max_order_hours=int(params[11]),
                                      gflops_default=int(params[17]),
                                      file_max_bytes=request_terms.file_max_bytes(sets, head.timestamp))
        self._tell_open_requests(reads, head)

    def _tell_open_requests(self, reads: request_terms.TermsReads, head) -> None:
        """request_terms.STILL_OPEN for each request of this wallet added in the last
        OPEN_REQUESTS_SECONDS of chain time that is AVAILABLE or whose order
        is OPEN and that no runner of this process holds; a read that fails
        tells nothing."""
        try:
            start = request_terms.block_at_time(reads.reads, head.timestamp - OPEN_REQUESTS_SECONDS, head)
            ids = request_terms.added_by(self.contract.pox_contract, self.signer.address, start, head.number,
                                         GET_LOGS_MAX_BLOCKS)
            held = {request_id for key, request_id in _HELD_REQUESTS if key == self._requests_key()}
            for request_id, escrow in reads.open_requests(head.number, self.signer.address, ids, held):
                self.logger.warning(request_terms.STILL_OPEN.format(id=request_id, e=escrow))
        except Exception as error:
            self.logger.debug(f"The open requests of this wallet were not read ({provider_message(error)})")

    def _requests_key(self) -> tuple:
        """The chain and the PoX a request id of this runner names."""
        return int(self.network_config.CHAIN_ID), self.contract.get_protocol_address().lower()

    def _funds(self, reads: request_terms.TermsReads, escrow: int) -> Tuple[int, int, int, int]:
        """(ledger balance, token balance, allowance, block) at one block."""
        wallet = self.signer.address

        def read() -> tuple:
            block = reads.reads.head().number
            return (reads.ledger_balance(block, wallet), reads.token_balance(block, wallet),
                    reads.allowance(block, wallet), block)

        return self._read_before_request(read)

    def _cover(self, reads: request_terms.TermsReads, escrow: int) -> Tuple[int, int]:
        """The escrow covered before the add: what the balance inside the PoX
        pays and what the token's balance pays; a wallet whose token balance
        does not cover the rest draws the token's faucet (on an entry that
        holds TOKEN_FAUCET_BELOW only while it holds less), else the run is
        refused with both figures. The PoX is approved for the whole escrow
        where the allowance is below the rest (runner-terms.json
        rules.sends)."""
        ledger, balance, allowance, _ = self._funds(reads, escrow)
        taken, pulled = request_terms.ledger_charge(ledger, escrow)
        token = self.network_config.TOKEN_NAME
        if balance < pulled:
            below = getattr(self.network_config, "TOKEN_FAUCET_BELOW", None)
            if below is None or balance < below * 10 ** 18:
                self.logger.info(f"The wallet holds {balance} wei of {token}; it draws the token's faucet.")
                self._sends().send(Send("The faucet", lambda: self.contract.token_contract.functions.faucet(),
                                        lambda block: True))
                ledger, balance, allowance, _ = self._funds(reads, escrow)
                taken, pulled = request_terms.ledger_charge(ledger, escrow)
            if balance < pulled:
                raise request_terms.TermsRefused(
                    f"the escrow is {escrow} wei, and the wallet {self.signer.address} holds {ledger} wei inside the "
                    f"PoX and {balance} wei of {token}: a transfer of {pulled - balance} wei of {token} or more "
                    "covers it")
        if allowance < pulled:
            pox = self.contract.get_protocol_address()
            self.logger.info(f"Approving the PoX {pox} for the escrow of {escrow} wei of {token}")
            token_contract = self.contract.token_contract
            self._sends().send(Send(
                "The token's approval", lambda: token_contract.functions.approve(pox, escrow),
                lambda block: reads.allowance(block, self.signer.address) >= escrow))
        return taken, pulled

    def _add_request(self, metadata: List[str]) -> bool:
        """The add of the request whose strings are `metadata`: its terms
        held to the PoX's bounds (request_terms.add_terms), its escrow at one
        block, covered (_cover) and held to escrow_wei, and addDORequestV2
        through a send whose effect is the request of this wallet that names
        the challenge (chain_reads.request_of), judged at the network's
        reading depth. An add refused at its estimate or mined reverted
        took nothing: the escrow and the funds are read again, and where one
        moved the add is tried again, ADD_ATTEMPTS times at most. The run
        records the add's hash and the request's id (_Run.request_hash,
        _Run.request_id); told: the request, its escrow and what came from
        the balance inside the PoX."""
        t = self._terms
        terms = request_terms.add_terms(t.settings, t.epc, t.memory, t.bid, metadata, False, t.gflops_max,
                                        t.max_order_hours)
        arguments = request_terms.add_arguments(terms, metadata)
        pox = self.contract.pox_contract
        run = getattr(self._calling, "run", None)
        last = None

        def escrow_now() -> tuple:
            """(escrow, its parts, the count of requests) at one block."""
            def read() -> tuple:
                block = t.reads.reads.head().number
                network_fee, validator_fee, publisher = t.reads.fees(block, metadata[0])
                chain_fee, _ = t.reads.chain_fee(block, t.settings)
                count = int(t.reads.at(block, pox.functions._getDORequestsCount()))
                return network_fee, validator_fee, publisher, chain_fee, count

            network_fee, validator_fee, publisher, chain_fee, count = self._read_before_request(read)
            return (*request_terms.escrow_of(t.bid, t.settings.max_gflops, t.gflops_default, t.settings.hours,
                                             network_fee, validator_fee, publisher, chain_fee), count)

        for _ in range(ADD_ATTEMPTS):
            escrow, parts, before = escrow_now()
            if t.settings.escrow_wei is not None and escrow > t.settings.escrow_wei:
                raise request_terms.TermsRefused(f"the escrow is {escrow} wei, above escrow_wei, "
                                                 f"{t.settings.escrow_wei} wei")
            self.logger.info(f"The escrow: {escrow} wei, of which {parts}")
            taken, _ = self._cover(t.reads, escrow)
            funds = self._funds(t.reads, escrow)[:3]
            effect_reads = ChainReads(self.contract.get_provider(), self._clock, self._ended_run)
            challenge = self.challenge_ipfs_hash
            send = Send("The request", lambda: pox.functions.addDORequestV2(*arguments),
                        lambda block: request_of(effect_reads, pox, self.signer.address, challenge, before, block),
                        self.network_config.READING_DEPTH)
            try:
                landed = self._sends().send(send)
            except (SendRefused, SendReverted) as refused:
                last = refused
                if escrow_now()[0] == escrow and self._funds(t.reads, escrow)[:3] == funds:
                    raise
                continue
            except RunEndedError as ended:
                if run is not None and ended.transaction_hash is not None:
                    run.request_hash = ended.transaction_hash
                raise
            self.do_hash, self.request_from_id = landed.transaction_hash, before
            logs = []
            if landed.receipt is not None:
                logs = pox.events._addDORequestEV().process_receipt(landed.receipt, errors=DISCARD)
            if logs:
                self.do_request = int(logs[0]["args"]["_rowNumber"])
            else:
                self.do_request = self._request_found(effect_reads, landed, before)
            self._offer_ask = (self.do_request, *request_terms.offer_ask(terms))
            if run is not None:
                run.request_hash, run.request_id = landed.transaction_hash, self.do_request
                run.held.add((self._requests_key(), self.do_request))
            _HELD_REQUESTS.add((self._requests_key(), self.do_request))
            self.logger.info(f"Request {self.do_request} is on chain; escrow {escrow} wei, {taken} of it from the "
                             "balance inside the PoX.")
            return True
        raise last
    def _request_found(self, reads: ChainReads, landed, before: int) -> int:
        """The id of the request an add landed without its _addDORequestEV:
        the effect that decided it, or, for a receipt that carries no such
        log, the request of this wallet that names the challenge among those
        from `before` at the receipt's block (chain_reads.request_of)."""
        found = landed.effect
        if found is None:
            block = int(landed.receipt["blockNumber"])
            found = self._polled(lambda: request_of(reads, self.contract.pox_contract, self.signer.address,
                                                    self.challenge_ipfs_hash, before, block))
            if found is False:
                raise RuntimeError(f"The request's transaction {landed.transaction_hash} was mined in block {block}, "
                                   "and no request of this wallet names its challenge there.")
        return int(found)

    def _apply_envelope(self, result: Dict[str, Any], binding: Optional[Tuple[int, str]] = None) -> Dict[str, Any]:
        """Decode the structured result envelope (every other text passes
        through; state_cache.parse_result_envelope), bound to the order and
        the run's enclave challenge `binding` where it is given.

        Keeps `value` as the legacy STRING view so string-treating dApps work
        against both old and new enclaves, and adds the typed accessors:
        result_type / result_data / result_esr / result_raw. The esr's
        wallet, where it is 0x and 40 hex digits, is kept as the wallet of
        the run's securelock (esr_version, esr_read without a wallet)."""
        parsed = parse_result_envelope(result.get("value"), *(binding or (None, None)))
        result["value"] = parsed["legacy"]
        result["result_type"] = parsed["type"]
        result["result_data"] = parsed["data"]
        # The parsed data under "result" as well: the value of result_data.
        result["result"] = parsed["data"]
        result["result_esr"] = parsed["esr"]
        result["result_raw"] = parsed["raw"]
        if wallet_refusal(parsed["esr"]) is None and self.securelock_enclave:
            self._esr_wallet_memo[self.securelock_enclave] = parsed["esr"]["wallet"]
        return result

    @staticmethod
    def _state_item(entry: Any) -> Dict[str, Any]:
        """The item of result_states of an esr entry, with no standing: its
        key, version and cid as the result holds them."""
        held = entry if isinstance(entry, dict) else {}
        return {"key": held.get("key"), "version": held.get("version"), "cid": held.get("cid"), "standing": None,
                "registry_version": None, "registry_cid": None, "refused_rows": [], "why": None}

    def _local_states(self, result: Dict[str, Any]) -> Dict[str, Any]:
        """result_states of a result of the local test API: each entry with
        no standing (LOCAL_STATES); each entry that is a state and holds a
        state is cached as the result states it, under LOCAL_CHAIN and no
        registry."""
        esr = result.get("result_esr")
        entries = esr.get("entries") if isinstance(esr, dict) else None
        items = []
        cache = self._get_state_cache()
        for entry in entries if isinstance(entries, list) else []:
            items.append(dict(self._state_item(entry), why=LOCAL_STATES))
            if (cache is not None and wallet_refusal(esr) is None and entry_refusal(entry) is None
                    and "state" in entry):
                cache.set(self._cache_chain(), "", esr["wallet"], entry["key"], entry["state"], entry["version"],
                          entry["cid"])
        result["result_states"] = items
        return result

    def _refused_rows(self, order_id: int, wallet: str, start_block: int, result_block: int
                      ) -> Callable[[str], List[int]]:
        """(key) -> the output rows, in their order, of order `order_id`
        whose CommitRefused names `wallet` and the key: the logs of the order
        and the wallet (the event's first two indexed topics) from the
        session's start block to the result's block, in queries of at most
        GET_LOGS_MAX_BLOCKS blocks, read when the first key is asked for and
        kept; none where the session never started, before which no row of
        the order lands."""
        found: Optional[Dict[bytes, List[int]]] = None

        def rows(key: str) -> List[int]:
            nonlocal found
            if found is None:
                logs: Dict[bytes, List[int]] = {}
                event = self.contract.pox_contract.events.CommitRefused
                filters = {"orderId": order_id, "enclave": Web3.to_checksum_address(wallet)}
                for low in range(start_block, result_block + 1, GET_LOGS_MAX_BLOCKS) if start_block else ():
                    high = min(low + GET_LOGS_MAX_BLOCKS - 1, result_block)
                    for log in event.get_logs(from_block=low, to_block=high, argument_filters=filters):
                        logs.setdefault(bytes(log["args"]["key"]), []).append(int(log["args"]["position"]))
                found = logs
            return sorted(found.get(key_hash(key), []))

        return rows

    def _hold_states(self, reads: ChainReads, order_id: int, head: int, result_block: int,
                     result: Dict[str, Any]) -> Dict[str, Any]:
        """result_states of the result of order `order_id` whose block is
        `result_block`, the registry read at `head` (result_states): an item
        for each esr entry, in their order, its key, version and cid as the
        result holds them, its standing (None for an entry that is no state,
        past the first MAX_ENTRIES, of an esr whose wallet keys no state, or
        of a PoX that names no state registry, "why" saying which), the
        registry's version and cid of its key at `head`, and the output rows
        of a REFUSED entry. The registry the runner's PoX names is learned
        (_state_registry) only for a result that names an entry and whose
        wallet is in its form. Each entry not SAVED is told once, its key by
        its literal (STATE_REPLACED, STATE_REFUSED, STATE_UNSAVED, NO_STATE;
        ESR_NO_STATE, STATES_PAST and STATES_UNREAD once a result); each SAVED
        entry that holds a state enters the cache under the runner's chain
        (_cache_chain), the registry, the wallet and the key."""
        esr = result.get("result_esr")
        entries = esr.get("entries") if isinstance(esr, dict) else None
        if not isinstance(entries, list):
            result["result_states"] = []
            return result
        wallet_why = wallet_refusal(esr)
        registry, unread = None, None
        if entries and wallet_why is None:
            try:
                registry = self._state_registry("get_result_from_order()")
            except NoStateRegistry as refused:
                unread = str(refused)
        items = [self._state_item(entry) for entry in entries]
        if len(entries) > MAX_ENTRIES:
            self.logger.warning(STATES_PAST.format(order=order_id, count=len(entries), held=MAX_ENTRIES))
        if wallet_why is not None and entries:
            self.logger.warning(ESR_NO_STATE.format(order=order_id, why=wallet_why))
        elif unread is not None and entries:
            self.logger.warning(STATES_UNREAD.format(order=order_id, refusal=unread))
        refused = None
        cache = self._get_state_cache()
        for index, (entry, item) in enumerate(zip(entries, items)):
            if index >= MAX_ENTRIES:
                item["why"] = PAST_ENTRIES
                continue
            entry_why = None if wallet_why else entry_refusal(entry)
            if entry_why is not None:
                self.logger.warning(NO_STATE.format(order=order_id, index=index, why=entry_why))
            item["why"] = wallet_why or entry_why or unread
            if item["why"] is not None:
                continue
            wallet = esr["wallet"]
            if refused is None:
                start = int(self._polled(lambda: reads.call_at(
                    head, self.contract.pox_contract.functions.sessionOf(order_id)))[2])
                refused = self._refused_rows(order_id, wallet, start, result_block)
            standing = self._polled(lambda: standing_of(registry, head, wallet, entry, refused))
            item.update(standing=standing.standing, registry_version=standing.registry.version,
                        registry_cid=standing.registry.cid, refused_rows=list(standing.rows))
            told = dict(order=order_id, key=key_literal(entry["key"]), version=entry["version"],
                        held=standing.registry.version)
            if standing.standing == SAVED:
                if cache is not None and "state" in entry:
                    cache.set(self._cache_chain(), registry.address, wallet, entry["key"], entry["state"],
                              entry["version"], entry["cid"])
            elif standing.standing == REPLACED:
                self.logger.warning(STATE_REPLACED.format(**told))
            elif standing.standing == REFUSED:
                self.logger.warning(STATE_REFUSED.format(rows=", ".join(map(str, standing.rows)), **told))
            else:
                walked = ("" if standing.lowest is None or standing.lowest <= entry["version"]
                          else STATE_WALKED.format(walked=standing.walked, lowest=standing.lowest))
                self.logger.warning(STATE_UNSAVED.format(**told) + walked)
        result["result_states"] = items
        return result

    def _request_fields(self) -> Dict[str, Any]:
        """The result fields of the DO request the runner sent last: its
        transaction hash, its image, its payload and its input; and its
        challenge's CID, which names its keys in the key store."""
        return {
            "input_transaction_hash": self.do_hash,
            "image_hash": f"{self.enclave_image_ipfs_hash}:{self.securelock_enclave}",
            "script_hash": self.script_hash,
            "file_set_hash": self.file_set_hash,
            "challenge_cid": self.challenge_ipfs_hash,
        }

    def _found_keys(self, challenge_cid: Optional[str]) -> Optional[RequestKeys]:
        """The keys the wallet's key ring gives under `challenge_cid`, None
        where it gives none or cannot open them (logged, with the reason)."""
        if not challenge_cid:
            return None
        try:
            return self.key_ring.find(challenge_cid)
        except (KeyStoreError, ValueError) as error:
            self.logger.error(f"The keys of the request of {challenge_cid} are not read: {error}")
            return None

    def get_result_from_order(self, order_id: int, keys: Optional[RequestKeys] = None,
                              request: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        """The result of order `order_id` once the order has ended. `keys`
        are the keys of the order's request: where none are given, those of
        the request the runner sent last (request_keys) where `request` is
        None too, else those the key store gives under
        request["challenge_cid"]. `request` holds the result fields of the
        order's request ("input_transaction_hash", "image_hash",
        "script_hash", "file_set_hash"; None for each not given); the
        runner's last request's where None is given. Without keys nothing is
        read and None is answered: a result whose signer is not checked is
        not taken.

        The order's end is waited for at one block (_order_end). An order
        CANCELED with no result answers the result fields with no code and
        "ended", what ended it, and "outcome", its settlementOutcome. An
        order with a result: the stored result is the bytes of the one
        OrderResult log of the block orderResultAt names, held to
        orderResultDigest (_stored_of), read in the members' order with the
        keys' client challenge (stored_result.read_result: "result_reading"
        the first test that fails, None where every one stands); where the
        signer and the tag stand its result.txt is read and opened
        (_result_text: "value" its text, "result_note" why there is none),
        and a text of code 0 is read as an envelope bound to the order and
        the run's enclave challenge (_apply_envelope), the states its esr
        names held to the chain at the head the order's end was read at
        ("result_states", _hold_states). "success" where every test stands
        and the code is 0. The run's block and the start's time
        (_run_fields), the order's output rows (_output_rows), and the row of
        the end (result_report.row_of: its "report" and "result_told",
        _report) stand beside them. "result_states", "outputs_counted",
        "output_head" and "landed_at" are members of every answer: [] and
        None where the order holds no stored result, or its reading does not
        give them."""
        read = self._order_result(order_id, keys, request)
        return None if read is None else read[0]

    def _order_result(self, order_id: int, keys: Optional[RequestKeys] = None,
                      request: Optional[Dict[str, Any]] = None) -> Optional[Tuple[Dict[str, Any], List[str], int]]:
        """(get_result_from_order's answer, the fields of the stored result's
        result string, [] where it holds none, the head the order's end was
        read at), None where it answers None: the one read of an order's
        result."""
        if keys is None:
            if request is None:
                keys, request = self.request_keys, self._request_fields()
            else:
                keys = self._found_keys(request.get("challenge_cid"))
        request = request or {}
        if keys is None:
            self.logger.error(f"The signer of the result of order {order_id} cannot be checked: no keys of its "
                              "request are held. The result is not read.")
            return None
        reads = self._chain()
        end = self._order_end(reads, order_id)
        if end is None:
            return None
        fields = {
            "contract_address": self.contract.get_protocol_address(),
            "input_transaction_hash": request.get("input_transaction_hash"),
            "output_transaction_hash": "",
            "order_id": order_id,
            "success": False,
            "image_hash": request.get("image_hash"),
            "script_hash": request.get("script_hash"),
            "file_set_hash": request.get("file_set_hash"),
            "public_timestamp": 0,
            "result_hash": "",
            "result_task_code": None,
            "result_task_code_int": None,
            "result_value": None,
            "result_timestamp": 0,
            "value": None,
            "result_states": [],
            "outputs_counted": None,
            "output_head": None,
            "landed_at": None,
        }
        if end.result_block == 0:
            ended = ENDED_UNRESULTED.get(end.outcome, f"its settlement outcome is {end.outcome}")
            self.logger.warning(f"Order {order_id} was canceled without a result: {ended}.")
            row = result_report.ROWS_BY_NAME["ended"] if end.outcome in (2, 3) else None
            return dict(fields, ended=ended, outcome=end.outcome, **self._report(row, order_id, None)), [], end.head
        stored, output_hash = self._polled(lambda: self._stored_of(reads, order_id, end.result_block, end.head))
        reading = stored_result.read_result(stored, order_id, self.network_config.CHAIN_ID,
                                            self.contract.get_protocol_address(), keys.client_challenge)
        result_fields = reading.read.result.split(":") if reading.read.result is not None else []
        code = reading.code
        if reading.why is not None:
            self.logger.error(f"The stored result of order {order_id} fails its test {reading.why} "
                              f"(stored_result.READ_TESTS): it is not the enclave's result of this order.")
        text, note = None, None
        if reading.why in TEXT_READ:
            text, note = self._result_text(reads, reading, keys, order_id, end.result_at, result_fields)
        if note is not None:
            self.logger.warning(f"Order {order_id}, task code {code}: {note}.")
        run = stored_result.run_block(result_fields[:-1])
        row = result_report.row_of(reading.why, code, _plain_field(result_fields, 17), run,
                                   result_fields[2] if len(result_fields) > 2 else "",
                                   _plain_field(result_fields, 8), self.is_unsafe())
        fields.update({
            "output_transaction_hash": output_hash,
            "success": reading.why is None and code == 0,
            "result_hash": reading.cid or "",
            "result_task_code": None if code is None else task_status_name(code),
            "result_task_code_int": code,
            "result_value": text,
            "result_timestamp": end.result_at,
            "value": text,
            "result_reading": reading.why,
            "result_note": note,
            **self._run_fields(reads, order_id, end.head, run, reading.why is None),
            **self._output_rows(reads, order_id, end.head, result_fields, reading.why is None),
            **self._report(row, order_id, code),
        })
        binding = (order_id, result_fields[3]) if reading.why is None and code == 0 else None
        if binding is None:
            return dict(fields, result_type="text", result_data=text, result=text, result_esr=None,
                        result_raw=text), result_fields, end.head
        return (self._hold_states(reads, order_id, end.head, end.result_block, self._apply_envelope(fields, binding)),
                result_fields, end.head)

    def _report(self, row: Optional[result_report.Row], order_id: int, code: Optional[int]) -> Dict[str, Any]:
        """The result's fields of its end's row (result_report): "report", the
        row's name, who it lies with, what is paid, whether the task is sent
        again and the ends it rests on (None for a code without a row), and
        "result_told", what the runner tells of it, logged."""
        text = result_report.told(row, order_id, code, None if code is None else task_status_name(code))
        self.logger.warning(text)
        report = None if row is None else {"row": row.name, "lies_with": row.lies_with, "pays": row.pays,
                                           "sent_again": row.sent_again, "ends": list(row.ends)}
        return {"report": report, "result_told": text}

    def _run_fields(self, reads: ChainReads, order_id: int, head: int, run, read: bool) -> Dict[str, Any]:
        """The result's fields of the run's block (field 20) of a result whose
        reading stands (`read`): "run_block" its number (None where the
        field is outside its form), "run_started_at" that block's time (None
        for none, or a block above `head`), "start_recorded_at" the start's
        time (sessionOf startedAt) at `head`. Told: STARTED_NO_PROGRAM for 0,
        and STARTED_LATE where the run's block is past the order's run
        allowance from the start (_run_allowance); no result is refused for
        it."""
        fields = {"run_block": run if isinstance(run, int) else None, "run_started_at": None,
                  "start_recorded_at": None}
        if not read or not isinstance(run, int):
            return fields
        pox = self.contract.pox_contract
        session = self._polled(lambda: reads.call_at(head, pox.functions.sessionOf(order_id)))
        started_at, start_block = int(session[1]), int(session[2])
        fields["start_recorded_at"] = started_at
        if run == 0:
            self.logger.warning(f"Order {order_id}: {STARTED_NO_PROGRAM}")
            return fields
        if run > head:
            return fields
        fields["run_started_at"] = run_at = self._polled(lambda: reads.block(run)).timestamp
        seconds, blocks = self._run_allowance(reads, head, order_id)
        if started_at and run_at - started_at > seconds and (blocks == 0 or run - start_block > blocks):
            self.logger.warning(f"Order {order_id}: " + STARTED_LATE.format(s=run_at - started_at))
        return fields

    def _output_rows(self, reads: ChainReads, order_id: int, head: int, fields: List[str],
                     read: bool) -> Dict[str, Any]:
        """The result's fields of its order's output rows, of a result whose
        reading stands (`read`) and that holds field 11, a plain task's or a
        session's (stored_result.output_rows): "outputs_counted" field 10,
        "output_head" field 9 and "landed_at" field 15, each None where its
        field is outside its form; None for each on every other result.
        Fields 10 and 9 are held to sessionOf's outputs and outputHead at
        `head`: a difference is told (OUTPUT_COVER) and changes nothing
        else."""
        rows = stored_result.output_rows(fields) if read else None
        if rows is None:
            return {"outputs_counted": None, "output_head": None, "landed_at": None}
        counted, output_head, landed_at = rows
        session = self._polled(lambda: reads.call_at(head, self.contract.pox_contract.functions.sessionOf(order_id)))
        outputs, session_head = int(session[4]), bytes(session[10]).hex()
        if counted != outputs or output_head != session_head:
            self.logger.warning(OUTPUT_COVER.format(order=order_id, counted=fields[stored_result.OUTPUTS_FIELD],
                                                    head=fields[stored_result.OUTPUT_HEAD_FIELD], outputs=outputs,
                                                    session_head=session_head))
        return {"outputs_counted": counted, "output_head": output_head, "landed_at": landed_at}

    def _run_allowance(self, reads: ChainReads, head: int, order_id: int) -> Tuple[int, int]:
        """(seconds, blocks) a program may start after its order's start was
        recorded: allowanceSeconds and allowanceBlocks of the PoxMatching's
        parameter set in force at the order's approval (the newest whose
        effectAt is at or before orderApprovedAt), else the network's
        RUN_ALLOWANCE."""
        approved = int(self._polled(lambda: reads.call_at(
            head, self.contract.pox_contract.functions.orderApprovedAt(order_id))))
        newest = self._set_in_force(self._terms_reads(), head, approved)
        if newest is None:
            return tuple(self.network_config.RUN_ALLOWANCE)
        return int(newest[request_terms.SET_ALLOWANCE_SECONDS]), int(newest[request_terms.SET_ALLOWANCE_BLOCKS])

    def _set_in_force(self, terms: request_terms.TermsReads, block: int, approved: int) -> Optional[tuple]:
        """The parameter set an order approved at `approved` is held to: of
        the PoxMatching the PoX names, read at `block` through `terms` (made
        again while the read fails, _polled), the newest set whose effectAt
        is at or before `approved` (request_terms.set_in_force); None where
        it names none or no set is in force then."""
        return request_terms.set_in_force(self._polled(lambda: terms.parameter_sets(block)), approved)

    def _order_end(self, reads: ChainReads, order_id: int) -> Optional[SimpleNamespace]:
        """The wait for the end of order `order_id`: getOrderStatus,
        orderStartedAt and orderResultAt read at one block every
        CHAIN_POLL_SECONDS, the head read first; STARTED is told once with
        the start's time. Ends where orderResultAt names a block at or below
        the head (head, result_at, result_block), or where the order is
        CANCELED with no result (head, result_block 0 and its
        settlementOutcome at that block); None where the run stopped. A
        status below one already read is a replica behind and is passed
        over. A PROCESSING order past its deadline is expired (_overdue,
        _expire) where expire_orders is on; with it off the wait ends with
        RequestError naming the order as live. At each read that is not
        passed over, the guard the calling thread holds (_calling.guard: a
        session handle's close(wait=True), EthernityCloudSession._close_guard)
        is given the read's block, its time and sessionOf's status there; it
        waits for nothing and changes nothing of the wait."""
        pox = self.contract.pox_contract
        status, told, figures, past, judged, held = Highest(), False, None, None, False, False
        guard = getattr(self._calling, "guard", None)
        while self.is_running():
            head = self._polled(reads.head)
            read_status, started, (result_at, result_block), terminated, session = self._polled(lambda: (
                int(reads.call_at(head.number, pox.functions.getOrderStatus(order_id))),
                int(reads.call_at(head.number, pox.functions.orderStartedAt(order_id))),
                tuple(int(v) for v in reads.call_at(head.number, pox.functions.orderResultAt(order_id))),
                int(reads.call_at(head.number, pox.functions.orderTerminatedAt(order_id))),
                reads.call_at(head.number, pox.functions.sessionOf(order_id))))
            if read_status < status.keep(read_status):
                self._clock.sleep(CHAIN_POLL_SECONDS)
                continue
            if started and not told:
                told = True
                self.logger.info(f"{STARTED} Order {order_id}, at {started}.")
            if guard is not None:
                guard(head.number, head.timestamp, int(session[3]))
            if result_block and result_block <= head.number:
                return SimpleNamespace(head=head.number, result_at=result_at, result_block=result_block,
                                       outcome=None)
            if read_status == request_terms.ORDER_CANCELED and not result_block:
                outcome = int(self._polled(lambda: reads.call_at(head.number,
                                                                 pox.functions.settlementOutcome(order_id))))
                return SimpleNamespace(head=head.number, result_at=0, result_block=0, outcome=outcome)
            if read_status == request_terms.ORDER_PROCESSING and not result_block:
                if figures is None:
                    terms, approvals = self._terms_reads(), self._approvals()
                    figures = self._polled(lambda: self._end_figures(reads, terms, head.number, order_id))
                due, late_at, holds_row = self._overdue(figures, started, terminated, int(session[8]))
                if head.timestamp >= due:
                    if not self.expire_orders:
                        raise self._request_failed(EXPIRY_OFF.format(order=order_id),
                                                   f"attach_task({order_id}) waits for it again")
                    if holds_row and late_at is not None and head.timestamp < late_at:
                        if not judged:
                            judged = True
                            self.logger.warning(f"Order {order_id}: {VALIDATORS_JUDGE}")
                    else:
                        past = past if past is not None and past[0] == due else (due, head.timestamp)
                        if head.timestamp >= past[1] + CANCEL_AFTER_SECONDS:
                            if self._polled(lambda: self._verdict_held(reads, approvals, head.number, order_id)):
                                if not held:
                                    held = True
                                    self.logger.info(f"Order {order_id}: {VERDICT_HELD}")
                            else:
                                late = late_at is not None and head.timestamp >= late_at
                                self._expire(reads, order_id, figures, due, late)
            self._clock.sleep(CHAIN_POLL_SECONDS)
        return None

    def _end_figures(self, reads: ChainReads, terms: request_terms.TermsReads, block: int,
                     order_id: int) -> SimpleNamespace:
        """What the deadlines of order `order_id` are made of, read at
        `block`: orderApprovedAt and the start time-out frozen on it
        (orderDeclared), orderPlacedAt and its request's hours, the pricing's
        epochSeconds and hasBaseFee() through `terms` (the terms reads
        _order_end builds outside its reads made again, so that a refusal of
        the PoX's check ends the wait), the end terms' noticeSeconds and
        judgingSeconds, the order's gasPriceCapWei (orderTerms)."""
        pox = self.contract.pox_contract
        request_id = int(reads.call_at(block, pox.functions._getOrder(order_id))[2])
        end_terms = reads.call_at(block, pox.functions.endTerms())
        return SimpleNamespace(
            approved_at=int(reads.call_at(block, pox.functions.orderApprovedAt(order_id))),
            start_timeout=int(reads.call_at(block, pox.functions.orderDeclared(order_id))[2]),
            placed_at=int(reads.call_at(block, pox.functions.orderPlacedAt(order_id))),
            seconds=int(reads.call_at(block, pox.functions.getDORequestStamp(request_id))[4]),
            epoch_seconds=int(terms.params(block)[10]),
            has_base_fee=bool(reads.call_at(block, terms.pricing.functions.hasBaseFee())),
            notice_seconds=int(end_terms[1]), judging_seconds=int(end_terms[2]),
            gas_cap=int(reads.call_at(block, pox.functions.orderTerms(order_id))[3]))

    @staticmethod
    def _overdue(figures: SimpleNamespace, started: int, terminated: int, last_output_at: int) -> tuple:
        """(due, late_at, holds_row) of a PROCESSING order, as the PoX counts
        them (_due, _resultDue, _requireOverdue, _lateEnd): due, with no start,
        the second after its approval plus its start time-out; with one, its
        result's deadline, the earlier of its end and its termination plus
        the epoch. late_at, where judgingSeconds is not 0, the deadline plus
        it, from which an expiry needs no notice and no gas test; holds_row,
        whether the session holds an output row, which the PoX does not
        expire before late_at (its validators judge it)."""
        if not started:
            due = figures.approved_at + figures.start_timeout + 1
        else:
            due = figures.placed_at + figures.seconds + figures.epoch_seconds
            if terminated and terminated + figures.epoch_seconds < due:
                due = terminated + figures.epoch_seconds
        late_at = due + figures.judging_seconds if figures.judging_seconds else None
        return due, late_at, last_output_at != 0

    def _approvals(self):
        """The approvals contract the PoX names (verify_protocol, read where it
        was not), None for none; learned outside the reads made again
        (_polled), so that a refusal of the PoX's check ends the call."""
        named = self.release_contracts or self.verify_protocol()
        if int(named["approvals"], 16) == 0:
            return None
        return self.contract.get_provider().eth.contract(address=Web3.to_checksum_address(named["approvals"]),
                                                         abi=APPROVALS_ABI)

    @staticmethod
    def _verdict_held(reads: ChainReads, approvals, block: int, order_id: int) -> bool:
        """Whether the approvals contract `approvals` (_approvals) holds a
        sealed verdict of order `order_id` at `block` (verdictHeld); False
        where the PoX names none."""
        return approvals is not None and bool(reads.call_at(block, approvals.functions.verdictHeld(order_id)))

    def _expire(self, reads: ChainReads, order_id: int, figures: SimpleNamespace, due: int, late: bool) -> None:
        """The expiry of order `order_id`, overdue at `due`: on a chain with a
        base fee and before its late end, a notice first (_notice) and the
        expiry noticeSeconds after it, both within the order's
        gasPriceCapWei; else the expiry alone, at any gas price. Its effect is
        the order CANCELED. _order_end sends none while the approvals
        contract holds a sealed verdict of it; a refusal of "verdict held" or "order not live"
        (another ended it) is no error: the wait reads the order again. Told:
        EXPIRED, with the refund the OrderExpired log states."""
        pox = self.contract.pox_contract
        head = self._polled(reads.head)
        bounded = figures.has_base_fee and not late
        cap = (figures.gas_cap or None) if bounded else None
        if bounded:
            noticed_at = self._notice(reads, order_id, due, cap)
            if noticed_at is None or head.timestamp < noticed_at + figures.notice_seconds + CANCEL_AFTER_SECONDS:
                return
        try:
            landed = self._sends().send(Send(
                f"The expiry of order {order_id}", lambda: pox.functions.expire(order_id),
                lambda block: int(reads.call_at(block, pox.functions.getOrderStatus(order_id)))
                == request_terms.ORDER_CANCELED, fee_cap=cap))
        except (SendRefused, SendReverted) as refused:
            self.logger.info(f"The expiry of order {order_id} was refused ({refused.reason}); the order is read "
                             "again.")
            return
        refund = None
        if landed.receipt is not None:
            logs = pox.events.OrderExpired().process_receipt(landed.receipt, errors=DISCARD)
            refund = int(logs[0]["args"]["refundWei"]) if logs else None
        self.logger.warning(EXPIRED.format(order=order_id, refund="" if refund is None else f" of {refund} wei"))

    def _notice(self, reads: ChainReads, order_id: int, due: int, cap: Optional[int]) -> Optional[int]:
        """The time of the notice of order `order_id` at or after its deadline
        `due`: the block time of its OrderNoticed log, this wallet's notice
        sent where none stands (within `cap`); None where none is read yet.
        A notice refused because one stands ("order noticed") is another's,
        found by its log."""
        pox = self.contract.pox_contract
        head = self._polled(reads.head)
        first = request_terms.block_at_time(reads, due, head)

        def noticed(block: int) -> Optional[int]:
            logs = pox.events.OrderNoticed.get_logs(from_block=first, to_block=block,
                                                    argument_filters={"orderId": order_id})
            return int(reads.block(int(logs[-1]["blockNumber"])).timestamp) if logs else None

        at = self._polled(lambda: noticed(head.number))
        if at is not None:
            return at
        try:
            self._sends().send(Send(f"The notice of order {order_id}", lambda: pox.functions.notice(order_id),
                                    lambda block: noticed(block) is not None, fee_cap=cap))
        except (SendRefused, SendReverted) as refused:
            self.logger.info(f"The notice of order {order_id} was refused ({refused.reason}).")
        return self._polled(lambda: noticed(self._polled(reads.head).number))

    def _stored_of(self, reads: ChainReads, order_id: int, block: int, head: int) -> Tuple[bytes, str]:
        """(the stored result, its transaction's hash): the bytes of the one
        OrderResult log of order `order_id` in block `block`, as the log
        holds them, with no string decoding, and their keccak256 equal to
        orderResultDigest at `head`. chain_reads.NotHeld where the block
        holds none of it, two or more, or bytes of another digest: no answer,
        and the read is made again."""
        pox = self.contract.pox_contract
        topics = ["0x" + ORDER_RESULT_TOPIC.hex(), "0x" + int(order_id).to_bytes(32, "big").hex()]
        logs = reads.logs_at(block, pox.address, topics)
        if len(logs) != 1:
            raise NotHeld(f"{len(logs)} OrderResult logs of order {order_id} in block {block}")
        stored = abi_decode(["bytes"], bytes(logs[0]["data"]))[0]
        digest = bytes(reads.call_at(head, pox.functions.orderResultDigest(order_id)))
        if keccak(stored) != digest:
            raise NotHeld(f"the OrderResult log of order {order_id} in block {block} is not of its digest")
        transaction_hash = logs[0]["transactionHash"]
        return stored, transaction_hash if isinstance(transaction_hash, str) else "0x" + bytes(transaction_hash).hex()

    def _result_text(self, reads: ChainReads, reading: Any, keys: RequestKeys, order_id: int, result_at: int,
                     fields: List[str]) -> Tuple[Optional[str], Optional[str]]:
        """(text, None) of the result.txt the stored result names, opened
        under the result key of `keys` and held to field 2 under the result
        digest key of their client challenge (task_digest.result_digest_key)
        with the stored result's signer as the task wallet and its task code
        (result_seal.open_result; the code None where the reading is fields or
        noCode, where the keyed form alone opens), or (None, what is told).
        Where it names none: NO_RESULT_KEY under code 32 with field 2 the
        SHA-256 of result_report.NO_RESULT_KEY_TEXT, else NO_RESULT_TEXT.
        Otherwise the storage is asked for it in rounds CHAIN_POLL_SECONDS
        apart (IPFSClient.get_file_content: the caller's own API, the
        network's gateway, the public one), each round's answer held to the
        CID, until RESULT_READ_SECONDS of chain time after `result_at`
        (NOT_SERVED); bytes that do not open are told with the reader's test
        they fail."""
        if reading.cid is None:
            if reading.code == 32 and len(fields) > 2 and fields[2] == sha256(result_report.NO_RESULT_KEY_TEXT, True):
                return None, NO_RESULT_KEY
            return None, NO_RESULT_TEXT
        gateway = getattr(self.network_config, "IPFS_GATEWAY", None) or ETHERNITY_GATEWAY
        private_key, _ = KEM.result_key_pair(keys.result_key_seed)
        digest_key = task_digest.result_digest_key(keys.client_challenge)
        while self.is_running():
            head = self._polled(reads.head)
            content = self.storage().get_file_content(reading.cid, gateway, RESULT_TXT_MAX_BYTES)
            if content is not None:
                try:
                    return open_result(content, reading.cid, order_id, private_key, self.network_config.CHAIN_ID,
                                       self.contract.get_protocol_address(), fields[2] if len(fields) > 2 else "",
                                       digest_key, reading.read.signer, reading.code), None
                except ResultRefused as refused:
                    return None, f"its result.txt does not open ({refused.why})"
            if head.timestamp >= result_at + RESULT_READ_SECONDS:
                return None, NOT_SERVED.format(s=RESULT_READ_SECONDS, order=order_id)
            self._clock.sleep(CHAIN_POLL_SECONDS)
        return None, NOT_SERVED.format(s=RESULT_READ_SECONDS, order=order_id)

    def create_task(self, code: str) -> bool:
        """Create a new task on the terms _check_terms read: its challenge,
        code and input are sealed under suite 2 to the trustedzone's key set
        (image_metadata, payload_metadata, input_metadata), each added to the
        caller's IPFS API and held to the CID the runner gives its bytes
        before anything names it, and its DO request is added
        (_add_request); metadata4 names the pinned node, empty for none."""
        self._large_files = False
        image_metadata = self.image_metadata()
        code_metadata = self.payload_metadata(code)
        input_metadata = self.input_metadata()
        node = Web3.to_checksum_address(self.node_address) if self.node_address else ""
        return self._add_request([image_metadata, code_metadata, input_metadata, node])
    def attach_task(self, order_id: Optional[int] = None, request_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """Goes on with a task of this wallet from where its request stands,
        and never sends the task again: it does not hold its code. Of
        `order_id`, or of `request_id` for a request without an order. Before
        anything is approved, read at one block: the request's strings
        (DORequestData in its createdBlock); the keys the key store gives
        under field 4 of its metadata1 (else RequestError, KEYS_NOT_HELD);
        the check of the PoX (verify_protocol, a refusal's RuntimeError); each
        CID its strings name served by the storage, the first bytes read
        (IPFSClient.serves; else RequestError, FILE_NOT_SERVED). Then: a
        request AVAILABLE waits for a node (check_order_for_task); an OPEN
        order is approved (approve_task), or, where its end lies too near to
        run (APPROVAL_MARGIN_SECONDS past its start time-out), rejected and
        its request cancelled (NoNodeError, TOO_NEAR_CANCELLED), RequestError
        (TOO_NEAR_BOOKED) where a node's order booked the request before the
        cancel, and approve_task() serving the order where the rejection did
        not stand (_rejected_too_near); a PROCESSING or ended order's
        result is read (get_result_from_order) and answered, and kept as no
        result of the runner's (get_result() answers None). The call holds
        the runner's lock and is its run in progress, as attach_session() is;
        once its refusals have passed it begins as a run does (_begin_run),
        and one that raises after that leaves the status ERROR with the
        error's text as the last error (_raised_past_start). ValueError
        for neither or both ids and for an order or a request of another
        wallet; RuntimeError (NOT_CONNECTED) on a runner without a protocol
        contract; RequestError for a request canceled already;
        chain_reads.ReadReverted, the PoX's reason, for an id it does not
        hold."""
        if (order_id is None) == (request_id is None):
            raise ValueError("attach_task takes an order_id or a request_id, one of them")
        if self.contract is None:
            raise RuntimeError(NOT_CONNECTED.format(call="attach_task()"))
        with self._run_lock:
            self._await_closed_run("attach_task()")
            if self._run is not None:
                raise RuntimeError("A task is already running.")
            self._begin_run()
            with self._submission() as run:
                self.running = True
                try:
                    return self._attached(order_id, request_id)
                except BaseException as error:
                    self._raised_past_start(run, error)
                    raise
                finally:
                    self.running = bool(self._sessions)

    def _attached(self, order_id: Optional[int], request_id: Optional[int]) -> Optional[Dict[str, Any]]:
        """attach_task's work in the run it holds. A read of the order or
        the request that reverts with the PoX's reason ends it
        (chain_reads.ReadReverted)."""
        pox, reads = self.contract.pox_contract, self._chain()
        wallet = self.signer.address.lower()

        def first() -> tuple:
            """(the head, the request's id, its owner), the head read first."""
            head = reads.head()
            if order_id is not None:
                order = reads.call_at(head.number, pox.functions._getOrder(order_id))
                return head, int(order[2]), str(order[0])
            return head, request_id, str(reads.call_at(head.number, pox.functions._getDORequest(request_id))[0])

        head, request_id, owner = self._polled(first, reads)
        if owner.lower() != wallet:
            raise ValueError(f"Request {request_id} is not of this wallet ({self.signer.address}).")
        strings = self._polled(lambda: request_strings_of(reads, pox, request_id, head.number), reads)
        challenge = challenge_of(strings[0])
        keys = self._found_keys(challenge)
        if keys is None:
            raise self._keys_not_held(reads, head.number, request_id, order_id)
        self.verify_protocol()
        gateway = getattr(self.network_config, "IPFS_GATEWAY", None) or ETHERNITY_GATEWAY
        files = [challenge] + [str(text).split(":")[1] for text in strings[1:3]
                               if len(str(text).split(":")) > 1 and str(text).split(":")[1]]
        for cid in files:
            if not self.storage().serves(cid, gateway):
                raise RequestError(FILE_NOT_SERVED.format(cid=cid, id=request_id), request_id, order_id)
        self.do_request, self.request_keys, self.challenge_ipfs_hash = request_id, keys, challenge
        request = {"challenge_cid": challenge}
        status = int(self._polled(lambda: reads.call_at(head.number, pox.functions.getDORequestStamp(request_id)),
                                  reads)[9])
        if status == request_terms.REQUEST_CANCELED:
            raise RequestError(f"Request {request_id} is canceled; its escrow is in your balance inside the PoX.",
                               request_id, order_id)
        booked, booked_id = self._polled(lambda: reads.call_at(head.number, pox.functions.orderOfDORequest(request_id)),
                                         reads)
        if not booked:
            if not self.check_order_for_task():
                return None
        else:
            self.order_id = int(booked_id)
        order_status = int(self._polled(lambda: reads.call_at(reads.head().number,
                                                              pox.functions.getOrderStatus(self.order_id)), reads))
        if order_status == request_terms.ORDER_OPEN:
            if self._too_late(reads, self.order_id):
                ended = self._rejected_too_near(reads, self.order_id, request_id, "attach_task")
                if ended is not None:
                    raise ended
            if not self.approve_task():
                return None
        return self.get_result_from_order(self.order_id, keys, request)

    def _rejected_too_near(self, reads: ChainReads, order_id: int, request_id: int,
                           call: str) -> Optional[RequestError]:
        """The end of attach_session() and attach_task() (`call`, the call
        that serves another order of the request) over OPEN order `order_id`
        of request `request_id`, whose end lies too near to run (_too_late):
        the order is rejected (_reject). Where it is rejected (the rejection
        stood, or the order's settlementOutcome is OUTCOME_REJECTED at the
        head read after it) its request is cancelled (_cancel_available), and
        the end is NoNodeError (TOO_NEAR_CANCELLED), or, where a node's order
        booked the request before the cancel, RequestError (TOO_NEAR_BOOKED)
        naming that order, read at the head. None where the order is not
        rejected (the rejection refused: the order is OPEN no more): nothing
        is cancelled, and the order's status decides."""
        pox = self.contract.pox_contract
        if not self._reject(order_id):
            outcome = int(self._polled(lambda: reads.call_at(reads.head().number,
                                                              pox.functions.settlementOutcome(order_id))))
            if outcome != OUTCOME_REJECTED:
                return None
        if self._cancel_available(request_id):
            return NoNodeError(TOO_NEAR_CANCELLED.format(order=order_id, id=request_id), request_id, order_id)
        _, placed = self._polled(lambda: reads.call_at(reads.head().number, pox.functions.orderOfDORequest(request_id)))
        return RequestError(TOO_NEAR_BOOKED.format(order=order_id, id=request_id, placed=int(placed), call=call),
                            request_id, order_id)

    def _keys_not_held(self, reads: ChainReads, block: int, request_id: int,
                       order_id: Optional[int]) -> RequestError:
        """The RequestError of request `request_id` (of order `order_id`, None
        where the call was given the request) whose keys the key store does
        not give: KEYS_NOT_HELD, naming the call that serves its order by the
        status read at `block`: cancel_request for a request AVAILABLE or
        whose order is OPEN, terminate_order for an order PROCESSING, none
        for an order that has ended or a request canceled."""
        pox = self.contract.pox_contract

        def instead() -> str:
            order = order_id
            if order is None:
                status = int(reads.call_at(block, pox.functions.getDORequestStamp(request_id))[9])
                if status == request_terms.REQUEST_AVAILABLE:
                    return KEYS_CANCEL.format(id=request_id)
                if status != request_terms.REQUEST_BOOKED:
                    return ""
                order = int(reads.call_at(block, pox.functions.orderOfDORequest(request_id))[1])
            status = int(reads.call_at(block, pox.functions.getOrderStatus(order)))
            if status == request_terms.ORDER_OPEN:
                return KEYS_CANCEL.format(id=request_id)
            if status == request_terms.ORDER_PROCESSING:
                return KEYS_TERMINATE.format(order=order)
            return ""

        told = self._polled(instead, reads)
        return RequestError(KEYS_NOT_HELD.format(id=request_id, location=self.key_store.location(), instead=told),
                            request_id, order_id)

    def _too_late(self, reads: ChainReads, order_id: int) -> bool:
        """Whether OPEN order `order_id`'s end, orderPlacedAt plus its
        request's hours, lies less than its start time-out and
        APPROVAL_MARGIN_SECONDS ahead of the head's time (approve_task)."""
        pox = self.contract.pox_contract
        head = self._polled(reads.head)
        placed, declared, request_id = self._polled(lambda: (
            int(reads.call_at(head.number, pox.functions.orderPlacedAt(order_id))),
            reads.call_at(head.number, pox.functions.orderDeclared(order_id)),
            int(reads.call_at(head.number, pox.functions._getOrder(order_id))[2])))
        seconds = int(self._polled(lambda: reads.call_at(head.number,
                                                         pox.functions.getDORequestStamp(request_id)))[4])
        return placed + seconds < head.timestamp + int(declared[2]) + APPROVAL_MARGIN_SECONDS

    def terminate_order(self, order_id: int) -> bool:
        """Terminates order `order_id` of this wallet while it is PROCESSING
        (terminateOrder, its effect orderTerminatedAt not 0): its result
        counts the hours served, at least one once it started (TERMINATED).
        True once terminated, or where it is already. RequestError for an
        order of another wallet or one not PROCESSING, and for a refusal;
        chain_reads.ReadReverted, the PoX's reason, for an id it does not
        hold; RuntimeError (NOT_CONNECTED) on a runner without a protocol
        contract."""
        if self.contract is None:
            raise RuntimeError(NOT_CONNECTED.format(call="terminate_order()"))
        pox, reads = self.contract.pox_contract, self._chain()

        def read() -> tuple:
            head = reads.head().number
            return (reads.call_at(head, pox.functions._getOrder(order_id)),
                    int(reads.call_at(head, pox.functions.getOrderStatus(order_id))),
                    int(reads.call_at(head, pox.functions.orderTerminatedAt(order_id))))

        order, status, terminated = self._polled(read, reads)
        if str(order[0]).lower() != self.signer.address.lower():
            raise RequestError(f"Order {order_id} is not of this wallet: nothing was sent.", int(order[2]), order_id)
        if terminated:
            return True
        if status != request_terms.ORDER_PROCESSING:
            raise RequestError(f"Order {order_id} is not running (status {status}): nothing was sent.",
                               int(order[2]), order_id)
        try:
            self._sends().send(Send(f"The termination of order {order_id}",
                                    lambda: pox.functions.terminateOrder(order_id),
                                    lambda block: int(reads.call_at(block, pox.functions.orderTerminatedAt(order_id)))
                                    != 0))
        except (SendRefused, SendReverted) as refused:
            raise RequestError(f"The termination of order {order_id} was refused ({refused.reason}).",
                               int(order[2]), order_id) from refused
        self.logger.warning(TERMINATED.format(order=order_id))
        return True

    def settlement(self, order_id: int) -> Dict[str, Any]:
        """What was decided of order `order_id`, read at one block: the
        reader's settlementOf (hours_billed, work_wei, fees_wei,
        chain_paid_wei, refund_wei, outcome: 0 not judged yet, 1 validated, 2
        invalidated, 3 expired, 4 rejected, 5 reclaimed) and the PoX's
        verdictOf (verdict_word, the low 24 bits of the verdict's word, and
        judged_at, its time; 0 and 0 for none). For an order no verdict has
        judged (outcome 0) hours_billed is what a verdict that pays the order
        with no bound would bill on the record as it stands. A session's spot
        order that holds no termination answers its duration, the booked
        hours, until its session holds a close row or the order a result, and
        from then on the hours from its placement to the latest of the close
        row's time, its last output row's and its result's, rounded up, one
        at least and the duration at most, so that each output row that lands
        after the close row, and then the result, moves the answer; a session
        with no close row answers its duration until its result lands and the
        hours to its result from then on; an order that ended before its
        session's start answers 0, and a terminated one the hours to its
        termination. The order is read first at
        that block (_getOrder), so that an id the PoX does not hold, for
        which the reader answers zeros, ends the call with
        chain_reads.ReadReverted, the PoX's reason; so does a read of the
        order that reverts with one. Nothing is sent."""
        if self.contract is None:
            raise RuntimeError(NOT_CONNECTED.format(call="settlement()"))
        terms, reads = self._terms_reads(), self._chain()
        pox = self.contract.pox_contract

        def read() -> tuple:
            head = reads.head().number
            reads.call_at(head, pox.functions._getOrder(order_id))
            return (reads.call_at(head, terms.reader.functions.settlementOf(order_id)),
                    reads.call_at(head, pox.functions.verdictOf(order_id)))

        (hours, work, fees, chain_paid, refund, outcome), (word, judged_at) = self._polled(read, reads)
        return {"order_id": order_id, "hours_billed": int(hours), "work_wei": int(work), "fees_wei": int(fees),
                "chain_paid_wei": int(chain_paid), "refund_wei": int(refund), "outcome": int(outcome),
                "outcome_name": OUTCOMES.get(int(outcome), str(outcome)), "verdict_word": int(word),
                "judged_at": int(judged_at)}

    def ledger_balance(self) -> int:
        """The wallet's balance inside the PoX (balanceOfLedger), in wei, at
        the head: what refunds and cancels credit and the next request draws
        on first."""
        if self.contract is None:
            raise RuntimeError(NOT_CONNECTED.format(call="ledger_balance()"))
        reads = self._chain()
        head = self._polled(reads.head)
        return int(self._polled(lambda: reads.call_at(
            head.number, self.contract.pox_contract.functions.balanceOfLedger(self.signer.address))))

    def withdraw(self, amount_wei: Optional[int] = None) -> int:
        """Takes `amount_wei` of the wallet's balance inside the PoX out to
        the wallet (withdraw), all of it where None is given; the amount
        withdrawn, 0 with nothing sent for a balance of 0. ValueError for an
        amount above the balance or of another form, before anything is
        sent; a withdrawal judged lost is not sent again (sends.SendRefused)."""
        if self.contract is None:
            raise RuntimeError(NOT_CONNECTED.format(call="withdraw()"))
        if amount_wei is not None and (not isinstance(amount_wei, int) or isinstance(amount_wei, bool)
                                       or amount_wei < 1):
            raise ValueError(f"amount_wei is a whole number of wei of 1 or more, not {amount_wei!r}")
        pox, wallet = self.contract.pox_contract, self.signer.address
        reads = self._chain()
        balance = self.ledger_balance()
        amount = balance if amount_wei is None else amount_wei
        if amount > balance:
            raise ValueError(f"The balance inside the PoX holds {balance} wei, less than {amount}: nothing was sent.")
        if amount == 0:
            return 0
        self._sends().send(Send(f"The withdrawal of {amount} wei", lambda: pox.functions.withdraw(amount),
                                lambda block: int(reads.call_at(block, pox.functions.balanceOfLedger(wallet)))
                                <= balance - amount, again=False))
        self.logger.info(f"{amount} wei of the balance inside the PoX are withdrawn to {wallet}.")
        return amount

    def reclaim(self, order_id: int) -> Dict[str, Any]:
        """Takes back the whole escrow of order `order_id`, CLOSED with a
        result no verdict judged within the end terms' judgingSeconds
        (reclaim, by anyone, its effect settlementOutcome 5); waits while the
        approvals contract holds a sealed verdict of it, which then decides.
        The order's settlement once it is reclaimed or judged. RequestError
        for an order not CLOSED with no outcome, where the end terms set no
        judging time-out, and before its time, naming it; nothing is sent
        then. chain_reads.ReadReverted, the PoX's reason, for an id it does
        not hold."""
        if self.contract is None:
            raise RuntimeError(NOT_CONNECTED.format(call="reclaim()"))
        pox, reads, approvals = self.contract.pox_contract, self._chain(), self._approvals()

        def read() -> tuple:
            head = reads.head()
            return (head, int(reads.call_at(head.number, pox.functions.getOrderStatus(order_id))),
                    int(reads.call_at(head.number, pox.functions.settlementOutcome(order_id))),
                    reads.call_at(head.number, pox.functions.orderResultAt(order_id)),
                    reads.call_at(head.number, pox.functions.endTerms()),
                    self._verdict_held(reads, approvals, head.number, order_id))

        told = False
        while True:
            head, status, outcome, (result_at, _), end_terms, held = self._polled(read, reads)
            if outcome != 0 and told:
                return self.settlement(order_id)
            if status != request_terms.ORDER_CLOSED or outcome != 0:
                raise RequestError(f"Order {order_id} is not closed with a result no verdict judged (status "
                                   f"{status}, outcome {outcome}): nothing was sent.", None, order_id)
            judging = int(end_terms[2])
            if judging == 0:
                raise RequestError("The end terms of this PoX set no judging time-out: no order is reclaimed. "
                                   "Nothing was sent.", None, order_id)
            opens = int(result_at) + judging
            if head.timestamp < opens:
                raise RequestError(f"Order {order_id} is reclaimable from {opens}, its result's time and the "
                                   f"judging time-out of {judging} s, {opens - head.timestamp} s from now: nothing "
                                   "was sent.", None, order_id)
            if held:
                if not told:
                    told = True
                    self.logger.info(f"Order {order_id}: {VERDICT_HELD}")
                self._clock.sleep(CHAIN_POLL_SECONDS)
                continue
            try:
                self._sends().send(Send(f"The reclaim of order {order_id}", lambda: pox.functions.reclaim(order_id),
                                        lambda block: int(reads.call_at(block, pox.functions.settlementOutcome(
                                            order_id))) == OUTCOME_RECLAIMED))
            except (SendRefused, SendReverted) as refused:
                self.logger.info(f"The reclaim of order {order_id} was refused ({refused.reason}); the order is "
                                 "read again.")
                told = True
                self._clock.sleep(CHAIN_POLL_SECONDS)
                continue
            return self.settlement(order_id)
    def _chain(self) -> ChainReads:
        return ChainReads(self.contract.get_provider(), self._clock, self._ended_run)

    def _polled(self, read: callable, id_reads: Optional[ChainReads] = None) -> Any:
        """`read()`, made again while the run lives and it fails, every
        CHAIN_POLL_SECONDS: a wait's read decides nothing when it fails. A
        read of an id the caller passed names the ChainReads it reads
        through (`id_reads`): a call of it that reverts with the contract's
        reason at a block not below a head they read is the contract's
        answer and ends the read (chain_reads.ReadReverted). A node's error
        answer is told with the read it met (chain_reads.NodeError) at INFO,
        every other failed read at DEBUG; reads of the call that fail for
        READS_FAILING_SECONDS with none answering between are told once at
        WARNING, and once more when a read answers (_FailedReads).
        errors.RunEndedError once the run has ended."""
        failed = _FailedReads(self.logger, self._clock, "the wait")
        while True:
            if self._ended_run():
                raise RunEndedError(RUN_ENDED)
            try:
                answer = read()
            except RunEndedError:
                raise
            except NodeError as error:
                self.logger.info(f"{error}; it is made again in {CHAIN_POLL_SECONDS} s.")
                failed.failed(error)
            except Exception as error:
                reverted = None if id_reads is None else id_reads.reverted(error)
                if reverted is not None:
                    raise reverted from error
                self.logger.debug(f"A read of the wait failed ({provider_message(error)}); it is made again")
                failed.failed(error)
            else:
                failed.answered()
                return answer
            self._clock.sleep(CHAIN_POLL_SECONDS)

    def _request_failed(self, text: str, call: str) -> RequestError:
        return RequestError(f"{text} Request {self.do_request}{'' if self.order_id < 0 else f', order {self.order_id}'}"
                            f": {call}.", self.do_request, None if self.order_id < 0 else self.order_id)

    def check_order_for_task(self, since: Optional[int] = None) -> bool:
        """The wait for a node's order on the request: orderOfDORequest at
        one block every CHAIN_POLL_SECONDS, `booked` deciding (a request a
        rejection freed keeps the rejected order's id); told every minute.
        After order_wait_seconds of chain time from `since` (the request's
        createdAt where None is given) the request is cancelled at a block at
        least CANCEL_AFTER_SECONDS of chain time after the first one read
        past that time, once it is held to this run's challenge
        (_held_to_request: where its id names another request, the wait
        starts again for the request found again); a cancel a node's
        placement overtook takes the order.
        Where the runner added the request, each line of the wait adds what
        the PoX's reader answered of the AVAILABLE offers when the wait
        began and at every OFFERS_EVERY-th line after (_offers_note).
        True with self.order_id and self.order once an order is placed;
        NoNodeError once the request is cancelled; False where the run
        stopped."""
        pox = self.contract.pox_contract
        reads = self._chain()
        wait = getattr(self, "order_wait_seconds", DEFAULT_ORDER_WAIT_SECONDS)
        if since is None:
            since = int(self._polled(lambda: reads.call_at(
                reads.head().number, pox.functions.getDORequestStamp(self.do_request)))[6])
        started, told, past = self._clock.monotonic(), self._clock.monotonic(), None
        note, lines = self._offers_note() or "", 0
        while self.is_running():
            head = self._polled(reads.head)
            booked, order_id = self._polled(lambda: reads.call_at(
                head.number, pox.functions.orderOfDORequest(self.do_request)))
            if booked:
                return self._take_order(int(order_id), head.number)
            if head.timestamp >= since + wait:
                past = past or head
                if head.timestamp >= past.timestamp + CANCEL_AFTER_SECONDS:
                    if not self._held_to_request(reads, head.number):
                        return self.check_order_for_task()
                    if self._cancel_available(self.do_request):
                        raise NoNodeError(f"Request {self.do_request} was cancelled; its escrow is in your balance "
                                          "inside the PoX.", self.do_request, None)
                    continue
            if self._clock.monotonic() - told >= ORDER_WAIT_TOLD_SECONDS:
                told, lines = self._clock.monotonic(), lines + 1
                if lines % OFFERS_EVERY == 0:
                    read = self._offers_note()
                    note = note if read is None else read
                self.logger.info(f"Request {self.do_request}: no node has placed an order on it for "
                                 f"{int((told - started) // 60)} min.{note}")
            self._clock.sleep(CHAIN_POLL_SECONDS)
        return False

    def _offers_note(self) -> Optional[str]:
        """What a line of the wait for a node adds of the AVAILABLE offers of
        the request this runner added last (_offer_ask), read with the PoX's
        reader (cheapestOffer) at the head, over the newest OFFERS_READ DP
        requests at the most, OFFER_WINDOW a call: "" where one covers the
        request's resources within its ceiling; NO_OFFER_WITHIN, naming the
        ceiling and the GFLOPS of the cheapest that covers its resources
        under no ceiling; NO_OFFER where none covers them. None where the
        runner holds no ask of the request in hand, and where a read fails or
        is refused (told at DEBUG)."""
        held = self._offer_ask
        if held is None or held[0] != self.do_request:
            return None
        _, ask, ceiling = held
        try:
            terms = self._terms_reads()
            block = terms.reads.head().number
            count = terms.dp_requests(block)
            first = max(0, count - OFFERS_READ)
            if terms.cheapest_offer(block, ask, ceiling, first, count, OFFER_WINDOW) is not None:
                return ""
            above = terms.cheapest_offer(block, ask, 0, first, count, OFFER_WINDOW) if ceiling else None
        except Exception as error:
            self.logger.debug(f"The offers of request {self.do_request} were not read ({provider_message(error)})")
            return None
        scope = (OFFERS_NEWEST.format(count=OFFERS_READ, block=block) if count > OFFERS_READ
                 else OFFERS_AT.format(block=block))
        if above is not None:
            return NO_OFFER_WITHIN.format(scope=scope, ceiling=ceiling, gflops=above[2])
        return NO_OFFER.format(scope=scope)

    def _take_order(self, order_id: int, block: int) -> bool:
        """The order a node placed on the request, read at `block`."""
        reads = self._chain()
        self.order_id = order_id
        self.order = self._polled(lambda: reads.call_at(block, self.contract.pox_contract.functions._getOrder(order_id)))
        self.logger.info(f"Order {order_id} of node {self.order[1]} is placed on request {self.do_request}.")
        return True

    def _cancel_available(self, request_id: int) -> bool:
        """Cancels an AVAILABLE request (_cancelDORequest, its effect the
        request's status CANCELED): True once cancelled, False where a
        node's placement booked it first."""
        pox = self.contract.pox_contract
        reads = self._chain()
        try:
            self._sends().send(Send(
                f"The cancel of request {request_id}", lambda: pox.functions._cancelDORequest(request_id),
                lambda block: int(reads.call_at(block, pox.functions.getDORequestStamp(request_id))[9])
                == request_terms.REQUEST_CANCELED))
        except (SendRefused, SendReverted) as refused:
            head = self._polled(reads.head)
            booked, _ = self._polled(lambda: reads.call_at(head.number, pox.functions.orderOfDORequest(request_id)))
            if booked:
                return False
            raise RequestError(f"The cancel of request {request_id} was refused ({refused.reason}).",
                               request_id, None) from refused
        self.logger.info(f"Request {request_id} was cancelled; its escrow is in your balance inside the PoX.")
        return True

    def list_requests(self, hours: Optional[int] = None) -> List[Dict[str, Any]]:
        """This wallet's requests added in the last `hours` of chain time, by
        default the longest order (params().maxOrderHours) and
        LIST_REQUESTS_EXTRA_HOURS, read at one block B, the head read first,
        and nothing sent. The ids: the wallet's _addDORequestEV logs from the
        first block at or past the start time (request_terms.block_at_time)
        to the network's reading depth below B, in queries of at most
        GET_LOGS_MAX_BLOCKS blocks (request_terms.added_by), and, of the
        requests added above that depth (from the count at that block to the
        count at B), those whose owner at B is the wallet and whose createdAt
        is at or past the start time. An entry for each, in the order of the
        ids, read at B: do_request_id; status (getDORequestStamp's:
        request_terms.REQUEST_AVAILABLE, REQUEST_BOOKED, REQUEST_CANCELED);
        escrow_wei (escrowOf); order_id, the order orderOfDORequest names
        where that order is the request's (a request a rejection freed keeps
        the rejected order's id), else None; order_status (getOrderStatus)
        and outcome (settlementOutcome) of that order, None without one;
        session, whether metadata3 of the request's DORequestData, read in
        its createdBlock, names a session; keys_held, whether the key store
        gives the keys of the challenge field 4 of its metadata1 names.
        ValueError for `hours` that is no whole number of 1 or more,
        RuntimeError (NOT_CONNECTED) on a runner without a protocol contract;
        a read that fails raises its error."""
        if hours is not None and (not isinstance(hours, int) or isinstance(hours, bool) or hours < 1):
            raise ValueError(f"hours is a whole number of 1 or more, not {hours!r}")
        if self.contract is None:
            raise RuntimeError(NOT_CONNECTED.format(call="list_requests()"))
        terms = self._terms_reads()
        reads, pox, wallet = terms.reads, self.contract.pox_contract, self.signer.address
        head = reads.head()
        block = head.number
        if hours is None:
            hours = int(terms.params(block)[11]) + LIST_REQUESTS_EXTRA_HOURS
        since = head.timestamp - hours * 3600
        depth = self.network_config.READING_DEPTH
        settled = min(block, reads.judged(depth) if depth == "finalized" else max(0, block - int(depth)))
        start = request_terms.block_at_time(reads, since, head)
        ids = request_terms.added_by(pox, wallet, start, settled, GET_LOGS_MAX_BLOCKS) if start <= settled else []
        first = int(reads.call_at(settled, pox.functions._getDORequestsCount()))
        for request_id in range(first, int(reads.call_at(block, pox.functions._getDORequestsCount()))):
            if str(reads.call_at(block, pox.functions._getDORequest(request_id))[0]).lower() != wallet.lower():
                continue
            if int(reads.call_at(block, pox.functions.getDORequestStamp(request_id))[6]) >= since:
                ids.append(request_id)
        return [self._request_entry(reads, request_id, block) for request_id in sorted(set(ids))]

    def _request_entry(self, reads: ChainReads, request_id: int, block: int) -> Dict[str, Any]:
        """list_requests' entry of request `request_id`, read at `block`."""
        pox = self.contract.pox_contract
        status = int(reads.call_at(block, pox.functions.getDORequestStamp(request_id))[9])
        escrow = int(reads.call_at(block, pox.functions.escrowOf(request_id)))
        booked, order_id = reads.call_at(block, pox.functions.orderOfDORequest(request_id))
        order_id = int(order_id)
        if not booked:
            try:
                order = reads.call_at(block, pox.functions._getOrder(order_id))
            except ContractLogicError:
                order = None
            if order is None or int(order[2]) != request_id:
                order_id = None
        order_status = outcome = None
        if order_id is not None:
            order_status = int(reads.call_at(block, pox.functions.getOrderStatus(order_id)))
            outcome = int(reads.call_at(block, pox.functions.settlementOutcome(order_id)))
        metadata1, _, metadata3, _ = reads.at(block, lambda number: request_strings_of(reads, pox, request_id, number))
        return {"do_request_id": request_id, "status": status, "escrow_wei": escrow, "order_id": order_id,
                "order_status": order_status, "outcome": outcome, "session": suite_of(str(metadata3 or ""))[1],
                "keys_held": self._keys_held(challenge_of(metadata1))}

    def _keys_held(self, challenge_cid: Optional[str]) -> bool:
        """Whether the wallet's key ring gives the keys kept under
        `challenge_cid`."""
        if not challenge_cid:
            return False
        try:
            return self.key_ring.find(challenge_cid) is not None
        except (KeyStoreError, ValueError):
            return False

    def cancel_request(self, request_id: int) -> bool:
        """Cancels request `request_id` of this wallet, whose escrow returns to
        its balance inside the PoX: an AVAILABLE request is cancelled; one
        BOOKED by an OPEN order has the order rejected and is then
        cancelled, again where a node placed in between, CANCEL_ATTEMPTS
        times at most. True once cancelled, or where it is cancelled already.
        RequestError for a request whose order is running (the PoX's
        terminateOrder ends it, not this call) or has ended, and after
        CANCEL_ATTEMPTS placements; chain_reads.ReadReverted, the PoX's
        reason, for an id it does not hold; RuntimeError (NOT_CONNECTED) on
        a runner without a protocol contract. Nothing is sent where the
        request's state refuses."""
        if self.contract is None:
            raise RuntimeError(NOT_CONNECTED.format(call="cancel_request()"))
        pox = self.contract.pox_contract
        reads = self._chain()

        def read() -> tuple:
            """(status, its order's id, the order's status) at one block, the head read first; the order's
            None for a request CANCELED or AVAILABLE."""
            head = reads.head().number
            status = int(reads.call_at(head, pox.functions.getDORequestStamp(request_id))[9])
            if status in (request_terms.REQUEST_CANCELED, request_terms.REQUEST_AVAILABLE):
                return status, None, None
            _, booked_id = reads.call_at(head, pox.functions.orderOfDORequest(request_id))
            return status, int(booked_id), int(reads.call_at(head, pox.functions.getOrderStatus(booked_id)))

        for _ in range(CANCEL_ATTEMPTS):
            status, order_id, order_status = self._polled(read, reads)
            if status == request_terms.REQUEST_CANCELED:
                return True
            if status == request_terms.REQUEST_AVAILABLE:
                if self._cancel_available(request_id):
                    return True
                continue
            if order_status == request_terms.ORDER_OPEN:
                self._reject(int(order_id))
                continue
            if order_status == request_terms.ORDER_PROCESSING:
                raise RequestError(f"Request {request_id}'s order {order_id} is running: "
                                   f"terminate_order({order_id}) ends it, cancel_request does not.", request_id,
                                   int(order_id))
            raise RequestError(f"Request {request_id}'s order {order_id} has ended (status {order_status}): the "
                               "request is not cancelled.", request_id, int(order_id))
        raise RequestError(f"Request {request_id} was booked by a node each of {CANCEL_ATTEMPTS} times it was to "
                           "be cancelled: cancel_request again.", request_id, None)

    def _reject(self, order_id: int) -> bool:
        """Rejects the OPEN order `order_id` (rejectOrder, its effect
        settlementOutcome 4): its request is AVAILABLE again with its whole
        escrow. True once the rejection stands; False where it was refused
        (told at INFO), which decides nothing: the order's status is read
        again by the caller."""
        pox = self.contract.pox_contract
        reads = self._chain()
        try:
            self._sends().send(Send(
                f"The rejection of order {order_id}", lambda: pox.functions.rejectOrder(order_id),
                lambda block: int(reads.call_at(block, pox.functions.settlementOutcome(order_id))) == OUTCOME_REJECTED))
        except (SendRefused, SendReverted) as refused:
            self.logger.info(f"The rejection of order {order_id} was refused ({refused.reason}).")
            return False
        return True

    def _held_to_request(self, reads: ChainReads, block: int) -> bool:
        """Whether the DORequestData of self.do_request, read at `block`,
        names this run's challenge. Where it names another (a reorganization
        of the chain gave the id to another add), the request is looked for
        again among those from the count read before the add
        (chain_reads.request_of): found, self.do_request is its id, the
        order in hand is dropped and False is answered; not found, or with
        no count read before an add, RequestError."""
        pox = self.contract.pox_contract
        metadata1 = self._polled(lambda: request_strings_of(reads, pox, self.do_request, block))[0]
        if challenge_of(metadata1) == self.challenge_ipfs_hash:
            return True
        found = False
        if self.request_from_id is not None:
            found = self._polled(lambda: request_of(reads, pox, self.signer.address, self.challenge_ipfs_hash,
                                                    self.request_from_id, block))
        if found is False:
            raise self._request_failed("The request's id names another request after a reorganization of the "
                                       "chain, and no request of this wallet names this run's challenge.",
                                       "list_requests names this wallet's requests")
        self.logger.warning(f"Request {self.do_request} names another request after a reorganization of the "
                            f"chain; this run's request is {found}.")
        self.do_request, self.order_id, self.order = int(found), -1, None
        return False

    def approve_task(self) -> bool:
        """The approval of the order a node placed. A pinned request's order
        is born approved: its status is waited for. Any other order, OPEN at
        one block, is approved (_approveOrder, its effect orderApprovedAt not
        0) while its end, orderPlacedAt plus the request's hours, lies at
        least its start time-out (orderDeclared's third value) and
        APPROVAL_MARGIN_SECONDS ahead of the block's time; otherwise it is
        rejected, and the wait for a node goes on (check_order_for_task)
        from that time, as after a rejection by its node. Before either the
        request is held to this run's challenge (_held_to_request): where
        its id names another request, the wait goes on for the request found
        again. An approval the fee ceiling refuses (FeeCeilingError) is told
        and tried again CHAIN_POLL_SECONDS later, so a ceiling raised
        meanwhile holds from the next try. True once the order is
        PROCESSING; False where the run stopped."""
        pox = self.contract.pox_contract
        reads = self._chain()
        while self.is_running():
            head = self._polled(reads.head)
            order_id = self.order_id
            status = int(self._polled(lambda: reads.call_at(head.number, pox.functions.getOrderStatus(order_id))))
            if status == request_terms.ORDER_PROCESSING:
                self.logger.info(f"Order {order_id} is approved.")
                return True
            if status != request_terms.ORDER_OPEN or self.node_address:
                if status != request_terms.ORDER_OPEN:
                    self.logger.info(f"Order {order_id} ended unapproved; the request waits for another node.")
                    if not self.check_order_for_task(head.timestamp):
                        return False
                    continue
                self._clock.sleep(CHAIN_POLL_SECONDS)
                continue
            if not self._held_to_request(reads, head.number):
                if not self.check_order_for_task():
                    return False
                continue
            placed, (_, _, start_timeout), stamp = self._polled(lambda: (
                int(reads.call_at(head.number, pox.functions.orderPlacedAt(order_id))),
                reads.call_at(head.number, pox.functions.orderDeclared(order_id)),
                reads.call_at(head.number, pox.functions.getDORequestStamp(self.do_request))))
            end = placed + int(stamp[4])
            if end >= head.timestamp + int(start_timeout) + APPROVAL_MARGIN_SECONDS:
                try:
                    self._sends().send(Send(
                        f"The approval of order {order_id}", lambda: pox.functions._approveOrder(order_id),
                        lambda block: int(reads.call_at(block, pox.functions.orderApprovedAt(order_id))) != 0))
                except (SendRefused, SendReverted) as refused:
                    self.logger.info(f"The approval of order {order_id} was refused ({refused.reason}); its status "
                                     "decides.")
                except FeeCeilingError as refused:
                    self.logger.warning(f"The approval of order {order_id} was not sent: {refused} It is tried "
                                        f"again in {CHAIN_POLL_SECONDS} s while the order's end lies far enough "
                                        "ahead.")
                    self._clock.sleep(CHAIN_POLL_SECONDS)
                continue
            self.logger.warning(f"Order {order_id} ends at {end}, too near to run its start time-out of "
                                f"{start_timeout} s: it is rejected, and the request waits for another node.")
            self._reject(order_id)
            if not self.check_order_for_task(head.timestamp):
                return False
        return False
    def process_task(self) -> Optional[Dict[str, Any]]:
        """The result of the order in hand (get_result_from_order). Where its
        end's row says the task is sent again (result_report), the request
        can serve the order no more (_served_no_more) and the order's session
        holds no row, what is told of it is kept in self._fault and None is
        answered: the task is sent again as a new request (_process_events).
        Where the session holds a row SAVES_STAND is told, and where the
        end is a fault of the delivery of files above the validators' bound
        LARGE_FILES_KEPT: the result stands."""
        self._fault = None
        result = self.get_result_from_order(self.order_id)
        if result is None or not (result["report"] or {}).get("sent_again"):
            return result
        served_no_more, holds_rows = self._served_no_more(self.order_id)
        if holds_rows:
            self.logger.warning(SAVES_STAND)
        elif result["report"]["row"] == "delivery" and self._large_files:
            self.logger.warning(LARGE_FILES_KEPT)
        elif served_no_more:
            self._fault = result["result_told"]
            return None
        return result

    def _served_no_more(self, order_id: int) -> Tuple[bool, bool]:
        """(whether order `order_id`'s request serves it no more: the order
        CLOSED, or CANCELED with a settlementOutcome other than 4; whether
        its session holds an output row, sessionOf's lastOutputAt not 0),
        read at one block."""
        pox, reads = self.contract.pox_contract, self._chain()
        head = self._polled(reads.head)
        status, outcome, session = self._polled(lambda: (
            int(reads.call_at(head.number, pox.functions.getOrderStatus(order_id))),
            int(reads.call_at(head.number, pox.functions.settlementOutcome(order_id))),
            reads.call_at(head.number, pox.functions.sessionOf(order_id))))
        ended = status == request_terms.ORDER_CLOSED or (
            status == request_terms.ORDER_CANCELED and outcome != OUTCOME_REJECTED)
        return ended, int(session[8]) != 0
    @property
    def do_request_id(self) -> int:
        """The DO request of the current run: the _rowNumber of its
        _addDORequestEV, or the request the add's effect found where no
        receipt decided (create_task), the order's request on attach_task;
        -1 before the request is on chain and after reset()."""
        return self.do_request
    def reset(self) -> None:
        """Reset state variables."""
        self.order = None
        self.order_id = -1
        self.do_hash = None
        self.do_request = -1
        self.script_hash = ""
        self.file_set_hash = ""
    def cleanup(self) -> None:
        """Cleanup resources."""
        self.reset()
    # The contracts verify_protocol reads from the PoX: the key of each in
    # release_contracts and the function that names it.
    RELEASE_POINTERS = (("image_registry", "imageRegistryAddress"), ("state_registry", "stateRegistryAddress"),
                        ("approvals", "approvalsAddress"), ("matching", "matchingAddress"),
                        ("pricing", "pricingAddress"), ("reader", "readerAddress"),
                        ("reservation_broker", "reservationBrokerAddress"))

    def verify_protocol(self) -> Dict[str, str]:
        """The check of the PoX before anything of a run is sent, made at
        one block, the head read first: VERSION() is RELEASE_VERSION,
        erc20Address() is the runner's token and suitesAdmitted() holds
        SUITE2_BIT; then the contracts the PoX names (RELEASE_POINTERS),
        kept as release_contracts and returned. The reads are tried as the
        reads before a request are (_read_before_request); a read no try
        answers raises RuntimeError naming the PoX and the provider's
        message, and each refusal RuntimeError naming what was read. Nothing
        is sent before it, and each message says so. In the thread of a run
        the reads go through the contract the run began with (_sender); a
        run close() ended raises errors.RunEndedError and keeps nothing."""
        self.logger.info("Checking the protocol contract...")
        contract = self._sender()
        pox = contract.get_protocol_address()
        functions = contract.pox_contract.functions

        def read() -> tuple:
            block = contract.get_provider().eth.block_number
            words = (functions.VERSION().call(block_identifier=block),
                     functions.erc20Address().call(block_identifier=block),
                     functions.suitesAdmitted().call(block_identifier=block))
            return words + ({key: getattr(functions, name)().call(block_identifier=block)
                             for key, name in self.RELEASE_POINTERS},)

        try:
            version, token, suites, named = self._read_before_request(read)
        except RunEndedError:
            raise
        except Exception as error:
            raise RuntimeError(f"The PoX {pox} did not answer the reads of its version, its token and its suites "
                               f"({provider_message(error)}). Nothing was sent.") from error
        if self._ended_run():
            raise RunEndedError(RUN_ENDED)
        if version != RELEASE_VERSION:
            raise RuntimeError(f"The PoX {pox} answers VERSION() {version!r}, not {RELEASE_VERSION!r}: it is no "
                               "PoX of this release. Nothing was sent.")
        if token.lower() != contract.get_token_address().lower():
            raise RuntimeError(f"The PoX {pox} names the token {token} (erc20Address()), not "
                               f"{contract.get_token_address()}, the token of {self.network_name} "
                               f"{self.network_type}. Nothing was sent.")
        if not int(suites) & SUITE2_BIT:
            raise RuntimeError(f"The PoX {pox} admits the suites {int(suites):#04x} (suitesAdmitted()), and not "
                               "suite 2, which this release seals. Nothing was sent.")
        self.release_contracts = {key: Web3.to_checksum_address(address) for key, address in named.items()}
        return self.release_contracts

    def _image_registry(self) -> ImageRegistryContract:
        """The image registry of the runner's PoX, its imageRegistryAddress()
        as verify_protocol read it."""
        return ImageRegistryContract(self.network_name, self.network_type, self.release_contracts["image_registry"],
                                     self.signer)

    def _terms_reads(self, contract: Optional[protocolContract] = None) -> request_terms.TermsReads:
        """The reads of a request's terms through `contract` (the runner's
        where None is given): on its PoX and the contracts the runner's PoX
        names (verify_protocol, read where it was not)."""
        named = self.release_contracts or self.verify_protocol()
        contract = contract or self.contract
        w3 = contract.get_provider()

        def contract_at(address, abi):
            return w3.eth.contract(address=Web3.to_checksum_address(address), abi=abi)

        return request_terms.TermsReads(ChainReads(w3, self._clock, self._ended_run), contract.pox_contract,
                                        contract.token_contract, contract_at, named)

    def quote_task(self, resources: Optional[Dict[str, Any]], securelock: str,
                   trustedzone: Optional[str] = None) -> Dict[str, Any]:
        """What a run of `resources` on the securelock `securelock` and
        `trustedzone` (the network's by default) would take, read at one
        block, the head read first, and nothing sent:
        price_per_cu_hour_wei, the first value of the reader's quote();
        bid_wei, the bid the settings give or that price and the execution
        object's headroomPercent of it, rounded down; lowest_bid_wei, the
        lowest bid at which a listed node matches (None where the PoX names
        no PoxMatching or no node is listed); escrow_wei and its parts
        (request_terms.escrow_of); serving_gas, the gas units of the chain
        fee (chainFeeOf's third value). Resources whose execution object is
        of mode session are quoted as run_session() takes them, a session's
        request: its relays_per_hour and the session's chain fee, so
        escrow_wei is what a session's add pulls. request_terms.TermsRefused
        for settings the release does not take; a read that fails raises its
        error."""
        terms = request_terms.settings(resources, session=False)
        if terms.mode == "session":
            terms = request_terms.settings(resources, session=True)
        trustedzone = self._resolve_trustedzone(trustedzone)
        reads = self._terms_reads()
        registry = self._image_registry()
        image, _, compose, _ = read_again(lambda: registry.get_enclave_details_v3(securelock, trustedzone),
                                          self._ended_run)
        block = reads.reads.head().number
        params = reads.params(block)
        records, image_units = reads.image(block, registry.get_contract(), image)
        memory = max(terms.memory, int(records[3]))
        epc = request_terms.epc_units(image_units, terms.epc_mib)
        price = reads.price(block)
        bid = terms.bid if terms.bid is not None else request_terms.bid_of_quote(price, terms.headroom)
        network_fee, validator_fee, publisher = reads.fees(block, image_string(image, trustedzone, compose, ""))
        chain_fee, serving_gas = reads.chain_fee(block, terms)
        escrow, parts = request_terms.escrow_of(bid, terms.max_gflops, int(params[17]), terms.hours, network_fee,
                                                validator_fee, publisher, chain_fee)
        page = request_terms.QUOTE_PAGE.get(self.network_config.SPEC_NAME, request_terms.QUOTE_PAGE_DEFAULT)
        return {"price_per_cu_hour_wei": price, "bid_wei": bid,
                "lowest_bid_wei": reads.lowest_bid(block, terms, memory, epc, trustedzone, page),
                "escrow_wei": escrow, "parts": parts, "serving_gas": serving_gas}

    def set_storage_ipfs(self, ipfs_address: str, token: str = "") -> None:
        """Upload and read through a Kubo RPC API: one of your own, or the
        public API (https://ipfs.ethernity.cloud/api/v0) with a writer token
        as `token`. The token is sent as the Authorization header of every
        request. The call sets the client and asks nothing of the API."""
        self.ipfs_client = IPFSClient(ipfs_address, token)

    def _seal_artefact(self, plaintext: bytes, seal: SealOf) -> str:
        """The CID of a request's file (its code or its input) sealed as
        `seal` states (suite2_envelope.SealOf: its kind, the trustedzone's
        key set, the chain, the PoX, and a payload's and an input's account
        and challenge digest), added through the storage (storage()). A
        sealed file above the bound of a file its terms read (_check_terms)
        is refused before it is stored, request_terms.LARGE_FILE its text,
        unless the settings give allow_large_files, where that text is
        told."""
        ciphertext = seal.envelope(plaintext)
        terms = getattr(self, "_terms", None)
        if terms is not None and len(ciphertext) > terms.file_max_bytes:
            if not terms.settings.allow_large_files:
                raise request_terms.TermsRefused(request_terms.LARGE_FILE,
                                                 f"a sealed file of {len(ciphertext)} bytes, above {terms.file_max_bytes}")
            self.logger.warning(request_terms.LARGE_FILE)
            self._large_files = True
        return self.storage().upload_to_ipfs(ciphertext)

    def set_public_intake(self, base_url: str = PUBLIC_INTAKE) -> None:
        """The storage of the payload intake at `base_url`, under the
        current network's key: the client storage() builds when neither this
        nor set_storage_ipfs() was called. Such a client reads through the
        gateways and takes no file (ipfs.StorageRefused before any request):
        no intake serves a network of this release, and a run, a session and
        a session's input are refused with it before anything is sent
        (_resolve_storage, NO_STORAGE; session.NO_INPUT_STORAGE)."""
        self.ipfs_client = self._intake_client(base_url, self._intake_network())
    @staticmethod
    def _intake_client(base_url: str, network: str) -> IPFSClient:
        """A client of the payload intake at `base_url` under the network
        key `network`: it reads through the gateways and takes no file."""
        return IPFSClient(f"{base_url.rstrip('/')}/api/v0", "", intake_url=base_url, network=network)
    def _intake_network(self) -> str:
        """The network's key in the intake's route, the node agent's name for
        it: <network>_<type>, lower case (bloxberg_testnet)."""
        return f"{self.network_name.lower()}_{self.network_type.lower()}"
    def storage(self) -> IPFSClient:
        """The client every upload and read goes through: the one
        set_storage_ipfs() or set_public_intake() configured, else the
        bootnode's payload intake, built on first use, whose client reads
        through the gateways and takes no file."""
        if self.ipfs_client is None:
            self.set_public_intake()
        return self.ipfs_client
    def _resolve_storage(self) -> None:
        """The storage a new task's or session's files go through: an IPFS API
        of the caller's own (set_storage_ipfs), which is held to the CID the
        runner gives each file before anything names it. A runner with no such
        API is refused before anything is sent (NO_STORAGE): no payload intake
        serves a network of this release."""
        if self._own_storage() is None:
            raise RuntimeError(NO_STORAGE)

    def _own_storage(self) -> Optional[IPFSClient]:
        """The IPFS API of the caller's own the runner holds (set_storage_ipfs),
        None where it holds none or the intake's client."""
        client = self.ipfs_client
        return None if client is None or client.intake_url else client
    def retry_operation(self, func: callable, max_retries: int = 10, delay: Optional[int] = None, backoff_factor: float = 1.5, final: tuple = ()) -> Any:
        """Retry a function with exponential backoff. An exception of a type
        in `final`, and errors.RunEndedError, is raised as it is, with no
        further try and no wait; so is any exception in the thread of a run
        close() has ended (_ended_run), which tries nothing again."""
        delay = delay or self.block_time
        current_delay = delay
        for attempt in range(max_retries):
            try:
                return func()
            except final:
                raise
            except RunEndedError:
                raise
            except Exception as e:
                self.logger.warning(f"Retry {attempt + 1}/{max_retries}: {e}")
                if attempt == max_retries - 1 or self._ended_run():
                    raise
                time.sleep(current_delay)
                current_delay = min(current_delay * backoff_factor, 60)
        raise RuntimeError("Max retries exceeded")
    def run(
        self,
        resources: Optional[Dict[str, int]],
        securelock_enclave: str,
        securelock_version: str,
        code: str,
        node_address: str = "",
        trustedzone_enclave: Optional[str] = None,
        max_retries: int = 2,
        retry_delay: int = 30,
        input_data: Optional[str] = None,
    ) -> None:
        """Run the task.

        trustedzone_enclave: the trustedzone the securelock was built against,
        e.g. etny-nodenithy-testnet-pox20 for a nodenithy dApp. Default: the
        network's (TRUSTEDZONE_IMAGE). A securelock published without a CAS
        runs on the -unsafe network (BLOXBERG TESTNET_UNSAFE, LITVM
        LITEFORGE_UNSAFE, ETHEREUM SEPOLIA_UNSAFE, POLYGON AMOY_UNSAFE) against
        an -unsafe trustedzone, and only there.
        max_retries: how many times to resubmit the task as a NEW DO request
        where its order's end says so (result_report: the row's sent_again,
        an order its request serves no more, its session holding no row;
        process_task). Failures caused by the submitted code itself are
        final results and are never retried.
        retry_delay: seconds to wait between resubmissions.
        input_data: the task's input dataset, a string the payload reads as
        ___etny_data_set___ (ecld.input). It travels sealed to the
        trustedzone's suite-2 key, which holds it to the input's digest the
        request carries under the request digest key (input_metadata).

        Thread-safety: task state (do_request, order, result, ...) lives on
        THIS instance, and two interleaved runs would track the same order,
        fail each other's integrity checks and collide on the wallet's
        transaction nonce. A call starts its thread under the runner's lock,
        which a submission, a connect() or a change of the network or the
        wallet under way holds until it is done. A call made while a run or
        a session of the runner is in progress raises RuntimeError("A task is
        already running.") and changes nothing of it; one made while the
        thread of a run close() ended is still at work raises RuntimeError
        after RUN_END_WAIT_SECONDS (_await_closed_run), one that waited
        for the lock while close() was called raises CLOSED_WHILE_WAITING,
        and one on a runner without a protocol contract (not connected, or
        closed) raises NOT_CONNECTED before it writes anything; LOCAL mode
        needs none. For parallel tasks use one runner instance per task."""
        closes = self._closes
        if not self._run_lock.acquire(blocking=False):
            self.logger.info(
                "Another call holds this runner's lock -- waiting for it to be done.")
            self._run_lock.acquire()
        try:
            self._refuse_closed_since(closes, "run()")
            return self.__run_exclusive(
                resources, securelock_enclave, securelock_version, code,
                node_address, trustedzone_enclave, max_retries, retry_delay, input_data)
        finally:
            self._run_lock.release()

    @staticmethod
    def _refuse_request(resources: Optional[Dict[str, Any]], code: Any, input_data: Optional[str],
                        session: bool) -> None:
        """What refuses a request before anything is read or sent: settings
        the release does not take (request_terms.settings), a code that is no
        string (TypeError), and a code or an input whose first bytes are a
        reserved prefix (request_strings.reserved_prefix), which both
        trustedzones end an order of under 6 or 7, paid."""
        request_terms.settings(resources, session)
        if not isinstance(code, str):
            raise TypeError(f"code must be a string, not {type(code).__name__}")
        for name, data in (("code", code), ("input", input_data or "")):
            prefix = reserved_prefix(data.encode("utf-8"))
            if prefix is not None:
                raise request_terms.TermsRefused(
                    f"the {name} begins with the reserved prefix {prefix!r}, the prefix of a statement an enclave "
                    "signs: an order of it ends under code 6 or 7, and is paid")

    def __run_exclusive(
        self,
        resources,
        securelock_enclave,
        securelock_version,
        code,
        node_address,
        trustedzone_enclave,
        max_retries,
        retry_delay,
        input_data,
    ) -> None:
        self._await_closed_run("run()")
        if self.running or self._run is not None or self._sessions:
            raise RuntimeError("A task is already running.")
        if input_data is not None and not isinstance(input_data, str):
            raise TypeError("input_data must be a string")
        trustedzone = self._resolve_trustedzone(trustedzone_enclave)
        if not self.local_mode:
            self._refuse_request(resources, code, input_data, session=False)
            if self.contract is None:
                raise RuntimeError(NOT_CONNECTED.format(call="run()"))
            self._resolve_storage()
        self.input_data = input_data
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self._fault = None
        self.resources = resources
        self.trustedZoneImage = trustedzone
        # Recorded for every mode, LOCAL included: esr_read() and the ESR
        # wallet memo name the enclave of the last run.
        self.securelock_enclave = securelock_enclave
        self.securelock_version = securelock_version
        self._begin_run()
        self.running = True
        self._populate_event_queue()
        run = _Run(self.contract)
        self._run = run
        self.task_thread = threading.Thread(
            target=self._process_events,
            args=(code, node_address, resources, run),
            daemon=True
        )
        self.task_thread.start()
    def _populate_event_queue(self) -> None:
        """Makes the event queue the events of one submission, INIT through
        FINISHED, whatever it holds: the events a failed run or attempt did
        not reach stay queued after it, where get_state() reports them as
        remaining_events, and are dropped here, so every run and every
        resubmission starts at INIT."""
        events = [
            ECEvent.INIT,
            ECEvent.CREATED,
            ECEvent.ORDER_PLACED,
            ECEvent.IN_PROGRESS,
            ECEvent.FINISHED,
        ]
        with self.event_queue.mutex:
            self.event_queue.queue.clear()
        for event in events:
            self.event_queue.put(event)
    def _process_events(self, code: str, node_address: str, resources: Dict[str, int], run: _Run) -> None:
        """Process events, resubmitting on operator-side failures. `run` is
        the run() this thread works for: its transactions go through that
        run's contract (_sender), and once close() has ended the run the
        thread sends nothing, tries nothing again, and leaves the runner's
        status (ERROR where close() found the thread still at work, else
        SUCCESS), error and running flag as close() set them. When the call
        is over the thread works for no run."""
        self._calling.run = run
        attempt = 0
        fault = None
        try:
            while True:
                try:
                    self._run_attempt(code, node_address, resources)
                    return
                except OperatorFaultError as e:
                    if self._ended_run():
                        return
                    attempt += 1
                    fault = str(e)
                    if attempt > getattr(self, "max_retries", 2):
                        self._ended(f"Failed on the operator side after {attempt} attempt(s): {e}")
                        self.logger.error(self.last_error)
                        return
                    delay = getattr(self, "retry_delay", 30)
                    self.logger.warning(
                        f"Operator-side failure: {e}. Resubmitting as a new request "
                        f"(retry {attempt}/{getattr(self, 'max_retries', 2)}) in {delay}s..."
                    )
                    time.sleep(delay)
                    if self._ended_run():
                        return
                    self._populate_event_queue()
                except Exception as e:
                    if self._ended_run():
                        self.logger.info(f"The run close() ended has left its thread: {e}")
                        return
                    error = str(e) + self._open_request_note(run, e)
                    if fault is not None and isinstance(e, request_terms.TermsRefused):
                        error = f"{fault} {RESENT_UNCOVERED} ({e})"
                    self._ended(error)
                    self.logger.error(f"Error: {self.last_error}")
                    return
        finally:
            if self._run is run:
                self._run = None
                self.running = False
            del self._calling.run
            run.release()
            run.ended.set()

    def _open_request_note(self, run: _Run, error: Exception) -> str:
        """What last_error adds for a failure after the run's add and before
        its order's approval that does not name the request itself (a
        RequestError does): the task's request, which holds its escrow, and
        how it comes back (OPEN_TASK_REQUEST, RECOVER_TASK)."""
        if (run.request_id is None or isinstance(error, RequestError)
                or self.progress not in (ECEvent.INIT, ECEvent.CREATED, ECEvent.ORDER_PLACED)):
            return ""
        return OPEN_TASK_REQUEST.format(id=run.request_id)

    def _finish(self, completed: str) -> None:
        """The FINISHED event: SUCCESS when the enclave's task code is 0. A
        non-zero code is the task's own failure (an exception in the dApp, a
        checksum mismatch, ...): ERROR, with last_error naming the code and the
        result kept, since its value carries the enclave's error report. A
        result whose row is terminated (task code 43) is told as its data
        owner's termination (_terminated_end). The end's sentence is made
        first, its reads among them; then last_error, the status and the
        progress FINISHED are set, in that order."""
        result = self.result or {}
        if result.get("success"):
            self.status = ECStatus.SUCCESS
            self.progress = ECEvent.FINISHED
            self.logger.info(completed)
            return
        if result.get("ended") is not None:
            error = f"Order {result.get('order_id')} ended without a result: {result['ended']}."
        elif result.get("result_reading") is not None:
            error = (f"The stored result of order {result.get('order_id')} fails its test "
                     f"{result['result_reading']}: it is not the enclave's result of this order.")
        elif (result.get("report") or {}).get("row") == "terminated":
            error = self._terminated_end(result.get("order_id"))
        else:
            error = (f"The task failed in the enclave with {result.get('result_task_code')} "
                     f"({result.get('result_task_code_int')}); the result holds its error report.")
        self._ended(error)
        self.logger.error(error)

    def _ended(self, error: str) -> None:
        """The end of a run that failed with `error`: last_error, then the
        status ERROR, then the progress FINISHED, so that a reader of
        get_state() who follows the progress reads the end's status with
        it."""
        self.last_error = error
        self.status = ECStatus.ERROR
        self.progress = ECEvent.FINISHED

    def _terminated_end(self, order_id: int) -> str:
        """TERMINATED_END of order `order_id`, with the hours billed the
        reader's settlementOf answers at the head where that read answers
        (TERMINATED_HOURS), else without them (told at DEBUG)."""
        hours = ""
        try:
            terms, reads = self._terms_reads(), self._chain()
            block = reads.head().number
            billed = int(reads.call_at(block, terms.reader.functions.settlementOf(order_id))[0])
            hours = TERMINATED_HOURS.format(block=block, hours=billed)
        except Exception as error:
            self.logger.debug(f"The settlement of order {order_id} was not read ({provider_message(error)})")
        return TERMINATED_END.format(order=order_id, hours=hours)

    def _run_local_attempt(self, code: str) -> None:
        """LOCAL mode: run the task against the ecld-test API, no blockchain.

        Walks the same event queue so get_state() reports the same progress
        shape as a real run; the result dict mirrors get_result_from_order's."""
        import json
        import urllib.request

        while self.is_running():
            event = self._next_event()
            if event is None:
                break
            if event == ECEvent.INIT:
                self.progress = ECEvent.INIT
                try:
                    with urllib.request.urlopen(self.local_endpoint + "/v1/health", timeout=5) as r:
                        info = json.loads(r.read())
                except Exception as e:
                    raise ConnectionError(
                        f"Local test API not reachable at {self.local_endpoint} — "
                        f"start it with 'ecld-test serve' in your project. ({e})"
                    )
                self.logger.info(f"LOCAL mode: backend functions {info.get('backend')}")
            elif event in (ECEvent.CREATED, ECEvent.ORDER_PLACED):
                self.progress = event  # no chain interaction locally
            elif event == ECEvent.IN_PROGRESS:
                self.progress = event
                body = json.dumps({"payload": code, "input": self.input_data or None}).encode("utf-8")
                req = urllib.request.Request(
                    self.local_endpoint + "/v1/task", data=body,
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=600) as r:
                    resp = json.loads(r.read())
                self.result = self._local_states(self._apply_envelope({
                    "success": resp["task_code"] == 0,
                    "contract_address": "LOCAL",
                    "input_transaction_hash": None,
                    "output_transaction_hash": None,
                    "order_id": -1,
                    "image_hash": "local",
                    "script_hash": "",
                    "file_set_hash": "",
                    "public_timestamp": 0,
                    "result_hash": resp["checksum"],
                    "result_task_code": resp["task_code_name"],
                    "result_task_code_int": resp["task_code"],
                    "result_value": resp["result"],
                    "result_timestamp": 0,
                    "value": resp["result"],
                }))
            elif event == ECEvent.FINISHED:
                self._finish("Task completed (LOCAL mode).")
            self.processed_events.append(event.name)

    def _next_event(self) -> Optional[ECEvent]:
        """The next event of the queue, or None when it holds none: the event
        is taken without waiting, so a queue close() empties meanwhile ends
        the attempt instead of blocking its thread."""
        try:
            return self.event_queue.get_nowait()
        except Empty:
            return None
    def _before_request(self, node_address: str, session: bool) -> None:
        """What a request's add waits on, nothing sent: the check of the PoX
        (verify_protocol), the images and their key sets in the PoX's
        registry (get_enclave_details) and the reads of the terms
        (_check_terms)."""
        self.verify_protocol()
        self.node_address = normalize_node_address(node_address)
        self.cleanup()
        self.logger.info(f"Checking the images {self.securelock_enclave} and {self.trustedZoneImage} in the "
                         "registry...")
        self.image_registry_contract = self._image_registry()
        if not self.check_web3_connection():
            raise ConnectionError("Web3 connection failed.")
        if not self.get_enclave_details():
            raise ValueError("The run stopped before the images were read.")
        self._check_terms(session)

    def _run_attempt(self, code: str, node_address: str, resources: Dict[str, int]) -> None:
        """One full submission attempt: INIT through FINISHED."""
        if self.local_mode:
            return self._run_local_attempt(code)
        while self.is_running():
            event = self._next_event()
            if event is None:
                break
            if event == ECEvent.INIT:
                self.progress = ECEvent.INIT
                self._before_request(node_address, session=False)
                if not self.create_task(code):
                    raise ValueError("Unable to create a DO request")
            elif event == ECEvent.CREATED:
                self.progress = event
                if not self.check_order_for_task():
                    raise ValueError("Could not find any available operator matching this task request.")
            elif event == ECEvent.ORDER_PLACED:
                self.progress = event
                if not self.approve_task():
                    raise ValueError("Task approval failed.")
            elif event == ECEvent.IN_PROGRESS:
                self.progress = event
                result = self.process_task()
                if not result:
                    fault = getattr(self, "_fault", None)
                    if fault:
                        raise OperatorFaultError(fault)
                    raise ValueError("Task processing failed.")
                self.result = result
            elif event == ECEvent.FINISHED:
                self._finish("Task completed successfully.")
                self.logger.warning(MONEY_BACK)
            self.processed_events.append(event.name)
    def run_session(
        self,
        resources: Optional[Dict[str, int]],
        securelock_enclave: str,
        securelock_version: str,
        code: str,
        node_address: str = "",
        trustedzone_enclave: Optional[str] = None,
    ) -> "EthernityCloudSession":
        """Start an INTERACTIVE SESSION task and return its handle.

        Same submission flow and trustedzone selection as run() up to order
        approval, but the request's input string names a session by its
        prefix (v4s, request_strings.input_string), so the enclaves stay
        alive for the order duration and take inputs and give outputs as rows
        of the order's session. Returns once the order is PROCESSING; use the
        returned EthernityCloudSession to send_input / wait_output / close.
        The handle holds the request's keys and fields and the trustedzone
        build the request was sealed to; CLOSE_BILLS (session.py), how the
        order is billed, is told once it is made.
        Before anything is read or sent the call is refused
        (request_terms.TermsRefused) where relays_per_hour x the hours of the
        settings, the rows the request buys in each direction, is below
        SESSION_ROWS_LEAST.
        Once its refusals have passed the call begins as a run does
        (_begin_run), and keeps no result as the runner's (get_result()
        answers None). An error of the wait for a node or of the approval
        that names no request (a RequestError does) is raised as a
        RequestError of the request, its text the error's and OPEN_REQUEST,
        the error its cause; an error before the add is raised as it is. A
        call that raises once it has begun leaves the status ERROR with the
        error's text as the last error (_raised_past_start).
        Synchronous by design -- the session handle is the async surface.

        The whole call holds the runner's lock and is the runner's run in
        progress (_submission): its transactions go through the contract the
        runner held when it began, and a close() during it ends it with
        errors.RunEndedError, whose cause is the error of the step it was in.
        RuntimeError("A task is already running.")
        while a run() of the runner is in progress, RuntimeError (NOT_CONNECTED)
        on a runner without a protocol contract, RuntimeError from
        _await_closed_run while the thread of a run close() ended is still
        at work, and CLOSED_WHILE_WAITING when close() was called while the
        call waited for the runner's lock. When close() ends the call after
        its DO request was sent, the errors.RunEndedError names the request
        and how its escrow comes back (_submission). The handle returned stays among
        the runner's handles, and the runner in progress, until its
        close(wait=True) has returned the session's summary or the runner's
        close(); a call that fails leaves the runner in progress only for
        the handles it already holds.
        """
        from .session import CLOSE_BILLS, Build, EthernityCloudSession
        closes = self._closes
        with self._run_lock:
            self._refuse_closed_since(closes, "run_session()")
            self._await_closed_run("run_session()")
            if self._run is not None:
                raise RuntimeError("A task is already running.")
            trustedzone = self._resolve_trustedzone(trustedzone_enclave)
            self._refuse_request(resources, code, None, session=True)
            terms = request_terms.settings(resources, session=True)
            rows = terms.relays_per_hour * terms.hours
            if rows < SESSION_ROWS_LEAST:
                raise request_terms.TermsRefused(
                    f"a session's request buys relays_per_hour x its hours rows in each direction, "
                    f"{terms.relays_per_hour} x {terms.hours} = {rows} here, and a session takes "
                    f"{SESSION_ROWS_LEAST} at least: an input and the close row")
            if self.contract is None:
                raise RuntimeError(NOT_CONNECTED.format(call="run_session()"))
            self._resolve_storage()
            self.trustedZoneImage = trustedzone
            self.input_data = None
            self._fault = None
            self.resources = resources
            self._begin_run()
            with self._submission() as run:
                # get_enclave_details() and the waits of the submission below
                # go on only while is_running() holds.
                self.running = True
                try:
                    self.securelock_enclave = securelock_enclave
                    self.securelock_version = securelock_version
                    self._before_request(node_address, session=True)
                    self._session_request = True
                    try:
                        if not self.create_task(code):
                            raise ValueError("Unable to create a DO request")
                    finally:
                        self._session_request = False
                    try:
                        if not self.check_order_for_task():
                            raise ValueError("Could not find any available operator matching this task request.")
                        if not self.approve_task():
                            raise ValueError("Task approval failed.")
                    except (RequestError, RunEndedError):
                        raise
                    except Exception as error:
                        raise RequestError(str(error) + OPEN_REQUEST.format(id=run.request_id), run.request_id,
                                           None if self.order_id < 0 else self.order_id) from error
                    self.logger.info(f"Session order {self.order_id} is processing")
                    session = EthernityCloudSession(
                        self, self.order_id, keys=self.request_keys, request=self._request_fields(),
                        securelock_hash=self.enclave_image_ipfs_hash, trustedzone=self.trustedZoneImage,
                        build=Build(self.trustedzone_image_hash, self.enclave_public_key, self.trustedzone_key_set),
                        securelock=self.securelock_enclave)
                    self.logger.warning(CLOSE_BILLS.format(order=self.order_id, hours=session.duration_hours))
                    self._hold_session(run, session)
                except BaseException as error:
                    # The flag stays set for the handles the runner holds,
                    # and as close() left it when close() ended this call.
                    self._raised_past_start(run, error)
                    if self._run is run:
                        self.running = bool(self._sessions)
                    raise
            return session

    def attach_session(self, order_id: int, approve: bool = True) -> "EthernityCloudSession":
        """The handle of a session order of this wallet, made in this process
        or another, from the chain alone. Read at one block, the head read
        first, each read of the id ended by the PoX's revert
        (chain_reads.ReadReverted, the PoX's reason, for an id it does not
        hold): the order (ValueError for an order of another wallet); its
        request's strings in its createdBlock and getDORequestImages of it
        (ValueError for a request that names no session). Field 1 of the
        image string is the securelock image's hash, field 2 the
        trustedzone's name, field 4 the challenge's CID; the keys are the key
        ring's under that CID, else RequestError (KEYS_NOT_HELD, naming the
        call that serves the order). With `approve` the order named, OPEN at
        that block, is approved and no other order (_approve_attached): where
        it ends unapproved, RequestError (ENDED_UNAPPROVED, what stands of its
        request) and no handle; where its end lies too near to run, it is
        rejected and its request cancelled (NoNodeError, TOO_NEAR_CANCELLED),
        RequestError (TOO_NEAR_BOOKED) where a node's order booked the request
        before the cancel, and its status decides where the rejection did not
        stand. With `approve`
        False an OPEN order is neither approved nor rejected and its request
        is not cancelled: NOT_APPROVED is told, and the handle is made as for
        an order of any other status; it sends nothing while the order waits
        for its approval (session.WAITS_FOR_APPROVAL), and serves as any
        other handle once the order is approved. Once the handle is made,
        session.CLOSE_BILLS, how the order is billed, is told where the last
        read of the order's status the call made holds it PROCESSING (an
        order read so, or one approved): not of an order that has ended, and
        not of an OPEN order it did not approve.
        The handle holds no certificate and no key set: its start is verified
        under the builds of the trustedzone's name (_trustedzone_builds), and
        the key set of the build it verifies under is read before its first
        input. It reads through the runner's storage, and without an IPFS API
        of the caller's own it sends no input (session.NO_INPUT_STORAGE).

        The whole call holds the runner's lock, as run_session() does, and a
        call made while another holds it waits. An order id names an order
        of one network and one wallet, those the runner has when the call is
        made: a call that waited for a set_network() or a set_private_key()
        of another thread raises RuntimeError naming both the network and
        the wallet asked for and those the runner has, and reads nothing; a
        call that waited for a close() raises CLOSED_WHILE_WAITING and reads
        nothing; a call that waited for anything else attaches once that is
        done. RuntimeError("A task is already running.") while a run() of the
        runner is in progress, RuntimeError (NOT_CONNECTED) on a runner
        without a protocol contract, RuntimeError from _await_closed_run while
        the thread of a run close() ended is still at work,
        errors.RunEndedError when close() ends the call, as run_session()
        raises it. A read that fails is made again (_polled). The handle
        returned stays among the runner's handles, and the runner in
        progress, until its close(wait=True) has returned the session's
        summary or the runner's close(); a call that fails leaves the runner
        in progress only for the handles it already holds.
        """
        from .session import EthernityCloudSession
        closes = self._closes
        asked_on = self._network_and_wallet()
        with self._run_lock:
            self._refuse_closed_since(closes, "attach_session()")
            self._await_closed_run("attach_session()")
            if self._run is not None:
                raise RuntimeError("A task is already running.")
            held = self._network_and_wallet()
            if held != asked_on:
                raise RuntimeError(
                    f"attach_session() waited for a change of this runner, which is on {held[0]} {held[1]} with "
                    f"the wallet {held[2]}; order {order_id} was asked for on {asked_on[0]} {asked_on[1]} with "
                    f"the wallet {asked_on[2]}, and an order id names an order of one network and one wallet. "
                    "Call attach_session() again for the order meant.")
            if self.contract is None:
                raise RuntimeError(NOT_CONNECTED.format(call="attach_session()"))
            with self._submission() as run:
                # The order is PROCESSING on chain once approved, so the
                # runner is running from this process's point of view; the
                # waits of the approval and of the handle's reads need the
                # flag set.
                self.running = True
                try:
                    session = self._attached_session(int(order_id), bool(approve))
                    self._hold_session(run, session)
                except BaseException:
                    # The flag stays set for the handles the runner holds,
                    # and as close() left it when close() ended this call.
                    if self._run is run:
                        self.running = bool(self._sessions)
                    raise
            return session

    def _attached_session(self, order_id: int, approve: bool) -> "EthernityCloudSession":
        """attach_session's work in the run it holds."""
        from .session import CLOSE_BILLS, EthernityCloudSession
        pox, reads = self.contract.pox_contract, self._chain()
        wallet = self.signer.address

        def first() -> tuple:
            """(the head, the order), the head read first."""
            head = reads.head()
            return head, reads.call_at(head.number, pox.functions._getOrder(order_id))

        head, order = self._polled(first, reads)
        request_id = int(order[2])
        if str(order[0]).lower() != wallet.lower():
            raise ValueError(f"Order {order_id} is not of this wallet ({wallet}).")
        strings, images = self._polled(lambda: (
            request_strings_of(reads, pox, request_id, head.number),
            reads.call_at(head.number, pox.functions.getDORequestImages(request_id))), reads)
        if not images[3]:
            raise ValueError(f"Order {order_id} is not a session's: its request {request_id} names no session.")
        fields = str(strings[0]).split(":")
        challenge = challenge_of(strings[0])
        keys = self._found_keys(challenge)
        if keys is None:
            raise self._keys_not_held(reads, head.number, request_id, order_id)
        self.verify_protocol()
        self.do_request, self.order_id, self.request_keys, self.challenge_ipfs_hash = (request_id, order_id, keys,
                                                                                       challenge)
        status = int(self._polled(lambda: reads.call_at(head.number, pox.functions.getOrderStatus(order_id)), reads))
        if status == request_terms.ORDER_OPEN and not approve:
            self.logger.warning(NOT_APPROVED.format(order=order_id))
        elif status == request_terms.ORDER_OPEN:
            status = self._approve_attached(reads, order_id, request_id)
        session = EthernityCloudSession(self, order_id, keys=keys, request={"challenge_cid": challenge},
                                        securelock_hash=fields[1] if len(fields) > 1 else None,
                                        trustedzone=fields[2] if len(fields) > 2 else None)
        if status == request_terms.ORDER_PROCESSING:
            self.logger.warning(CLOSE_BILLS.format(order=order_id, hours=session.duration_hours))
        return session

    def _approve_attached(self, reads: ChainReads, order_id: int, request_id: int) -> int:
        """attach_session()'s approval of OPEN order `order_id` of request
        `request_id`, and of no other order: the order's status and
        orderApprovedAt read at one block every CHAIN_POLL_SECONDS while the
        run lives. Done once the order is PROCESSING, or OPEN no more and
        approved, answering the status of that read; an order OPEN no more
        and never approved ends the call
        (_ended_unapproved). An OPEN order whose end lies too near to run
        (_too_late) is rejected and its request cancelled
        (_rejected_too_near), and where the rejection does not stand its
        status decides at the next read; any other OPEN order is approved
        (_approveOrder, its effect orderApprovedAt not 0), an approval the fee
        ceiling refuses (FeeCeilingError) told and tried again
        CHAIN_POLL_SECONDS later. RuntimeError where the run stopped."""
        pox = self.contract.pox_contract
        while self.is_running():
            head = self._polled(reads.head)
            status, approved_at = self._polled(lambda: (
                int(reads.call_at(head.number, pox.functions.getOrderStatus(order_id))),
                int(reads.call_at(head.number, pox.functions.orderApprovedAt(order_id)))), reads)
            if status == request_terms.ORDER_PROCESSING or (status != request_terms.ORDER_OPEN and approved_at):
                self.logger.info(f"Order {order_id} is approved.")
                return status
            if status != request_terms.ORDER_OPEN:
                raise self._ended_unapproved(reads, head.number, order_id, request_id)
            if self._too_late(reads, order_id):
                ended = self._rejected_too_near(reads, order_id, request_id, "attach_session")
                if ended is not None:
                    raise ended
                continue
            try:
                self._sends().send(Send(
                    f"The approval of order {order_id}", lambda: pox.functions._approveOrder(order_id),
                    lambda block: int(reads.call_at(block, pox.functions.orderApprovedAt(order_id))) != 0))
            except (SendRefused, SendReverted) as refused:
                self.logger.info(f"The approval of order {order_id} was refused ({refused.reason}); its status "
                                 "decides.")
            except FeeCeilingError as refused:
                self.logger.warning(f"The approval of order {order_id} was not sent: {refused} It is tried again in "
                                    f"{CHAIN_POLL_SECONDS} s while the order's end lies far enough ahead.")
                self._clock.sleep(CHAIN_POLL_SECONDS)
        raise RuntimeError(f"Order {order_id} was not approved: the runner stopped meanwhile.")

    def _ended_unapproved(self, reads: ChainReads, block: int, order_id: int, request_id: int) -> RequestError:
        """attach_session()'s RequestError where OPEN order `order_id` of
        request `request_id` ended unapproved: ENDED_UNAPPROVED and what
        stands of the request at `block` (ENDED_STANDS by its status:
        AVAILABLE, BOOKED with the order orderOfDORequest names, or
        CANCELED)."""
        pox = self.contract.pox_contract

        def stands() -> str:
            status = int(reads.call_at(block, pox.functions.getDORequestStamp(request_id))[9])
            placed = int(reads.call_at(block, pox.functions.orderOfDORequest(request_id))[1])
            return ENDED_STANDS[status].format(id=request_id, placed=placed)

        return RequestError(ENDED_UNAPPROVED.format(order=order_id, block=block, id=request_id)
                            + self._polled(stands, reads), request_id, order_id)

    def _trustedzone_builds(self, contract: protocolContract, name: str, block: int,
                            seen: set) -> Iterator[Tuple[str, str]]:
        """The builds of the trustedzone `name`, read at `block` through the
        image registry the PoX names (imageRegistryAddress(), as
        verify_protocol keeps it, read where it was not) on `contract`'s
        provider, each (hash, certificate) once, those of `seen` passed over
        (and added to it): the newest certified build first
        (getLatestTrustedZoneImageCertPublicKey: its hash and its
        certificate; none where that read reverts), then the name's list from
        index 0 (trustedZoneVersionsHash and getTrustedZoneImageCertPublicKey)
        until the list's getter reverts past its end. A read that fails
        otherwise is made again (_polled)."""
        named = self.release_contracts or self.verify_protocol()
        w3 = contract.get_provider()
        registry = w3.eth.contract(address=Web3.to_checksum_address(named["image_registry"]), abi=REGISTRY_ABI)
        reads = ChainReads(w3, self._clock, self._ended_run)

        def reverted(read):
            """read(), or None where the call reverts."""
            try:
                return read()
            except ContractLogicError:
                return None

        newest = self._polled(lambda: reverted(lambda: reads.call_at(
            block, registry.functions.getLatestTrustedZoneImageCertPublicKey(name, TRUSTEDZONE_VERSION))))
        if newest is not None and newest[0] not in seen:
            seen.add(newest[0])
            yield newest[0], newest[1]
        index = 0
        while True:
            held = self._polled(lambda: reverted(lambda: reads.call_at(
                block, registry.functions.trustedZoneVersionsHash(name, TRUSTEDZONE_VERSION, index))))
            if held is None:
                return
            index += 1
            if held in seen:
                continue
            seen.add(held)
            yield held, self._polled(lambda: reads.call_at(
                block, registry.functions.getTrustedZoneImageCertPublicKey(held)))

    def list_sessions(self, hours: Optional[int] = None) -> List[Dict[str, Any]]:
        """The entries of list_requests(hours) that are session requests
        whose order is PROCESSING: the sessions attach_session(order_id)
        takes up."""
        return [entry for entry in self.list_requests(hours)
                if entry["session"] and entry["order_status"] == request_terms.ORDER_PROCESSING]

    def get_state(self) -> Dict[str, Any]:
        """Retrieve the current task status."""
        remaining_events = list(self.event_queue.queue)
        return {
            "status": self.status.name,
            "progress": self.progress.name,
            "last_error": self.last_error,
            "result": self.result,
            "processed_events": self.processed_events,
            "remaining_events": [e.name for e in remaining_events],
        }
    def is_running(self) -> bool:
        """Check if a task is currently running: the running flag, set while
        a run's thread works and from a session's submission or attachment
        until close(). In the thread of a run close() has ended it is False
        whatever the flag says, so the waits of that run stop."""
        if self._ended_run():
            return False
        return self.running
    def get_result(self) -> Optional[Any]:
        """Retrieve the result of the task."""
        return self.result

    def _get_state_cache(self) -> Optional["StateCache"]:
        """The active state cache, creating the default (in-memory) one on first
        use. The cache is ON BY DEFAULT; returns None only after
        disable_state_cache()."""
        if self._state_cache_disabled:
            return None
        if self.state_cache is None:
            self.state_cache = StateCache()   # in-memory; no disk writes
        return self.state_cache

    def enable_state_cache(self, backend=None, file=None) -> "StateCache":
        """Configure the ESR state cache (it is already ON BY DEFAULT).

        Use this only to choose a backend or add persistence: `backend` is any
        dict-like store; `file` persists the cache as JSON across restarts.
        Every task result carrying an ESR attachment refreshes the cache, and
        esr_read() serves unchanged state from it after a free on-chain check
        -- zero orders, zero gas."""
        self._state_cache_disabled = False
        self.state_cache = StateCache(backend=backend, file=file)
        return self.state_cache

    def disable_state_cache(self) -> None:
        """Turn the ESR state cache OFF -- esr_read then always runs a task."""
        self._state_cache_disabled = True
        self.state_cache = None

    def _cache_chain(self) -> str:
        """The chain the ESR state cache keeps the runner's states under: its
        network's chain id (the entry's CHAIN_ID) as decimal text, LOCAL_CHAIN
        in LOCAL mode. The cache's key names the state registry too, which is
        a PoX's own, so an entry cached for one chain or one registry is read
        for no other."""
        return LOCAL_CHAIN if self.local_mode else str(int(self.network_config.CHAIN_ID))

    def esr_read(
        self,
        key: str,
        enclave_wallet: Optional[str] = None,
        read_code: Optional[str] = None,
        force: bool = False,
        securelock_enclave: Optional[str] = None,
        securelock_version: Optional[str] = None,
        node_address: str = "",
        resources: Optional[Dict[str, int]] = None,
    ) -> Dict[str, Any]:
        """Cache-gated ESR read.

        Serves the state from the cache while a FREE on-chain check
        (`getState` eth_call) confirms it is current; otherwise submits one
        state-fetch task, whose payload is `ecld.fetch(<the key's literal>)`
        (state_registry.key_literal, the literal JSON.stringify writes, which
        both SDKs' securelocks take), or `read_code` if given, as it stands;
        its result's states are held to the chain as every result's
        (_hold_states), the saved one entering the cache. A key that is no
        string, or the empty string, is refused with TypeError before
        anything is read, in LOCAL mode too; the key is read with its pairs
        of surrogates joined (state_registry.joined_key), once, so the hash,
        the literal, the cache's key and the entry looked for in the task's
        result are of one text. The network is read once, as the call
        begins: the cache is read under its chain id (_cache_chain) and the
        address of the state registry its PoX names (_state_registry;
        state_registry.NoStateRegistry where it names none), the free check
        is made at the head on that registry, tried as the reads before a
        request are (_read_before_request; a check that fails is told at
        DEBUG and the task runs), and a state-fetch task is run only while
        the runner is still on that network (RuntimeError otherwise, before
        any task). A state cached on another chain or of another registry is
        not served. A cached entry is served where its cid and the
        registry's are both known and the same; where either is missing,
        where the two versions are the same. LOCAL mode reads no registry:
        every read runs the task.

        Wallet resolution: explicit `enclave_wallet`, else the wallet learned
        from previous result envelopes for this enclave (self-healing across
        enclave identity rotation).

        Returns {state, version, cid, wallet, from_cache, checked_on_chain,
        standing}: `standing` the result entry's (result_states) on a task,
        SAVED for a cached entry whose cid or version is the registry's, None
        in LOCAL mode.
        """
        _refuse_key("esr_read", key)
        key = joined_key(key)
        literal = key_literal(key)
        with self._change_lock:
            network_name, network_type, chain = self.network_name, self.network_type, self._cache_chain()
        enclave_name = securelock_enclave or self.securelock_enclave
        wallet = enclave_wallet or self._esr_wallet_memo.get(enclave_name or "")
        registry = None if self.local_mode else self._state_registry("esr_read()")

        checked_on_chain = False
        cache = self._get_state_cache()
        if (not force) and cache is not None and wallet and registry is not None:
            entry = cache.get(chain, registry.address, wallet, key)
            if entry is not None:
                try:
                    onchain = self._read_before_request(lambda: registry.at_head(wallet, key))
                    checked_on_chain = True
                    standing = self._cached_standing(entry, onchain)
                    if standing is not False:
                        return {
                            "state": entry.get("state"),
                            "version": entry.get("version"),
                            "cid": entry.get("cid"),
                            "wallet": wallet,
                            "from_cache": True,
                            "checked_on_chain": True,
                            "standing": standing,
                        }
                except RunEndedError:
                    raise
                except Exception as e:
                    # Fail safe: never serve a maybe-stale cache on an errored
                    # check -- fall through and run the read task.
                    self.logger.debug(f"esr_read free check failed ({provider_message(e)}); running task")
                    checked_on_chain = False

        # Miss / stale / forced: run one state-fetch task and cache its result.
        code = read_code or f"ecld.fetch({literal})"
        if enclave_name is None or securelock_version is None and self.securelock_version is None:
            if enclave_name is None:
                raise ValueError(
                    "esr_read needs securelock_enclave (no previous run to inherit from)")
        version = securelock_version or self.securelock_version
        if (self.network_name, self.network_type) != (network_name, network_type):
            raise RuntimeError(
                f"esr_read({literal}) was called on {network_name} {network_type}, and the runner was moved to "
                f"{self.network_name} {self.network_type} before its state-fetch task: no task was run. Call "
                "esr_read again on the network meant.")
        self.run(
            resources or getattr(self, "resources", None),
            enclave_name,
            version,
            code,
            node_address=node_address or (self.node_address or ""),
            trustedzone_enclave=self.trustedZoneImage,
        )
        # run() hands the task to task_thread and returns at once; the result
        # exists only when that thread has finished.
        if self.task_thread is not None:
            self.task_thread.join()
        result = self.get_result()
        if not result or not result.get("success"):
            reason = self.last_error or (result or {}).get("result_task_code")
            raise RuntimeError(f"esr_read task failed for key {literal}: {reason}")
        esr_att = result.get("result_esr") or {}
        wallet = esr_att.get("wallet") or wallet
        entries = esr_att.get("entries") if isinstance(esr_att.get("entries"), list) else []
        found = next(((entry, item) for entry, item in zip(entries, result.get("result_states") or [])
                      if isinstance(entry, dict) and entry.get("key") == key), None)
        if found is None:
            raise RuntimeError(
                f"esr_read: result carried no state for key {literal} "
                f"(is the enclave built with ESR and the new result API?)")
        entry, item = found
        return {
            "state": entry.get("state"),
            "version": entry.get("version"),
            "cid": entry.get("cid"),
            "wallet": wallet,
            "from_cache": False,
            "checked_on_chain": item["standing"] is not None,
            "standing": item["standing"],
        }

    @staticmethod
    def _cached_standing(entry: Dict[str, Any], onchain: State) -> Any:
        """Whether esr_read serves the cached `entry` against the registry's
        state `onchain`: SAVED where both cids are known and the same, or
        where one is missing and the two versions are the same; else
        False."""
        cached = entry.get("cid")
        if cached and onchain.cid:
            served = cached == onchain.cid
        else:
            served = int(entry.get("version", -1)) == onchain.version
        return SAVED if served else False
    def _state_registry(self, call: str) -> StateRegistry:
        """The state registry of the runner's PoX, its stateRegistryAddress()
        as verify_protocol keeps it (read where it was not), on the runner's
        own provider. RuntimeError (NOT_CONNECTED, naming `call`) on a runner
        without a protocol contract; state_registry.NoStateRegistry where the
        PoX names none."""
        contract = self._sender()
        if contract is None:
            raise RuntimeError(NOT_CONNECTED.format(call=call))
        named = self.release_contracts or self.verify_protocol()
        return StateRegistry(ChainReads(contract.get_provider(), self._clock, self._ended_run),
                             registry_address(named, contract.get_protocol_address()))

    def _esr_wallet(self, enclave_wallet: Optional[str], call: str) -> str:
        """The ESR wallet of a state call: `enclave_wallet`, else the one
        learned from the results of the last run's securelock; ValueError
        naming `call` where neither names one."""
        wallet = enclave_wallet or self._esr_wallet_memo.get(self.securelock_enclave or "")
        if not wallet:
            raise ValueError(f"{call} needs enclave_wallet (no previous run to learn it from)")
        return wallet

    @staticmethod
    def _esr_answer(wallet: str, state: State) -> Dict[str, Any]:
        """{wallet, version, cid, committed_block} of the registry's state
        `state` of `wallet`."""
        return {"wallet": wallet, "version": state.version, "cid": state.cid,
                "committed_block": state.committed_block}

    def _esr_onchain(self, key: str, enclave_wallet: Optional[str], call: str) -> Dict[str, Any]:
        """{wallet, version, cid, committed_block} of `key` (its pairs of
        surrogates joined) at the head: the state registry's getState of the
        wallet (_esr_wallet), read first, at one block, asked again while the
        RPC does not serve it (rpc.read_again)."""
        wallet = self._esr_wallet(enclave_wallet, call)
        registry = self._state_registry(call)
        key = joined_key(key)
        return self._esr_answer(wallet, read_again(lambda: registry.at_head(wallet, key), self._ended_run))

    def esr_version(self, key: str, enclave_wallet: Optional[str] = None) -> Dict[str, Any]:
        """The state of `key` in the state registry of the runner's PoX:
        {wallet, version, cid, committed_block}, read at the head and nothing
        sent. Version 0, no cid and block 0 for a key never committed; cid
        the CID of the registry's pointer (ipfs.pointer_cid). A key that is
        no string, or the empty string, is refused with TypeError before
        anything is read. The wallet is `enclave_wallet`, else the one
        learned from the results of the last run's securelock. A read the
        RPC does not serve is asked again (rpc.read_again);
        state_registry.NoStateRegistry, not asked again, on a PoX that names
        no state registry."""
        _refuse_key("esr_version", key)
        return self._esr_onchain(key, enclave_wallet, "esr_version()")

    def esr_nonce(self, key: str, enclave_wallet: Optional[str] = None) -> Dict[str, Any]:
        """{wallet, nonce} of `key`: the nonce is the version getState gives
        at the head, read as esr_version reads it (session-commits.json
        idempotency.rule), a key that is no string or the empty string
        refused as it refuses one. The idempotency number of the next save of
        the key is that and 1: a save under any other number ends the step or
        the task under task code 36, whose text names the next number."""
        _refuse_key("esr_nonce", key)
        state = self._esr_onchain(key, enclave_wallet, "esr_nonce()")
        return {"wallet": state["wallet"], "nonce": state["version"]}

    def esr_wait_for_version(
        self,
        key: str,
        since_version: int,
        enclave_wallet: Optional[str] = None,
        timeout: float = 120.0,
        interval: float = 2.0,
    ) -> Dict[str, Any]:
        """Waits until the version of `key` in the state registry is above
        `since_version`, and answers its state as esr_version does. Refused
        before anything is read: a key that is no string, or the empty
        string (TypeError), then a call with no wallet (_esr_wallet,
        ValueError). Each round asks the runner for the registry
        (_state_registry: RuntimeError NOT_CONNECTED on a runner that holds
        no contract, close() having closed it during the wait among them,
        state_registry.NoStateRegistry, a refusal of the PoX's check, each of
        which ends the wait at that round) and reads the state at the head
        once (StateRegistry.at_head), with no tries of its own inside the
        round. A read that fails, whatever the failure but the end of a run
        (errors.RunEndedError), is told at DEBUG and made again at the next
        round, `interval` seconds later; the pauses and the `timeout` are of
        the runner's steady clock. TimeoutError where the version is not above
        `since_version` within `timeout` seconds.

            v = runner.esr_version("dashboard", enclave_wallet=W)["version"]
            runner.run(...)                       # a task that saves the key
            runner.esr_wait_for_version("dashboard", v, enclave_wallet=W)
        """
        _refuse_key("esr_wait_for_version", key)
        key = joined_key(key)
        literal = key_literal(key)
        wallet = self._esr_wallet(enclave_wallet, "esr_wait_for_version()")
        deadline = self._clock.monotonic() + float(timeout)
        while True:
            registry = self._state_registry("esr_wait_for_version()")
            try:
                state = registry.at_head(wallet, key)
            except RunEndedError:
                raise
            except Exception as error:
                self.logger.debug(f"The state of {literal} was not read ({provider_message(error)})")
                state = None
            if state is not None and state.version > int(since_version):
                return self._esr_answer(wallet, state)
            if self._clock.monotonic() >= deadline:
                raise TimeoutError(
                    f"The state of {literal} did not pass version {since_version} within {timeout} s")
            self._clock.sleep(interval)

    def _release_session(self, session: Any) -> None:
        """Takes `session` out of the runner's handles once its close(wait=True)
        has returned the session's summary: it reads nothing more through the
        runner. The runner stays in progress for the handles it still holds
        and a run in progress."""
        with self._handles_lock:
            if any(held is session for held in self._sessions):
                self._sessions = [held for held in self._sessions if held is not session]
                self.running = bool(self._sessions) or self._run is not None
    def close(self) -> None:
        """Close resources and stop the runner. The run in progress (a run()
        whose thread is at work, a run_session() or attach_session() call
        under way) ends: its thread sends no transaction after this
        (_sender). A connect(), set_network() or set_private_key() building
        and assigning in another thread is waited for, and its outcome ended
        with the rest; one that waits for the runner meanwhile does nothing
        and raises CLOSED_WHILE_WAITING. Every protocol contract the runner
        built is retired (protocolContract.retire), so nothing is sent
        through it by anything that still holds one: the contract the runner
        holds, the one the run in progress began with, the one each session
        handle was made with, and any other the runner built (_contracts). A
        transaction being handed to the node is handed over before close()
        goes on, and none is sent through these contracts after it. The
        contracts, the signer and the key are dropped with the change lock
        held. Every session handle of the runner is detached: it sends and
        reads nothing more and raises session.SessionError
        (EthernityCloudSession._detach). The thread of a run is waited for
        two block times; one still at work then is waited for again, for up
        to RUN_END_WAIT_SECONDS, by the next connect(), run(), run_session(),
        attach_session(), set_network() or set_private_key(), which raises
        RuntimeError while the thread has not ended (_await_closed_run). The
        status close() leaves is ERROR where the thread was still at work
        after its two block times, else SUCCESS; last_error is left as it
        is."""
        self.running = False
        with self._change_lock:
            with self._handles_lock:
                run, self._run = self._run, None
                sessions, self._sessions = self._sessions, []
                if run is not None:
                    self._closed_run = run
                built = list(self._contracts)
            ended = [self.contract] + ([run.contract] if run is not None else []) + [
                session._contract for session in sessions] + built
            for contract in ended:
                if contract is not None:
                    contract.retire("The runner was closed with close()")
            providers = [self.contract, self.image_registry_contract]
            self.contract = None
            self.token_contract = None
            self.protocol_contract = None
            self.image_registry_contract = None
            self.signer = None
            self.private_key = ""
            # Counted as the change lock is let go: a call that began before
            # this point finds another count than at its start.
            self._closes += 1
        detached = (
            f"The runner was closed with close(): this handle of a session on {self.network_name} "
            f"{self.network_type} sends and reads nothing more. The session's order stays as it is on chain; "
            "attach_session(order_id) on a connected runner of that network and wallet gives a new handle.")
        for session in sessions:
            session._detach(detached)
        for obj in providers:
            if obj:
                try:
                    provider = obj.get_provider()
                    if hasattr(provider, 'http') and provider.http:
                        provider.http.close()
                    if hasattr(provider, 'ws') and provider.ws:
                        provider.ws.close()
                except Exception:
                    pass
        stuck = False
        if self.task_thread and self.task_thread.is_alive():
            self.logger.info("Stopping task thread...")
            self.task_thread.join(timeout=self.block_time * 2)
            if self.task_thread.is_alive():
                self.logger.error("Task thread did not terminate; potential stuck loop.")
                self.status = ECStatus.ERROR
                stuck = True
        with self.event_queue.mutex:
            self.event_queue.queue.clear()
        self.event_queue = Queue()
        self.reset()
        self.processed_events = []
        self.result = None
        self.task_thread = None
        self.ipfs_client = None
        if not stuck:
            self.status = ECStatus.SUCCESS
        self.logger.info("Runner resources closed successfully")