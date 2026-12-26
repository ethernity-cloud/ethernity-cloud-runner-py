"""The inputs a suite-2 session writes: each sealed to the trustedzone's
suite-2 key as an envelope of kind 0x04 naming the order, added to the
caller's own IPFS API under the CID the runner gives its bytes before its row
is sent, and its input row of version 2 (114 bytes, 0x03, the seq the
enclave expects, the order, the checksum of its plaintext, the input row's
digest at its seq, the pointer of its sealed object and the tag under the
order's proof key and the start's task wallet) sent through the handle's
sender; the handle the order and the row's
position; what refuses an input before anything is sent. The chain is the
stand-in (session_world.py), its PoX's addInput the contract's, which refuses
a row whose first byte is 0x02 that is not the order's close row ("close row
invalid") and closes the session's inputs at its close row alone, recording
its block's time (orderCloseRowAt); the API is the Kubo stand-in."""
import hashlib
import re
import threading

import pytest

from chain_standin import parameter_set
from ethernity_cloud_runner_py import proof_tags, task_digest
from ethernity_cloud_runner_py.ipfs import StorageRefused, pointer_cid
from ethernity_cloud_runner_py.key_sets import KeySet
from ethernity_cloud_runner_py.request_terms import TermsRefused
from ethernity_cloud_runner_py.runner import SESSION_ROWS_LEAST
from ethernity_cloud_runner_py.sends import Send, SendRefused
from ethernity_cloud_runner_py.session import (DEFAULT_MESSAGE_MAX_BYTES, MAX_SESSION_MESSAGES, NO_INPUT_STORAGE,
                                               SEND_CUTOFF_SECONDS, SESSION_BYTES, SessionError, size_text)
from ethernity_cloud_runner_py.session_rows import input_checksum, input_row
from runner_world import world
from session_world import input_rows, session_world, texts
from suite2_reference import hexbytes, spec


def _session(monkeypatch, admitted=16, start=True, **settings):
    """A session of suite2Session's start, its trustedzone's key set key-set.json's trustedzone image's,
    admitting `admitted` rows."""
    key_set = KeySet(1, hexbytes(spec("key-set.json")["vectors"]["images"]["trustedzone"]["publicKey"]))
    w = session_world(monkeypatch, spec("session-rows.json"),
                      spec("capability-record.json")["trustedzoneKey"]["publicKeyPem"], key_set=key_set,
                      admitted=admitted, **settings)
    if start:
        w.start()
        w.mine()
    return w


def _whole(text):
    return int(text.replace(",", ""))


def test_the_figures_of_a_sessions_inputs_are_the_specifications():
    sr, vw = spec("session-rows.json"), spec("verdict-word.json")
    figures = {figure["name"]: figure for figure in sr["times"]["figures"]}
    assert MAX_SESSION_MESSAGES == figures["maxMessages"]["count"]
    assert SEND_CUTOFF_SECONDS == figures["inputCutoff"]["seconds"]
    assert DEFAULT_MESSAGE_MAX_BYTES == _whole(
        re.search(r"\(([\d,]+) where there is none\)", vw["memberRecords"]["sessionFiles"]["rule"]).group(1))
    assert SESSION_BYTES == _whole(
        re.search(r"beyond ([\d,]+) bytes of the order's inputs together", sr["suite2Inputs"]["served"]).group(1))
    assert SESSION_ROWS_LEAST == 2


def test_an_input_is_sealed_for_its_order_added_under_its_rows_cid_and_written_as_an_input_row_of_version_2(
        monkeypatch):
    w = _session(monkeypatch)
    assert w.session.send_input("hello") == {"order_id": w.order_id, "position": 0}
    assert w.session.send_input("again") == {"order_id": w.order_id, "position": 1}
    rows = input_rows(w)
    files = w.kubo.files()
    for seq, text in ((0, "hello"), (1, "again")):
        row = rows[seq]
        assert len(row) == 114 and row[0] == 0x03
        assert int.from_bytes(row[1:9], "big") == seq and int.from_bytes(row[9:17], "big") == w.order_id
        assert row[17:49] == input_checksum(text.encode("utf-8"), seq, w.key, w.order)
        assert row[17:49] == task_digest.input_row_digest(w.key, w.order, seq, text.encode("utf-8"))
        assert row[17:49] != hashlib.sha256(text.encode("utf-8")).digest()
        assert row[49] == 2
        envelope = files[pointer_cid(2, row[50:82])]
        assert hashlib.sha256(envelope).digest() == row[50:82]
        assert envelope[12] == 0x04 and int.from_bytes(envelope[17:25], "big") == w.order_id
        assert proof_tags.tag_verifies(w.key, proof_tags.input_tag_message(w.order, row), row[82:])
    another = w.make()
    assert another.send_input("third") == {"order_id": w.order_id, "position": 2}
    assert int.from_bytes(input_rows(w)[2][1:9], "big") == 2, "a handle made later writes the seq after the rows"
    assert (f"Session input 0 of order {w.order_id} is its input row 0 ({pointer_cid(2, rows[0][50:82])}).") in texts(w)


def test_an_input_of_260432_bytes_is_one_raw_block_and_one_byte_more_a_tree(monkeypatch):
    w = _session(monkeypatch)
    w.session.send_input("a" * 260432)
    w.session.send_input("a" * 260433)
    assert [row[49] for row in input_rows(w)] == [2, 3]


def test_an_input_sent_before_the_start_waits_for_it(monkeypatch):
    w = _session(monkeypatch, start=False)
    at = w.clock.now + 20
    started = []

    def start_once(now):
        if now >= at and not started:
            started.append(now)
            w.start()

    w.clock.waits.append(start_once)
    assert w.session.send_input("early") == {"order_id": w.order_id, "position": 0}
    assert w.clock.now >= at


def test_two_rows_bought_and_two_inputs_the_second_is_refused_and_the_close_rows_place_kept(monkeypatch):
    w = _session(monkeypatch, admitted=2)
    w.session.send_input("one")
    with pytest.raises(SessionError) as refused:
        w.session.send_input("two")
    assert refused.value.reason == "rows-used"
    assert str(refused.value) == f"Session {w.order_id}: the rows of this purchase are used; nothing was sent."
    assert len(input_rows(w)) == 1


def test_a_row_outside_the_layouts_takes_no_seq_and_the_input_after_it_carries_the_seq_expected(monkeypatch):
    w = _session(monkeypatch)
    w.input(hexbytes(w.sr["session"]["inputs"][0]["row"]))
    w.mine()
    assert w.session.send_input("after") == {"order_id": w.order_id, "position": 1}
    assert int.from_bytes(input_rows(w)[1][1:9], "big") == 0


def test_a_row_of_0x02_that_is_not_the_orders_close_row_is_refused_and_the_close_row_closes_the_inputs(monkeypatch):
    """session-rows.json reading.refused close-short, close-ten-bytes and close-other-order, each sent as an input row
    of the order by its requester through the runner's sender: refused "close row invalid", the session at status
    1 with its input count and head as they stood and no close row's time; a row of 513 bytes whose first byte is
    0x02: "row invalid"; suite2Inputs.accepted close-with-depth then lands, the session at status 2 and
    orderCloseRowAt its block's time."""
    w = _session(monkeypatch)
    pox, order_id = w.pox_contract, w.order_id

    def send(row, effect=lambda block: False):
        return w.runner._sends().send(Send("An input row", lambda: pox.functions.addInput(order_id, row), effect))

    def stands():
        session = pox.functions.sessionOf(order_id).call()
        return int(session[3]), int(session[5]), bytes(session[11]), int(pox.functions.orderCloseRowAt(order_id).call())

    before = stands()
    assert before[0] == 1 and before[3] == 0
    refused = {case["name"]: hexbytes(case["row"]) for case in w.sr["reading"]["refused"]}
    for name in ("close-short", "close-ten-bytes", "close-other-order"):
        assert refused[name][0] == 0x02
        with pytest.raises(SendRefused) as raised:
            send(refused[name])
        assert raised.value.reason == "execution reverted: close row invalid", name
        assert stands() == before, name
    with pytest.raises(SendRefused) as raised:
        send(b"\x02" + int(order_id).to_bytes(8, "big") + bytes(504))
    assert raised.value.reason == "execution reverted: row invalid"
    assert stands() == before and input_rows(w) == []
    close = next(case for case in w.sr["suite2Inputs"]["accepted"] if case["name"] == "close-with-depth")
    landed = send(hexbytes(close["row"]),
                  lambda block: pox.functions.orderCloseRowAt(order_id).call(block_identifier=block) != 0)
    block = int(landed.receipt["blockNumber"])
    status, inputs, _, closed_at = stands()
    assert (status, inputs) == (2, 1) and closed_at == w.chain.blocks[block]["timestamp"]
    assert input_rows(w) == [hexbytes(close["row"])]


def test_a_lost_answer_to_an_inputs_send_leaves_one_row(monkeypatch):
    w = _session(monkeypatch)
    w.chain.lost_answers = 1
    assert w.session.send_input("once") == {"order_id": w.order_id, "position": 0}
    assert len(input_rows(w)) == 1


def test_an_api_that_answers_another_cid_and_one_that_takes_no_add_for_ten_minutes_leave_no_row(monkeypatch):
    w = _session(monkeypatch)
    w.runner.ipfs_client.clock = w.clock
    w.kubo.answers = ["bafkreiaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]
    with pytest.raises(StorageRefused, match="the pointer rule gives them"):
        w.session.send_input("named otherwise")
    w.kubo.answers = [500] * 200
    with pytest.raises(StorageRefused, match="took no add for 600 s"):
        w.session.send_input("not taken")
    assert input_rows(w) == []


def test_an_input_inside_the_last_send_cutoff_seconds_sends_nothing(monkeypatch):
    w = _session(monkeypatch)
    w.mine(w.session.end - SEND_CUTOFF_SECONDS - w.clock.now)
    with pytest.raises(SessionError) as refused:
        w.session.send_input("late")
    assert str(refused.value) == (f"Order {w.order_id} ends at {w.session.end}: an input from "
                                  f"{w.session.end - SEND_CUTOFF_SECONDS} on gets a late notice, and nothing was sent.")
    assert input_rows(w) == [] and w.kubo.added == []


def test_256_inputs_on_the_order_send_nothing_more(monkeypatch):
    w = _session(monkeypatch, admitted=MAX_SESSION_MESSAGES + 4)
    for seq in range(MAX_SESSION_MESSAGES):
        w.input(input_row(seq, input_checksum(b"input %d" % seq, seq, w.key, w.order), 2,
                          hashlib.sha256(b"object %d" % seq).digest(), w.key, w.order))
    w.mine()
    with pytest.raises(SessionError) as refused:
        w.session.send_input("one more")
    assert str(refused.value) == f"The session of order {w.order_id} holds its 256 messages: nothing was sent."
    assert len(input_rows(w)) == MAX_SESSION_MESSAGES


def test_a_message_above_the_message_bound_of_the_set_in_force_and_one_past_session_bytes_are_told_and_sent(
        monkeypatch):
    w = _session(monkeypatch)
    values = list(parameter_set(0, 104_857_600))
    values[30] = 1000
    w.matching.sets = [tuple(values)]
    w.mine()
    w.session.send_input("x" * 2000)
    told = [m for m in texts(w).split("\n") if m.startswith("This message of ")]
    assert told and told[0].endswith("bytes is above the 1000 bytes the validators check: if it does not reach the "
                                     "program, the session is paid for up to its end.")
    w.session._sent_bytes = SESSION_BYTES - 100
    w.session._message_max_bytes = DEFAULT_MESSAGE_MAX_BYTES
    w.session.send_input("y")
    assert [m for m in texts(w).split("\n") if m.startswith("This message of ")][-1].endswith(
        "bytes is above the 100 bytes the validators check: if it does not reach the program, the session is paid "
        "for up to its end.")
    assert len(input_rows(w)) == 2
    assert size_text(10, 100, 5) == ("This message of 10 bytes is above the 5 bytes the validators check: if it does "
                                     "not reach the program, the session is paid for up to its end.")
    assert size_text(10, 100, 50) is None and size_text(10, 100, -3).count("above the 0 bytes") == 1


def test_without_an_ipfs_api_of_the_callers_own_no_input_is_sent(monkeypatch):
    w = _session(monkeypatch)
    w.runner.set_public_intake()
    with pytest.raises(SessionError) as refused:
        w.session.send_input("nowhere")
    assert str(refused.value) == NO_INPUT_STORAGE
    assert input_rows(w) == []


def test_two_threads_sending_at_once_write_two_rows_of_two_seqs(monkeypatch):
    w = _session(monkeypatch)
    handles, start = [], threading.Barrier(2)

    def send(text):
        start.wait(5)
        handles.append(w.session.send_input(text))

    threads = [threading.Thread(target=send, args=(text,)) for text in ("left", "right")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert sorted(handle["position"] for handle in handles) == [0, 1]
    assert sorted(int.from_bytes(row[1:9], "big") for row in input_rows(w)) == [0, 1]


def test_a_sessions_request_of_1_row_an_hour_for_1_hour_is_refused_before_anything_is_read(monkeypatch):
    w = world(monkeypatch)
    served = len(w.chain.served)
    with pytest.raises(TermsRefused) as refused:
        w.runner.run_session({"relays_per_hour": 1}, "my-dapp-securelock", "v3", "code")
    assert str(refused.value) == ("a session's request buys relays_per_hour x its hours rows in each direction, "
                                  "1 x 1 = 1 here, and a session takes 2 at least: an input and the close row. "
                                  "Nothing was sent.")
    assert len(w.chain.served) == served
