"""close() and the calls that change or use the runner from other threads.

close() is serialised with connect(), set_network() and set_private_key():
a change building and assigning when close() is called is waited for, and
close() then retires what it assigned and drops the contracts, the signer
and the key, so no protocol contract close() did not retire is left and no
key comes back; a change that waited for close() does nothing and raises
CLOSED_WHILE_WAITING, as do connect(), run(), run_session() and
attach_session() when they waited for the runner's lock while close() was
called. A transaction being handed to the node when close() is called is
handed over before close() returns, and none is sent after. A ceiling set
with set_max_fee_per_gas is that of every protocol contract of the runner,
the one a run began with and the one a handle was made with included. A
session handle whose close(wait=True) returned the summary is out of the
runner's handles. The thread of an attempt takes its events without waiting,
so a queue close() empties never blocks it.

No chain: the contracts, the provider and the stand-ins of a run are
test_set_network.py's, the session handles are the real ones."""
import threading
from queue import Queue

import pytest

import test_request_flow as flow
import test_set_network
import ethernity_cloud_runner_py.runner as runner_module
from ethernity_cloud_runner_py.enums import ECStatus
from ethernity_cloud_runner_py.errors import FeeCeilingError, RunEndedError
from ethernity_cloud_runner_py.runner import (CLOSED_WHILE_WAITING, NOT_CONNECTED, RUN_ENDED, RUN_ENDED_REQUEST,
                                              RUN_ENDED_REQUEST_SENT, EthernityCloudRunner, _Run)

from test_set_network import (  # noqa: F401 (chain is the fixture the cases ask for)
    AMOY, IOTEX, KEY, ORDER, RESOURCES, SECURELOCK, _expected, _run, _runner, _switch, chain, in_session,
)
from test_runner_lifetime import (
    CLOSE, CLOSE_ROW, DO_REQUEST, HELD_AT, OTHER_KEY, SWITCHES, _Hold, _held_run, _open, _read_of, _row, _sends,
)

REQUEST_TX = "0x" + "ab" * 32


def _a_send(contract):
    """A send of the protocol contract: a session's close row on DO_REQUEST."""
    return contract.add_metadata_to_request(DO_REQUEST, "etny-si", CLOSE)

# The three calls that change the runner's contract, network or key, by the name their refusal gives them.
CHANGES = {
    "connect()": lambda runner: runner.connect(),
    "set_network()": lambda runner: _switch(runner, IOTEX),
    "set_private_key()": lambda runner: runner.set_private_key(OTHER_KEY),
}
EVERY_CHANGE = pytest.mark.parametrize("call", list(CHANGES))


def _in_a_thread(call, outcome, name):
    """A started thread that makes `call` and keeps what it raised, or None, in outcome[name]."""
    def work():
        try:
            call()
            outcome[name] = None
        except Exception as raised:
            outcome[name] = raised

    thread = threading.Thread(target=work)
    thread.start()
    return thread


def _building_held(runner):
    """Holds the next _protocol_contract call of the runner, in the thread that makes it, once it has built
    its contract: (reached, release, built), built listing what it built."""
    build = runner._protocol_contract
    reached, release, built = threading.Event(), threading.Event(), []

    def held(*arguments):
        contract = build(*arguments)
        built.append(contract)
        if not reached.is_set():
            reached.set()
            assert release.wait(10)
        return contract

    runner._protocol_contract = held
    return reached, release, built


def _closed_and_keyless(runner):
    return (runner.contract, runner.signer, runner.private_key, runner.token_contract, runner.protocol_contract) == (
        None, None, "", None, None)


# ---- close() during a change ----

@EVERY_CHANGE
def test_close_waits_for_a_change_building_its_contract_and_retires_what_it_assigned(chain, call):
    runner = _runner(AMOY)
    reached, release, built = _building_held(runner)
    outcome = {}
    changing = _in_a_thread(lambda: CHANGES[call](runner), outcome, "change")
    try:
        assert reached.wait(10)
        closing = _in_a_thread(runner.close, outcome, "close")
        closing.join(0.5)
        waited = closing.is_alive()
    finally:
        release.set()
        changing.join(10)
        closing.join(10)
    assert waited
    # The change was made before close(), which ended what it assigned.
    assert outcome == {"change": None, "close": None}
    assert len(built) == 1 and built[0].retired == "The runner was closed with close()"
    assert _closed_and_keyless(runner)
    with pytest.raises(RunEndedError):
        _a_send(built[0])
    assert _sends(chain) == []


def test_close_waits_for_a_set_network_in_its_round_trip_to_the_network_set(chain):
    """set_network() is held in the provider's answer to is_connected of the network it moves the runner to,
    the round trip of a public RPC."""
    runner = _runner(AMOY)
    left, build, built = runner.contract, runner._protocol_contract, []
    runner._protocol_contract = lambda *arguments: built.append(build(*arguments)) or built[-1]
    hold = _Hold(chain, lambda url, method, params: method == "is_connected")
    outcome = {}
    switching = _in_a_thread(lambda: _switch(runner, IOTEX), outcome, "switch")
    try:
        assert hold.reached.wait(10)
        closing = _in_a_thread(runner.close, outcome, "close")
        closing.join(0.5)
        waited = closing.is_alive()
    finally:
        hold.release()
        switching.join(10)
        closing.join(10)
    assert waited
    assert outcome == {"switch": None, "close": None}
    assert (runner.network_name, runner.network_type) == IOTEX
    assert _closed_and_keyless(runner)
    # Neither the contract of the network left nor the one set_network() built sends.
    assert len(built) == 1 and built[0].network_config is runner.network_config
    assert built[0].retired == "The runner was closed with close()"
    for contract in (left, built[0]):
        with pytest.raises(RunEndedError):
            _a_send(contract)
    assert _sends(chain) == []


@EVERY_CHANGE
def test_a_change_that_waited_for_close_does_nothing(chain, call):
    """close() is held while it retires the runner's contract; the change, called meanwhile, waits for it
    and raises."""
    runner = _runner(AMOY)
    contract = runner.contract
    retire = contract.retire
    reached, release = threading.Event(), threading.Event()

    def held_retire(reason):
        reached.set()
        assert release.wait(10)
        retire(reason)

    contract.retire = held_retire
    outcome = {}
    closing = _in_a_thread(runner.close, outcome, "close")
    try:
        assert reached.wait(10)
        changing = _in_a_thread(lambda: CHANGES[call](runner), outcome, "change")
        changing.join(0.5)
        waited = changing.is_alive()
    finally:
        release.set()
        closing.join(10)
        changing.join(10)
    assert waited
    assert outcome["close"] is None
    assert type(outcome["change"]) is RuntimeError
    assert str(outcome["change"]) == CLOSED_WHILE_WAITING.format(call=call)
    assert (runner.network_name, runner.network_type) == AMOY
    assert _closed_and_keyless(runner)
    assert not runner._run_lock.locked() and not runner._change_lock.locked()
    # A call made after close() returned is taken.
    runner.set_private_key(KEY)
    runner.connect()
    assert runner.contract.retired is None


def test_the_message_of_a_call_that_waited_for_close():
    assert CLOSED_WHILE_WAITING.format(call="set_network()") == (
        "The runner was closed with close() while set_network() waited for it: set_network() did nothing. A "
        "closed runner takes a key with set_private_key() and connect() again; another EthernityCloudRunner "
        "serves meanwhile.")


# ---- the calls that waited for the runner's lock while close() was called ----

LOCK_TAKERS = {
    "connect()": lambda runner: runner.connect(),
    "run()": lambda runner: runner.run(RESOURCES, SECURELOCK, "v3", "code"),
    "run_session()": lambda runner: runner.run_session(RESOURCES, SECURELOCK, "v3", "code"),
    "attach_session()": lambda runner: runner.attach_session(ORDER),
}


@pytest.mark.parametrize("call", list(LOCK_TAKERS))
def test_a_call_that_waited_behind_a_submission_close_ended_does_nothing(chain, call):
    """A run_session() of another thread holds the runner's lock, held in its first read, the PoX's VERSION();
    the call waits for the lock, close() ends the submission, and the call raises once it has the lock. An
    attach_session() of that kind names no change of the network or the wallet: the runner was closed."""
    in_session(chain)
    runner = _runner(AMOY)
    runner.block_time = 0.05
    hold = _Hold(chain, _read_of("VERSION"))
    outcome = {}
    submitting = _in_a_thread(lambda: runner.run_session(RESOURCES, SECURELOCK, "v3", "code"), outcome, "submission")
    try:
        assert hold.reached.wait(10)
        waiting = _in_a_thread(lambda: LOCK_TAKERS[call](runner), outcome, "call")
        waiting.join(0.3)
        waited = waiting.is_alive()
        runner.close()
    finally:
        hold.release()
        submitting.join(10)
        waiting.join(10)
    assert waited
    assert isinstance(outcome["submission"], RunEndedError)
    assert type(outcome["call"]) is RuntimeError
    assert str(outcome["call"]) == CLOSED_WHILE_WAITING.format(call=call)
    assert runner.task_thread is None
    assert _sends(chain) == []
    assert not runner._run_lock.locked()


# ---- a transaction being handed to the node ----

def test_close_waits_for_a_transaction_being_handed_to_the_node_and_none_is_sent_after(chain):
    runner = _runner(AMOY)
    thread, hold = _held_run(chain, runner, lambda url, method, params: method == "eth_sendRawTransaction")
    outcome = {}
    sent_when_closed = []

    def close():
        runner.close()
        sent_when_closed.append(len(_sends(chain)))

    closing = _in_a_thread(close, outcome, "close")
    try:
        closing.join(0.5)
        waited = closing.is_alive()
    finally:
        hold.release()
        closing.join(10)
        thread.join(10)
    assert waited
    assert outcome == {"close": None}
    # The request was handed over before close() returned, and nothing was sent after it.
    assert sent_when_closed == [1]
    assert [entry[4] for entry in _sends(chain)] == ["addDORequestV2"]
    assert not thread.is_alive()


def test_retire_takes_the_lock_a_send_holds_while_it_hands_its_transaction_over(chain):
    runner = _runner(AMOY)
    contract = runner.contract
    hold = _Hold(chain, lambda url, method, params: method == "eth_sendRawTransaction")
    outcome = {}
    sending = _in_a_thread(lambda: _a_send(contract), outcome, "send")
    try:
        assert hold.reached.wait(10)
        retiring = _in_a_thread(lambda: contract.retire("Retired"), outcome, "retire")
        retiring.join(0.3)
        waited = retiring.is_alive()
    finally:
        hold.release()
        sending.join(10)
        retiring.join(10)
    assert waited
    assert outcome == {"send": None, "retire": None}
    with pytest.raises(RunEndedError):
        _a_send(contract)
    assert len(_sends(chain)) == 1


def test_a_contract_keeps_the_reason_it_was_first_retired_for(chain):
    runner = _runner(AMOY)
    left = runner.contract
    _switch(runner, IOTEX)
    runner.close()
    assert left.retired == "The runner was moved to IOTEX TESTNET with set_network()"
    assert all(contract.retired is not None for contract in list(runner._contracts))


# ---- the fee ceiling of the contracts a run and a handle hold ----

CEILING_50 = "is above the fee ceiling of 50 gwei (set with set_max_fee_per_gas)"


def test_a_ceiling_set_after_a_connect_is_that_of_a_handle_made_before_it(chain):
    """The base fee is 20 gwei: a row's maxFeePerGas is 54 gwei, above a ceiling of 50."""
    in_session(chain)
    runner = _runner(AMOY)
    session = _open(runner)
    runner.connect()
    assert session._contract is not runner.contract
    runner.set_max_fee_per_gas(50)
    mark = len(chain.log)
    with pytest.raises(FeeCeilingError) as refused:
        session.close(wait=False)
    assert CEILING_50 in str(refused.value)
    assert _sends(chain, mark) == []


def test_a_raised_ceiling_reaches_a_handle_made_before_a_connect(chain, monkeypatch):
    """The base fee is 600 gwei: a row's maxFeePerGas is 692 gwei, above the network's 500 and within a
    ceiling of 1000 set after the connect()."""
    in_session(chain)
    runner = _runner(AMOY)
    session = _open(runner)
    runner.connect()
    monkeypatch.setattr(test_set_network, "BASE_FEE", 600 * 10 ** 9)
    runner.set_max_fee_per_gas(1000)
    mark = len(chain.log)
    session.close(wait=False)
    assert _sends(chain, mark) == [_row(AMOY, CLOSE_ROW)]


def test_a_ceiling_set_after_a_connect_is_that_of_a_run_that_began_before_it(chain):
    """The run is held in its last read before its request; the base fee is 20 gwei, and the request's
    maxFeePerGas of 54 gwei is above a ceiling of 50 set meanwhile."""
    runner = _runner(AMOY)
    thread, hold = _held_run(chain, runner, HELD_AT["identityKey"]())
    try:
        runner.connect()
        assert runner._run.contract is not runner.contract
        runner.set_max_fee_per_gas(50)
    finally:
        hold.release()
        thread.join(10)
    assert runner.status == ECStatus.ERROR
    assert CEILING_50 in runner.last_error
    assert _sends(chain) == []


def test_a_contract_built_later_holds_the_ceiling_set(chain):
    runner = _runner(AMOY)
    runner.set_max_fee_per_gas(50)
    _switch(runner, IOTEX)
    assert runner.contract.max_fee_per_gas == 50


# ---- the events of an attempt ----

class _EmptiedMeanwhile(Queue):
    """A queue whose empty() answers False while it holds nothing: the answer a thread had just before close()
    emptied the queue."""

    def empty(self):
        return False


def test_an_attempt_whose_queue_was_emptied_meanwhile_ends():
    runner = EthernityCloudRunner(*AMOY)
    runner.running = True
    runner.event_queue = _EmptiedMeanwhile()
    attempt = threading.Thread(target=runner._run_attempt, args=("code", "", RESOURCES), daemon=True)
    attempt.start()
    attempt.join(2)
    assert not attempt.is_alive()
    assert runner.processed_events == []


def test_close_empties_the_queue_whatever_another_thread_does_with_it():
    runner = EthernityCloudRunner(*AMOY)
    runner.event_queue = _EmptiedMeanwhile()
    runner.close()
    assert runner.event_queue.qsize() == 0 and type(runner.event_queue) is Queue


# ---- a session closed with wait=True ----

RESULT = {"success": True, "result_task_code": "SUCCESS", "result_task_code_int": 0, "value": "the summary",
          "result_states": [], "outputs_counted": None, "output_head": None, "landed_at": None}
# The summary of a session whose result is RESULT: its input rows all answered, no field 10 to fold.
SUMMARY = dict(RESULT, unanswered=[], fold_matches=None)


def _settles_on_its_close_row(chain):
    """The order's session runs until its close row is sent, and takes no input after it (status 2)."""
    running = list(chain.answers["sessionOf"])

    def session(arguments):
        closed = any(entry[0] == "send" and entry[4] == "addInput" and entry[5][1] == CLOSE_ROW
                     for entry in chain.log)
        return running[:3] + [2 if closed else 1] + running[4:]

    chain.answers["sessionOf"] = session


def _summarizing(runner):
    """The runner's read of the order's result answers RESULT and no field; returns the order ids it was asked
    for."""
    asked = []
    runner._order_result = lambda order_id, keys=None, request=None: (asked.append(order_id) or (dict(RESULT), []))
    return asked


def test_a_session_closed_with_wait_leaves_the_runner_to_change_and_run(chain):
    in_session(chain)
    _settles_on_its_close_row(chain)
    runner = _runner(AMOY)
    asked = _summarizing(runner)
    session = _open(runner)
    assert session.close(wait=True) == SUMMARY
    assert runner._sessions == [] and runner.is_running() is False
    # A later close(wait=True) of the handle returns the summary and reads nothing.
    mark = len(chain.log)
    assert session.close(wait=True) == SUMMARY
    assert session.close(wait=False) is None
    assert chain.log[mark:] == [] and asked == [ORDER]
    runner.set_private_key(OTHER_KEY)
    runner.set_private_key(KEY)
    _switch(runner, IOTEX)
    runner.connect()
    del chain.log[:]
    _run(runner)
    assert chain.log == _expected(IOTEX)


def test_a_session_closed_without_wait_keeps_the_runner_until_a_close_with_wait(chain):
    in_session(chain)
    _settles_on_its_close_row(chain)
    runner = _runner(AMOY)
    _summarizing(runner)
    session = _open(runner)
    assert session.close(wait=False) is None
    change, refused = SWITCHES["set_network"]
    with pytest.raises(RuntimeError) as refusal:
        change(runner)
    assert str(refusal.value) == refused
    assert session.close(wait=True) == SUMMARY
    change(runner)
    assert (runner.network_name, runner.network_type) == IOTEX


def test_a_runner_stays_in_progress_for_the_handles_it_still_holds(chain):
    in_session(chain)
    _settles_on_its_close_row(chain)
    runner = _runner(AMOY)
    _summarizing(runner)
    first, second = _open(runner), _open(runner)
    assert first.close(wait=True) == SUMMARY
    assert runner._sessions == [second] and runner.is_running() is True
    change, refused = SWITCHES["set_private_key"]
    with pytest.raises(RuntimeError) as refusal:
        change(runner)
    assert str(refusal.value) == refused
    assert second.close(wait=True) == SUMMARY
    change(runner)
    assert runner.is_running() is False


# ---- a session submission close() ended after its DO request was sent ----

def test_the_run_of_the_calling_thread_keeps_the_request_it_sent(monkeypatch, tmp_path):
    monkeypatch.setenv("ETHERNITY_CLOUD_HELD_DIR", str(tmp_path / "held"))
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))
    runs = []

    class Recorded(_Run):
        def __init__(self, contract):
            super().__init__(contract)
            runs.append(self)

    monkeypatch.setattr(runner_module, "_Run", Recorded)
    w = flow._world(monkeypatch)
    assert flow._run(w)["status"] == "SUCCESS"
    [run] = runs
    assert (run.request_hash, run.request_id) == (w.runner.do_hash, 0)


@pytest.mark.parametrize("request_id", [41, None], ids=["read from the receipt", "only sent"])
@pytest.mark.parametrize("error", [ValueError("Task approval failed."), RunEndedError(RUN_ENDED)],
                         ids=["the step's error", "the send refused"])
def test_a_submission_close_ended_after_its_request_was_sent_names_the_request_and_the_way_back(request_id, error):
    """What close() does to the submission is to end it as the runner's run in progress; the step the
    submission was in then fails."""
    runner = EthernityCloudRunner(*AMOY)
    with pytest.raises(RunEndedError) as ended:
        with runner._submission() as run:
            run.request_hash, run.request_id = REQUEST_TX, request_id
            runner._run = None
            raise error
    added = (RUN_ENDED_REQUEST.format(request_id=41, request_hash=REQUEST_TX) if request_id is not None
             else RUN_ENDED_REQUEST_SENT.format(request_hash=REQUEST_TX))
    assert str(ended.value) == RUN_ENDED + added
    assert (ended.value.request_id, ended.value.request_hash) == (request_id, REQUEST_TX)
    assert ended.value.__cause__ is error
    assert "runner.cancel_request(id)" in str(ended.value) and "list_sessions()" in str(ended.value)


def test_a_submission_close_ended_before_its_request_raises_as_it_did():
    runner = EthernityCloudRunner(*AMOY)
    refused = RunEndedError(RUN_ENDED)
    with pytest.raises(RunEndedError) as ended:
        with runner._submission():
            runner._run = None
            raise refused
    assert ended.value is refused and ended.value.request_id is None


# ---- run(), run_session() and attach_session() on a runner without a contract ----

UNCONNECTED_CALLS = {
    "run()": lambda runner: runner.run(RESOURCES, SECURELOCK, "v3", "code"),
    "run_session()": lambda runner: runner.run_session(RESOURCES, SECURELOCK, "v3", "code"),
    "attach_session()": lambda runner: runner.attach_session(ORDER),
}


@pytest.mark.parametrize("closed", [True, False], ids=["closed", "never connected"])
@pytest.mark.parametrize("call", list(UNCONNECTED_CALLS))
def test_a_runner_without_a_contract_refuses_a_run_and_a_session_before_anything(chain, call, closed):
    runner = _runner(AMOY, connect=closed)
    if closed:
        runner.close()
    del chain.log[:]
    with pytest.raises(RuntimeError) as refused:
        UNCONNECTED_CALLS[call](runner)
    assert str(refused.value) == NOT_CONNECTED.format(call=call)
    assert runner.task_thread is None and runner.running is False
    assert chain.log == []
    assert not runner._run_lock.locked()
