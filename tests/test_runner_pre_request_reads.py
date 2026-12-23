"""The reads a DO request depends on: the escrow's figures, and the wallet's
balance inside the PoX, its token balance and its allowance for the PoX, at
one block (EthernityCloudRunner._funds). Each read is tried
PRE_REQUEST_READ_ATTEMPTS times, PRE_REQUEST_READ_RETRY_SECONDS apart
(_read_before_request), and the last error is raised after that: a read the
RPC does not answer is never a balance of 0, which would draw the faucet, and
the run ends with nothing sent. Over test_request_flow.py's world, its reads
of the funds failing as a test makes them fail."""
import pytest
from requests.exceptions import ConnectionError as RequestsConnectionError

import test_request_flow as flow
from ethernity_cloud_runner_py import request_terms
from ethernity_cloud_runner_py import runner as runner_module
from ethernity_cloud_runner_py.runner import (
    EthernityCloudRunner,
    PRE_REQUEST_READ_ATTEMPTS,
    PRE_REQUEST_READ_RETRY_SECONDS,
)


@pytest.fixture(autouse=True)
def keys(monkeypatch, tmp_path):
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))
    monkeypatch.setenv("ETHERNITY_CLOUD_HELD_DIR", str(tmp_path / "held"))


@pytest.fixture
def slept(monkeypatch):
    sleeps = []
    monkeypatch.setattr(runner_module.time, "sleep", sleeps.append)
    return sleeps


def _failing(monkeypatch, name, failures):
    """TermsReads.`name` raises a dropped connection `failures` times, then reads; the list counts its calls."""
    read, calls = getattr(request_terms.TermsReads, name), []

    def failing(self, *arguments):
        calls.append(arguments)
        if len(calls) <= failures:
            raise RequestsConnectionError("Connection aborted.")
        return read(self, *arguments)

    monkeypatch.setattr(request_terms.TermsReads, name, failing)
    return calls


def test_the_reads_are_tried_three_times_two_seconds_apart(slept):
    assert PRE_REQUEST_READ_ATTEMPTS == 3
    assert PRE_REQUEST_READ_RETRY_SECONDS == 2
    errors = [RequestsConnectionError("first"), RequestsConnectionError("second"), RequestsConnectionError("last")]

    def read():
        raise errors.pop(0)

    with pytest.raises(RequestsConnectionError, match="^last$"):
        EthernityCloudRunner("BLOXBERG", "TESTNET")._read_before_request(read)
    assert slept == [PRE_REQUEST_READ_RETRY_SECONDS] * (PRE_REQUEST_READ_ATTEMPTS - 1)


@pytest.mark.parametrize("name", ["ledger_balance", "token_balance", "allowance"])
def test_a_funds_read_that_fails_twice_then_answers_passes(monkeypatch, slept, name):
    w = flow._world(monkeypatch)
    calls = _failing(monkeypatch, name, 2)
    assert flow._run(w)["status"] == "SUCCESS"
    assert len(calls) >= 3
    assert flow._sends(w) == ["approve", "addDORequestV2", "_approveOrder"]


@pytest.mark.parametrize("name", ["ledger_balance", "token_balance", "allowance"])
def test_a_funds_read_that_fails_three_times_ends_the_run_with_its_error_and_nothing_sent(monkeypatch, slept, name):
    w = flow._world(monkeypatch, balance=0)
    _failing(monkeypatch, name, PRE_REQUEST_READ_ATTEMPTS)
    state = flow._run(w)
    assert state["status"] == "ERROR" and state["last_error"] == "Connection aborted."
    # An empty wallet whose read failed draws no faucet: nothing is sent.
    assert w.chain.sent == [] and w.pox.requests == []
