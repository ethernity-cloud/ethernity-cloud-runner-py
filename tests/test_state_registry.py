"""The state registry of the runner's PoX against pox-smart-contract-litvm
spec/ at SPEC_COMMIT (session-rows.json pointerKinds, session-commits.json
objects.cid and idempotency, challenge-binding.json rule.cidForm): a
pointer's CID both ways over the three kinds, a text of another spelling
refused; then, over a stand-in chain with the release's contracts
(runner_world.py), the registry the PoX names read on the runner's provider
at one block, the head read first: a state as its kind, digest, version,
block and CID, a key's hash as TextEncoder's UTF-8, a key that is no string
refused, a key never committed, the next idempotency number, a block a
replica does not hold asked again, the commits of a key read back block by
block, the wait for a version on the runner's clock (one read a round, a
failed read told and made again, a closed runner ending it), and a PoX that
names no registry refused."""
import base64
import logging

import pytest
import requests
from eth_utils import keccak
from web3 import Web3

from chain_standin import rpc_error, state_commit
from ethernity_cloud_runner_py.chain_reads import ChainReads, NotHeld
from ethernity_cloud_runner_py.ipfs import (KIND_CIDV0, KIND_CIDV1_DAG_PB, KIND_CIDV1_RAW, cid_pointer, cidv1_raw,
                                            pointer_cid)
from ethernity_cloud_runner_py.runner import NOT_CONNECTED, EthernityCloudRunner
from ethernity_cloud_runner_py.state_registry import (NO_STATE_REGISTRY, NoStateRegistry, StateRegistry, key_hash,
                                                      registry_address)
from runner_world import ADDRESSES, POX, world

from suite2_reference import spec

ESR_WALLET = Web3.to_checksum_address("0x7b1b9cf0a2b4dbbd395874f0225855a909c96ff9")


# ---- the pointer of a CID ----

def test_each_records_cid_and_each_cases_pointer_are_read_both_ways_over_the_three_kinds():
    rows = spec("session-rows.json")["pointerKinds"]["table"]
    assert (rows["cidv0"], rows["cidv1Raw"], rows["cidv1DagPb"]) == (KIND_CIDV0, KIND_CIDV1_RAW, KIND_CIDV1_DAG_PB)
    kinds = set()
    for case in spec("session-commits.json")["objects"]["cid"]["cases"]:
        for cid in (case["record"]["cid"], case["pointer"]):
            kind, digest = cid_pointer(cid)
            assert len(digest) == 32 and pointer_cid(kind, digest) == cid, case["name"]
            kinds.add(kind)
        assert cid_pointer(case["pointer"])[0] == case["pointerKind"], case["name"]
    assert kinds == {KIND_CIDV0, KIND_CIDV1_RAW, KIND_CIDV1_DAG_PB}
    digest = cid_pointer(cidv1_raw(b"balance-v8"))[1]
    assert cid_pointer(pointer_cid(KIND_CIDV0, digest)) == (KIND_CIDV0, digest)
    assert pointer_cid(KIND_CIDV1_DAG_PB, digest).startswith("bafybei")


def _challenge_cid(name):
    vector = next(v for v in spec("challenge-binding.json")["vectors"] if v["name"] == name)
    return vector["metadata1"].split(":")[4]


def test_a_text_of_another_spelling_names_no_pointer():
    upper, another = _challenge_cid("upper-case"), _challenge_cid("another-spelling")
    canonical = another[:-1] + "m"
    assert cid_pointer(canonical)[0] == KIND_CIDV1_RAW and canonical.upper() == upper
    v0 = pointer_cid(KIND_CIDV0, cid_pointer(canonical)[1])
    for text in (upper, another, canonical + "=" * 6, canonical[:-1], "B" + canonical[1:], v0[:-1] + "0",
                 v0[:-1], "z" + v0, "b" + "a" * 58, None, 7):
        with pytest.raises(ValueError):
            cid_pointer(text)
    dag_cbor = "b" + base64.b32encode(bytes([0x01, 0x71, 0x12, 0x20]) + cid_pointer(canonical)[1]).decode(
        "ascii").lower().rstrip("=")
    assert len(dag_cbor) == 59
    with pytest.raises(ValueError):
        cid_pointer(dag_cbor)
    for kind, digest in ((0, bytes(32)), (4, bytes(32)), (KIND_CIDV1_RAW, bytes(31))):
        with pytest.raises(ValueError):
            pointer_cid(kind, digest)


# ---- the registry of the PoX ----

def _calls(w):
    """The eth_call requests the chain served, by the replica that served each."""
    return [index for method, index in w.chain.served if method == "eth_call"]


def test_the_registry_is_the_poxs_and_a_state_is_read_at_the_head_as_its_pointer(monkeypatch):
    w = world(monkeypatch)
    cid = cidv1_raw(b"counter 1")
    state_commit(w.chain, ADDRESSES["state_registry"], ESR_WALLET, "counter", cid)
    w.chain.mine()
    committed = w.chain.head
    w.chain.mine(2)
    assert w.runner.esr_version("counter", enclave_wallet=ESR_WALLET) == {
        "wallet": ESR_WALLET, "version": 1, "cid": cid, "committed_block": committed}
    assert w.runner.release_contracts["state_registry"] == ADDRESSES["state_registry"]
    kind, digest = cid_pointer(cid)
    assert w.state_registry.entries[(ESR_WALLET.lower(), keccak(text="counter"))][:2] == (kind, digest)
    assert key_hash("counter") == keccak("counter".encode("utf-8"))


def test_a_key_is_hashed_as_textencoder_writes_it_a_lone_surrogate_as_u_fffd():
    assert key_hash("\ud800") == keccak(b"\xef\xbf\xbd") == key_hash("\udc00") == key_hash("\ufffd")
    assert key_hash("a\udc00b") == keccak(b"a\xef\xbf\xbdb")
    assert key_hash("\ud83d\ude00") == keccak("\U0001f600".encode("utf-8")) == key_hash("\U0001f600")
    assert key_hash("\ude00\ud83d") == keccak(b"\xef\xbf\xbd" * 2)
    assert key_hash("zürich") == keccak("zürich".encode("utf-8"))


@pytest.mark.parametrize("key, given", [(7, "int"), (None, "NoneType"), (b"k", "bytes"), ("", "the empty string")],
                         ids=["7", "None", "bytes", "empty"])
def test_a_key_that_is_no_string_or_is_empty_is_refused_by_each_state_call_before_any_request(monkeypatch, key,
                                                                                               given):
    w = world(monkeypatch)
    del w.chain.served[:]
    calls = {
        "esr_read": lambda runner: runner.esr_read(key, enclave_wallet=ESR_WALLET, securelock_enclave="s",
                                                   securelock_version="v3"),
        "esr_version": lambda runner: runner.esr_version(key, enclave_wallet=ESR_WALLET),
        "esr_nonce": lambda runner: runner.esr_nonce(key, enclave_wallet=ESR_WALLET),
        "esr_wait_for_version": lambda runner: runner.esr_wait_for_version(key, 0, enclave_wallet=ESR_WALLET),
    }
    for call, made in calls.items():
        with pytest.raises(TypeError) as refused:
            made(w.runner)
        assert str(refused.value) == f"{call} takes a key, a string of one character or more, not {given}"
    assert w.chain.served == [] and w.runner.release_contracts is None
    local = EthernityCloudRunner("LOCAL")
    with pytest.raises(TypeError) as refused:
        calls["esr_read"](local)
    assert str(refused.value) == f"esr_read takes a key, a string of one character or more, not {given}"


def test_a_key_never_committed_answers_version_0_no_cid_and_block_0(monkeypatch):
    w = world(monkeypatch)
    assert w.runner.esr_version("never", enclave_wallet=ESR_WALLET) == {
        "wallet": ESR_WALLET, "version": 0, "cid": None, "committed_block": 0}
    registry = StateRegistry(ChainReads(w.runner.contract.get_provider(), w.clock), ADDRESSES["state_registry"])
    state = registry.at_head(ESR_WALLET, "never")
    assert (state.kind, state.digest, state.version, state.committed_block, state.cid) == (0, bytes(32), 0, 0, None)


def test_the_nonce_is_the_version_and_the_next_number_one_more(monkeypatch):
    """Against a key at version 5 the number of the next save is 6, the one number the registry signs."""
    idempotency = spec("session-commits.json")["idempotency"]
    w = world(monkeypatch)
    for i in range(idempotency["version"]):
        state_commit(w.chain, ADDRESSES["state_registry"], ESR_WALLET, "counter", cidv1_raw(b"%d" % i))
        w.chain.mine()
    answer = w.runner.esr_nonce("counter", enclave_wallet=ESR_WALLET)
    assert answer == {"wallet": ESR_WALLET, "nonce": 5}
    signed = [case["number"] for case in idempotency["cases"] if case["answer"] == "signed"]
    assert signed == [answer["nonce"] + 1]
    for case in idempotency["cases"]:
        assert case["expectedVersion"] == case["number"] - 1
        if case["answer"] == 36:
            assert case["text"] == idempotency["text"].replace("<n>", str(case["number"])).replace(
                "<next>", str(answer["nonce"] + 1))


def test_a_read_at_a_block_the_answering_replica_does_not_hold_is_asked_again(monkeypatch):
    w = world(monkeypatch)
    state_commit(w.chain, ADDRESSES["state_registry"], ESR_WALLET, "counter", cidv1_raw(b"held"))
    w.chain.mine()
    w.runner.verify_protocol()
    w.chain.replicas[1].lag = 3
    turns = iter([0, 1, 1, 0])
    w.chain.route = lambda method: next(turns, 0)
    del w.chain.served[:]
    assert w.runner.esr_version("counter", enclave_wallet=ESR_WALLET)["version"] == 1
    assert _calls(w) == [1, 1, 0]
    assert w.clock.slept[-2:] == [2, 2]


def test_the_commits_of_a_key_are_read_back_block_by_block(monkeypatch):
    """Two commits of the key in one block and one before them: each block's commits, the highest version first,
    each naming the block of the key's commit before it; a block whose answer holds none is no answer."""
    w = world(monkeypatch)
    cids = [cidv1_raw(b"v%d" % i) for i in range(3)]
    state_commit(w.chain, ADDRESSES["state_registry"], ESR_WALLET, "counter", cids[0])
    w.chain.mine()
    first = w.chain.head
    w.chain.mine(2)
    for cid in cids[1:]:
        state_commit(w.chain, ADDRESSES["state_registry"], ESR_WALLET, "counter", cid)
    state_commit(w.chain, ADDRESSES["state_registry"], ESR_WALLET, "other", cids[0])
    w.chain.mine()
    last = w.chain.head
    registry = StateRegistry(ChainReads(w.runner.contract.get_provider(), w.clock), ADDRESSES["state_registry"])
    state = registry.at_head(ESR_WALLET, "counter")
    assert (state.version, state.committed_block, state.cid) == (3, last, cids[2])
    newest = registry.commits(state.committed_block, ESR_WALLET, "counter")
    assert [(c.version, c.cid, c.previous_key_block, c.block) for c in newest] == [
        (3, cids[2], last, last), (2, cids[1], first, last)]
    assert [(c.version, c.previous_key_block) for c in registry.commits(first, ESR_WALLET, "counter")] == [(1, 0)]
    for replica in w.chain.replicas:
        replica.empty_logs = True
    with pytest.raises(NotHeld):
        registry.commits(last, ESR_WALLET, "counter")


def test_the_wait_for_a_version_reads_at_each_interval_on_the_runners_clock(monkeypatch):
    w = world(monkeypatch)
    w.chain.every = None
    started = w.clock.now

    def landed(now):
        if now - started >= 20 and not w.state_registry.entries:
            state_commit(w.chain, ADDRESSES["state_registry"], ESR_WALLET, "counter", cidv1_raw(b"landed"))
            w.chain.mine()

    w.clock.waits.append(landed)
    answer = w.runner.esr_wait_for_version("counter", 0, enclave_wallet=ESR_WALLET, timeout=60, interval=5)
    assert answer["version"] == 1 and answer["cid"] == cidv1_raw(b"landed")
    assert w.clock.now - started == 20 and set(w.clock.slept) == {5}
    with pytest.raises(TimeoutError) as late:
        w.runner.esr_wait_for_version("counter", 1, enclave_wallet=ESR_WALLET, timeout=30, interval=5)
    assert w.clock.now - started == 20 + 30
    assert str(late.value) == 'The state of "counter" did not pass version 1 within 30 s'


def _registry_reads(w):
    """The calls of the state registry the chain served."""
    return [to for to in w.chain.called if to == ADDRESSES["state_registry"].lower()]


def test_a_wait_whose_read_meets_a_nodes_error_tells_it_at_debug_and_reads_again_at_the_next_round(monkeypatch,
                                                                                                  caplog):
    w = world(monkeypatch)
    state_commit(w.chain, ADDRESSES["state_registry"], ESR_WALLET, "counter", cidv1_raw(b"held"))
    w.chain.mine()
    w.runner.verify_protocol()
    caplog.set_level(logging.DEBUG, logger="ethernity_cloud_runner_py.runner")
    answered = []

    def once(method, tx):
        if method == "eth_call" and tx["to"].lower() == ADDRESSES["state_registry"].lower() and not answered:
            answered.append(method)
            return rpc_error("the node is not synced")

    w.chain.call_hooks.append(once)
    slept = len(w.clock.slept)
    answer = w.runner.esr_wait_for_version("counter", 0, enclave_wallet=ESR_WALLET, timeout=60, interval=5)
    assert answer["version"] == 1 and answered == ["eth_call"]
    assert w.clock.slept[slept:] == [5]
    assert ("ethernity_cloud_runner_py.runner", logging.DEBUG,
            'The state of "counter" was not read (the node is not synced)') in caplog.record_tuples


def test_a_wait_makes_one_read_a_round_with_no_tries_inside_it(monkeypatch):
    """The state's read the RPC does not serve three times: three rounds, one read each, `interval` apart on
    the runner's clock, and no pause of two seconds between."""
    w = world(monkeypatch)
    state_commit(w.chain, ADDRESSES["state_registry"], ESR_WALLET, "counter", cidv1_raw(b"held"))
    w.chain.mine()
    w.runner.verify_protocol()
    missed = []

    def unserved(method, tx):
        if method == "eth_call" and tx["to"].lower() == ADDRESSES["state_registry"].lower() and len(missed) < 3:
            missed.append(method)
            raise requests.exceptions.ReadTimeout("Read timed out. (read timeout=10)")

    w.chain.call_hooks.append(unserved)
    del w.chain.called[:]
    slept = len(w.clock.slept)
    assert w.runner.esr_wait_for_version("counter", 0, enclave_wallet=ESR_WALLET, timeout=60, interval=5)[
        "version"] == 1
    assert len(missed) == 3 and len(_registry_reads(w)) == 4
    assert w.clock.slept[slept:] == [5, 5, 5]


def test_a_runner_closed_during_the_wait_ends_it_at_its_next_round(monkeypatch):
    w = world(monkeypatch)
    started = w.clock.now

    def close_once(now):
        if now - started >= 12 and w.runner.contract is not None:
            w.runner.close()

    w.clock.waits.append(close_once)
    with pytest.raises(RuntimeError) as ended:
        w.runner.esr_wait_for_version("counter", 0, enclave_wallet=ESR_WALLET, timeout=60, interval=5)
    assert str(ended.value) == NOT_CONNECTED.format(call="esr_wait_for_version()")
    assert w.clock.now - started == 15


def test_a_pox_that_names_no_state_registry_is_refused_and_not_asked_again(monkeypatch):
    w = world(monkeypatch)
    w.pox.named["state_registry"] = "0x" + "00" * 20
    w.chain.mine()
    with pytest.raises(NoStateRegistry) as refused:
        w.runner.esr_version("counter", enclave_wallet=ESR_WALLET)
    assert str(refused.value) == NO_STATE_REGISTRY.format(pox=POX)
    assert "setStateRegistry" in str(refused.value)
    calls = len(_calls(w))
    for read in (lambda: w.runner.esr_nonce("counter", enclave_wallet=ESR_WALLET),
                 lambda: w.runner.esr_wait_for_version("counter", 0, enclave_wallet=ESR_WALLET, timeout=60)):
        with pytest.raises(NoStateRegistry):
            read()
    assert len(_calls(w)) == calls
    with pytest.raises(NoStateRegistry):
        registry_address({"state_registry": "0x" + "00" * 20}, POX)


def test_a_runner_without_a_protocol_contract_reads_no_state():
    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    with pytest.raises(RuntimeError, match=r"esr_version\(\) needs a connected runner"):
        runner.esr_version("counter", enclave_wallet=ESR_WALLET)
    with pytest.raises(ValueError, match=r"esr_nonce\(\) needs enclave_wallet"):
        runner.esr_nonce("counter")
