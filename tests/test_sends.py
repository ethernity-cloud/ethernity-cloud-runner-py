"""sends.Sender over a stand-in chain (tests/chain_standin.py) with two
replicas, a pool and blocks the test's clock makes every five seconds: each
case ends with the number of requests on the chain. The add is the purpose
of most cases: its effect is chain_reads.request_of, the request of the
wallet whose image string names the challenge, judged eight blocks below the
head. A browser wallet's refusal and its answer with neither hash nor
refusal are a JavaScript runner's: this runner always holds the key."""
from types import SimpleNamespace

import pytest
from eth_account import Account

from chain_standin import Chain, Clock, Pox, Replica, Token
from ethernity_cloud_runner_py.chain_reads import ChainReads, Highest, NotHeld, request_of
from ethernity_cloud_runner_py.contract.operation.protocolContract import protocolContract
from ethernity_cloud_runner_py.enums import ECNetwork
from ethernity_cloud_runner_py.errors import RunEndedError
from ethernity_cloud_runner_py.ipfs import cidv1_raw
from ethernity_cloud_runner_py.request_strings import image_string
from ethernity_cloud_runner_py.sends import CHAIN_STILL, NO_RECEIPT, Send, SendRefused, SendReverted, Sender

KEY = "0x" + "11" * 32
WALLET = Account.from_key(KEY).address
POX = ECNetwork.BLOXBERG.TESTNET.PROTOCOL_ADDRESS
TOKEN = ECNetwork.BLOXBERG.TESTNET.TOKEN_ADDRESS
NODE = "0x" + "22" * 20
CID = cidv1_raw(b"the challenge line of the request")
OTHER_CID = cidv1_raw(b"the challenge line of another request")
RESOURCES = (1, 1, 1, 1, 1, 1, 0)


def _world(network=("BLOXBERG", "TESTNET"), contracts=None, chain_id=8995, base_fee=None):
    """A chain with the token and the PoX, the wallet funded and the PoX approved; the protocol contract of
    the wallet on `network` through it, and a Sender told into `told`."""
    clock = Clock()
    chain = Chain(clock, chain_id, base_fee)
    pox = (contracts or {}).get("pox", POX)
    token_address = (contracts or {}).get("token", TOKEN)
    token = chain.deploy(token_address, Token())
    token.balances[WALLET.lower()] = 10 ** 21
    token.allowances[(WALLET.lower(), pox.lower())] = 10 ** 21
    chain.deploy(pox, Pox(token_address))
    chain.mine()
    contract = protocolContract(Account.from_key(KEY), *network, contracts=contracts)
    contract.provider.provider = chain.provider()
    told = []
    world = SimpleNamespace(clock=clock, chain=chain, contract=contract, told=told, pox=pox)
    world.sender = Sender(contract, told.append, clock=clock)
    chain.every = 5
    return world


def _requests(world):
    return len(world.chain.model(world.pox).requests)


def _add(world, cid=CID, contract=None):
    """The add of a request whose image string names `cid`, judged eight blocks below the head."""
    contract = contract or world.contract
    pox = contract.pox_contract
    before = _requests(world)
    reads = ChainReads(contract.get_provider(), world.clock)
    metadata1 = image_string("QmImage", "etny-pynithy-testnet-pox20", "QmCompose", cid)
    return Send("The request", lambda: pox.functions.addDORequestV2(
        RESOURCES, 0, 1, 1, 10 ** 19, 0, 10 ** 18, 0, 0, metadata1, "v4:QmCode:" + "0" * 64, "v4::" + "0" * 64,
        ""), lambda block: request_of(reads, pox, WALLET, cid, before, block), depth=8)


def _ours(world):
    """The distinct transactions the chain was handed."""
    return list(dict.fromkeys(world.chain.sent))


def _receipts_late(world, blocks=10):
    """Every receipt is read from the second replica, which is `blocks` behind the head."""
    world.chain.replicas[1].lag = blocks
    world.chain.route = lambda method: 1 if method == "eth_getTransactionReceipt" else 0


# ---- the cases ----

def test_a_hand_over_answered_by_a_time_out_and_then_by_nonce_too_low_while_the_add_is_mined(monkeypatch):
    world = _world()
    _receipts_late(world)
    world.chain.lost_answers = 1
    landed = world.sender.send(_add(world))
    assert landed.receipt is not None or landed.effect == 0
    assert len(_ours(world)) == 1
    assert len(world.chain.sent) >= 2
    assert "nonce too low" in world.chain.refusals
    assert _requests(world) == 1


def test_a_chain_that_makes_no_block_for_an_hour_tells_chain_still_and_no_receipt_and_sends_once():
    world = _world()
    world.chain.every = None
    start = world.clock.now

    def resume(now):
        if now - start >= 3600 and world.chain.every is None:
            world.chain.every = 5
            world.chain._last_auto = now

    world.clock.waits.append(resume)
    landed = world.sender.send(_add(world))
    assert landed.transaction_hash == _ours(world)[0]
    assert len(_ours(world)) == 1
    assert _requests(world) == 1
    waiting = [text for text in world.told if text.startswith("The request: transaction")]
    still = [text for text in world.told if text.startswith("The chain has made no block")]
    assert waiting[0] == NO_RECEIPT.format(what="The request", hash=_ours(world)[0], s=60)
    assert still[0] == CHAIN_STILL.format(s=180, n=1)
    assert 55 <= len(waiting) <= 61
    assert 50 <= len(still) <= 58


def test_a_wallet_that_replaced_the_transaction_with_a_higher_fee_lands_by_its_effect():
    world = _world()
    _receipts_late(world, blocks=10 ** 6)
    replaced = []

    def replace(transaction_hash, handed):
        if handed == 0 and not replaced:
            replaced.append(transaction_hash)
        return None

    world.chain.send_hooks.append(replace)
    original_mine = world.chain.mine

    def mine(count=1):
        for held_hash, held in list(world.chain.pool.items()):
            if held_hash in replaced:
                # The wallet's other program signed the same call again at a higher fee.
                del world.chain.pool[held_hash]
                world.chain.pool["0x" + "ee" * 32] = dict(held)
        original_mine(count)

    world.chain.mine = mine
    landed = world.sender.send(_add(world))
    assert landed.receipt is None and landed.effect == 0
    assert len(_ours(world)) == 1
    assert _requests(world) == 1


def test_a_transaction_of_another_program_at_the_nonce_is_lost_and_the_add_sent_again_once():
    world = _world()
    _receipts_late(world, blocks=10 ** 6)
    other = protocolContract(Account.from_key(KEY), "BLOXBERG", "TESTNET")
    other.provider.provider = world.chain.provider()
    taken = []

    def take_the_nonce(transaction_hash, handed):
        if not taken:
            taken.append(transaction_hash)
            nonce = world.chain.nonces.get(WALLET.lower(), 0)
            approval = other.token_contract.functions.approve(NODE, 1).build_transaction(
                {"from": WALLET, "nonce": nonce, "gas": 60_000, "gasPrice": 3_000_000, "chainId": 8995})
            signed = Account.sign_transaction(approval, KEY)
            world.chain.pool["0x" + bytes(signed.hash).hex()] = {
                "sender": WALLET.lower(), "nonce": nonce, "to": TOKEN, "data": bytes.fromhex(approval["data"][2:]),
                "max_fee": None, "raw": bytes(signed.raw_transaction)}
            return {"jsonrpc": "2.0", "id": 1, "result": transaction_hash}
        return None

    world.chain.send_hooks.append(take_the_nonce)
    landed = world.sender.send(_add(world))
    assert landed.effect == 0
    assert len(_ours(world)) == 2
    assert _requests(world) == 1


def _no_receipts(world):
    """Every receipt is read from a third replica, which holds no block past the genesis; the other reads
    go to the first two in turn."""
    frozen = Replica()
    frozen.frozen = 0
    world.chain.replicas.append(frozen)
    turns = iter(range(10 ** 9))
    world.chain.route = lambda method: 2 if method == "eth_getTransactionReceipt" else next(turns) % 2


def test_a_lost_answer_judged_by_a_replica_that_lags_decides_nothing():
    world = _world()
    world.chain.replicas[1].lag = 30
    _no_receipts(world)
    landed = world.sender.send(_add(world))
    assert landed.effect == 0
    assert len(_ours(world)) == 1
    assert _requests(world) == 1


def test_a_revert_is_told_with_its_reason():
    world = _world()

    def spend_the_allowance(transaction_hash, handed):
        world.chain.model(TOKEN).allowances.clear()
        return None

    world.chain.send_hooks.append(spend_the_allowance)
    with pytest.raises(SendReverted) as reverted:
        world.sender.send(_add(world))
    assert reverted.value.reason == "execution reverted: token transfer failed"
    assert reverted.value.transaction_hash == _ours(world)[0]
    assert _requests(world) == 0


def test_an_add_whose_estimate_and_call_revert_is_refused_and_nothing_is_sent():
    world = _world()
    world.chain.model(TOKEN).allowances.clear()
    world.chain.mine()
    with pytest.raises(SendRefused) as refused:
        world.sender.send(_add(world))
    assert refused.value.reason == "execution reverted: token transfer failed"
    assert world.chain.sent == []
    assert _requests(world) == 0


def test_close_during_the_wait_ends_it_naming_the_transaction():
    world = _world()
    world.chain.every = None
    ended = []
    world.clock.waits.append(lambda now: ended.append(True) if now >= 1_120 else None)
    world.sender.ended = lambda: bool(ended)
    with pytest.raises(RunEndedError) as stopped:
        world.sender.send(_add(world))
    assert stopped.value.transaction_hash == _ours(world)[0]
    assert len(_ours(world)) == 1
    assert _requests(world) == 0


def test_a_replica_that_answers_every_log_query_empty_while_the_add_is_mined_loses_nothing():
    world = _world()
    world.chain.replicas[1].empty_logs = True
    _no_receipts(world)
    landed = world.sender.send(_add(world))
    assert landed.effect == 0
    assert len(_ours(world)) == 1
    assert _requests(world) == 1


def test_an_estimate_a_replica_behind_reverts_is_made_again_and_the_add_sent_once():
    world = _world()
    world.chain.model(TOKEN).allowances.clear()
    world.chain.mine()
    world.chain.model(TOKEN).allowances[(WALLET.lower(), POX.lower())] = 10 ** 21
    world.chain.mine()
    # The second replica holds the block before the approval.
    world.chain.replicas[1].lag = 1
    world.chain.route = lambda method: 1 if method == "eth_estimateGas" else 0
    landed = world.sender.send(_add(world))
    assert landed.receipt is not None
    assert world.chain.served.count(("eth_estimateGas", 1)) >= 2
    assert len(_ours(world)) == 1
    assert _requests(world) == 1


def test_two_runners_of_one_process_on_one_wallet_take_two_nonces():
    world = _world()
    world.chain.every = None
    for replica in world.chain.replicas:
        replica.hides_pool = True
    second = protocolContract(Account.from_key(KEY), "BLOXBERG", "TESTNET")
    second.provider.provider = world.chain.provider()
    other = Sender(second, world.told.append, clock=world.clock)
    first_open = world.sender._open(_add(world))
    second_open = other._open(_add(world, OTHER_CID, second))
    try:
        assert (first_open.nonce, second_open.nonce) == (0, 1)
    finally:
        world.sender._close(first_open)
        other._close(second_open)
    world.chain.mine()
    assert _requests(world) == 2


def test_another_processes_transaction_holding_the_nonce_in_the_pool_moves_the_add_to_the_next():
    world = _world()
    for replica in world.chain.replicas:
        replica.hides_pool = True
    other = protocolContract(Account.from_key(KEY), "BLOXBERG", "TESTNET")
    approval = other.token_contract.functions.approve(NODE, 1).build_transaction(
        {"from": WALLET, "nonce": 0, "gas": 60_000, "gasPrice": 2_000_000, "chainId": 8995})
    world.contract.get_provider().eth.send_raw_transaction(Account.sign_transaction(approval, KEY).raw_transaction)
    landed = world.sender.send(_add(world))
    assert landed.receipt is not None
    assert world.chain.refusals == ["replacement transaction underpriced"]
    assert world.chain.transactions[landed.transaction_hash]["nonce"] == 1
    assert _requests(world) == 1


def test_a_base_fee_above_the_open_sends_fee_signs_it_again_at_the_same_nonce():
    pox, token = "0x" + "B1" * 20, "0x" + "C1" * 20
    world = _world(("POLYGON", "AMOY"), {"pox": pox, "token": token}, 80002, base_fee=30 * 10 ** 9)
    raised = []

    def raise_the_base_fee(transaction_hash, handed):
        if not raised:
            raised.append(transaction_hash)
            world.chain.base_fee = 100 * 10 ** 9
        return None

    world.chain.send_hooks.append(raise_the_base_fee)
    landed = world.sender.send(_add(world))
    signed = _ours(world)
    assert len(signed) == 2
    nonces = {world.chain.transactions[h]["nonce"] for h in signed}
    assert nonces == {0}
    assert landed.transaction_hash == signed[1]
    assert world.chain.transactions[signed[1]]["max_fee"] >= int(100 * 10 ** 9 * 1.1) + 32 * 10 ** 9
    assert _requests(world) == 1


def test_a_send_of_a_fee_cap_waits_while_the_base_fee_is_above_it_and_is_never_signed_above_it():
    pox, token = "0x" + "B1" * 20, "0x" + "C1" * 20
    world = _world(("POLYGON", "AMOY"), {"pox": pox, "token": token}, 80002, base_fee=50 * 10 ** 9)
    cap = 45 * 10 ** 9
    start = world.clock.now

    def lower(now):
        if now - start >= 60:
            world.chain.base_fee = 40 * 10 ** 9

    world.clock.waits.append(lower)
    world.sender.send(_add(world)._replace(fee_cap=cap))
    [signed] = _ours(world)
    assert world.chain.transactions[signed]["max_fee"] == cap and _requests(world) == 1
    assert world.clock.now - start >= 60


def test_a_legacy_gas_price_above_a_sends_fee_cap_is_refused_and_nothing_is_sent():
    world = _world()
    with pytest.raises(SendRefused) as refused:
        world.sender.send(_add(world)._replace(fee_cap=1))
    assert "above the order's cap of 1 wei" in refused.value.reason and _ours(world) == []


def test_a_send_that_is_not_sent_again_ends_lost_with_one_transaction():
    world = _world()
    _receipts_late(world, blocks=10 ** 6)
    other = protocolContract(Account.from_key(KEY), "BLOXBERG", "TESTNET")
    other.provider.provider = world.chain.provider()
    taken = []

    def take_the_nonce(transaction_hash, handed):
        if not taken:
            taken.append(transaction_hash)
            nonce = world.chain.nonces.get(WALLET.lower(), 0)
            approval = other.token_contract.functions.approve(NODE, 1).build_transaction(
                {"from": WALLET, "nonce": nonce, "gas": 60_000, "gasPrice": 3_000_000, "chainId": 8995})
            signed = Account.sign_transaction(approval, KEY)
            world.chain.pool["0x" + bytes(signed.hash).hex()] = {
                "sender": WALLET.lower(), "nonce": nonce, "to": TOKEN, "data": bytes.fromhex(approval["data"][2:]),
                "max_fee": None, "raw": bytes(signed.raw_transaction)}
            return {"jsonrpc": "2.0", "id": 1, "result": transaction_hash}
        return None

    world.chain.send_hooks.append(take_the_nonce)
    with pytest.raises(SendRefused) as refused:
        world.sender.send(_add(world)._replace(again=False))
    assert "it is not sent again" in refused.value.reason
    assert len(_ours(world)) == 1 and _requests(world) == 0


# ---- the reads ----

def test_a_read_at_a_block_a_replica_does_not_hold_is_made_again_at_that_block():
    world = _world()
    world.chain.mine(3)
    world.chain.replicas[1].lag = 2
    turns = iter([1, 1, 0])
    world.chain.route = lambda method: next(turns)
    reads = ChainReads(world.contract.get_provider(), world.clock)
    count = reads.call_at(world.chain.head, world.contract.pox_contract.functions._getDORequestsCount())
    assert count == 0
    assert world.chain.served == [("eth_call", 1), ("eth_call", 1), ("eth_call", 0)]
    assert world.clock.slept == [2, 2]


def test_a_read_no_replica_holds_raises_not_held_after_its_tries():
    world = _world()
    world.chain.replicas[0].lag = world.chain.replicas[1].lag = 5
    world.chain.mine(6)
    reads = ChainReads(world.contract.get_provider(), world.clock)
    with pytest.raises(NotHeld):
        reads.call_at(world.chain.head, world.contract.pox_contract.functions._getDORequestsCount())
    assert world.clock.slept == [2] * 4


def test_the_highest_count_read_stands():
    highest = Highest()
    assert [highest.keep(v) for v in (3, 5, 4, 5, 6)] == [3, 5, 5, 5, 6]
