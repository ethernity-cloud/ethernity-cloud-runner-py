"""What get_state() gives where a run begins and where it ends: run() and
run_session() begin, once their refusals have passed, from the status
RUNNING and the progress INIT, as a first run does, with no last error, no
result and no event of the run before; a refused run() changes nothing of
the state; a run_session() that raises once it has begun leaves the status
ERROR with the error's text; close() with nothing at work ends SUCCESS and
leaves the last error. The contracts, the provider that keeps every read and
transaction and the steps of a run after its request are test_set_network.py's
(no chain)."""
import threading

import pytest

from ethernity_cloud_runner_py.request_terms import TermsRefused
from ethernity_cloud_runner_py.runner import NO_STORAGE, NOT_CONNECTED

from test_set_network import (  # noqa: F401 (chain is the fixture the cases ask for)
    AMOY, ORDER, RESOURCES, SECURELOCK, _run, _runner, chain, in_session)

SUBMISSION = ["INIT", "CREATED", "ORDER_PLACED", "IN_PROGRESS", "FINISHED"]
# What get_state() and get_result() give where a run begins: (status, progress, last_error, the result).
BEGUN = ("RUNNING", "INIT", None, None)


def _begun(runner):
    state = runner.get_state()
    return state["status"], state["progress"], state["last_error"], runner.get_result()


def _after_a_run():
    """A runner on POLYGON AMOY whose run ended with a result."""
    runner = _runner(AMOY)
    _run(runner)
    state = runner.get_state()
    assert (state["status"], state["progress"], state["processed_events"]) == ("SUCCESS", "FINISHED", SUBMISSION)
    assert runner.get_result() is not None
    return runner


def _held_before_its_first_event(runner):
    """The runner's next run() is held before its thread takes its first event: (held, release)."""
    held, release = threading.Event(), threading.Event()
    taken = runner._next_event

    def next_event():
        held.set()
        release.wait(10)
        return taken()

    runner._next_event = next_event
    return held, release


def test_a_second_run_held_before_its_first_event_begins_as_a_first_run(chain):
    runner = _after_a_run()
    held, release = _held_before_its_first_event(runner)
    runner.run(RESOURCES, SECURELOCK, "v3", "code")
    try:
        assert held.wait(10)
        assert _begun(runner) == BEGUN
        state = runner.get_state()
        assert (state["processed_events"], state["remaining_events"]) == ([], SUBMISSION)
    finally:
        release.set()
        runner.task_thread.join(10)
    assert runner.get_state()["status"] == "SUCCESS"


def test_run_session_after_a_run_begins_as_a_first_run_and_keeps_no_result_of_the_runners(chain):
    in_session(chain)
    runner = _after_a_run()
    seen = []
    waited = runner.check_order_for_task

    def check_order_for_task():
        state = runner.get_state()
        seen.append((_begun(runner), state["processed_events"], state["remaining_events"]))
        return waited()

    runner.check_order_for_task = check_order_for_task
    session = runner.run_session(RESOURCES, SECURELOCK, "v3", "code")
    assert session.order_id == ORDER
    assert seen == [(BEGUN, [], [])]
    state = runner.get_state()
    assert (_begun(runner), state["processed_events"], state["remaining_events"]) == (BEGUN, [], [])


@pytest.mark.parametrize("refusal", ["running", "not connected", "no storage"])
def test_a_refused_run_leaves_the_state_of_the_run_before_as_it_was(chain, refusal):
    runner = _after_a_run()
    before = (dict(runner.get_state()), runner.get_result())
    if refusal == "running":
        runner.running = True
        told = "A task is already running."
    elif refusal == "not connected":
        runner.contract = None
        told = NOT_CONNECTED.format(call="run()")
    else:
        runner.ipfs_client = None
        told = NO_STORAGE
    with pytest.raises(RuntimeError) as refused:
        runner.run(RESOURCES, SECURELOCK, "v3", "code")
    assert str(refused.value) == told
    assert (runner.get_state(), runner.get_result()) == before


def test_run_session_that_raises_once_it_has_begun_leaves_error_with_the_errors_text(chain):
    runner = _after_a_run()

    def refused(session):
        raise TermsRefused("the test's terms are refused")

    runner._check_terms = refused
    with pytest.raises(TermsRefused) as raised:
        runner.run_session(RESOURCES, SECURELOCK, "v3", "code")
    state = runner.get_state()
    assert (state["status"], state["progress"], state["last_error"], runner.get_result()) == (
        "ERROR", "INIT", str(raised.value), None)
    assert str(raised.value) == "the test's terms are refused. Nothing was sent."
    assert runner.is_running() is False


def test_close_with_nothing_at_work_ends_success_and_leaves_the_last_error(chain):
    runner = _after_a_run()
    runner.last_error = "the last run's error"
    runner.close()
    assert (runner.get_state()["status"], runner.last_error) == ("SUCCESS", "the last run's error")
