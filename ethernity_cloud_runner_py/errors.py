"""
errors.py

Centralized error-handling helpers and logging filters for Ethernity Cloud Runner.

Why this exists
---------------
Web3.py sometimes logs a separate, "friendly" line from `web3.manager.RequestManager`:

    "An RPC error was returned by the node. Check the message provided in the error and any available logs for more information."

That message is fine for simple scripts, but in production it becomes noisy—especially
when you already log the *actual* node error (e.g., "nonce too low", "replacement
transaction underpriced"). Worse, this friendly line is emitted as its own log
record (often **without** `exc_info`), so:
- You can’t suppress it by catching the exception,
- Overriding `Web3RPCError.__str__` doesn’t help,
- And filters that depend on the error code usually can’t see the code.

This module solves it by providing:
1) `raw_rpc_error_message(e)`: extract the **raw** JSON-RPC error message from a `Web3RPCError`.
2) A **context manager** `suppress_web3_friendly_prefix()` that temporarily drops the friendly
   line around a specific RPC call (works even when `exc_info` is missing).
3) A **global filter** `install_web3_rpc_error_filter()`, which the runner's constructor
   installs: the friendly line is a record of level DEBUG, whatever it carries, and reaches
   no log that is not open to DEBUG. The runner tells each error of its own reads and sends
   in a line of its own that names the read or the send, the node's message and what follows.
4) `ECWeb3RPCError`: a subclass that renders only the raw node message when stringified.

Recommended usage
-----------------
- Around calls that may emit the friendly line (e.g. `send_raw_transaction`):

    with suppress_web3_friendly_prefix():
        w3.eth.send_raw_transaction(...)

- In `except Web3RPCError as e:` blocks, always log:

    msg = raw_rpc_error_message(e)

Notes
-----
- Multiprocessing: each process has its own logging config; install filters per process.
- Performance: filters run only on `web3.manager.RequestManager` records; overhead is negligible.
- If Web3.py changes the friendly text, update `_PREFIX` below.
"""

import logging
from typing import Optional
from web3.exceptions import ContractLogicError, Web3RPCError

__all__ = [
    "raw_rpc_error_message",
    "provider_message",
    "ECWeb3RPCError",
    "NodeError",
    "FeeCeilingError",
    "RunEndedError",
    "suppress_web3_friendly_prefix",
    "install_web3_rpc_error_filter",
]

# ---------- Helpers ----------

def raw_rpc_error_message(e: Web3RPCError) -> str:
    """
    Return the raw JSON-RPC 'error.message' if available; otherwise fall back.
    Safe to use everywhere instead of e.message / str(e).
    """
    try:
        resp = getattr(e, "rpc_response", {}) or {}
        err = resp.get("error", {}) or {}
        return err.get("message") or getattr(e, "message", "") or str(e)
    except Exception:
        return getattr(e, "message", "") or str(e)


class NodeError(Exception):
    """A node's error answer to a read, other than one of a block not held
    and other than a revert (chain_reads.node_error_message): `read`, the
    read (a contract's function with its arguments, or `the block <tag>`),
    and `message`, the node's. chain_reads raises it and names it."""

    def __init__(self, read: str, message: str) -> None:
        super().__init__(f"The read of {read} met the node's error ({message})")
        self.read = read
        self.message = message


def provider_message(e: BaseException) -> str:
    """The message a failed RPC call is reported with: the node's message
    for a NodeError, the node's raw error.message for a Web3RPCError, the
    revert message for a ContractLogicError (its str() is the tuple of that
    message and the revert data), str(e) for every other exception (a
    requests timeout or connection failure, a response the ABI cannot
    decode)."""
    if isinstance(e, NodeError):
        return e.message
    if isinstance(e, Web3RPCError):
        return raw_rpc_error_message(e)
    if isinstance(e, ContractLogicError) and e.message:
        return e.message
    return str(e)

def raw_rpc_error_code(e: Web3RPCError):
        """
        Return the raw JSON-RPC 'error.code' if available; otherwise fall back.
        Safe to use everywhere instead of e.code / str(e).
        """
        try:
            resp = getattr(e, "rpc_response", {}) or {}
            err = resp.get("error", {}) or {}
            return err.get("code", getattr(e, "code", None)) or str(e)
        except Exception:
            return getattr(e, "messacodege", "") or str(e)
    

class ECWeb3RPCError(Web3RPCError):
    """
    Optional: a Web3RPCError that prints ONLY the raw node message.
    You can raise this from your own handlers if you want cleaner logs.
    """
    def __str__(self) -> str:
        return raw_rpc_error_message(self)


class FeeCeilingError(Exception):
    """A transaction the fee ceiling refuses, raised before the transaction
    is built, signed or sent, on a network whose table entry says EIP1559
    (protocolContract.fee_ceiling resolves the ceiling). Either the
    maxFeePerGas computed for the transaction is above the ceiling in force:
    the message states the network's base fee, the fee computed, the ceiling,
    what set it (EthernityCloudRunner.set_max_fee_per_gas, the environment
    variable ECLD_MAX_FEE_PER_GAS or the network's default) and how to raise
    it. Or the environment variable is the ceiling in force and does not hold
    a positive whole number of gwei in at most 30 digits: the message names
    the variable and its value.
    protocolContract._build_sign_send (a session's rows) and sends.Sender (a
    run's faucet draw, token approval, request, rejection and cancel) raise
    it as it is, before anything is signed, and the run ends with it. The
    approval of an order, which the placed order waits for, is tried again
    after it while the order's end lies far enough ahead
    (EthernityCloudRunner.approve_task)."""


class RunEndedError(RuntimeError):
    """A transaction that is not sent because what it belongs to has ended.
    EthernityCloudRunner raises it for a transaction of a run or of a session
    submission that close() ended (EthernityCloudRunner._sender), and
    protocolContract._build_sign_send for a transaction through a protocol
    contract its runner retired (protocolContract.retire): at close(), and at
    a set_network() or a set_private_key() that built another one. It is
    raised as it is, with no further attempt (protocolContract._build_sign_send,
    EthernityCloudRunner.retry_operation). `request_id` and `request_hash`
    name the DO request a session submission close() ended had sent, its id
    once read from the receipt and its transaction hash; None when it sent
    none. `transaction_hash` is the transaction a retired protocol contract
    had handed to the node in a hand-over that went unanswered, which the
    node may hold and mine (protocolContract._hand_over); None when there
    was none."""

    def __init__(self, message: str, request_id: Optional[int] = None, request_hash: Optional[str] = None,
                 transaction_hash: Optional[str] = None) -> None:
        super().__init__(message)
        self.request_id = request_id
        self.request_hash = request_hash
        self.transaction_hash = transaction_hash


# ---------- Filter (global) ----------

_PREFIX = "An RPC error was returned by the node"
_WEB3_LOGGER = "web3.manager.RequestManager"


class _Web3RpcErrorAtDebug(logging.Filter):
    """Web3.py's friendly line, whatever it carries, as a record of level
    DEBUG: it passes only where its logger is open to DEBUG. Every other
    record passes as it is."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name != _WEB3_LOGGER:
            return True
        try:
            msg = record.getMessage()
        except Exception:
            return True
        if not (isinstance(msg, str) and msg.startswith(_PREFIX)):
            return True
        record.levelno, record.levelname = logging.DEBUG, logging.getLevelName(logging.DEBUG)
        return logging.getLogger(_WEB3_LOGGER).isEnabledFor(logging.DEBUG)


def install_web3_rpc_error_filter() -> None:
    """Attaches _Web3RpcErrorAtDebug to 'web3.manager.RequestManager', once
    a process."""
    logger = logging.getLogger(_WEB3_LOGGER)
    if not any(isinstance(f, _Web3RpcErrorAtDebug) for f in logger.filters):
        logger.addFilter(_Web3RpcErrorAtDebug())


# ---------- Context manager (works 100% of the time) ----------

class _DropWeb3FriendlyPrefix(logging.Filter):
    """Drops ONLY the fixed friendly prefix line, regardless of exc_info presence."""
    def filter(self, record: logging.LogRecord) -> bool:
        if record.name != "web3.manager.RequestManager":
            return True
        try:
            msg = record.getMessage()
        except Exception:
            return True
        return not (isinstance(msg, str) and msg.startswith(_PREFIX))


class suppress_web3_friendly_prefix:
    """
    Use this around the exact RPC call that tends to emit the friendly prefix:
        with suppress_web3_friendly_prefix():
            w3.eth.send_raw_transaction(...)

    This guarantees the prefix line is not emitted during the call.
    If you want that line for other error codes, re-log it yourself
    after you catch the exception and know the code.
    """
    def __enter__(self):
        self._logger = logging.getLogger("web3.manager.RequestManager")
        self._filter = _DropWeb3FriendlyPrefix()
        self._logger.addFilter(self._filter)
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            self._logger.removeFilter(self._filter)
        except Exception:
            pass