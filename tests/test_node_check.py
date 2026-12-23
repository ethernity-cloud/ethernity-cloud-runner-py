"""The node check of a run that names its node
(EthernityCloudRunner.is_node_operator_address): the protocol contract's
_getMyDPRequests read as a call from the node's address
(protocolContract.is_node_operator, which gives web3 the address in its EIP-55
form whatever spelling the caller used). An answer decides: a node with a DP
request passes, one with none is not a node operator. A read the contract or
the RPC refuses decides nothing about the node and raises RuntimeError with
the contract's address and the provider's message (errors.provider_message: a
revert by its message, not by the tuple of message and revert data web3
prints). A run and a session whose check fails end with that message
(_process_events, run_session). No chain: the cases use stand-in contracts,
raising what web3 7.6 raises (ContractLogicError for a reverted eth_call,
Web3RPCError for an RPC error that is no revert, requests' ConnectionError for
a dropped connection)."""
from types import SimpleNamespace

import pytest
from requests.exceptions import ConnectionError as RequestsConnectionError
from web3.exceptions import ContractLogicError, Web3RPCError

from ethernity_cloud_runner_py import runner as runner_module
from ethernity_cloud_runner_py.contract.operation.protocolContract import protocolContract
from ethernity_cloud_runner_py.enums import ECNetwork, ECStatus
from ethernity_cloud_runner_py.errors import provider_message
from ethernity_cloud_runner_py.runner import EthernityCloudRunner

WALLET = "0x" + "11" * 20
NODE = "0x837EA0A09612CFF93a787db84Bbe11c65E431133"
POX = ECNetwork.BLOXBERG.TESTNET.PROTOCOL_ADDRESS
RESOURCES = {"taskPrice": 5, "cpu": 1, "memory": 1, "storage": 40, "bandwidth": 1, "duration": 1, "validators": 1}
# A contract's refusal of a call.
GUARD = "execution reverted: Allowed caller: caller is not allowed"


def _reverted():
    """The refused read as web3 raises it on bloxberg: the guard's text and the revert data."""
    return ContractLogicError(GUARD, "Reverted 0x08c379a0" + "00" * 100)


def _rpc_error(message):
    """A Web3RPCError carrying the node's error.message: an RPC error that is no revert."""
    return Web3RPCError(f"{{'code': -32000, 'message': '{message}'}}",
                        rpc_response={"jsonrpc": "2.0", "id": 1,
                                      "error": {"code": -32000, "message": message}})


def _generic(reason):
    return (f"Could not verify the node address: the protocol contract {POX} did not answer the read of the "
            f"node's requests ({reason}).")


def _contract():
    """A BLOXBERG TESTNET protocolContract of the wallet WALLET; nothing is requested at construction."""
    return protocolContract(SimpleNamespace(address=WALLET), "BLOXBERG", "TESTNET")


def _requests_read(outcome, calls):
    """A protocol_contract whose _getMyDPRequests().call(tx) records tx and returns `outcome`, raised when it is an exception."""
    def call(tx):
        calls.append(tx)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome
    return SimpleNamespace(functions=SimpleNamespace(_getMyDPRequests=lambda: SimpleNamespace(call=call)))


def _runner(is_node_operator):
    """A BLOXBERG TESTNET runner whose contract answers is_node_operator with the given function;
    runner.errors lists what it logged as errors."""
    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    runner.contract = SimpleNamespace(protocol_address=POX, is_node_operator=is_node_operator)
    runner.errors = []
    runner.logger = SimpleNamespace(error=runner.errors.append, info=lambda *a: None, warning=lambda *a: None)
    return runner


def _raises(error):
    def is_node_operator(account):
        raise error
    return is_node_operator


# ---- protocolContract.is_node_operator ----

def test_is_node_operator_reads_the_requests_from_the_nodes_address():
    contract = _contract()
    calls = []
    contract.protocol_contract = _requests_read([7], calls)
    assert contract.is_node_operator(NODE) is True
    contract.protocol_contract = _requests_read([], calls)
    assert contract.is_node_operator(NODE) is False
    assert calls == [{"from": NODE}, {"from": NODE}]


@pytest.mark.parametrize("spelling", [NODE.lower(), "0x" + NODE[2:].upper(), NODE[2:]])
def test_is_node_operator_reads_from_the_eip55_form_of_any_spelling(spelling):
    contract = _contract()
    calls = []
    contract.protocol_contract = _requests_read([7], calls)
    assert contract.is_node_operator(spelling) is True
    assert calls == [{"from": NODE}]


def test_is_node_operator_raises_what_the_read_raises():
    contract = _contract()
    refused = _reverted()
    contract.protocol_contract = _requests_read(refused, [])
    with pytest.raises(ContractLogicError) as raised:
        contract.is_node_operator(NODE)
    assert raised.value is refused


# ---- EthernityCloudRunner.is_node_operator_address ----

def test_a_node_with_a_request_passes_and_one_without_is_not_a_node_operator():
    asked = []
    runner = _runner(lambda account: asked.append(account) or True)
    assert runner.is_node_operator_address(NODE) is True
    assert asked == [NODE]
    assert runner.errors == []
    none = _runner(lambda account: False)
    assert none.is_node_operator_address(NODE) is False
    assert none.errors == ["The target address is not a valid node operator address"]


def test_no_address_passes_without_a_read_and_a_string_that_is_no_address_does_not():
    runner = _runner(_raises(AssertionError("not to be called")))
    assert runner.is_node_operator_address("") is True
    assert runner.is_node_operator_address("0x1234") is False
    assert runner.errors == ["Introduced address is not a valid wallet address."]


# The ways the read is refused, as web3 7.6 raises them, each with the message it is reported with
# (errors.provider_message).
REFUSED_READS = [
    (_reverted(), GUARD),
    (_rpc_error("header not found"), "header not found"),
    (RequestsConnectionError("Failed to fetch"), "Failed to fetch"),
]


@pytest.mark.parametrize("error, reason", REFUSED_READS)
def test_a_refused_read_names_the_contract_and_the_providers_message(error, reason):
    runner = _runner(_raises(error))
    with pytest.raises(RuntimeError) as raised:
        runner.is_node_operator_address(NODE)
    assert str(raised.value) == _generic(reason)
    assert raised.value.__cause__ is error
    assert runner.errors == [_generic(reason)]


def test_a_revert_is_reported_by_its_message_not_by_the_tuple_web3_prints():
    reverted = _reverted()
    assert str(reverted).startswith("('execution reverted")
    assert provider_message(reverted) == GUARD


# ---- a run and a session whose node check fails ----

def _submitting_runner(monkeypatch):
    """A BLOXBERG TESTNET runner with a funded wallet whose protocol check is answered and whose node check
    read is refused; runner.calls lists that read and every later step of a submission that is reached."""
    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    runner.running = True
    runner.resources = RESOURCES
    runner.signer = SimpleNamespace(address=WALLET)
    runner.calls = []

    def is_node_operator(account):
        runner.calls.append(("requests", account))
        raise _reverted()

    runner.contract = SimpleNamespace(
        protocol_address=POX,
        get_balance=lambda: 100,
        get_protocol_address=lambda: POX,
        is_node_operator=is_node_operator,
        faucet=lambda: runner.calls.append(("faucet",)),
        set_allowance=lambda tokens: runner.calls.append(("approve", tokens)))
    runner.verify_protocol = lambda: {}
    runner.token_contract = SimpleNamespace(functions=SimpleNamespace(
        allowance=lambda owner, spender: runner.calls.append(("allowance",)) or SimpleNamespace(call=lambda: 10**30)))
    runner.check_web3_connection = lambda: runner.calls.append(("web3",)) or True
    runner.get_enclave_details = lambda: runner.calls.append(("enclave",)) or True
    runner.create_task = lambda code: runner.calls.append(("task",)) or True
    runner._resolve_storage = lambda: None
    monkeypatch.setattr(runner_module, "ImageRegistryContract",
                        lambda *args: runner.calls.append(("registry",)) or SimpleNamespace())
    return runner


def test_a_run_whose_node_check_read_fails_ends_with_the_checks_message(monkeypatch):
    runner = _submitting_runner(monkeypatch)
    runner._populate_event_queue()
    # The runner's run in progress, as run() makes it for its thread.
    run = runner_module._Run(runner.contract)
    runner._run = run
    runner._process_events("code", NODE, RESOURCES, run)
    assert runner.status == ECStatus.ERROR
    assert runner.last_error == _generic(GUARD)
    assert runner.processed_events == []
    assert runner.calls == [("requests", NODE)]
    assert runner.running is False


def test_a_session_whose_node_check_read_fails_raises_the_checks_message(monkeypatch):
    runner = _submitting_runner(monkeypatch)
    with pytest.raises(RuntimeError) as raised:
        runner.run_session(RESOURCES, "securelock", "v1", "code", NODE)
    assert str(raised.value) == _generic(GUARD)
    assert runner.calls == [("requests", NODE)]
    assert runner.running is False
