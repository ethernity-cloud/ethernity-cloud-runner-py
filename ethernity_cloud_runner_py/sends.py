"""One transaction for one purpose.

A send is a Send: `what`, the text of its purpose; `build()`, the contract
function it calls; `effect(block)`, whether the purpose stands on chain at
that block: a value other than None and False where it does (the add's is
its request's id), False where it does not, and chain_reads.NotHeld, or any
other error of a read, where the reads decide nothing. Sender.send takes it
to its end:

1. The gas is estimated at the head B, read before it. An estimate that
   reverts (chain_reads.reverts) is refused only where the call reverts at B
   too (SendRefused with the revert's reason). A node's error answer to the
   estimate (chain_reads.node_error_message) is told (ESTIMATE_ANSWERED) and
   raised: nothing is sent. An estimate or a replay that no node answered,
   that a replica answered for a block it does not hold or that carries no
   node's answer, and a replay that does not revert, say nothing: the
   estimate is made again at the next poll.
2. The nonce is chosen under a lock of the process for each chain and
   account: the larger of the wallet's pending count and one past the
   highest nonce of a send open there, so the runners of one program on one
   wallet take two nonces. The transaction is signed, and its hash and
   bytes kept, before they are handed over. The head B, the latest block
   whose base fee the fee is computed at (on a network whose table entry
   says EIP1559) and the pending count are read again at the next poll
   while their read fails, whatever the failure, and nothing is told of it.
3. A hand-over is not taken where no node received it (each of the
   HANDOVER_ATTEMPTS tries of the first, HANDOVER_RETRY_SECONDS apart,
   refused untaken: refused_untaken), where the fee ceiling refuses the fee
   (FeeCeilingError), or where a node's answer to the first hand-over names
   its own refusal (SendRefused, told as HANDOVER_REFUSED). Answers that the
   nonce is used or the transaction known (NOT_REFUSED) are no refusal: the node may
   have mined these very bytes. A nonce held in the pool by another program
   of the wallet (NONCE_HELD) is passed over: the call is signed at the next
   nonce, NEXT_NONCE_ATTEMPTS times at most. Each answer is matched as a
   whole phrase of the node's message (_names).
4. Settling, every POLL_SECONDS: the receipt of any of the send's hashes
   decides first, status 1 landed, status 0 reverted (SendReverted, the
   reason read by replaying the call at its block). Without one, at the
   block the send is judged at (the head, or for a send of a depth, that
   many blocks below it or the finalized block): the wallet's count there at
   or below the nonce is pending, and the kept bytes are handed over again
   every REHAND_SECONDS; above the nonce, the effect decides: landed (a
   wallet that sped the transaction up gave it another hash), or lost, and
   only then the purpose is sent again, as a new transaction. A read that
   fails, or that a replica answers for a block it does not hold, decides
   nothing.
5. The wait has no end of its own: after RECEIPT_NOTICE_SECONDS without a
   receipt NO_RECEIPT is told, and while the newest block's number has not
   moved for STILL_SECONDS of the steady clock CHAIN_STILL, each once a
   minute. Where the
   network's fees follow EIP-1559 and the newest base fee is above the open
   send's maxFeePerGas, the call is signed again at the same nonce at the
   fee of that base fee, at least 12.5 % above the last, within the ceiling;
   a receipt of any of its hashes lands the send. The wait ends where the run
   ends (`ended()`): errors.RunEndedError naming the hash.
6. A send of a fee cap (Send.fee_cap) is signed at a gas price at most the
   cap and is never signed again above it; a send that is not sent again
   (Send.again False) ends lost with SendRefused.
"""
import threading
import unicodedata
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Set, Tuple

import requests
from urllib3.exceptions import ConnectTimeoutError, MaxRetryError
from web3.exceptions import BadResponseFormat, ContractLogicError, Web3RPCError

from .chain_reads import ChainReads, Clock, node_answer, node_error_message, not_held, reverts
from .errors import FeeCeilingError, RunEndedError, provider_message, raw_rpc_error_message

POLL_SECONDS = 5
REHAND_SECONDS = 30
RECEIPT_NOTICE_SECONDS = 60
STILL_SECONDS = 180
NOTICE_EVERY_SECONDS = 60
NEXT_NONCE_ATTEMPTS = 20
# How many times a first hand-over no node took is tried, the same bytes,
# and the seconds between two tries.
HANDOVER_ATTEMPTS = 5
HANDOVER_RETRY_SECONDS = 1
# The HTTP statuses with which an RPC answers a request it did not take: 429
# Too Many Requests (refused_untaken). A 503 Service Unavailable is not one
# of them: a gateway answers it also for a request it passed on.
UNTAKEN_STATUSES = (429,)
# What a node answers, in lower case, to bytes it may have mined: no refusal
# (geth's and bor's "already known", formerly "known transaction",
# Nethermind's "AlreadyKnown" and "OldNonce", OpenEthereum's and Parity's).
NOT_REFUSED = ("nonce too low", "nonce is too low", "oldnonce", "already known", "alreadyknown",
               "already imported", "known transaction")
# What a node answers, in lower case, to a nonce another transaction holds in its pool.
NONCE_HELD = ("replacement transaction underpriced", "same nonce in the queue")
# The least step of a fee signed again at the same nonce: 12.5 %, as 9 / 8.
FEE_STEP = (9, 8)
# The gas of a send: the estimate and a quarter on top, for the state moving before its block.
GAS_MARGIN = (5, 4)
# What a hand-over or a read raises when the RPC does not answer it, or
# answers what is no JSON-RPC answer: a requests error (no connection, a
# connection reset, a timeout, an HTTP error status), a body that is not JSON
# (json.JSONDecodeError, a ValueError), a JSON body with neither a result nor
# an error (BadResponseFormat).
UNANSWERED = (requests.exceptions.RequestException, ValueError, BadResponseFormat)

# What is told while the chain makes no block, and of a send with no receipt.
CHAIN_STILL = ("The chain has made no block for {s} s (the newest is {n}). Nothing is sent again; the run goes on "
               "with the next block.")
NO_RECEIPT = "{what}: transaction {hash} has no receipt after {s} s; it is waited for and not sent a second time."
# What is told of a node's error answer to a send's estimate and to its first hand-over.
ESTIMATE_ANSWERED = "{what}: the node answered its gas estimate with an error ({message}); nothing was sent."
HANDOVER_REFUSED = "{what}: the node refused the transaction ({message}); nothing was sent."


class Send(NamedTuple):
    """A purpose: its text, the call that serves it, whether it stands at a
    block, and the depth the wallet's count and the effect are judged at
    where no receipt decides (0: the head). `fee_cap`, where given, is the
    highest gas price the purpose takes (an order's gasPriceCapWei): on a
    network whose fees follow EIP-1559 its maxFeePerGas is at most the cap,
    and it is waited for while the newest base fee is above the cap; a
    gasPrice above it is SendRefused. `again` False: a purpose judged lost
    is SendRefused and not sent again."""
    what: str
    build: Callable[[], Any]
    effect: Callable[[int], Any]
    depth: Any = 0
    fee_cap: Optional[int] = None
    again: bool = True


class Landed(NamedTuple):
    """A send whose purpose stands: its receipt where one decided, else
    None; the effect where it decided, else None; the hash last handed
    over."""
    receipt: Optional[dict]
    effect: Any
    transaction_hash: str


class SendRefused(RuntimeError):
    """A send no node took: nothing of it is on chain."""

    def __init__(self, what: str, reason: str) -> None:
        super().__init__(f"{what}: the transaction was not taken ({reason}). Nothing was sent.")
        self.what = what
        self.reason = reason


class SendReverted(RuntimeError):
    """A send mined reverted."""

    def __init__(self, what: str, reason: str, transaction_hash: str) -> None:
        super().__init__(f"{what}: transaction {transaction_hash} was mined and reverted ({reason}).")
        self.what = what
        self.reason = reason
        self.transaction_hash = transaction_hash


# The nonces of the sends open in this process, by (chain id, account), and
# the lock under which a nonce is chosen.
_OPEN: Dict[Tuple[int, str], Set[int]] = {}
_NONCE_LOCK = threading.Lock()


def refused_untaken(error: BaseException) -> bool:
    """Whether the error of a hand-over shows that no node took the request:
    an HTTP status of UNTAKEN_STATUSES, or a connection that was never made
    (urllib3's ConnectTimeoutError and NewConnectionError: a connect timeout,
    a connection refused, a name that does not resolve), before which
    nothing was sent. Every other error of UNANSWERED may follow the node's
    receipt of the request: a timeout or a reset after the request was sent,
    an HTTP 503, 504 or another status, a body that is no JSON-RPC answer."""
    if isinstance(error, requests.exceptions.HTTPError):
        return error.response is not None and error.response.status_code in UNTAKEN_STATUSES
    if isinstance(error, requests.exceptions.ConnectTimeout):
        return True
    if isinstance(error, requests.exceptions.ConnectionError) and error.args:
        reason = error.args[0]
        if isinstance(reason, MaxRetryError):
            reason = reason.reason
        return isinstance(reason, ConnectTimeoutError)
    return False


def _letter_or_digit(character: str) -> bool:
    """Whether `character` is a letter or a digit of any script: Unicode's
    general categories L and N."""
    return character != "" and unicodedata.category(character)[0] in "LN"


def _stands_whole(message: str, phrase: str) -> bool:
    """Whether `phrase` stands whole in `message` at one of its places: the
    character directly before it and the character directly after it is no
    letter and no digit (_letter_or_digit), or the text begins or ends
    there. The characters are code points."""
    at = message.find(phrase)
    while at != -1:
        end = at + len(phrase)
        if not _letter_or_digit(message[at - 1:at]) and not _letter_or_digit(message[end:end + 1]):
            return True
        at = message.find(phrase, at + 1)
    return False


def _names(message: str, texts: tuple) -> bool:
    """Whether the lower-cased `message` holds one of `texts` as a whole
    phrase (_stands_whole), so "unknown transaction" does not name "known
    transaction"."""
    return any(_stands_whole(message, text) for text in texts)


def _no_answer(error: BaseException) -> bool:
    """Whether `error` says nothing of the call: no answer of the RPC
    (UNANSWERED), the answer of a replica that does not hold the block
    (chain_reads.not_held), or web3's error of an answer that carries no
    node's answer (chain_reads.node_answer)."""
    return isinstance(error, UNANSWERED) or not_held(error) or (
        isinstance(error, (Web3RPCError, ContractLogicError)) and node_answer(error) is None)


class _Open:
    """A send in flight: its nonce, its signed transactions (hash, bytes,
    maxFeePerGas or None) and its gas."""

    def __init__(self, nonce: int, gas: int) -> None:
        self.nonce = nonce
        self.gas = gas
        self.signed: List[Tuple[str, bytes, Optional[int]]] = []
        self.handed_at: Optional[float] = None
        self.rehanded_at: Optional[float] = None


class Sender:
    """The sends of a runner through `contract` (a protocolContract: its
    provider, signer, chain, fee fields and retirement), told to the caller
    through `told(text)`; `ended()` answers whether the run has ended, and
    `clock` gives the steady clock and the waits."""

    def __init__(self, contract, told: Callable[[str], None], ended: Callable[[], bool] = lambda: False,
                 clock: Optional[Clock] = None) -> None:
        self.contract = contract
        self.w3 = contract.get_provider()
        self.account = contract.signer.address
        self.told = told
        self.ended = ended
        self.clock = clock or Clock()
        self.reads = ChainReads(self.w3, self.clock, ended)
        self._key = (int(contract.chain_id), self.account.lower())

    # ---- the send ----

    def send(self, send: Send) -> Landed:
        """`send` to its end: Landed, or SendRefused, SendReverted,
        FeeCeilingError, errors.RunEndedError. A purpose judged lost is sent
        again as a new transaction, NEXT_NONCE_ATTEMPTS times at most."""
        for _ in range(NEXT_NONCE_ATTEMPTS):
            opened = self._open(send)
            try:
                landed = self._settle(send, opened)
            finally:
                self._close(opened)
            if landed is not None:
                return landed
            if not send.again:
                raise SendRefused(send.what, f"transaction {opened.signed[-1][0]} was lost: another transaction took "
                                             "its nonce, and it is not sent again")
        raise SendRefused(send.what, f"it was lost {NEXT_NONCE_ATTEMPTS} times")

    def _ensure_running(self, transaction_hash: Optional[str] = None) -> None:
        if self.ended():
            sent = f" Transaction {transaction_hash} was handed over and may be mined." if transaction_hash else ""
            raise RunEndedError("The run has ended: nothing more is sent." + sent, transaction_hash=transaction_hash)

    def _read_again(self, read: Callable[[], Any]) -> Any:
        """`read()`, made again every POLL_SECONDS while it fails, whatever
        the failure, and while the run lives (errors.RunEndedError once it
        has ended)."""
        while True:
            self._ensure_running()
            try:
                return read()
            except Exception:
                pass
            self.clock.sleep(POLL_SECONDS)

    def _estimate(self, send: Send, function) -> int:
        """The gas of `function`: its estimate and GAS_MARGIN on top, at the
        head read before it (_read_again). A node's error answer to the
        estimate (chain_reads.node_error_message) is told (ESTIMATE_ANSWERED)
        and raised as it is: nothing is sent. An estimate that reverts
        (chain_reads.reverts) is replayed at that head, and the send is
        SendRefused, with the replay's reason, only where the replay reverts
        too. An estimate or a replay that says nothing of the call
        (_no_answer), a replay that meets a node's error, and a replay that
        answers are made again at the next poll; any other error of the
        estimate is raised as it is."""
        while True:
            head = self._read_again(lambda: self.reads.head().number)
            try:
                estimate = function.estimate_gas({"from": self.account})
                return estimate * GAS_MARGIN[0] // GAS_MARGIN[1]
            except Exception as estimated:
                answered = node_error_message(estimated)
                if answered is not None:
                    self.told(ESTIMATE_ANSWERED.format(what=send.what, message=answered))
                    raise
                if reverts(estimated):
                    try:
                        function.call({"from": self.account}, block_identifier=head)
                    except Exception as replayed:
                        if reverts(replayed):
                            raise SendRefused(send.what, provider_message(replayed)) from estimated
                elif not _no_answer(estimated):
                    raise
            self.clock.sleep(POLL_SECONDS)

    def _fee_fields(self) -> dict:
        """The send's fee fields (protocolContract.fee_fields): on a network
        whose table entry says EIP1559, at the base fee of the latest block,
        read again at the next poll while its read fails (_read_again). A
        block that holds no base fee ends the send."""
        if self.contract.network_config.EIP1559 != True:
            return self.contract.fee_fields()
        latest = self._read_again(lambda: self.w3.eth.get_block("latest"))
        return self.contract.fee_fields(latest.baseFeePerGas)

    def _choose_nonce(self, least: int = 0) -> int:
        """The largest of the pending count, read again at the next poll
        while its read fails (_read_again), `least` and one past the highest
        nonce of a send open in this process on the chain and the account,
        kept open."""
        pending = self._read_again(lambda: self.w3.eth.get_transaction_count(self.account, "pending"))
        with _NONCE_LOCK:
            held = _OPEN.setdefault(self._key, set())
            nonce = max([pending, least] + [n + 1 for n in held])
            held.add(nonce)
        return nonce

    def _close(self, opened: _Open) -> None:
        with _NONCE_LOCK:
            _OPEN.get(self._key, set()).discard(opened.nonce)

    def _sign(self, function, opened: _Open, fee: dict) -> Tuple[str, bytes, Optional[int]]:
        tx = function.build_transaction({"from": self.account, "nonce": opened.nonce, "gas": opened.gas,
                                         "chainId": self.contract.chain_id, **fee})
        signed = self.w3.eth.account.sign_transaction(tx, private_key=self.contract.signer._private_key)
        entry = (self.w3.to_hex(signed.hash), bytes(signed.raw_transaction), fee.get("maxFeePerGas"))
        opened.signed.append(entry)
        return entry

    def _open(self, send: Send) -> _Open:
        """The send signed at a nonce of its own and handed over; on a
        contract retire() ended, errors.RunEndedError before anything is
        read."""
        self.contract._refuse_retired()
        function = send.build()
        gas = self._estimate(send, function)
        fee = self._capped(send, self._fee_fields())
        least = 0
        for _ in range(NEXT_NONCE_ATTEMPTS):
            self._ensure_running()
            opened = _Open(self._choose_nonce(least), gas)
            transaction_hash, raw, _ = self._sign(function, opened, fee)
            try:
                if self._hand_over(send, transaction_hash, raw, first=True):
                    opened.handed_at = opened.rehanded_at = self.clock.monotonic()
                    return opened
            except BaseException:
                self._close(opened)
                raise
            self._close(opened)
            least = opened.nonce + 1
        raise SendRefused(send.what, f"another transaction held each of {NEXT_NONCE_ATTEMPTS} nonces")

    def _capped(self, send: Send, fee: dict) -> dict:
        """The fee fields `fee` under the send's fee_cap: a gasPrice above it
        SendRefused; a maxFeePerGas lowered to it, the priority fee at most
        it, waited for every POLL_SECONDS while the newest base fee is above
        the cap, and while no base fee is read (a read of the head that
        fails, whatever the failure)."""
        cap = send.fee_cap
        if cap is None:
            return fee
        if "gasPrice" in fee:
            if fee["gasPrice"] > cap:
                raise SendRefused(send.what, f"the network's gas price of {fee['gasPrice']} wei is above the "
                                             f"order's cap of {cap} wei")
            return fee
        while True:
            self._ensure_running()
            try:
                base_fee = self.reads.head().base_fee
            except Exception:
                base_fee = None
            if base_fee is not None and base_fee <= cap:
                return dict(fee, maxFeePerGas=min(fee["maxFeePerGas"], cap),
                            maxPriorityFeePerGas=min(fee["maxPriorityFeePerGas"], cap))
            self.clock.sleep(POLL_SECONDS)

    def _hand_over(self, send: Send, transaction_hash: str, raw: bytes, first: bool) -> bool:
        """Hands `raw` to the node: True once a node may hold it, False where
        another transaction holds its nonce (NONCE_HELD). SendRefused where no
        node received it or the first hand-over is refused; a later hand-over
        decides nothing."""
        untaken = None
        for _ in range(HANDOVER_ATTEMPTS):
            with self.contract._send_lock:
                self.contract._refuse_retired(None if first else transaction_hash)
                try:
                    self.w3.eth.send_raw_transaction(raw)
                    return True
                except UNANSWERED as error:
                    if not refused_untaken(error):
                        return True
                    untaken = error
                except Web3RPCError as error:
                    message = raw_rpc_error_message(error).lower()
                    if _names(message, NOT_REFUSED):
                        return True
                    if _names(message, NONCE_HELD):
                        return False
                    if not first:
                        return True
                    self.told(HANDOVER_REFUSED.format(what=send.what, message=raw_rpc_error_message(error)))
                    raise SendRefused(send.what, raw_rpc_error_message(error)) from error
            if not first:
                return True
            self.clock.sleep(HANDOVER_RETRY_SECONDS)
        raise SendRefused(send.what, f"no node received it ({provider_message(untaken)})") from untaken

    # ---- settling ----

    def _receipt(self, opened: _Open) -> Optional[Tuple[str, dict]]:
        for transaction_hash, _, _ in reversed(opened.signed):
            try:
                receipt = self.reads.receipt(transaction_hash)
            except Exception:
                continue
            if receipt:
                return transaction_hash, receipt
        return None

    def _reason(self, send: Send, receipt: dict) -> str:
        """The reason a mined send reverted, read by replaying its call at its
        block: the replay's reason where it reverts (chain_reads.reverts)."""
        try:
            send.build().call({"from": self.account}, block_identifier=int(receipt["blockNumber"]))
        except Exception as error:
            if reverts(error):
                return provider_message(error)
            return f"its reason was not read: {provider_message(error)}"
        return "the replayed call does not revert"

    def _settle(self, send: Send, opened: _Open) -> Optional[Landed]:
        """Landed, or None where the purpose is lost."""
        newest, moved_at = None, self.clock.monotonic()
        told_still = told_waiting = None
        while True:
            self._ensure_running(opened.signed[-1][0])
            found = self._receipt(opened)
            if found is not None:
                transaction_hash, receipt = found
                if int(receipt["status"]) == 1:
                    return Landed(receipt, None, transaction_hash)
                raise SendReverted(send.what, self._reason(send, receipt), transaction_hash)
            now = self.clock.monotonic()
            try:
                head = self.reads.head()
            except Exception:
                head = None
            if head is not None and head.number != newest:
                newest, moved_at = head.number, now
            if now - opened.handed_at >= RECEIPT_NOTICE_SECONDS and (
                    told_waiting is None or now - told_waiting >= NOTICE_EVERY_SECONDS):
                self.told(NO_RECEIPT.format(what=send.what, hash=opened.signed[-1][0], s=int(now - opened.handed_at)))
                told_waiting = now
            if newest is not None and now - moved_at >= STILL_SECONDS and (
                    told_still is None or now - told_still >= NOTICE_EVERY_SECONDS):
                self.told(CHAIN_STILL.format(s=int(now - moved_at), n=newest))
                told_still = now
            if head is not None:
                lost = self._judge(send, opened, head)
                if isinstance(lost, Landed):
                    return lost
                if lost:
                    return None
            self.clock.sleep(POLL_SECONDS)

    def _judge(self, send: Send, opened: _Open, head) -> Any:
        """At the block the send is judged at: Landed where the effect stands
        with the count past the nonce, True where it does not (lost), None
        where the send is pending or nothing is decided; a pending send is
        handed over again or signed again at a higher fee."""
        try:
            block = head.number if not send.depth else self.reads.judged(send.depth)
            count = self.w3.eth.get_transaction_count(self.account, block)
        except Exception:
            return None
        if count <= opened.nonce:
            self._keep_handing(send, opened, head)
            return None
        try:
            effect = send.effect(block)
        except Exception:
            return None
        if effect is None:
            return None
        if effect is False:
            return True
        return Landed(None, effect, opened.signed[-1][0])

    def _keep_handing(self, send: Send, opened: _Open, head) -> None:
        now = self.clock.monotonic()
        last_fee = opened.signed[-1][2]
        if last_fee is not None and head.base_fee is not None and head.base_fee > last_fee:
            try:
                fee = self.contract.fee_fields(head.base_fee)
            except FeeCeilingError:
                fee = None
            if fee is not None:
                least = -(-last_fee * FEE_STEP[0] // FEE_STEP[1])
                fee["maxFeePerGas"] = max(fee["maxFeePerGas"], least)
                if fee["maxFeePerGas"] <= self.contract.fee_ceiling()[0] and (
                        send.fee_cap is None or fee["maxFeePerGas"] <= send.fee_cap):
                    transaction_hash, raw, _ = self._sign(send.build(), opened, fee)
                    self._hand_over(send, transaction_hash, raw, first=False)
                    opened.rehanded_at = now
                    return
        if now - opened.rehanded_at >= REHAND_SECONDS:
            transaction_hash, raw, _ = opened.signed[-1]
            self._hand_over(send, transaction_hash, raw, first=False)
            opened.rehanded_at = now
