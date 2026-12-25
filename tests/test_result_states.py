"""What a task's result carries of states, held to the chain, against
pox-smart-contract-litvm spec/ at SPEC_COMMIT (session-commits.json
refused.sequence), over a stand-in chain with the release's contracts
(runner_world.py) whose node starts the order and posts its result, an
envelope bound to the order whose esr names the states (test_result_wait):
an entry is SAVED where the registry's pointer is its cid, REPLACED where the
key's chain holds its save under a later one, REFUSED where a CommitRefused of
the order names its key, UNSAVED otherwise; only a saved state is cached; an
entry outside the form of a state, of an esr whose wallet is outside its form,
past the first 256 or of a PoX that names no registry has no standing; a key
that holds a lone surrogate is read to its end and a wallet in mixed case is
read as its address; a key is told by its literal; the result's dict passes
json.dumps."""
import json
import logging

import pytest
from eth_utils import keccak
from web3 import Web3

import test_order_end as order_end
import test_result_wait as wait
from chain_standin import commit_refused, node_result, state_commit
from ethernity_cloud_runner_py import result_states
from ethernity_cloud_runner_py.ipfs import cidv1_raw
from ethernity_cloud_runner_py.result_states import (KEY_CHAIN_COMMITS, MAX_ENTRIES, REFUSED, REPLACED, SAVED,
                                                     UNSAVED, entry_refusal, wallet_refusal)
from ethernity_cloud_runner_py.runner import (ESR_NO_STATE, NO_STATE, PAST_ENTRIES, STATE_REFUSED, STATE_REPLACED,
                                              STATE_UNSAVED, STATE_WALKED, STATES_PAST, STATES_UNREAD,
                                              EthernityCloudRunner)
from ethernity_cloud_runner_py.state_registry import NO_STATE_REGISTRY
from result_standin import ENCLAVE_CHALLENGE, stored_of
from runner_world import ADDRESSES, POX

from suite2_reference import spec

REGISTRY = ADDRESSES["state_registry"]
SEQUENCE = spec("session-commits.json")["refused"]["sequence"]["steps"]
STEPS = {step["name"]: step for step in SEQUENCE}
WALLET = STEPS["overtaken"]["record"]["enclave"]


def _envelope(entries, order_id=0, wallet=WALLET):
    return json.dumps({"ecld": 1, "type": "json", "data": {"done": True}, "esr": {"wallet": wallet,
                       "entries": entries}, "order_id": order_id, "challenge": ENCLAVE_CHALLENGE})


def _entry(step, state=True):
    entry = {"key": "counter", "version": step["record"]["expectedVersion"] + 1, "cid": step["record"]["cid"]}
    return dict(entry, state={"saved by": step["name"]}) if state else entry


def _commits(w, cids, key="counter"):
    for cid in cids:
        state_commit(w.chain, REGISTRY, WALLET, key, cid)
        w.chain.mine()


def _result(monkeypatch, entries, before=(), during=(), caplog=None):
    """The result of order 0 whose esr names `entries`: the registry's commits `before` the order starts and,
    `during` its run, each a callable of the world, made 20 s into it; `caplog`, where given, holds the runner's
    warnings."""
    w, endpoints, keys = wait._order(monkeypatch)
    if caplog is not None:
        caplog.set_level(logging.WARNING, logger="ethernity_cloud_runner_py.runner")
    for action in before:
        action(w)
    stored, result_txt, cid = wait._posts(w, keys, text=_envelope(entries))
    endpoints.served[wait.API] = {cid: (200, result_txt)}
    for action in during:
        wait._at(w, 20, lambda action=action: action(w))
    return w, w.runner.get_result_from_order(0)


def _cached(w, key="counter"):
    return w.runner.state_cache.get(w.runner._cache_chain(), REGISTRY, WALLET, key)


def test_the_registry_at_the_overtaking_save_gives_the_overtaken_entry_as_refused_or_unsaved(monkeypatch, caplog):
    """The registry at version 4 with before.cid, order 4102's save at version 5; the result of order 0 states
    the overtaken save at version 5: REFUSED with the row its CommitRefused names, UNSAVED without one."""
    before = STEPS["other-order-first"]["before"]["cid"]
    assert STEPS["overtaken"]["answer"] == "VersionMismatch" and STEPS["overtaken"]["before"]["version"] == 5
    landed = STEPS["other-order-first"]["record"]["cid"]
    history = [cidv1_raw(b"v1"), cidv1_raw(b"v2"), cidv1_raw(b"v3"), before, landed]
    for refused in (True, False):
        during = [lambda w: commit_refused(w.chain, POX, 0, WALLET, "counter", 3)] if refused else []
        w, result = _result(monkeypatch, [_entry(STEPS["overtaken"])], before=[lambda w: _commits(w, history)],
                            during=during, caplog=caplog)
        [item] = result["result_states"]
        assert item == {"key": "counter", "version": 5, "cid": STEPS["overtaken"]["record"]["cid"],
                        "standing": REFUSED if refused else UNSAVED, "registry_version": 5, "registry_cid": landed,
                        "refused_rows": [3] if refused else [], "why": None}
        assert _cached(w) is None
        told = (STATE_REFUSED.format(order=0, key='"counter"', version=5, held=5, rows="3") if refused
                else STATE_UNSAVED.format(order=0, key='"counter"', version=5, held=5))
        assert caplog.messages.count(told) == 1


@pytest.mark.parametrize("name, refused, standing", [
    ("other-order-first", False, SAVED), ("overtaken", True, REFUSED), ("overtaken", False, UNSAVED),
    ("made-on-the-overtaken", True, REFUSED), ("made-on-the-overtaken", False, UNSAVED),
    ("after-reading-again", False, SAVED)])
def test_each_step_of_the_refused_sequence_stated_by_a_result(monkeypatch, name, refused, standing):
    """The registry at the step's `after`, from version 4 with before.cid through the saves that landed; the
    result states the step's record, with the row of a CommitRefused of its order where `refused`."""
    step = STEPS[name]
    history = [cidv1_raw(b"v1"), cidv1_raw(b"v2"), cidv1_raw(b"v3"), STEPS["other-order-first"]["before"]["cid"],
               STEPS["other-order-first"]["record"]["cid"]]
    if step["after"]["version"] == 6:
        history.append(STEPS["after-reading-again"]["record"]["cid"])
    assert (len(history), history[-1]) == (step["after"]["version"], step["after"]["cid"])
    during = [lambda w: commit_refused(w.chain, POX, 0, WALLET, "counter", 2)] if refused else []
    w, result = _result(monkeypatch, [_entry(step)], before=[lambda w: _commits(w, history)], during=during)
    [item] = result["result_states"]
    assert (item["standing"], item["registry_version"], item["registry_cid"]) == (
        standing, step["after"]["version"], step["after"]["cid"]), name
    assert item["refused_rows"] == ([2] if refused else [])
    assert (_cached(w) is not None) == (standing == SAVED)


def test_an_entry_the_registry_holds_is_saved_and_cached(monkeypatch):
    """The registry at version 6 with the save of after-reading-again: the entry stating it is SAVED and
    cached, its state the program's word."""
    step = STEPS["after-reading-again"]
    assert step["after"] == {"version": 6, "cid": step["record"]["cid"]}
    history = [cidv1_raw(b"v%d" % i) for i in range(1, 6)] + [step["record"]["cid"]]
    w, result = _result(monkeypatch, [_entry(step)], before=[lambda w: _commits(w, history)])
    [item] = result["result_states"]
    assert (item["standing"], item["registry_version"], item["registry_cid"]) == (SAVED, 6, step["record"]["cid"])
    cached = _cached(w)
    assert (cached["state"], cached["version"], cached["cid"], cached["registry"]) == (
        {"saved by": "after-reading-again"}, 6, step["record"]["cid"], REGISTRY)


def test_a_save_of_the_result_a_later_order_replaced_is_given_as_replaced_and_not_cached(monkeypatch, caplog):
    saved, later = cidv1_raw(b"this order's save"), cidv1_raw(b"a later order's save")
    w, result = _result(monkeypatch, [{"key": "counter", "version": 2, "cid": saved, "state": {"n": 2}}],
                        before=[lambda w: _commits(w, [cidv1_raw(b"first")])],
                        during=[lambda w: _commits(w, [saved, later])], caplog=caplog)
    [item] = result["result_states"]
    assert (item["standing"], item["registry_version"], item["registry_cid"]) == (REPLACED, 3, later)
    assert _cached(w) is None
    assert caplog.messages.count(STATE_REPLACED.format(order=0, key='"counter"', version=2, held=3)) == 1


def test_an_entry_of_version_0_with_no_cid_is_saved_where_the_registry_answers_version_0(monkeypatch):
    w, result = _result(monkeypatch, [{"key": "never", "version": 0, "cid": None, "state": None},
                                      {"key": "counter", "version": 0, "cid": None}],
                        before=[lambda w: _commits(w, [cidv1_raw(b"v1")])])
    never, counter = result["result_states"]
    assert (never["standing"], never["registry_version"], never["registry_cid"]) == (SAVED, 0, None)
    assert (counter["standing"], counter["registry_version"]) == (UNSAVED, 1)
    assert _cached(w, "never")["state"] is None and _cached(w) is None


@pytest.mark.parametrize("entry, why", [
    ({"key": "counter", "version": True, "cid": None}, "its version is no whole number of 0 to 2^64 - 1"),
    ({"key": "counter", "version": "5", "cid": None}, "its version is no whole number of 0 to 2^64 - 1"),
    ({"key": "counter", "version": 5.5, "cid": None}, "its version is no whole number of 0 to 2^64 - 1"),
    ({"key": "counter", "version": 5.0, "cid": None}, "its version is no whole number of 0 to 2^64 - 1"),
    ({"key": "counter", "version": 2 ** 64, "cid": None}, "its version is no whole number of 0 to 2^64 - 1"),
    ({"key": 7, "version": 1, "cid": None}, "its key is no string"),
    ({"key": "counter", "version": 1}, "it holds no cid"),
    ({"key": "counter", "version": 1, "cid": None}, "its cid is none at a version above 0"),
    ({"key": "counter", "version": 0, "cid": cidv1_raw(b"x")}, "its cid stands at version 0"),
    ({"key": "counter", "version": 1, "cid": cidv1_raw(b"x").upper()},
     "its cid is no CID of a pointer kind in its canonical spelling"),
    ("counter", "the entry is no object"),
], ids=["true", "text", "fraction", "5.0", "2^64", "key", "no cid", "cid none", "cid at 0", "spelling",
        "no object"])
def test_an_entry_outside_the_form_is_no_state_and_is_given_as_the_program_wrote_it(monkeypatch, caplog, entry,
                                                                                     why):
    assert entry_refusal(entry) == why
    w, result = _result(monkeypatch, [entry], caplog=caplog)
    [item] = result["result_states"]
    assert item["standing"] is None and item["why"] == why
    assert caplog.messages.count(NO_STATE.format(order=0, index=0, why=why)) == 1
    assert entry_refusal({"key": "counter", "version": 2 ** 64 - 1, "cid": cidv1_raw(b"x")}) is None


def test_a_wallet_outside_its_form_and_an_esr_that_is_null_name_no_state(monkeypatch, caplog):
    why = "its wallet is not 0x and 40 hex digits"
    assert wallet_refusal({"wallet": "0x" + "ab" * 19, "entries": []}) == why
    assert wallet_refusal(None) == "the esr member is no object"
    entries = [_entry(STEPS["after-reading-again"]), {"key": "x", "version": "5", "cid": None}]
    w, endpoints, keys = wait._order(monkeypatch)
    caplog.set_level(logging.WARNING, logger="ethernity_cloud_runner_py.runner")
    stored, result_txt, cid = wait._posts(w, keys, text=_envelope(entries, wallet="0x" + "ab" * 19))
    endpoints.served[wait.API] = {cid: (200, result_txt)}
    result = w.runner.get_result_from_order(0)
    assert [(item["standing"], item["why"]) for item in result["result_states"]] == [(None, why), (None, why)]
    assert caplog.messages.count(ESR_NO_STATE.format(order=0, why=why)) == 1
    assert not [m for m in caplog.messages if m.startswith("Order 0: the result's esr entry")]
    assert w.runner.state_cache.get(w.runner._cache_chain(), REGISTRY, "0x" + "ab" * 19, "counter") is None
    w, endpoints, keys = wait._order(monkeypatch)
    stored, result_txt, cid = wait._posts(w, keys, text=json.dumps(
        {"ecld": 1, "type": "text", "data": "x", "esr": None, "order_id": 0, "challenge": ENCLAVE_CHALLENGE}))
    endpoints.served[wait.API] = {cid: (200, result_txt)}
    result = w.runner.get_result_from_order(0)
    assert result["result_esr"] is None and result["result_states"] == []


def test_past_the_first_entries_none_has_a_standing_and_that_is_told_once(monkeypatch, caplog):
    entries = [{"key": f"key {i}", "version": 0, "cid": None} for i in range(MAX_ENTRIES + 1)]
    w, result = _result(monkeypatch, entries, caplog=caplog)
    states = result["result_states"]
    assert MAX_ENTRIES == 256 and len(states) == 257
    assert all(item["standing"] == SAVED for item in states[:MAX_ENTRIES])
    assert states[MAX_ENTRIES]["standing"] is None and states[MAX_ENTRIES]["why"] == PAST_ENTRIES
    assert caplog.messages.count(STATES_PAST.format(order=0, count=257, held=256)) == 1
    assert not [m for m in caplog.messages if m.startswith("Order 0: the result's esr entry")]


def test_a_key_whose_chain_is_longer_than_the_walk_reads_is_unsaved_saying_how_far_it_was_read(monkeypatch,
                                                                                               caplog):
    first = cidv1_raw(b"version 1")
    later = [cidv1_raw(b"version %d" % i) for i in range(2, KEY_CHAIN_COMMITS + 46)]

    def commits(w):
        _commits(w, [first])
        for at in range(0, len(later), 10):
            for cid in later[at:at + 10]:
                state_commit(w.chain, REGISTRY, WALLET, "counter", cid)
            w.chain.mine()

    w, result = _result(monkeypatch, [{"key": "counter", "version": 1, "cid": first}], before=[commits],
                        caplog=caplog)
    [item] = result["result_states"]
    held = KEY_CHAIN_COMMITS + 45
    assert (item["standing"], item["registry_version"]) == (UNSAVED, held)
    told = STATE_UNSAVED.format(order=0, key='"counter"', version=1, held=held) + STATE_WALKED.format(
        walked=KEY_CHAIN_COMMITS, lowest=held - KEY_CHAIN_COMMITS + 1)
    assert caplog.messages.count(told) == 1


def test_a_pox_that_names_no_state_registry_gives_the_states_with_no_standing(monkeypatch, caplog):

    def unlinked(w):
        w.pox.named["state_registry"] = "0x" + "00" * 20
        w.chain.mine()
        w.runner.release_contracts = None

    w, result = _result(monkeypatch, [{"key": "counter", "version": 0, "cid": None}], before=[unlinked],
                        caplog=caplog)
    [item] = result["result_states"]
    refusal = NO_STATE_REGISTRY.format(pox=POX)
    assert item["standing"] is None and item["why"] == refusal
    assert caplog.messages.count(STATES_UNREAD.format(order=0, refusal=refusal)) == 1


def test_the_registry_is_read_again_at_a_block_the_answering_replica_does_not_hold(monkeypatch):
    step = STEPS["after-reading-again"]
    history = [cidv1_raw(b"v%d" % i) for i in range(1, 6)] + [step["record"]["cid"]]

    def lagging(w):
        _commits(w, history)
        w.chain.replicas[1].lag = 2

    w, result = _result(monkeypatch, [_entry(step)], before=[lagging])
    assert result["result_states"][0]["standing"] == SAVED
    assert ("eth_call", 1) in w.chain.served


def test_the_result_with_its_states_passes_json_dumps_as_the_sdks_json_road_writes_it(monkeypatch):
    w, result = _result(monkeypatch, [_entry(STEPS["overtaken"]), {"key": "x", "version": "5", "cid": None}],
                        before=[lambda w: _commits(w, [cidv1_raw(b"v1")])])
    text = json.dumps(result, indent=2, default=str)
    assert json.loads(text)["result_states"][0]["key"] == "counter"


def test_a_result_read_after_the_keys_next_save_gives_its_save_as_replaced(monkeypatch):
    """attach_task of an order a day after its result, the key saved again by another order meanwhile."""
    w, endpoints, keys, request_id, order_id = order_end._attachable(monkeypatch, approved=True)
    saved, next_save = cidv1_raw(b"the order's save"), cidv1_raw(b"the next save")
    entries = [{"key": "counter", "version": 1, "cid": saved, "state": {"n": 1}}]
    stored, result_txt, cid = stored_of(keys, order_id, wait.CHAIN, POX, text=_envelope(entries, order_id))
    endpoints.served[wait.API][cid] = (200, result_txt)
    _commits(w, [saved])
    node_result(w.chain, POX, wait.NODE, order_id, stored, task_wallet=wait.NODE)
    w.chain.mine()
    assert w.runner.attach_task(order_id)["result_states"][0]["standing"] == SAVED
    _commits(w, [next_save])
    order_end._jump(w, 24 * 3600)
    [item] = w.runner.attach_task(order_id)["result_states"]
    assert (item["standing"], item["registry_version"], item["registry_cid"]) == (REPLACED, 2, next_save)


@pytest.mark.parametrize("held", [True, False], ids=["saved", "unsaved"])
def test_an_entry_whose_key_holds_a_lone_surrogate_is_read_to_its_end_with_the_standing_of_its_hash(
        monkeypatch, caplog, held):
    """The result's text writes the key as "\\ud800", which json reads as a lone surrogate: the registry holds
    the entry's pointer under the key's hash (state_registry.key_hash), or holds none, and the read ends with
    that standing; an unsaved entry is told once with the key's literal."""
    key, cid = "\ud800", cidv1_raw(b"a state under a lone surrogate")
    before = [lambda w: _commits(w, [cid], key=key)] if held else []
    w, result = _result(monkeypatch, [{"key": key, "version": 1, "cid": cid, "state": {"n": 1}}], before=before,
                        caplog=caplog)
    [item] = result["result_states"]
    assert (item["key"], item["standing"], item["registry_version"]) == (key, SAVED if held else UNSAVED,
                                                                         1 if held else 0)
    told = STATE_UNSAVED.format(order=0, key='"\\ud800"', version=1, held=0)
    assert caplog.messages.count(told) == (0 if held else 1)
    assert (_cached(w, key) is not None) is held
    assert w.runner.esr_version(key, enclave_wallet=WALLET)["version"] == (1 if held else 0)
    json.dumps(result)


def test_a_key_with_a_quote_is_told_by_its_literal(monkeypatch, caplog):
    w, result = _result(monkeypatch, [{"key": 'say "hi"', "version": 1, "cid": cidv1_raw(b"never saved")}],
                        caplog=caplog)
    assert result["result_states"][0]["standing"] == UNSAVED
    told = STATE_UNSAVED.format(order=0, key='"say \\"hi\\""', version=1, held=0)
    assert caplog.messages.count(told) == 1
    assert told == 'Order 0: the state of key "say \\"hi\\"" the result gives at version 1 is not the state ' \
                   "registry's, which holds version 0."


def test_an_entry_of_a_wallet_in_mixed_case_that_is_no_checksum_has_its_standing(monkeypatch):
    step = STEPS["after-reading-again"]
    history = [cidv1_raw(b"v%d" % i) for i in range(1, 6)] + [step["record"]["cid"]]
    mixed = "0x" + WALLET[2:22].lower() + WALLET[22:].upper()
    assert mixed.lower() == WALLET.lower() and not Web3.is_checksum_address(mixed)
    w, endpoints, keys = wait._order(monkeypatch)
    _commits(w, history)
    stored, result_txt, cid = wait._posts(w, keys, text=_envelope([_entry(step)], wallet=mixed))
    endpoints.served[wait.API] = {cid: (200, result_txt)}
    [item] = w.runner.get_result_from_order(0)["result_states"]
    assert (item["standing"], item["registry_version"], item["why"]) == (SAVED, 6, None)


def test_a_result_that_names_no_state_on_a_runner_that_checked_no_pox_reads_none_of_its_contracts(monkeypatch):
    """The order holds its result when it is read; the result's esr names no entry and its field 20 is 0 (no
    program started): its read asks the PoX for none of the contracts it names."""
    w, endpoints, keys = wait._order(monkeypatch)
    pointers = {"0x" + keccak(text=f"{name}()")[:4].hex() for _, name in EthernityCloudRunner.RELEASE_POINTERS}
    asked = []

    def pointer_read(method, tx):
        data = tx.get("data") or tx.get("input") or ""
        if method == "eth_call" and data[:10] in pointers:
            asked.append(data[:10])

    w.chain.call_hooks.append(pointer_read)
    stored, result_txt, cid = stored_of(keys, 0, wait.CHAIN, POX, text=_envelope([]), run_block="0")
    endpoints.served[wait.API] = {cid: (200, result_txt)}
    node_result(w.chain, POX, wait.NODE, 0, stored, task_wallet=wait.NODE)
    w.chain.mine()
    result = w.runner.get_result_from_order(0)
    assert result["success"] is True and result["result_states"] == [] and result["run_block"] == 0
    assert asked == [] and w.runner.release_contracts is None


def test_a_standing_is_one_of_four_words():
    assert {SAVED, REPLACED, REFUSED, UNSAVED} == {"saved", "replaced", "refused", "unsaved"}
    assert result_states.KEY_CHAIN_COMMITS == 256
