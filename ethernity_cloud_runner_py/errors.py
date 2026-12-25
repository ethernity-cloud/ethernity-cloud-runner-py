"""The node's message of an error, the runner's errors and the filter of
web3's record.

- raw_rpc_error_message and provider_message: the message a failed RPC call
  is reported with (the node's raw error.message of a Web3RPCError, the
  revert message of a ContractLogicError, the node's message of a
  NodeError).
- NodeError, a node's error answer to a read, which chain_reads raises and
  names; FeeCeilingError and RunEndedError, the two errors of a transaction
  the runner does not send.
- install_web3_rpc_error_filter, which the runner's constructor installs.
  web3 writes a record of its own, "An RPC error was returned by the node.
  ...", for each error a node answers (logger web3.manager.RequestManager,
  no exc_info); under the filter that record is of level DEBUG and reaches
  no log that is not open to DEBUG, for every web3 call of the process. The
  runner tells each error of its own reads and sends in a line of its own
  that names the read or the send, the node's message and what follows.
"""

import logging
from typing import Optional
from web3.exceptions import ContractLogicError, Web3RPCError

__all__ = [
    "raw_rpc_error_message",
    "provider_message",
    "NodeError",
    "FeeCeilingError",
    "RunEndedError",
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
    sends.Sender, which sends every transaction of the runner (a run's and a
    session's), raises it as it is, before anything is signed, and the run
    ends with it. The approval of an order, which the placed order waits
    for, is tried again after it while the order's end lies far enough ahead
    (EthernityCloudRunner.approve_task)."""


class RunEndedError(RuntimeError):
    """A transaction that is not sent because what it belongs to has ended.
    EthernityCloudRunner raises it for a transaction of a run or of a session
    submission that close() ended (EthernityCloudRunner._sender), and
    sends.Sender for a transaction through a protocol contract its runner
    retired (protocolContract.retire): at close(), and at a set_network() or
    a set_private_key() that built another one. It is raised as it is, with
    no further attempt (sends.Sender, EthernityCloudRunner.retry_operation).
    `request_id` and `request_hash` name the DO request a session submission
    close() ended had sent, its id once read from the receipt and its
    transaction hash; None when it sent none. `transaction_hash` is the
    transaction a send had handed to the node before it ended, which the
    node may hold and mine (sends.Sender); None when there was none."""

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