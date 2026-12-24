"""A read that reverts, over a stand-in chain with the release's contracts
(runner_world.py) whose PoX reverts a read of a request or an order it does
not hold: a read of an id the caller passed (cancel_request, attach_task,
terminate_order, reclaim) ends its call at once with the PoX's reason
(chain_reads.ReadReverted) where the revert carries a reason and its block
is not below a head the call already read; a revert at a block below such a
head, and a read the RPC does not serve, are made again."""
import pytest
import requests
from eth_abi import encode
from eth_utils import keccak
from web3.exceptions import ContractLogicError

import test_order_end as order_end
import test_result_wait as wait
from chain_standin import node_result
from ethernity_cloud_runner_py.chain_reads import ChainReads, ReadReverted, revert_reason
from ethernity_cloud_runner_py.runner import CHAIN_POLL_SECONDS
from result_standin import stored_of
from runner_world import POX, world


@pytest.fixture(autouse=True)
def folders(monkeypatch, tmp_path):
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))
    monkeypatch.setenv("ETHERNITY_CLOUD_HELD_DIR", str(tmp_path / "held"))


def _selector(signature):
    return "0x" + keccak(text=signature)[:4].hex()


def _unserved_once(w, signature):
    """A call hook under which the first eth_call of `signature` is not served (an HTTP 429); the list it
    returns holds that call once it is made."""
    missed = []

    def hook(method, tx):
        data = tx.get("data") or tx.get("input") or ""
        if method == "eth_call" and data.startswith(_selector(signature)) and not missed:
            missed.append(data)
            raise requests.exceptions.HTTPError("429 Client Error: Too Many Requests for url: RPC")

    w.chain.call_hooks.append(hook)
    return missed


def test_cancel_request_of_an_id_the_pox_does_not_hold_ends_with_its_reason_and_sends_nothing(monkeypatch):
    w = world(monkeypatch)
    with pytest.raises(ReadReverted) as reverted:
        w.runner.cancel_request(99)
    assert reverted.value.reason == "The request id does not exist"
    assert str(reverted.value) == (f"The contract reverts the read at block {reverted.value.block}: The request id "
                                   "does not exist. Nothing was sent.")
    assert reverted.value.block == w.chain.head and w.chain.sent == []


@pytest.mark.parametrize("call", ["terminate_order", "reclaim"])
def test_an_order_the_pox_does_not_hold_ends_terminate_order_and_reclaim_with_its_reason(monkeypatch, call):
    w = world(monkeypatch)
    with pytest.raises(ReadReverted) as reverted:
        getattr(w.runner, call)(77)
    assert reverted.value.reason == "The order id does not exist" and w.chain.sent == []


def test_attach_task_of_an_id_the_pox_does_not_hold_ends_with_its_reason(monkeypatch):
    w = world(monkeypatch)
    with pytest.raises(ReadReverted) as reverted:
        w.runner.attach_task(77)
    assert reverted.value.reason == "The order id does not exist"
    with pytest.raises(ReadReverted) as reverted:
        w.runner.attach_task(request_id=99)
    assert reverted.value.reason == "The request id does not exist"
    assert w.chain.sent == [] and not w.runner.is_running()


def test_a_read_the_rpc_does_not_serve_is_made_again(monkeypatch):
    w, endpoints, keys, request_id, order_id = order_end._attachable(monkeypatch)
    w.pox.orders[order_id]["status"], w.pox.requests[request_id]["status"] = 3, 0
    w.chain.mine()
    missed = _unserved_once(w, "getDORequestStamp(uint256)")
    assert w.runner.cancel_request(request_id) is True
    assert len(missed) == 1 and w.pox.requests[request_id]["status"] == 2


def test_in_a_run_a_revert_at_a_block_below_a_head_it_read_is_made_again(monkeypatch):
    """attach_task of an order placed in block P: its first read of the order at the head is not served; the
    next head is a replica's below P, whose read of the order reverts; the read is made again at the head."""
    w, endpoints, keys, request_id, order_id = order_end._attachable(monkeypatch, approved=True)
    placed = next(block["number"] for block in w.chain.blocks if len(block["state"][POX.lower()].orders) > order_id)
    stored, result_txt, cid = stored_of(keys, order_id, wait.CHAIN, POX)
    endpoints.served[wait.API][cid] = (200, result_txt)
    node_result(w.chain, POX, wait.NODE, order_id, stored, task_wallet=wait.NODE)
    w.chain.mine()
    w.chain.replicas[1].frozen = placed - 1
    missed = _unserved_once(w, "_getOrder(uint256)")
    turns = iter([0, 0, 1, 1])
    w.chain.route = lambda method: next(turns, 0)
    del w.chain.served[:]
    slept = len(w.clock.slept)
    result = w.runner.attach_task(order_id)
    assert result["value"] == "Hello, World!" and len(missed) == 1
    assert w.chain.served[:4] == [("eth_getBlockByNumber", 0), ("eth_call", 0), ("eth_getBlockByNumber", 1),
                                  ("eth_call", 1)]
    assert w.clock.slept[slept:slept + 2] == [CHAIN_POLL_SECONDS, CHAIN_POLL_SECONDS]


def test_the_contracts_answer_is_a_revert_with_a_reason_at_a_block_not_below_the_highest_head():
    def revert(reason, block, data=None):
        error = ContractLogicError(f"execution reverted: {reason}",
                                   data=data or "0x08c379a0" + encode(["string"], [reason]).hex())
        error.read_block = block
        return error

    reads = ChainReads(None)
    reads.highest = 40
    assert reads.reverted(revert("The order id does not exist", 40)).reason == "The order id does not exist"
    assert reads.reverted(revert("The order id does not exist", 41)).block == 41
    assert reads.reverted(revert("The order id does not exist", 39)) is None
    assert reads.reverted(revert("", 40)) is None
    assert reads.reverted(revert("x", 40, data="0x4e487b71" + "00" * 31 + "11")) is None
    assert reads.reverted(requests.exceptions.HTTPError("429")) is None
    assert revert_reason(revert("a reason", 1, data="Reverted 0x08c379a0" + encode(["string"], ["a reason"]).hex()))\
        == "a reason"
