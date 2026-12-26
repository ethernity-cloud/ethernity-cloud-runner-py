"""request_terms against pox-smart-contract-litvm at SPEC_COMMIT:
runner-terms.json's cases (the add's arguments or the refusal, with the
case's claims flag; its claims path and score test are a later release's),
execution-spec.json's schema, defaults, validation cases, normalization and
relays cases, ledger.json's charge vectors, the escrow's arithmetic, the
settings refused by name, the bound of a file, and quote_task over a
stand-in chain (runner_world.py)."""
from types import SimpleNamespace

import pytest

from chain_standin import parameter_set
from ethernity_cloud_runner_py import request_terms
from ethernity_cloud_runner_py.request_terms import (DEFAULT_FILE_MAX_BYTES, Settings, TermsRefused, add_terms,
                                                     escrow_of, execution_object, file_max_bytes, ledger_charge,
                                                     relays_per_hour, settings)
from litvm_spec import SPEC_COMMIT, spec_or_skip
from runner_world import SECURELOCK, world

ETHER = 10 ** 18


@pytest.fixture(scope="module")
def terms_file():
    return spec_or_skip("runner-terms.json", SPEC_COMMIT)


@pytest.fixture(scope="module")
def execution_file():
    return spec_or_skip("execution-spec.json", SPEC_COMMIT)


def _case_terms(case):
    """The Settings of a runner-terms.json case's settings."""
    s = case["settings"]
    commits, new_keys = s.get("commits", 0), s.get("newKeys", 0)
    return Settings(cpu=s["cpu"], memory=s["mem"], storage=s["storageGB"], bandwidth=s["bw"],
                    instances=s["instances"], hours=s["hours"], session=False, headroom=25, bid=int(s["bid"]),
                    max_gflops=s.get("ceilGflops", 0), required_gflops=s.get("needGflops", 0),
                    relays_per_hour=relays_per_hour("task", max(1, s["hours"]), 1, commits),
                    gas_level=int(s.get("gasLevel", 10 ** 18)), commits=commits, new_keys=new_keys,
                    epc_mib=s.get("clientEpcMiB", 0), escrow_wei=None, allow_marked_image=False,
                    allow_large_files=False, passed_over=())


def _replayed(case, bounds):
    s = case["settings"]
    terms = _case_terms(case)
    epc = request_terms.epc_units(s.get("imageEpcUnits", 0), terms.epc_mib)
    metadata = ["m" * s["metadata1Bytes"]] + ["m" * s["metadataBytes"]] * 3
    return epc, add_terms(terms, epc, terms.memory, terms.bid, metadata, s["claims"], bounds["gflopsMax"],
                          bounds["maxOrderHours"])


def test_every_case_of_runner_terms_gives_its_add_or_its_refusal(terms_file):
    bounds = terms_file["rules"]["bounds"]
    cases = terms_file["cases"]
    assert len(cases) == 34 and not [c for c in cases if c["name"] == "version-1.2"]
    replayed = 0
    for case in cases:
        expected = case["expected"]
        if "minScore" in case["settings"] and "refused" in expected:
            # A minimum score is no setting of this release: the key is refused by its name, the file's
            # message with this runner's words for the place and the key, as the case's rule names them.
            assert case["name"] == "score-above-max"
            assert "resources and min_node_score in the Python runner" in case["rule"]
            with pytest.raises(TermsRefused) as refused:
                settings({"min_node_score": case["settings"]["minScore"]}, session=False)
            assert refused.value.reason == expected["refused"]["message"].replace("<where>", "resources").replace(
                "<key>", "min_node_score")
            continue
        if "refused" in expected:
            with pytest.raises(TermsRefused) as refused:
                _replayed(case, bounds)
            assert refused.value.reason == expected["refused"]["message"], case["name"]
        else:
            epc, terms = _replayed(case, bounds)
            args = expected["add"]["args"]
            assert terms == {**args, "maxPricePerCuHourWei": int(args["maxPricePerCuHourWei"]),
                             "gasLevel": int(args["gasLevel"])}, case["name"]
            assert epc == expected["epcUnits"], case["name"]
            assert expected["add"]["selector"] == terms_file["selectors"]["addDORequestV2"]
        replayed += 1
    assert replayed == 33


def test_the_defaults_are_the_files(terms_file):
    defaults = terms_file["rules"]["defaults"]
    terms = settings({}, session=False)
    assert (terms.max_gflops, terms.relays_per_hour, terms.gas_level, terms.commits, terms.new_keys) == (
        defaults["maxGflops"], defaults["relaysPerHour"], int(defaults["gasLevel"]), defaults["commits"],
        defaults["newKeys"])


# ---- the execution object ----

def test_the_schemas_defaults_are_the_files(execution_file):
    assert request_terms.EXECUTION_DEFAULTS == execution_file["defaults"]
    assert [row["key"] for row in execution_file["schema"]] == [
        "mode", "durationHours", "parallelism", "maxGflops", "headroomPercent", "session.expectedInputs",
        "session.keepOpen", "session.renew", "session.maxRenewals", "esr.expectedCommits", "esr.expectedNewKeys"]


def test_each_validation_case_is_refused_with_its_message(execution_file):
    cases = execution_file["validationCases"]
    assert len(cases) == 13
    for case in cases:
        with pytest.raises(TermsRefused) as refused:
            execution_object(case["input"])
        assert refused.value.reason == case["error"], case["name"]


def test_each_normalization_case_gives_its_execution_object(execution_file):
    cases = execution_file["normalization"]["cases"]
    assert len(cases) == 3
    for case in cases:
        given = dict(case["input"])
        execution = execution_object(given.pop("execution", None), given.get("duration"))
        assert execution == case["output"]["execution"], case["name"]
        terms = settings(case["input"], session=False)
        assert terms.hours == case["output"]["execution"]["durationHours"]
        assert terms.passed_over == ("taskPrice", "validators")


def test_each_relays_case_gives_its_relays_per_hour(execution_file):
    cases = execution_file["relays"]["cases"]
    assert len(cases) == 7
    for case in cases:
        assert relays_per_hour(case["mode"], case["durationHours"], case["expectedInputs"],
                               case["expectedCommits"]) == case["relaysPerHour"], case["name"]


def test_a_session_takes_the_relays_of_a_session():
    terms = settings({"execution": {"durationHours": 3, "session": {"expectedInputs": 5}}}, session=True)
    assert terms.relays_per_hour == 2 and terms.session is True
    assert settings({"relays_per_hour": 9}, session=True).relays_per_hour == 9


# ---- the settings ----

@pytest.mark.parametrize("key", ["max_bid_per_cu_hour_wei", "min_node_score", "taskprice", "gpu"])
def test_a_key_the_release_does_not_read_is_refused_by_its_name(key):
    with pytest.raises(TermsRefused) as refused:
        settings({"cpu": 1, key: 1}, session=False)
    assert refused.value.reason == f'resources holds "{key}", which this release does not read'
    assert str(refused.value).endswith("Nothing was sent.")


def test_every_setting_the_requests_terms_take_and_the_flat_keys_beside_them_are_read():
    resources = {"cpu": 2, "memory": 3, "storage": 4, "bandwidth": 5, "execution": {"durationHours": 2},
                 "max_price_per_cu_hour_wei": 7, "max_gflops": 200, "required_gflops": 100, "relays_per_hour": 1,
                 "gas_level": 2 * ETHER, "commits": 4, "new_keys": 2, "epc_mib": 128, "escrow_wei": 9 * ETHER,
                 "allow_marked_image": True, "allow_large_files": True, "taskPrice": 3, "duration": 5,
                 "validators": 1}
    terms = settings(resources, session=False)
    assert (terms.cpu, terms.memory, terms.storage, terms.bandwidth, terms.hours) == (2, 3, 4, 5, 2)
    assert (terms.bid, terms.max_gflops, terms.required_gflops, terms.relays_per_hour) == (7, 200, 100, 1)
    assert (terms.gas_level, terms.commits, terms.new_keys, terms.epc_mib, terms.escrow_wei) == (
        2 * ETHER, 4, 2, 128, 9 * ETHER)
    assert terms.allow_marked_image and terms.allow_large_files


def test_a_setting_given_stands_before_the_execution_objects():
    terms = settings({"max_gflops": 100, "commits": 3, "execution": {"maxGflops": 50,
                                                                    "esr": {"expectedCommits": 9}}}, session=False)
    assert (terms.max_gflops, terms.commits) == (100, 3)
    assert terms.relays_per_hour == 3


@pytest.mark.parametrize("value", [-1, 1.5, "1", True])
def test_a_setting_that_is_no_whole_number_is_refused(value):
    with pytest.raises(TermsRefused, match="the setting cpu is a whole number of 0 or more"):
        settings({"cpu": value}, session=False)


def test_without_a_bid_the_bid_is_the_quotes_price_and_the_headroom_rounded_down():
    assert request_terms.bid_of_quote(10 ** 18, 25) == 1_250_000_000_000_000_000
    assert request_terms.bid_of_quote(3, 25) == 3
    assert request_terms.bid_of_quote(7, 100) == 14


# ---- the escrow and the ledger ----

def test_the_escrow_at_the_figures_of_the_deployment_of_2026_12_22():
    """A bid of 5 tETNY for one hour, the template's fee 10, the securelock's 0: 23.4 tETNY and the chain fee
    with no ceiling (400 GFLOPS), 5.85 tETNY and the chain fee with a ceiling of 100."""
    chain = 3 * 10 ** 15
    assert escrow_of(5 * ETHER, 0, 400, 1, 5, 2, (10, 0), chain)[0] == 23_400_000_000_000_000_000 + chain
    escrow, parts = escrow_of(5 * ETHER, 100, 400, 1, 5, 2, (10, 0), chain)
    assert escrow == 5_850_000_000_000_000_000 + chain
    assert parts == {"work": 5 * ETHER, "network": 250_000_000_000_000_000, "validators": 100_000_000_000_000_000,
                     "trustedzone": 500_000_000_000_000_000, "securelock": 0, "chain": chain}


def test_the_work_is_floored_once_and_each_fee_by_itself():
    escrow, parts = escrow_of(7, 3, 400, 1, 5, 2, (10, 15), 0)
    assert parts["work"] == 7 * 3 // 100 == 0
    escrow, parts = escrow_of(33, 7, 400, 3, 5, 2, (10, 15), 1)
    assert parts == {"work": 6, "network": 0, "validators": 0, "trustedzone": 0, "securelock": 0, "chain": 1}
    escrow, parts = escrow_of(3333, 7, 400, 3, 5, 2, (10, 15), 0)
    assert parts["work"] == 699 and parts["network"] == 34 and parts["validators"] == 13
    assert parts["trustedzone"] == 69 and parts["securelock"] == 104 and escrow == 919


def test_an_escrow_above_the_bound_is_refused():
    assert escrow_of(2 ** 96 - 1, 1, 400, 1, 0, 0, (0, 0), 0)[0] == (2 ** 96 - 1) // 100
    with pytest.raises(TermsRefused) as refused:
        escrow_of(2 ** 88 - 1, 6400, 400, 168, 5, 2, (15, 15), 0)
    assert refused.value.reason == "escrow invalid"


def test_each_charge_vector_of_the_ledger():
    vectors = spec_or_skip("ledger.json", SPEC_COMMIT)["vectors"]["charge"]
    assert len(vectors) == 30
    for vector in vectors:
        slot, amount = int(vector["slot"]), int(vector["amount"])
        balance = 0 if slot <= 1 else slot - 1
        taken, pulled = ledger_charge(balance, amount)
        assert (taken, pulled) == (int(vector["taken"]), int(vector["pulled"])), vector
        assert max(slot, 1) - taken == int(vector["after"]), vector


# ---- the bound of a file ----

def test_the_bound_of_a_file_without_a_parameter_set_is_the_default():
    assert file_max_bytes([], 1_000) == DEFAULT_FILE_MAX_BYTES == 104_857_600


def test_the_bound_is_the_smaller_of_the_set_in_force_and_one_that_waits():
    sets = [parameter_set(100, 104_857_600), parameter_set(500, 50_000_000), parameter_set(2_000, 90_000_000)]
    assert file_max_bytes(sets, 600) == 50_000_000
    assert file_max_bytes(sets, 100) == 50_000_000
    assert file_max_bytes([parameter_set(100, 104_857_600), parameter_set(2_000, 200_000_000)], 600) == 104_857_600
    assert file_max_bytes([parameter_set(2_000, 1_000)], 600) == 1_000


# ---- the image's records ----

def test_the_records_of_a_custom_securelock_say_which_ends_are_paid():
    text = request_terms.records_text("QmTree", (3, 0, True, 2, True, 25000, b"", b""))
    assert text == ("The image registry records the image QmTree as a custom securelock: its network is on, its "
                    "enclave memory 2 GiB, and its minimum score 2.5000. " + request_terms.PAID_ENDS)
    assert request_terms.records_text("QmTree", (0, 0, False, 0, False, 0, b"", b"")) == (
        "The image registry holds no records of the image QmTree.")
    assert request_terms.PAID_ENDS not in request_terms.records_text("QmTree", (1, 4, True, 1, False, 0, b"", b""))


# ---- the reads of the terms ----

NODE = "0x" + "22" * 20


def _reads(w):
    return w.runner._terms_reads()


@pytest.mark.parametrize("node, banned, refusal", [
    ((False, True, False, [1]), 0, f"the node {NODE} holds no record in force"),
    ((True, True, False, []), 0, f"the node {NODE} holds no offer"),
    ((True, False, False, [1]), 0, f"the node {NODE} holds no bond"),
    ((True, True, True, [1]), 0, f"the node {NODE} is paused"),
    ((True, True, False, [1]), 2_000_000_000, f"the node {NODE} is banned until 2000000000"),
    ((True, True, False, [1]), 5, None),
])
def test_a_pinned_nodes_refusal_is_named(monkeypatch, node, banned, refusal):
    w = world(monkeypatch)
    w.pox.nodes[NODE] = node
    w.matching.banned[NODE] = banned
    w.chain.mine()
    reads = _reads(w)
    head = reads.reads.head()
    assert reads.node_refusal(head.number, NODE, head.timestamp) == refusal


def test_an_image_the_matching_marks_is_told_marked(monkeypatch):
    w = world(monkeypatch)
    reads = _reads(w)
    assert reads.marked(w.chain.head, "QmTree") is False
    w.matching.marked.add(request_terms.image_key("QmTree"))
    w.chain.mine()
    assert reads.marked(w.chain.head, "QmTree") is True
    assert world(monkeypatch, matching=False).runner._terms_reads().marked(1, "QmTree") is False


def _added(w, count):
    """`count` requests the wallet adds, one a block, with no escrow."""
    from runner_world import POX, WALLET
    w.pox.escrow_wei = 0
    for _ in range(count):
        w.chain.actions.append((POX, WALLET, "addDORequestV2", ((1,) * 7, 0, 1, 1, 1, 0, ETHER, 0, 0,
                                                                "v3:a:b:c:d:", "v4:", "v4::", "")))
        w.chain.mine()


def test_the_requests_a_wallet_added_are_found_in_ranges_of_blocks(monkeypatch):
    from runner_world import WALLET
    w = world(monkeypatch)
    w.chain.mine(3)
    _added(w, 4)
    pox = w.runner.contract.pox_contract
    assert request_terms.added_by(pox, WALLET, 0, w.chain.head, 2) == [0, 1, 2, 3]
    assert request_terms.added_by(pox, "0x" + "33" * 20, 0, w.chain.head, 2) == []
    queries = [s for s in w.chain.served if s[0] == "eth_getLogs"]
    assert len(queries) == -(-(w.chain.head + 1) // 2) * 2


def test_the_open_requests_are_those_available_or_whose_order_is_open_but_those_held(monkeypatch):
    from chain_standin import node_place
    from runner_world import POX, WALLET
    w = world(monkeypatch)
    _added(w, 4)
    node_place(w.chain, POX, NODE, 1)
    node_place(w.chain, POX, NODE, 2)
    w.chain.mine()
    w.pox.orders[1]["status"] = 1
    w.pox.requests[3]["status"] = 2
    w.chain.mine()
    found = _reads(w).open_requests(w.chain.head, WALLET, [0, 1, 2, 3], held={0})
    assert found == [(1, 0)]
    assert request_terms.STILL_OPEN.format(id=1, e=0) == (
        "Request 1 of this wallet is still open with an escrow of 0 wei: attach_task or cancel_request. This run "
        "adds another one.")


def test_the_block_at_a_time_is_found_by_bisection(monkeypatch):
    w = world(monkeypatch)
    for _ in range(9):
        w.clock.now += 10
        w.chain.mine()
    reads = _reads(w).reads
    head = reads.head()
    target = w.chain.blocks[6]["timestamp"]
    assert request_terms.block_at_time(reads, target, head) == 6
    assert request_terms.block_at_time(reads, target - 1, head) == 6
    assert request_terms.block_at_time(reads, 0, head) == 0


# ---- quote_task ----

def test_quote_task_reads_the_price_the_escrow_its_parts_and_the_serving_gas(monkeypatch):
    w = world(monkeypatch)
    w.reader.price = 4 * ETHER
    w.match_reader.pages = [(3, 7 * ETHER), (2, 6 * ETHER)]
    w.chain.mine()
    quote = w.runner.quote_task({"execution": {"maxGflops": 100}}, SECURELOCK)
    assert quote["price_per_cu_hour_wei"] == 4 * ETHER
    assert quote["bid_wei"] == 5 * ETHER
    assert quote["escrow_wei"] == 5_850_000_000_000_000_000 + w.pox.chain_fee
    assert quote["parts"]["trustedzone"] == 500_000_000_000_000_000
    assert quote["serving_gas"] == w.pox.serving_gas
    assert quote["lowest_bid_wei"] == 6 * ETHER
    # The first page from the highest band; the next from the band and the entry the first named, carrying
    # its least bid.
    assert [asked[10:14] for asked in w.match_reader.asked] == [(49, 0, 650, 0), (0, 1, 650, 7 * ETHER)]
    assert w.chain.sent == []


def test_quote_task_gives_no_lowest_bid_where_no_node_is_listed_or_the_pox_names_no_matching(monkeypatch):
    assert world(monkeypatch).runner.quote_task(None, SECURELOCK)["lowest_bid_wei"] is None
    quote = world(monkeypatch, matching=False).runner.quote_task({"max_price_per_cu_hour_wei": 9}, SECURELOCK)
    assert quote["lowest_bid_wei"] is None and quote["bid_wei"] == 9


def test_quote_task_quotes_a_sessions_terms_for_resources_of_mode_session(monkeypatch):
    """The chain fee of a session's request is asked with its relays_per_hour and the session's flag, as
    run_session() asks it at its add; the escrow is escrow_of over that fee."""
    w = world(monkeypatch)
    session = {"execution": {"mode": "session", "maxGflops": 100, "session": {"expectedInputs": 3}}}
    quote = w.runner.quote_task(session, SECURELOCK)
    terms = request_terms.settings(session, session=True)
    assert terms.relays_per_hour == 4
    assert w.pox.fees_asked[-1] == (4, 1, request_terms.MIN_GAS_LEVEL, True, 0, 0)
    assert quote["escrow_wei"] == request_terms.escrow_of(quote["bid_wei"], 100, 400, 1, w.pox.network_fee,
                                                          w.pox.validator_fee, (10, 0), w.pox.chain_fee)[0]
    w.runner.quote_task({"execution": {"maxGflops": 100}}, SECURELOCK)
    assert w.pox.fees_asked[-1] == (0, 1, request_terms.MIN_GAS_LEVEL, False, 0, 0)


def test_quote_task_refuses_a_setting_before_any_read(monkeypatch):
    w = world(monkeypatch)
    served = len(w.chain.served)
    with pytest.raises(TermsRefused):
        w.runner.quote_task({"min_node_score": "4.9"}, SECURELOCK)
    assert len(w.chain.served) == served
