"""EthernityCloudSession.wait_output: the output answering one input's handle,
by the row's ack, however many outputs for other inputs arrive around it; a
row that answers no input (ack 0xffffffffffffffff) is given with ack -1 and
answers no handle; a time-out of the caller's, counted on the chain's time,
answers None; a handle is the order and the position of an input row; the
runner's close() ends a wait with the handle's SessionError; the handle's
reads that fail for READS_FAILING_SECONDS are told at WARNING, and once more
when a read answers. The rows are
output rows of version 2 tagged under the proof key of
spec/session-rows.json suite2Session; the chain is the stand-in
(session_world.py)."""
import pytest
import requests
from eth_utils import keccak

from ethernity_cloud_runner_py.runner import WAIT_ANSWERS, WAIT_FAILING
from ethernity_cloud_runner_py.session import SessionError
from session_world import NO_INPUT_ACK, session_world
from suite2_reference import spec


def _started(monkeypatch, **settings):
    """A started session of suite2Session's start whose chain gains, through w.answer(ack), an ok row with no
    object answering input `ack` at the next position."""
    w = session_world(monkeypatch, spec("session-rows.json"),
                      spec("capability-record.json")["trustedzoneKey"]["publicKeyPem"], **settings)
    w.start()
    w.mine()
    positions = iter(range(1000))
    w.answer = lambda ack: w.output(w.row(next(positions), ack))
    return w


@pytest.mark.parametrize("failing, told", [(70, True), (55, False)], ids=["70 s", "55 s"])
def test_a_handles_reads_that_fail_for_60_s_are_told_once_at_warning_and_once_when_a_read_answers(
        monkeypatch, failing, told):
    """The handle's reads of sessionOf are not served for `failing` seconds of the runner's clock, then are;
    the answer lands 80 s after the first failed read."""
    w = _started(monkeypatch)
    started = w.clock.now
    selector = "0x" + keccak(text="sessionOf(uint256)")[:4].hex()

    def unserved(method, tx):
        data = tx.get("data") or tx.get("input") or ""
        if method == "eth_call" and data.startswith(selector) and w.clock.now - started < failing:
            raise requests.exceptions.ReadTimeout("Read timed out. (read timeout=10)")

    answered = []

    def answer(now):
        if now - started >= 80 and not answered:
            answered.append(now)
            w.answer(0)

    w.chain.call_hooks.append(unserved)
    w.clock.waits.append(answer)
    assert w.session.wait_output(w.handle(0), 300)["ack"] == 0
    wait = f"session {w.order_id}"
    lines = [(level, message) for level, message in w.logged.records if message.startswith(f"The reads of {wait}")]
    assert lines == ([("WARNING", WAIT_FAILING.format(wait=wait, seconds=60,
                                                       message="Read timed out. (read timeout=10)")),
                      ("WARNING", WAIT_ANSWERS.format(wait=wait, seconds=70))] if told else [])


def test_the_answer_to_the_input_is_given_and_not_an_earlier_inputs_late_answer(monkeypatch):
    w = _started(monkeypatch)
    for ack in (7, 8, 9):
        w.answer(ack)
    answer = w.session.wait_output(w.handle(9), 60)
    assert (answer["ack"], answer["position"]) == (9, 2)
    assert [output["ack"] for output in w.session.outputs] == [7, 8, 9]


def test_an_answer_that_arrived_during_an_earlier_wait_is_found_without_a_read(monkeypatch):
    w = _started(monkeypatch)
    w.answer(1)
    w.answer(2)
    w.session.wait_output(w.handle(1), 60)
    served = len(w.chain.served)
    assert w.session.wait_output(w.handle(2), 60)["ack"] == 2
    assert len(w.chain.served) == served


def test_no_answer_within_the_time_out_of_chain_time_is_none_and_a_row_answering_no_input_has_ack_minus_1(
        monkeypatch):
    w = _started(monkeypatch)
    w.answer(NO_INPUT_ACK)
    first = w.chain.blocks[-1]["timestamp"]
    assert w.session.wait_output(w.handle(0), 50) is None
    assert w.chain.blocks[-1]["timestamp"] - first >= 50, "the time-out is the chain's"
    assert [(output["ack"], output["row_ack"]) for output in w.session.outputs] == [(-1, str(NO_INPUT_ACK))]


@pytest.mark.parametrize("handle", [0, None, {"order_id": 8, "position": 0}, {"order_id": 7, "position": -1},
                                    {"order_id": 7, "position": 1.5}, {"order_id": 7, "position": True},
                                    {"order_id": 7}])
def test_a_handle_is_the_order_and_the_position_of_an_input_row(monkeypatch, handle):
    w = _started(monkeypatch)
    with pytest.raises(TypeError) as refused:
        w.session.wait_output(handle, 10)
    assert str(refused.value) == ('wait_output takes the handle of an input of order 7, {"order_id", "position"}, '
                                  f"not {handle!r}")


def test_the_runners_close_ends_a_wait_with_the_handles_session_error(monkeypatch):
    w = _started(monkeypatch)
    at = w.clock.now + 30

    def close_once(now):
        if now >= at and w.runner.contract is not None:
            w.runner.close()

    w.clock.waits.append(close_once)
    with pytest.raises(SessionError) as ended:
        w.session.wait_output(w.handle(0), 600)
    assert str(ended.value).startswith("The runner was closed with close(): this handle of a session on BLOXBERG "
                                       "TESTNET sends and reads nothing more.")
    assert w.clock.now >= at
    assert w.session.is_running() is False


def test_wait_outputs_gives_the_outputs_until_count_or_the_time_out_of_chain_time(monkeypatch):
    w = _started(monkeypatch)
    w.answer(0)
    w.answer(1)
    assert [output["ack"] for output in w.session.wait_outputs(2, 60)] == [0, 1]
    first = w.chain.blocks[-1]["timestamp"]
    assert w.session.wait_outputs(1, 30) == []
    assert w.chain.blocks[-1]["timestamp"] - first >= 30
