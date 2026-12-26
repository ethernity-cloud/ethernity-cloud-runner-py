"""attach_session and list_sessions: a session order of this wallet taken up by
a runner that made none of it, from the chain alone and with no securelock
named; its request read from its strings in their block, a session's by
getDORequestImages; the trustedzone build its start verifies under, the
newest first and then the name's list from its first, whose key set its
inputs are sealed to; its handles the order's input rows; an OPEN order
approved, and no other order where it ends unapproved, one too near its end
rejected and its request cancelled (told booked where a node placed an order
on it first; given its handle where another sender approved it first), or,
with approve=False, taken up unapproved, its handle sending nothing until the
order is approved; keys not held refused with the call that serves the
order; the sessions the wallet's listed requests name. The chain is the stand-in
(session_world.py), its registry and key store key-set.json's."""
import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from ethernity_cloud_runner_py.chain_reads import ReadReverted
from ethernity_cloud_runner_py.result_keys import FileKeyStore
from ethernity_cloud_runner_py.request_terms import REQUEST_BOOKED
from ethernity_cloud_runner_py.runner import (ENDED_STANDS, ENDED_UNAPPROVED, NOT_APPROVED, OPEN_REQUEST,
                                              OPEN_TASK_REQUEST, RECOVER, RECOVER_TASK, TOO_NEAR_BOOKED, NoNodeError,
                                              RequestError)
from ethernity_cloud_runner_py.session import CLOSE_BILLS, WAITS_FOR_APPROVAL, SessionError
from runner_world import COMPOSE, SECURELOCK_TREE, TRUSTEDZONE, TRUSTEDZONE_TREE, WALLET
from session_world import CHALLENGE_CID, gate, input_rows, session_world
from suite2_reference import hexbytes, spec

BUILD_A = "QmTrustedzoneBuildA"


def _other_pem():
    return ec.generate_private_key(ec.SECP384R1()).public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode("ascii")


def _attaching(monkeypatch, tmp_path, status=1, keys=True, newest=None, builds=None):
    """The world of order 7's session, its start of the vectors landed where the order is PROCESSING, whose runner
    made none of it and whose key ring holds the request's keys where `keys`; the registry's newest build of the
    trustedzone is `newest` ((tree, certificate); the vectors' key under TRUSTEDZONE_TREE by default) and its
    list `builds`."""
    sr = spec("session-rows.json")
    key_pem = spec("capability-record.json")["trustedzoneKey"]["publicKeyPem"]
    w = session_world(monkeypatch, sr, key_pem, status=status, create=False)
    tree, certificate = newest or (TRUSTEDZONE_TREE, key_pem)
    w.registry.trustedzones[TRUSTEDZONE] = (tree, certificate, COMPOSE)
    w.registry.builds[TRUSTEDZONE] = list(builds or [])
    gate(w, spec("key-set.json"), [TRUSTEDZONE_TREE, BUILD_A])
    w.runner.set_key_store(FileKeyStore(str(tmp_path / "keys"), seal="none"))
    if keys:
        w.runner.key_ring.keep(CHALLENGE_CID, w.keys)
    if status == 1:
        w.start()
    w.mine()
    w.key_pem = key_pem
    return w


def _bills(w):
    """The lines of CLOSE_BILLS the runner told, (level, message)."""
    return [record for record in w.logged.records if record[1].startswith("A paying verdict without a bound bills")]


def test_attach_session_of_an_order_that_is_processing_tells_how_it_is_billed_once(monkeypatch, tmp_path):
    w = _attaching(monkeypatch, tmp_path)
    session = w.runner.attach_session(w.order_id)
    assert _bills(w) == [("WARNING", CLOSE_BILLS.format(order=w.order_id, hours=session.duration_hours))]
    assert session.duration_hours == 1 and w.chain.sent == []


def test_attach_session_of_an_order_that_has_ended_tells_no_bill_and_sends_nothing(monkeypatch, tmp_path):
    w = _attaching(monkeypatch, tmp_path)
    w.terminate()
    w.result(b"v3:the stored result")
    w.mine()
    session = w.runner.attach_session(w.order_id)
    assert session.order_id == w.order_id and session in w.runner._sessions
    assert _bills(w) == [] and w.chain.sent == []


def test_a_runner_that_made_none_of_a_session_takes_it_up_reads_its_rows_and_sends_an_input(monkeypatch, tmp_path):
    w = _attaching(monkeypatch, tmp_path)
    session = w.runner.attach_session(w.order_id)
    assert session in w.runner._sessions and w.runner.is_running()
    assert session._contract is w.runner.contract and session._securelock_hash == SECURELOCK_TREE
    w.output(w.row(0, 0))
    w.mine()
    handle = session.send_input("taken up")
    assert handle == {"order_id": w.order_id, "position": 0}
    assert session.wait_output(handle, 60)["position"] == 0
    assert session.handles() == [handle]
    assert session._build.hash == TRUSTEDZONE_TREE
    assert input_rows(w)[0][0] == 0x03 and w.kubo.added[0][12] == 0x04


def test_the_handles_of_a_session_taken_up_are_the_input_rows_the_order_holds_its_close_rows_but(monkeypatch,
                                                                                                tmp_path):
    w = _attaching(monkeypatch, tmp_path)
    v = w.sr["suite2Outputs"]["answers"]["vectors"]
    for row in v["rows"]:
        w.input(hexbytes(row["row"]))
    w.input(hexbytes(next(c for c in w.sr["suite2Inputs"]["accepted"] if c["name"] == "close")["row"]))
    w.mine()
    session = w.runner.attach_session(w.order_id)
    assert session.handles() == [{"order_id": row["handle"]["orderId"], "position": row["handle"]["position"]}
                                 for row in v["rows"]]


def test_a_build_registered_under_the_name_while_the_session_runs_is_taken_where_the_start_verifies_under_it(
        monkeypatch, tmp_path):
    other = _other_pem()
    w = _attaching(monkeypatch, tmp_path, newest=(TRUSTEDZONE_TREE, other),
                   builds=[(BUILD_A, spec("capability-record.json")["trustedzoneKey"]["publicKeyPem"]),
                           (TRUSTEDZONE_TREE, other)])
    session = w.runner.attach_session(w.order_id)
    handle = session.send_input("sealed for the build of the start")
    assert session.start.task_wallet.lower() == w.sr["session"]["taskWallet"]
    assert (session._build.hash, session._build.certificate) == (BUILD_A, w.key_pem)
    assert handle == {"order_id": w.order_id, "position": 0}
    assert len(w.kubo.added) == 1 and w.kubo.added[0][12] == 0x04
    assert (f"Session: task wallet attested by the trustedzone {TRUSTEDZONE} build {BUILD_A}: "
            in w.logged.texts())


def test_a_start_that_verifies_under_no_build_of_the_name_is_refused(monkeypatch, tmp_path):
    other = _other_pem()
    w = _attaching(monkeypatch, tmp_path, newest=(TRUSTEDZONE_TREE, other), builds=[(TRUSTEDZONE_TREE, other)])
    session = w.runner.attach_session(w.order_id)
    assert session.poll_outputs() == []
    assert session.start_refusal == "der"


def test_an_order_of_another_wallet_a_request_of_no_session_and_keys_not_held_are_refused(monkeypatch, tmp_path):
    w = _attaching(monkeypatch, tmp_path, keys=False)
    with pytest.raises(RequestError) as refused:
        w.runner.attach_session(w.order_id)
    assert str(refused.value).startswith("The keys of request 0 are not in ")
    with pytest.raises(ValueError) as refused:
        w.runner.attach_session(0)
    assert str(refused.value) == f"Order 0 is not of this wallet ({WALLET})."
    w.pox.requests[0]["session"] = False
    w.mine()
    with pytest.raises(ValueError) as refused:
        w.runner.attach_session(w.order_id)
    assert str(refused.value) == f"Order {w.order_id} is not a session's: its request 0 names no session."
    with pytest.raises(ReadReverted) as reverted:
        w.runner.attach_session(99)
    assert reverted.value.reason == "The order id does not exist"
    assert w.runner._sessions == [] and not w.runner.is_running()
    assert w.pox.orders[w.order_id]["status"] == 1


def test_an_open_order_is_approved_and_one_too_near_its_end_is_rejected_and_its_request_cancelled(monkeypatch,
                                                                                                  tmp_path):
    w = _attaching(monkeypatch, tmp_path, status=0)
    session = w.runner.attach_session(w.order_id)
    assert w.pox.orders[w.order_id]["status"] == 1 and w.pox.orders[w.order_id]["approved_at"]
    assert session.order_id == w.order_id

    near = _attaching(monkeypatch, tmp_path, status=0)
    near.mine(2600)
    with pytest.raises(NoNodeError) as refused:
        near.runner.attach_session(near.order_id)
    assert str(refused.value) == (f"Order {near.order_id} ends too near to run: it is rejected, and request 0 was "
                                  "cancelled; its escrow is in your balance inside the PoX.")
    assert near.pox.orders[near.order_id]["outcome"] == 4 and near.pox.requests[0]["status"] == 2


def _sent(w):
    """(function name, its first argument) of each transaction the wallet sent."""
    sent = []
    for transaction_hash in dict.fromkeys(w.chain.sent):
        data = bytes(w.chain.transactions[transaction_hash]["data"])
        sent.append((w.chain.functions[data[:4]]["name"], int.from_bytes(data[4:36], "big")))
    return sent


def _on_first_send(w, action):
    """`action()` once, when the wallet's first transaction is handed to the node, before the block that takes
    it."""
    done = []

    def hook(transaction_hash, handed):
        if not done and handed == 0:
            done.append(transaction_hash)
            action()

    w.chain.send_hooks.append(hook)


def test_an_open_order_that_ends_unapproved_is_not_replaced_by_another_nodes_order(monkeypatch, tmp_path):
    """Order 7 is rejected by its node and another node's order 8 placed on its request as the call's approval
    is handed over: the approval reverts, order 8 is not approved, no handle is made, and the RequestError names
    the request and the order placed."""
    w = _attaching(monkeypatch, tmp_path, status=0)
    other = "0x" + "66" * 20

    def ended_and_placed():
        now = w.chain.blocks[-1]["timestamp"]
        w.pox.orders[w.order_id].update(status=3, outcome=4)
        w.pox.orders.append({"owner": WALLET, "node": other, "request": 0, "status": 0, "placed_at": now,
                             "approved_at": 0, "start_timeout": 900, "outcome": 0})
        w.pox.requests[0].update(status=1, order=len(w.pox.orders) - 1)

    _on_first_send(w, ended_and_placed)
    with pytest.raises(RequestError) as refused:
        w.runner.attach_session(w.order_id)
    placed = w.order_id + 1
    assert not isinstance(refused.value, NoNodeError)
    assert (refused.value.do_request_id, refused.value.order_id) == (0, w.order_id)
    assert str(refused.value) == ENDED_UNAPPROVED.format(order=w.order_id, block=_block_of(refused.value),
                                                         id=0) + ENDED_STANDS[REQUEST_BOOKED].format(id=0, placed=placed)
    assert f"attach_session({placed})" in str(refused.value)
    assert _sent(w) == [("_approveOrder", w.order_id)]
    assert w.pox.orders[placed]["status"] == 0 and w.runner._sessions == [] and not w.runner.is_running()


def _block_of(error):
    return int(str(error).split("At block ")[1].split(" ")[0])


def test_an_order_too_near_its_end_whose_request_a_node_books_before_the_cancel_is_told_rejected_and_booked(
        monkeypatch, tmp_path):
    """A node places order 8 on the request in the block of the rejection, after it: the cancel is refused at its
    estimate and nothing more is sent, and the RequestError says the order was rejected and names the order
    placed, and not that the request was cancelled."""
    w = _attaching(monkeypatch, tmp_path, status=0)
    w.mine(2600)
    other = "0x" + "66" * 20
    _on_first_send(w, lambda: w.chain.actions.append((w.pox_address, other, "place", (other, 0))))
    with pytest.raises(RequestError) as refused:
        w.runner.attach_session(w.order_id)
    placed = w.order_id + 1
    assert not isinstance(refused.value, NoNodeError)
    assert str(refused.value) == TOO_NEAR_BOOKED.format(order=w.order_id, id=0, placed=placed,
                                                        call="attach_session")
    assert "rejected" in str(refused.value) and f"attach_session({placed})" in str(refused.value)
    assert "was cancelled" not in str(refused.value) and "balance" not in str(refused.value)
    assert (refused.value.do_request_id, refused.value.order_id) == (0, w.order_id)
    assert w.pox.orders[w.order_id]["outcome"] == 4 and w.pox.requests[0]["status"] == 1
    assert _sent(w) == [("rejectOrder", w.order_id)]
    assert w.pox.orders[placed]["status"] == 0 and w.runner._sessions == []


def test_an_order_too_near_its_end_another_sender_approves_before_the_rejection_gets_its_handle(monkeypatch,
                                                                                                tmp_path):
    """Order 7 is approved by another sender as the rejection is handed over: the rejection reverts, nothing is
    cancelled, the handle is made, and no line says the order was rejected."""
    w = _attaching(monkeypatch, tmp_path, status=0)
    w.mine(2600)
    _on_first_send(w, lambda: w.pox.orders[w.order_id].update(status=1, approved_at=w.chain.blocks[-1]["timestamp"]))
    session = w.runner.attach_session(w.order_id)
    assert session.order_id == w.order_id and session in w.runner._sessions
    assert [name for name, _ in _sent(w)] == ["rejectOrder"]
    assert w.pox.requests[0]["status"] == 1 and w.pox.orders[w.order_id]["outcome"] == 0
    assert "is rejected" not in w.logged.texts() and "was cancelled" not in w.logged.texts()


def test_attach_session_without_approving_takes_an_open_order_up_and_its_handle_sends_once_it_is_approved(
        monkeypatch, tmp_path):
    w = _attaching(monkeypatch, tmp_path, status=0)
    session = w.runner.attach_session(w.order_id, approve=False)
    order = w.pox.orders[w.order_id]
    assert (order["status"], order["approved_at"], w.pox.requests[0]["status"]) == (0, 0, 1)
    assert w.chain.sent == [] and session in w.runner._sessions
    assert NOT_APPROVED.format(order=w.order_id) in w.logged.texts().split("\n")
    assert _bills(w) == []
    assert NOT_APPROVED.format(order=w.order_id) == (
        f"Order {w.order_id} waits for its approval and was not approved: its handle sends nothing until the order "
        f"is approved, which attach_session({w.order_id}) does.")
    status = session.get_status()
    assert (status["order_id"], status["running"], status["session_status"]) == (w.order_id, False, 0)
    with pytest.raises(SessionError) as waiting:
        session.send_input("before the approval")
    assert str(waiting.value) == WAITS_FOR_APPROVAL.format(order=w.order_id) == (
        f"Order {w.order_id} waits for its approval: nothing was sent. attach_session({w.order_id}) approves it.")
    assert w.chain.sent == [] and w.kubo.added == []
    order.update(status=1, approved_at=w.chain.blocks[-1]["timestamp"])
    w.start()
    w.mine()
    handle = session.send_input("after the approval")
    assert handle == {"order_id": w.order_id, "position": 0}
    assert session.approved_at == order["approved_at"] and session.start_deadline == order["approved_at"] + 901


def test_attach_session_with_its_default_approves_an_open_order(monkeypatch, tmp_path):
    """The order approved, CLOSE_BILLS is told once, after the line that the order is approved."""
    w = _attaching(monkeypatch, tmp_path, status=0)
    session = w.runner.attach_session(w.order_id, approve=True)
    assert w.pox.orders[w.order_id]["status"] == 1
    assert NOT_APPROVED.format(order=w.order_id) not in w.logged.texts()
    bills = CLOSE_BILLS.format(order=w.order_id, hours=session.duration_hours)
    assert _bills(w) == [("WARNING", bills)]
    messages = [message for _, message in w.logged.records]
    assert messages.index(bills) > messages.index(f"Order {w.order_id} is approved.")


def test_an_open_order_another_sender_approves_and_that_ends_before_the_next_read_gets_its_handle_and_no_bill(
        monkeypatch, tmp_path):
    """Order 7 is approved by another sender and ends with its result as the call's approval is handed over: the
    approval reverts, the next read holds the order ended with its approval time, its handle is made and no
    CLOSE_BILLS is told."""
    w = _attaching(monkeypatch, tmp_path, status=0)

    def approved_and_ended():
        now = w.chain.blocks[-1]["timestamp"]
        w.pox.orders[w.order_id].update(status=2, approved_at=now, result_at=now, result_block=w.chain.head)

    _on_first_send(w, approved_and_ended)
    session = w.runner.attach_session(w.order_id)
    assert session.order_id == w.order_id and session in w.runner._sessions
    assert _sent(w) == [("_approveOrder", w.order_id)]
    assert f"Order {w.order_id} is approved." in w.logged.texts().split("\n")
    assert _bills(w) == []


@pytest.mark.parametrize("stands", ["open", "processing", "ended"])
def test_keys_not_held_names_the_call_that_serves_the_session_order(monkeypatch, tmp_path, stands):
    w = _attaching(monkeypatch, tmp_path, status=0 if stands == "open" else 1, keys=False)
    if stands == "ended":
        w.terminate()
        w.result(b"v3:the stored result")
        w.mine()
    with pytest.raises(RequestError) as refused:
        w.runner.attach_session(w.order_id)
    ends = {"open": ", or cancel_request(0)", "processing": f", or terminate_order({w.order_id})", "ended": ""}
    assert str(refused.value) == (f"The keys of request 0 are not in {w.runner.key_store.location()}: its result "
                                  f"could not be opened. Attach where they are{ends[stands]}.")
    assert w.chain.sent == [] and w.runner._sessions == []


def test_list_sessions_names_a_sessions_request_once_its_order_is_approved_and_runs(monkeypatch, tmp_path):
    """An OPEN order of a session's request: list_requests names it with its order's status 0, and
    list_sessions does not; once the order is approved, list_sessions names it, as RECOVER says."""
    w = _attaching(monkeypatch, tmp_path, status=0)
    [entry] = w.runner.list_requests()
    assert (entry["do_request_id"], entry["order_id"], entry["order_status"], entry["session"]) == (
        0, w.order_id, 0, True)
    assert w.runner.list_sessions() == []
    assert "list_sessions() names the order once it is approved and runs" in RECOVER
    w.pox.orders[w.order_id].update(status=1, approved_at=w.chain.blocks[-1]["timestamp"])
    w.mine()
    assert [e["order_id"] for e in w.runner.list_sessions()] == [w.order_id]


def test_a_sessions_request_and_a_tasks_request_each_tell_the_call_that_serves_its_order():
    """RECOVER, a session's request (the RequestError run_session() raises, a session submission close()
    ended), names attach_session; RECOVER_TASK, a task's request (run()'s last_error), names attach_task."""
    assert RECOVER == ("on a connected runner of the same network and wallet, runner.cancel_request(id) returns the "
                       "escrow while no order of the request runs; once a node has placed an order on it, "
                       "list_requests() names the request with its order and the order's status, "
                       "attach_session(order_id) approves the order and gives a handle that closes it, and "
                       "list_sessions() names the order once it is approved and runs.")
    assert RECOVER_TASK == ("on a connected runner of the same network and wallet, runner.cancel_request(id) returns "
                            "the escrow while no order of the request runs; once a node has placed an order on it, "
                            "list_requests() names the request with its order and the order's status, and "
                            "attach_task(order_id) goes on with the task and answers its result.")
    assert OPEN_REQUEST.format(id=3) == " Request 3 holds its escrow: " + RECOVER
    assert OPEN_TASK_REQUEST.format(id=3) == " Request 3 holds its escrow: " + RECOVER_TASK


def test_list_sessions_names_the_wallets_session_requests_whose_order_is_processing(monkeypatch, tmp_path):
    w = _attaching(monkeypatch, tmp_path)
    listed = w.runner.list_sessions()
    assert [(e["do_request_id"], e["order_id"], e["session"], e["order_status"], e["keys_held"]) for e in listed] == [
        (0, w.order_id, True, 1, True)]
    assert json.loads(json.dumps(listed)) == listed
    w.terminate()
    w.result(b"v3:the stored result")
    w.mine()
    assert w.runner.list_sessions() == []
    assert w.runner.list_sessions(hours=1) == []
