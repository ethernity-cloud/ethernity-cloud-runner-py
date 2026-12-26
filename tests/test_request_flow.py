"""A task's request up to its approved order, over a stand-in chain with the
release's contracts (runner_world.py) and a Kubo API of the caller's own
that the test stands in for: the settings and the strings refused before
anything is sent, the reads of the terms, the files added and held to the
runner's CIDs, the escrow covered (the balance inside the PoX first, the
faucet, the token's approval for the whole escrow), the add, the wait for a
node by orderOfDORequest and its cancel in chain time, the approval while
the order's end lies far enough ahead and the rejection otherwise. The
result's reading is a later step's: process_task stands in for it."""
from types import SimpleNamespace

import pytest
from eth_abi import decode
from web3 import Web3

import ethernity_cloud_runner_py.ipfs as ipfs_module
import ethernity_cloud_runner_py.runner as runner_module
from chain_standin import node_place, parameter_set
from ethernity_cloud_runner_py import request_terms
from ethernity_cloud_runner_py.enums import ECNetwork
from ethernity_cloud_runner_py.ipfs import unixfs_cid
from ethernity_cloud_runner_py.key_sets import KeySet
from ethernity_cloud_runner_py.request_terms import TermsRefused
from ethernity_cloud_runner_py.runner import NO_STORAGE
from litvm_spec import SPEC_COMMIT, spec_or_skip
from request_standin import TRUSTEDZONE_PUBLIC_KEY, Kubo
from runner_world import POX, SECURELOCK, TOKEN, WALLET, world

ETHER = 10 ** 18
NODE = Web3.to_checksum_address("0x" + "22" * 20)
OTHER_NODE = Web3.to_checksum_address("0x" + "33" * 20)
CODE = '___etny_result___("hello")'
RESOURCES = {"cpu": 1, "memory": 1, "storage": 40, "bandwidth": 1, "max_price_per_cu_hour_wei": 5 * ETHER,
             "execution": {"maxGflops": 100}}
RESULT = {"success": True, "result_task_code": "SUCCESS", "result_task_code_int": 0, "value": "ok"}


def _world(monkeypatch, place=True, pinned=None, **kwargs):
    """The world with the caller's Kubo, the key sets' gate taking the trustedzone's key, and a node that
    places an order on the request once it is on chain (`place`); process_task stands for the result."""
    w = world(monkeypatch, **kwargs)
    w.kubo = Kubo()
    monkeypatch.setattr(ipfs_module.requests, "post", w.kubo.post)
    runner = w.runner
    runner.set_storage_ipfs("http://kubo.invalid:5001/api/v0", "writer-token")
    runner.storage().clock = w.clock
    runner._read_key_set = lambda securelock_hash, trustedzone_hash: KeySet(1, TRUSTEDZONE_PUBLIC_KEY)
    runner.process_task = lambda: dict(RESULT)
    w.placed = []

    def placing(now):
        if place and w.pox.requests and not w.placed and w.pox.requests[-1]["status"] == 0:
            w.placed.append(len(w.pox.requests) - 1)
            node_place(w.chain, POX, pinned or NODE, len(w.pox.requests) - 1)

    w.clock.waits.append(placing)
    return w


@pytest.fixture(autouse=True)
def keys(monkeypatch, tmp_path):
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))


def _run(w, resources=RESOURCES, node="", input_data=None):
    w.runner.run(resources, SECURELOCK, "v3", CODE, node, input_data=input_data)
    w.runner.task_thread.join(60)
    assert not w.runner.task_thread.is_alive()
    return w.runner.get_state()


def _sends(w):
    """The names of the functions the wallet's transactions called, in order."""
    names = []
    for transaction_hash in dict.fromkeys(w.chain.sent):
        data = w.chain.transactions[transaction_hash]["data"]
        names.append(w.chain.functions[bytes(data[:4])]["name"])
    return names


# ---- refused before anything is sent ----

@pytest.mark.parametrize("resources, code, input_data, refusal", [
    (dict(RESOURCES, max_bid_per_cu_hour_wei=1), CODE, None,
     'resources holds "max_bid_per_cu_hour_wei", which this release does not read'),
    (RESOURCES, b"code", None, "code must be a string, not bytes"),
    (RESOURCES, "etny-sw|7|0x1", None, "the code begins with the reserved prefix 'etny-sw|'"),
    (RESOURCES, CODE, "ecld-handover-v2:rest", "the input begins with the reserved prefix 'ecld-handover-v2:'"),
    (dict(RESOURCES, execution={"durationHours": 0}), CODE, None,
     "execution.durationHours must be an integer between 1 and 65535"),
])
def test_a_run_is_refused_before_anything_is_read_or_sent(monkeypatch, resources, code, input_data, refusal):
    w = _world(monkeypatch)
    served = len(w.chain.served)
    with pytest.raises((TermsRefused, TypeError)) as refused:
        w.runner.run(resources, SECURELOCK, "v3", code, input_data=input_data)
    assert refusal in str(refused.value)
    assert len(w.chain.served) == served and w.chain.sent == [] and w.kubo.added == []
    assert not w.runner.is_running()


def test_a_run_that_names_no_api_of_the_callers_own_is_refused(monkeypatch):
    w = world(monkeypatch)
    for storage in (None, "intake"):
        if storage == "intake":
            w.runner.set_public_intake()
        with pytest.raises(RuntimeError) as refused:
            w.runner.run(RESOURCES, SECURELOCK, "v3", CODE)
        assert str(refused.value) == NO_STORAGE
    assert "set_storage_ipfs(url, token)" in NO_STORAGE
    assert w.chain.sent == []


def test_a_network_serving_requests_by_claims_is_refused(monkeypatch):
    w = _world(monkeypatch)
    w.matching.claims = True
    w.chain.mine()
    state = _run(w)
    assert state["status"] == "ERROR" and state["last_error"] == request_terms.CLAIMS_ON
    assert w.chain.sent == [] and w.kubo.added == []


def test_a_marked_image_is_refused_unless_the_settings_take_it(monkeypatch):
    w = _world(monkeypatch)
    w.matching.marked.add(request_terms.image_key("QmSecurelockTree"))
    w.chain.mine()
    state = _run(w)
    assert "marks the image QmSecurelockTree" in state["last_error"] and w.chain.sent == []
    assert _run(w, dict(RESOURCES, allow_marked_image=True))["status"] == "SUCCESS"


@pytest.mark.parametrize("node, refusal", [
    ((False, True, False, [1]), "holds no record in force"),
    ((True, True, False, []), "holds no offer"),
    ((True, False, False, [1]), "holds no bond"),
    ((True, True, True, [1]), "is paused"),
])
def test_a_pinned_node_that_gets_no_order_is_refused_before_the_add(monkeypatch, node, refusal):
    w = _world(monkeypatch)
    w.pox.nodes[NODE.lower()] = node
    w.chain.mine()
    state = _run(w, node=NODE)
    assert refusal in state["last_error"]
    assert w.chain.sent == [] and w.kubo.added == []


def test_a_file_above_the_bound_of_the_parameter_set_is_refused_unless_the_settings_take_it(monkeypatch):
    w = _world(monkeypatch)
    w.matching.sets = [parameter_set(0, 3_000)]
    w.chain.mine()
    state = _run(w, input_data="x" * 4_000)
    assert request_terms.LARGE_FILE in state["last_error"] and w.chain.sent == []
    assert _run(w, dict(RESOURCES, allow_large_files=True), input_data="x" * 4_000)["status"] == "SUCCESS"


# ---- the storage ----

def test_an_api_that_answers_another_cid_names_nothing_and_nothing_is_sent(monkeypatch):
    w = _world(monkeypatch)
    w.kubo.answers = ["bafkreiaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]
    state = _run(w)
    assert "the pointer rule gives them" in state["last_error"]
    assert w.chain.sent == []


def test_a_429_once_is_tried_again_and_the_run_goes_on(monkeypatch):
    w = _world(monkeypatch)
    w.kubo.answers = [429]
    assert _run(w)["status"] == "SUCCESS"
    assert len(w.kubo.added) == 2


@pytest.mark.parametrize("status", [400, 403, 404, 413])
def test_a_refusal_of_the_api_ends_the_run_before_the_add(monkeypatch, status):
    w = _world(monkeypatch)
    w.kubo.answers = [status]
    state = _run(w)
    assert f"({status}" in state["last_error"]
    assert w.chain.sent == [] and w.pox.requests == []


def test_answers_of_the_api_that_take_no_byte_for_ten_minutes_end_the_run(monkeypatch):
    w = _world(monkeypatch)
    w.kubo.answers = [503] * 1_000
    state = _run(w)
    assert "took no add for 600 s" in state["last_error"]
    assert w.chain.sent == []


# ---- the add ----

def test_a_task_is_added_on_its_terms_and_its_order_approved(monkeypatch):
    w = _world(monkeypatch)
    state = _run(w)
    assert state["status"] == "SUCCESS", state["last_error"]
    [request] = w.pox.requests
    assert request["arguments"] == ((1, 1, 40, 1, 1, 1, 0), 100, 1, 1, 5 * ETHER, 0, ETHER, 0, 0)
    assert request["escrow"] == 5_850_000_000_000_000_000 + w.pox.chain_fee
    metadata1, metadata2, metadata3, metadata4 = request["strings"]
    assert metadata1.split(":")[1:4] == ["QmSecurelockTree", "etny-pynithy-testnet-pox20", "QmSecurelockCompose"]
    assert metadata1.split(":")[4] == w.runner.challenge_ipfs_hash and metadata4 == ""
    assert [unixfs_cid(content) for content in w.kubo.added] == [metadata1.split(":")[4], metadata2.split(":")[1]]
    assert _sends(w) == ["approve", "addDORequestV2", "_approveOrder"]
    assert w.pox.orders[0]["status"] == 1
    assert (w.runner.do_request_id, w.runner.order_id) == (0, 0)


def test_the_balance_inside_the_pox_pays_first_and_the_token_is_approved_for_the_whole_escrow(monkeypatch):
    w = _world(monkeypatch)
    w.pox.ledger[WALLET.lower()] = 2 * ETHER
    w.chain.mine()
    assert _run(w)["status"] == "SUCCESS"
    escrow = w.pox.requests[0]["escrow"]
    assert w.pox.requests[0]["taken"] == 2 * ETHER
    assert w.token.balances[WALLET.lower()] == 10 ** 22 - (escrow - 2 * ETHER)
    assert w.chain.model(POX).ledger[WALLET.lower()] == 0


def test_an_allowance_that_covers_what_the_ledger_leaves_is_not_approved_again(monkeypatch):
    w = _world(monkeypatch, allowance=10 ** 21)
    assert _run(w)["status"] == "SUCCESS"
    assert _sends(w) == ["addDORequestV2", "_approveOrder"]


def _sends_to_the_add(w):
    """The wallet's transactions up to and with the add, in runner-terms.json's words: the token's approval of
    the PoX for the request's escrow as token.approve(pox, escrowWei), the add as addDORequestV2."""
    named = []
    for transaction_hash in dict.fromkeys(w.chain.sent):
        transaction = w.chain.transactions[transaction_hash]
        name = w.chain.functions[bytes(transaction["data"][:4])]["name"]
        if name == "approve":
            spender, amount = decode(["address", "uint256"], bytes(transaction["data"][4:]))
            assert transaction["to"].lower() == TOKEN.lower() and spender.lower() == POX.lower()
            assert amount == w.pox.requests[0]["escrow"]
            name = "token.approve(pox, escrowWei)"
        named.append(name)
        if name == "addDORequestV2":
            return named
    return named


@pytest.mark.parametrize("case_name, allowance", [("defaults", 0), ("allowance-covers-the-pull", 10 ** 21)])
def test_the_sends_up_to_the_add_are_the_runner_terms_cases_of_no_allowance_and_of_one_that_covers_the_pull(
        monkeypatch, case_name, allowance):
    """A wallet with no balance inside the PoX, with no allowance and with one that covers what the add pulls."""
    terms = spec_or_skip("runner-terms.json", SPEC_COMMIT)
    [case] = [case for case in terms["cases"] if case["name"] == case_name]
    assert bool(case["settings"].get("allowanceCovers")) == bool(allowance)
    w = _world(monkeypatch, allowance=allowance)
    assert w.pox.ledger.get(WALLET.lower(), 0) == 0
    assert _run(w)["status"] == "SUCCESS"
    assert _sends_to_the_add(w) == case["expected"]["sends"]


def test_a_wallet_below_the_escrow_draws_the_faucet_first(monkeypatch):
    w = _world(monkeypatch, balance=0)
    assert _run(w)["status"] == "SUCCESS"
    assert _sends(w)[:3] == ["faucet", "approve", "addDORequestV2"]


def test_a_wallet_the_faucet_leaves_below_the_escrow_is_refused_with_both_figures(monkeypatch):
    w = _world(monkeypatch, balance=0)
    w.token.faucet_amount = 1
    w.chain.mine()
    state = _run(w)
    assert "holds 0 wei inside the PoX and 1 wei of tETNY" in state["last_error"]
    assert _sends(w) == ["faucet"]


def _escrow(w):
    """The escrow of a request of RESOURCES on the world's PoX: the bid of 5 tokens a CU-hour at 100 GFLOPS for
    an hour, its fees, and the chain fee."""
    return 5_850_000_000_000_000_000 + w.pox.chain_fee


def test_a_balance_inside_the_pox_that_pays_the_whole_escrow_approves_nothing_and_pulls_nothing(monkeypatch):
    w = _world(monkeypatch, allowance=7)
    w.pox.ledger[WALLET.lower()] = _escrow(w) + 3
    w.chain.mine()
    assert _run(w)["status"] == "SUCCESS"
    assert w.pox.requests[0]["escrow"] == _escrow(w) and w.pox.requests[0]["taken"] == _escrow(w)
    assert _sends(w) == ["addDORequestV2", "_approveOrder"]
    assert w.chain.model(TOKEN).balances[WALLET.lower()] == 10 ** 22
    assert w.chain.model(TOKEN).allowances[(WALLET.lower(), POX.lower())] == 7
    assert w.chain.model(POX).ledger[WALLET.lower()] == 3


def test_an_allowance_at_or_above_the_pull_and_below_the_escrow_is_not_approved_and_its_rest_stands(monkeypatch):
    """The balance inside the PoX pays 2 tokens of the escrow; the allowance covers the rest and 5 wei."""
    w = _world(monkeypatch)
    w.pox.ledger[WALLET.lower()] = 2 * ETHER
    pulled = _escrow(w) - 2 * ETHER
    w.token.allowances[(WALLET.lower(), POX.lower())] = pulled + 5
    w.chain.mine()
    assert pulled + 5 < _escrow(w)
    assert _run(w)["status"] == "SUCCESS"
    assert _sends(w) == ["addDORequestV2", "_approveOrder"]
    assert w.chain.model(TOKEN).allowances[(WALLET.lower(), POX.lower())] == 5
    assert w.chain.model(TOKEN).balances[WALLET.lower()] == 10 ** 22 - pulled


@pytest.mark.parametrize("tokens, drawn", [(150, False), (50, True)], ids=["150 tokens", "50 tokens"])
def test_on_an_entry_whose_faucet_gives_only_below_a_balance_a_wallet_at_or_above_it_draws_none(monkeypatch,
                                                                                                tokens, drawn):
    """The entry's faucet gives only while the wallet holds less than 100 tokens; the escrow at a bid of 200
    tokens a CU-hour is above both balances."""
    monkeypatch.setattr(ECNetwork.BLOXBERG.TESTNET, "TOKEN_FAUCET_BELOW", 100, raising=False)
    w = _world(monkeypatch, balance=tokens * ETHER)
    resources = dict(RESOURCES, max_price_per_cu_hour_wei=200 * ETHER)
    state = _run(w, resources)
    escrow = 234 * ETHER + w.pox.chain_fee
    if drawn:
        assert state["status"] == "SUCCESS" and _sends(w)[:3] == ["faucet", "approve", "addDORequestV2"]
        assert w.pox.requests[0]["escrow"] == escrow
    else:
        assert state["status"] == "ERROR" and _sends(w) == [] and w.pox.requests == []
        assert state["last_error"] == (
            f"the escrow is {escrow} wei, and the wallet {WALLET} holds 0 wei inside the PoX and {tokens * ETHER} "
            f"wei of tETNY: a transfer of {escrow - tokens * ETHER} wei of tETNY or more covers it. Nothing was "
            "sent.")


def test_an_add_reverted_three_times_with_the_funds_moved_between_ends_with_the_third_error(monkeypatch):
    """Another run of the wallet uses the allowance at each hand-over of the add: each add is mined reverted
    and the allowance moved, so the cover and the add are made again, ADD_ATTEMPTS times and no fourth."""
    w = _world(monkeypatch)

    def another_run(transaction_hash, handed):
        # The wallet's transactions alternate the approval and the add: an add is the second, fourth, ...
        if handed == 0 and len(dict.fromkeys(w.chain.sent)) % 2 == 0:
            w.chain.model(TOKEN).allowances[(WALLET.lower(), POX.lower())] = 0

    w.chain.send_hooks.append(another_run)
    state = _run(w)
    assert runner_module.ADD_ATTEMPTS == 3
    assert state["status"] == "ERROR" and w.pox.requests == []
    assert _sends(w) == ["approve", "addDORequestV2"] * 3
    third = list(dict.fromkeys(w.chain.sent))[5]
    assert int(w.chain.receipts[third]["status"], 16) == 0
    assert state["last_error"] == (f"The request: transaction {third} was mined and reverted (execution reverted: "
                                   "token transfer failed).")


def test_an_allowance_another_run_used_between_the_approval_and_the_add_is_approved_anew(monkeypatch):
    w = _world(monkeypatch)
    used = []

    def another_run(transaction_hash, handed):
        # The second transaction of the run is its add: another run of the wallet has used the allowance.
        if len(dict.fromkeys(w.chain.sent)) == 2 and handed == 0 and not used:
            used.append(transaction_hash)
            w.token.allowances[(WALLET.lower(), POX.lower())] = 0

    w.chain.send_hooks.append(another_run)
    assert _run(w)["status"] == "SUCCESS"
    assert int(w.chain.receipts[used[0]]["status"], 16) == 0
    assert _sends(w) == ["approve", "addDORequestV2", "approve", "addDORequestV2", "_approveOrder"]
    assert len(w.pox.requests) == 1


def test_an_escrow_above_escrow_wei_is_refused(monkeypatch):
    w = _world(monkeypatch)
    state = _run(w, dict(RESOURCES, escrow_wei=ETHER))
    assert "above escrow_wei" in state["last_error"]
    assert w.pox.requests == []


def test_the_open_requests_of_the_wallet_are_told_before_another_add(monkeypatch, caplog):
    w = _world(monkeypatch, place=False)
    waits = [lambda since=None: False, w.runner.check_order_for_task]
    w.runner.check_order_for_task = lambda since=None: waits.pop(0)(since)
    # The first run adds request 0 and ends before a node takes it: the request stays open.
    assert _run(w)["status"] == "ERROR" and w.pox.requests[0]["status"] == 0
    assert runner_module._HELD_REQUESTS == set()
    caplog.set_level("WARNING", logger="ethernity_cloud_runner_py.runner")
    w.runner.set_log_level("WARNING")
    w.runner.set_order_wait(60)
    _run(w)
    assert any(request_terms.STILL_OPEN.format(id=0, e=w.pox.requests[0]["escrow"]) == m for m in caplog.messages)


@pytest.mark.parametrize("execution, told", [({"maxGflops": 100}, 1),
                                             ({"maxGflops": 100, "esr": {"expectedCommits": 2}}, 0)],
                         ids=["no commits", "two commits"])
def test_a_run_that_declares_no_commits_is_told_so_once_before_its_add(monkeypatch, caplog, execution, told):
    w = _world(monkeypatch)
    caplog.set_level("INFO", logger="ethernity_cloud_runner_py.runner")
    assert _run(w, dict(RESOURCES, execution=execution))["status"] == "SUCCESS"
    assert request_terms.NO_COMMITS == ("This run declares no commits (execution.esr.expectedCommits 0): a dApp that "
                                        "commits state ends under code 34.")
    assert caplog.messages.count(request_terms.NO_COMMITS) == told
    if told:
        added = next(i for i, m in enumerate(caplog.messages) if m.startswith("Request 0 is on chain"))
        assert caplog.messages.index(request_terms.NO_COMMITS) < added
        assert [r.levelname for r in caplog.records if r.getMessage() == request_terms.NO_COMMITS] == ["WARNING"]


# ---- the wait and the approval ----

def test_a_request_no_node_takes_is_cancelled_in_chain_time_and_its_escrow_is_in_the_ledger(monkeypatch):
    w = _world(monkeypatch, place=False)
    w.runner.set_order_wait(300)
    state = _run(w)
    assert state["status"] == "ERROR"
    assert state["last_error"] == "Request 0 was cancelled; its escrow is in your balance inside the PoX."
    assert w.pox.requests[0]["status"] == 2
    assert w.pox.ledger[WALLET.lower()] == w.pox.requests[0]["escrow"]
    cancel_block = next(b for b in w.chain.blocks if b["hashes"] and b["number"] > w.pox.requests[0]["created_block"]
                        and any(w.chain.functions[bytes(w.chain.transactions[h]["data"][:4])]["name"]
                                == "_cancelDORequest" for h in b["hashes"]))
    assert cancel_block["timestamp"] >= w.pox.requests[0]["created_at"] + 300 + 60


def test_the_wait_over_a_standstill_of_the_chain_cancels_in_chain_time_alone(monkeypatch):
    w = _world(monkeypatch, place=False)
    w.runner.set_order_wait(60)
    stood = {}

    def standstill(now):
        # No block is made for 900 s once the add has settled.
        if "from" not in stood and w.pox.requests and w.chain.head >= w.pox.requests[0]["created_block"] + 10:
            stood["from"], w.chain.every = now, None
        elif "from" in stood and "to" not in stood and now - stood["from"] >= 900:
            stood["to"], stood["sent"] = now, _sends(w)
            w.chain._last_auto, w.chain.every = now, 5

    w.clock.waits.append(standstill)
    state = _run(w)
    assert state["last_error"] == "Request 0 was cancelled; its escrow is in your balance inside the PoX."
    assert stood["sent"] == ["approve", "addDORequestV2"]
    cancel = next(b for b in w.chain.blocks if any(
        w.chain.functions[bytes(w.chain.transactions[h]["data"][:4])]["name"] == "_cancelDORequest"
        for h in b["hashes"]))
    assert cancel["timestamp"] >= stood["to"] + 60


OTHER_IMAGE = "v3:QmOther:etny-pynithy-testnet-pox20:QmOtherCompose:" + unixfs_cid(b"other") + ":"


def _reorganization(w, moved):
    """Once the add has settled, a reorganization of the chain gives id 0 to another add, whose image string
    names another challenge, and, where `moved`, this run's request comes back as id 1; a node places an
    order on id 0 and, where `moved`, OTHER_NODE one on id 1, in the same block."""

    def reorganized(context, request_id):
        request = w.pox.requests[request_id]
        if moved:
            w.pox.requests.append(dict(request, created_block=context.number, status=0))
            context.emit("_addDORequestEV", [context.sender, len(w.pox.requests) - 1])
            context.emit("DORequestData", [len(w.pox.requests) - 1, *request["strings"]])
        request["created_block"] = context.number
        request["strings"] = (OTHER_IMAGE, *request["strings"][1:])
        context.emit("DORequestData", [request_id, *request["strings"]])

    w.pox.reorganized = reorganized

    def place_after_reorganization(now):
        if w.pox.requests and not w.placed and w.chain.head >= w.pox.requests[0]["created_block"] + 10:
            w.placed.append(0)
            w.chain.actions.append((POX, WALLET, "reorganized", (0,)))
            node_place(w.chain, POX, NODE, 0)
            if moved:
                node_place(w.chain, POX, OTHER_NODE, 1)

    w.clock.waits.append(place_after_reorganization)


def test_an_id_a_reorganization_gave_to_another_request_is_looked_for_again_and_its_order_approved(monkeypatch):
    w = _world(monkeypatch, place=False)
    _reorganization(w, moved=True)
    assert _run(w)["status"] == "SUCCESS"
    assert w.runner.do_request_id == 1 and w.runner.order_id == 1
    assert [o["status"] for o in w.pox.orders] == [0, 1]
    assert _sends(w) == ["approve", "addDORequestV2", "_approveOrder"]


def test_an_id_a_reorganization_gave_to_another_request_with_no_request_of_the_challenge_approves_nothing(
        monkeypatch):
    w = _world(monkeypatch, place=False)
    _reorganization(w, moved=False)
    state = _run(w)
    assert state["status"] == "ERROR"
    assert state["last_error"].startswith("The request's id names another request after a reorganization")
    assert "_approveOrder" not in _sends(w)


def test_a_cancel_a_nodes_placement_overtakes_takes_the_order(monkeypatch):
    w = _world(monkeypatch, place=False)
    w.runner.set_order_wait(60)
    original = w.chain.mine

    def mine(count=1):
        # The node's placement is mined before the cancel, in the same block.
        names = [w.chain.functions[bytes(tx["data"][:4])]["name"] for tx in w.chain.pool.values()]
        if "_cancelDORequest" in names and not w.placed:
            w.placed.append(0)
            w.pox.place(SimpleNamespace(timestamp=int(w.clock.now), emit=lambda *a, **k: None), NODE, 0)
        original(count)

    w.chain.mine = mine
    assert _run(w)["status"] == "SUCCESS"
    assert w.pox.orders[0]["status"] == 1 and w.pox.requests[0]["status"] == 1


def test_an_order_whose_end_is_too_near_is_rejected_and_the_request_waits_for_another_node(monkeypatch):
    w = _world(monkeypatch, place=False)

    def place_late(now):
        if w.pox.requests and not w.placed:
            w.placed.append(0)
            node_place(w.chain, POX, NODE, 0)
        elif len(w.placed) == 1 and w.pox.orders and w.pox.orders[0]["outcome"] == 4:
            w.placed.append(1)
            node_place(w.chain, POX, OTHER_NODE, 0)

    w.clock.waits.append(place_late)
    original_place = w.pox.place

    def declared_long_start(context, node, request_id):
        # The first order declares a start time-out of the request's whole hour.
        answer = original_place(context, node, request_id)
        if len(w.pox.orders) == 1:
            w.pox.orders[0]["start_timeout"] = 3600
        return answer

    w.pox.place = declared_long_start
    assert _run(w)["status"] == "SUCCESS"
    assert w.pox.orders[0]["outcome"] == 4 and w.pox.orders[1]["status"] == 1
    assert _sends(w) == ["approve", "addDORequestV2", "rejectOrder", "_approveOrder"]


def test_an_order_its_node_rejected_sends_the_run_back_to_the_wait(monkeypatch):
    w = _world(monkeypatch, place=False)

    def place_and_reject(now):
        if w.pox.requests and not w.placed:
            w.placed.append(0)
            node_place(w.chain, POX, NODE, 0)
            w.chain.actions.append((POX, NODE, "node_reject", (0,)))
        elif len(w.placed) == 1 and w.pox.orders and w.pox.orders[0]["outcome"] == 4 and w.chain.head > 10:
            w.placed.append(1)
            node_place(w.chain, POX, OTHER_NODE, 0)

    w.clock.waits.append(place_and_reject)
    assert _run(w)["status"] == "SUCCESS"
    assert w.pox.orders[1]["node"] == OTHER_NODE and w.pox.orders[1]["status"] == 1
    # The task is not sent again: the rejection left its request open.
    assert _sends(w).count("addDORequestV2") == 1 and len(w.pox.requests) == 1


def test_a_pinned_requests_order_is_born_approved_and_no_approval_is_sent(monkeypatch):
    w = _world(monkeypatch, pinned=NODE)
    w.pox.nodes[NODE.lower()] = (True, True, False, [1])
    w.chain.mine()
    assert _run(w, node=NODE)["status"] == "SUCCESS"
    assert w.pox.requests[0]["strings"][3] == NODE
    assert "_approveOrder" not in _sends(w)


def test_cancel_request_rejects_an_open_order_and_cancels_its_request(monkeypatch):
    w = _world(monkeypatch)
    w.runner.approve_task = lambda: True
    w.runner.process_task = lambda: dict(RESULT)
    assert _run(w)["status"] == "SUCCESS"
    assert w.runner.cancel_request(0) is True
    assert w.pox.orders[0]["outcome"] == 4 and w.pox.requests[0]["status"] == 2


def test_cancel_request_of_a_request_a_node_books_between_the_rejection_and_the_cancel(monkeypatch):
    w = _world(monkeypatch)
    w.runner.approve_task = lambda: True
    assert _run(w)["status"] == "SUCCESS"
    before = len(dict.fromkeys(w.chain.sent))
    placed = []

    def book_again(transaction_hash, handed):
        # A node places in the block of the first rejection, after it.
        if len(dict.fromkeys(w.chain.sent)) == before + 1 and handed == 0 and not placed:
            placed.append(transaction_hash)
            node_place(w.chain, POX, OTHER_NODE, 0)

    w.chain.send_hooks.append(book_again)
    assert w.runner.cancel_request(0) is True
    assert [o["outcome"] for o in w.pox.orders] == [4, 4] and w.pox.requests[0]["status"] == 2
    assert _sends(w)[-3:] == ["rejectOrder", "rejectOrder", "_cancelDORequest"]


def test_cancel_request_refuses_a_request_whose_order_runs(monkeypatch):
    w = _world(monkeypatch)
    assert _run(w)["status"] == "SUCCESS"
    with pytest.raises(runner_module.RequestError, match=r"terminate_order\(0\) ends it") as refused:
        w.runner.cancel_request(0)
    assert (refused.value.do_request_id, refused.value.order_id) == (0, 0)
