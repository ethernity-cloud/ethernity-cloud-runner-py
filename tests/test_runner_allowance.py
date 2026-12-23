"""The allowance step before a DO request, EthernityCloudRunner.check_allowance.
The PoX pulls the request's escrow with transferFrom, so the wallet's
allowance for the protocol on the token is read and, when it is below the
escrow (protocolContract.request_escrow: taskPrice * validators * duration
tokens), the protocol is approved for exactly the escrow and the approval
waited for. No chain: the contracts, the registry and the session are
stand-ins."""
from types import SimpleNamespace

import pytest
from web3 import Web3

import ethernity_cloud_runner_py.runner as runner_module
import ethernity_cloud_runner_py.session as session_module
from ethernity_cloud_runner_py.contract.operation.protocolContract import protocolContract
from ethernity_cloud_runner_py.enums import ECEvent, ECNetwork, ECStatus
from ethernity_cloud_runner_py.runner import EthernityCloudRunner

BLOXBERG_TESTNET_POX = ECNetwork.BLOXBERG.TESTNET.PROTOCOL_ADDRESS
TX = "0x" + "ab" * 32
WALLET = "0x" + "11" * 20
PRICE = 5
RESOURCES = {"taskPrice": PRICE, "cpu": 1, "memory": 1, "storage": 40,
             "bandwidth": 1, "duration": 1, "validators": 1}
# Three instances over two hours: the PoX pulls 5 * 3 * 2 tokens.
TERMED = {"taskPrice": PRICE, "validators": 3, "duration": 2}
TERMED_ESCROW = 30


def test_the_request_escrow_is_the_price_of_every_instance_over_the_duration():
    assert protocolContract.request_escrow(TERMED) == TERMED_ESCROW
    assert protocolContract.request_escrow(RESOURCES) == PRICE


def test_a_request_takes_the_defaults_for_the_terms_it_leaves_out():
    assert protocolContract.request_terms({}) == protocolContract.REQUEST_DEFAULTS
    assert protocolContract.request_escrow({}) == 10
    assert protocolContract.request_terms(TERMED)["cpu"] == 1
    assert protocolContract.request_terms(TERMED)["validators"] == 3


def _stubbed_runner(monkeypatch, allowance, resources=RESOURCES, balance=100):
    """A BLOXBERG TESTNET runner whose wallet holds `balance` tokens and an allowance of `allowance` wei for
    the protocol on the token, with the submission steps around the balance and allowance checks stubbed.
    runner.calls records, in order, the faucet draws ("faucet",), the allowance reads ("allowance", owner,
    spender), the approvals ("approve", tokens) and the waits for their receipt ("wait", tx)."""
    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    runner.running = True
    runner.resources = resources
    runner.signer = SimpleNamespace(address=WALLET)
    runner.calls = []

    def faucet():
        runner.calls.append(("faucet",))

    def set_allowance(tokens):
        runner.calls.append(("approve", tokens))
        return TX

    def allowance_of(owner, spender):
        runner.calls.append(("allowance", owner, spender))
        return SimpleNamespace(call=lambda: allowance)

    def poll_transaction(tx_hash, max_attempts):
        runner.calls.append(("wait", tx_hash))
        return {"status": 1}

    runner.contract = SimpleNamespace(
        get_balance=lambda: balance,
        get_protocol_address=lambda: BLOXBERG_TESTNET_POX,
        set_allowance=set_allowance,
        faucet=faucet)
    runner.verify_protocol = lambda: {}
    runner.release_contracts = {"image_registry": BLOXBERG_TESTNET_POX}
    runner.token_contract = SimpleNamespace(functions=SimpleNamespace(allowance=allowance_of))
    runner.check_web3_connection = lambda: True
    runner.get_enclave_details = lambda: True
    runner.create_task = lambda code: True
    runner.poll_transaction = poll_transaction
    monkeypatch.setattr(runner_module, "ImageRegistryContract", lambda *args: SimpleNamespace())
    return runner


def _init_step(monkeypatch, allowance, **stub):
    """Runs the INIT step of a run attempt."""
    runner = _stubbed_runner(monkeypatch, allowance, **stub)
    runner.event_queue.put(ECEvent.INIT)
    runner._run_attempt("code", "", runner.resources)
    assert runner.processed_events == ["INIT"]
    return runner


def _session_submission(monkeypatch, allowance, **stub):
    """Runs a session's submission up to the order's approval."""
    runner = _stubbed_runner(monkeypatch, allowance, **stub)
    runner._resolve_storage = lambda: None

    def check_order_for_task():
        runner.order_id = 7
        return True

    runner.check_order_for_task = check_order_for_task
    runner.approve_task = lambda: True
    monkeypatch.setattr(session_module, "EthernityCloudSession",
                        lambda runner, order_id, challenge=None, request=None: SimpleNamespace(order_id=order_id))
    session = runner.run_session(runner.resources, "securelock", "v1", "code")
    assert session.order_id == 7
    return runner


SUBMISSIONS = pytest.mark.parametrize("submission", [_init_step, _session_submission],
                                      ids=["init", "session"])


@SUBMISSIONS
def test_the_bloxberg_testnet_approves_its_pox_on_the_token(monkeypatch, submission):
    runner = submission(monkeypatch, allowance=0, resources=TERMED)
    assert runner.calls == [("allowance", WALLET, BLOXBERG_TESTNET_POX), ("approve", TERMED_ESCROW), ("wait", TX)]


def test_an_allowance_at_the_escrow_is_left_as_it_is(monkeypatch):
    runner = _init_step(monkeypatch, allowance=Web3.to_wei(TERMED_ESCROW, "ether"), resources=TERMED)
    assert runner.calls == [("allowance", WALLET, BLOXBERG_TESTNET_POX)]


def test_an_allowance_a_wei_below_the_escrow_is_raised_to_it(monkeypatch):
    runner = _init_step(monkeypatch, allowance=Web3.to_wei(TERMED_ESCROW, "ether") - 1, resources=TERMED)
    assert runner.calls == [("allowance", WALLET, BLOXBERG_TESTNET_POX), ("approve", TERMED_ESCROW), ("wait", TX)]


def test_the_allowance_is_compared_with_the_escrow_in_wei(monkeypatch):
    # An allowance of as many wei as the escrow has tokens is below it.
    runner = _init_step(monkeypatch, allowance=TERMED_ESCROW, resources=TERMED)
    assert [call[0] for call in runner.calls] == ["allowance", "approve", "wait"]


def test_a_refused_approval_fails_the_submission(monkeypatch):
    runner = _stubbed_runner(monkeypatch, allowance=0)
    runner.poll_transaction = lambda tx_hash, max_attempts: {"status": 0}
    runner.event_queue.put(ECEvent.INIT)
    with pytest.raises(ValueError, match="Allowance approval failed"):
        runner._run_attempt("code", "", RESOURCES)


def test_a_resubmission_approves_the_escrow_again(monkeypatch):
    # The first request's add pulled its escrow, the whole allowance.
    runner = _stubbed_runner(monkeypatch, allowance=0, resources=TERMED)
    runner.max_retries = 1
    runner.retry_delay = 0
    runner.check_order_for_task = lambda: True
    runner.approve_task = lambda: True

    def process_task():
        runner._fault = "the node withheld the result"
        return False

    runner.process_task = process_task
    runner._populate_event_queue()
    # The runner's run in progress, as run() makes it for its thread.
    run = runner_module._Run(runner.contract)
    runner._run = run
    runner._process_events("code", "", TERMED, run)
    assert runner.status == ECStatus.ERROR
    walk = [("allowance", WALLET, BLOXBERG_TESTNET_POX), ("approve", TERMED_ESCROW), ("wait", TX)]
    assert runner.calls == walk + walk


def test_a_testnet_wallet_below_the_escrow_draws_the_faucet_first(monkeypatch):
    runner = _init_step(monkeypatch, allowance=0, resources=TERMED, balance=TERMED_ESCROW - 1)
    assert runner.calls[0] == ("faucet",)
    assert runner.calls[1:] == [("allowance", WALLET, BLOXBERG_TESTNET_POX), ("approve", TERMED_ESCROW),
                                ("wait", TX)]
