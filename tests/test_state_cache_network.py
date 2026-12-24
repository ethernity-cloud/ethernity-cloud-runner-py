"""The ESR state cache keeps each network's entries under that network and
its state registry: each network's PoX names a state registry of its own,
which holds its own state for a wallet and a key, so esr_read on one network
serves no state cached on another, nor one cached under another registry, in
a runner moved with set_network and in a cache file two runners share. One
esr_read reads the network once: its cache key, its free check and its
state-fetch task are those of the network the call began on. A cached entry
is served where its cid is the registry's; the versions decide only where a
cid is missing. The state-fetch task's payload names the key as a string
literal of the language, whatever the key holds. Over a stand-in chain with
the release's contracts (runner_world.py),
the runners on BLOXBERG TESTNET and on POLYGON AMOY with the deployment's
contracts: each network's state registry holds the key "counter" of the
wallet at version 1 with CID, and the state-fetch task is a stand-in whose
result carries the state of the network the runner is on, held to the chain
as a result's states are."""
import ast
import json

import pytest
from web3 import Web3

from chain_standin import Pox, StateRegistry, state_commit
from ethernity_cloud_runner_py.ipfs import cidv1_raw
from ethernity_cloud_runner_py.result_states import SAVED, UNSAVED
from ethernity_cloud_runner_py.runner import EthernityCloudRunner
from ethernity_cloud_runner_py.state_cache import StateCache
from runner_world import ADDRESSES, KEY, TOKEN, world

BLOXBERG = ("BLOXBERG", "TESTNET")
AMOY = ("POLYGON", "AMOY")
# POLYGON AMOY's deployment: a PoX of its own, which names a state registry of its own.
AMOY_POX = Web3.to_checksum_address("0x" + "a1" * 20)
AMOY_REGISTRY = Web3.to_checksum_address("0x" + "a2" * 20)
CONTRACTS = {AMOY: {"pox": AMOY_POX, "token": TOKEN}, BLOXBERG: None}
REGISTRIES = {AMOY: AMOY_REGISTRY, BLOXBERG: ADDRESSES["state_registry"]}
NETWORK_KEYS = {AMOY: "polygon_amoy", BLOXBERG: "bloxberg_testnet"}
ENCLAVE_WALLET = "0x" + "5E" * 20
SECURELOCK = "my-dapp-securelock"
CID = cidv1_raw(b"counter at version 1")
# The state each network's enclave holds under the key "counter".
STATES = {BLOXBERG: {"network": "bloxberg"}, AMOY: {"network": "amoy"}}


@pytest.fixture
def w(monkeypatch):
    """The world with POLYGON AMOY's PoX and state registry beside BLOXBERG TESTNET's; each registry holds
    "counter" of the wallet at version 1 with CID. `tasks` lists the networks the state-fetch tasks ran on, in
    order, and `fetched` is what the task's result states of the key."""
    made = world(monkeypatch)
    made.chain.deploy(AMOY_POX, Pox(TOKEN, dict(ADDRESSES, state_registry=AMOY_REGISTRY)))
    made.chain.deploy(AMOY_REGISTRY, StateRegistry())
    for registry in REGISTRIES.values():
        state_commit(made.chain, registry, ENCLAVE_WALLET, "counter", CID)
    made.chain.mine()
    made.tasks = []
    made.fetched = {"version": 1, "cid": CID}
    return made


def _runner(w, network):
    """A connected `network` runner on the world's chain whose run() is the state-fetch task: its result is an
    envelope carrying the state of the network the runner is on, at w.fetched's version and cid, its states
    held to the chain at the head."""
    runner = EthernityCloudRunner(*network, contracts=CONTRACTS[network])
    runner._clock = w.clock
    runner.set_private_key(KEY)
    runner.connect()

    def run(resources, enclave, version, code, **kwargs):
        on = (runner.network_name, runner.network_type)
        w.tasks.append(on)
        envelope = {"ecld": 1, "type": "json", "data": None, "esr": {"wallet": ENCLAVE_WALLET, "entries": [
            dict(w.fetched, key="counter", state=STATES[on])]}}
        reads = runner._chain()
        head = reads.head().number
        runner.result = runner._hold_states(reads, 0, head, head, runner._apply_envelope(
            {"success": True, "value": json.dumps(envelope)}))

    runner.run = run
    return runner


def _move(runner, network):
    runner.set_network(*network, contracts=CONTRACTS[network])


def _read(runner, **kwargs):
    answer = runner.esr_read("counter", enclave_wallet=ENCLAVE_WALLET, securelock_enclave=SECURELOCK,
                             securelock_version="v3", **kwargs)
    return answer["state"], answer["from_cache"], answer["checked_on_chain"]


def _key(network, registry=None):
    return f"{NETWORK_KEYS[network]}|{(registry or REGISTRIES[network]).lower()}|{ENCLAVE_WALLET.lower()}|counter"


def test_a_state_cached_on_one_network_is_not_served_on_the_network_set(w):
    runner = _runner(w, AMOY)
    assert _read(runner) == ({"network": "amoy"}, False, True)
    assert _read(runner) == ({"network": "amoy"}, True, True)
    assert w.tasks == [AMOY]
    _move(runner, BLOXBERG)
    assert _read(runner) == ({"network": "bloxberg"}, False, True)
    assert w.tasks == [AMOY, BLOXBERG]
    assert _read(runner) == ({"network": "bloxberg"}, True, True)
    # Each network's entry is kept: back on the first, its state is served without a task.
    _move(runner, AMOY)
    assert _read(runner) == ({"network": "amoy"}, True, True)
    assert w.tasks == [AMOY, BLOXBERG]


def test_a_cache_file_two_runners_share_keeps_each_networks_state_apart(w, tmp_path):
    file = str(tmp_path / "state.json")
    first = _runner(w, AMOY)
    first.enable_state_cache(file=file)
    assert _read(first) == ({"network": "amoy"}, False, True)
    second = _runner(w, BLOXBERG)
    second.enable_state_cache(file=file)
    assert _read(second) == ({"network": "bloxberg"}, False, True)
    assert w.tasks == [AMOY, BLOXBERG]
    third = _runner(w, AMOY)
    third.enable_state_cache(file=file)
    assert _read(third) == ({"network": "amoy"}, True, True)
    assert w.tasks == [AMOY, BLOXBERG]
    with open(file, encoding="utf-8") as stored:
        assert sorted(json.load(stored)) == sorted([_key(BLOXBERG), _key(AMOY)])


def test_the_runners_key_for_a_network_is_its_name_and_type_in_lower_case():
    assert EthernityCloudRunner("ETHEREUM", "SEPOLIA")._state_network() == "ethereum_sepolia"
    assert EthernityCloudRunner(*BLOXBERG)._state_network() == "bloxberg_testnet"


def test_the_cache_finds_an_entry_under_its_network_and_its_registry_alone():
    backend = {}
    cache = StateCache(backend=backend)
    cache.set("polygon_amoy", AMOY_REGISTRY, ENCLAVE_WALLET, "counter", {"n": 1}, 1, CID)
    assert list(backend) == [_key(AMOY)]
    entry = cache.get("polygon_amoy", AMOY_REGISTRY.lower(), ENCLAVE_WALLET.lower(), "counter")
    assert (entry["state"], entry["network"], entry["registry"]) == ({"n": 1}, "polygon_amoy", AMOY_REGISTRY)
    assert cache.get("ethereum_sepolia", AMOY_REGISTRY, ENCLAVE_WALLET, "counter") is None
    assert cache.get("polygon_amoy", REGISTRIES[BLOXBERG], ENCLAVE_WALLET, "counter") is None
    cache.invalidate("polygon_amoy", REGISTRIES[BLOXBERG], ENCLAVE_WALLET, "counter")
    assert cache.get("polygon_amoy", AMOY_REGISTRY, ENCLAVE_WALLET, "counter") is not None
    cache.invalidate("polygon_amoy", AMOY_REGISTRY, ENCLAVE_WALLET, "counter")
    assert backend == {}


# ---- what is served ----

def test_an_entry_of_the_registrys_version_and_another_cid_is_not_served(w):
    """Both cids are known and differ: they decide alone, whatever the versions say."""
    runner = _runner(w, AMOY)
    cache = runner.enable_state_cache()
    cache.set("polygon_amoy", AMOY_REGISTRY, ENCLAVE_WALLET, "counter", {"stale": True}, 1, cidv1_raw(b"other"))
    assert _read(runner) == ({"network": "amoy"}, False, True)
    assert w.tasks == [AMOY]


def test_an_entry_cached_under_another_registry_is_not_read(w):
    runner = _runner(w, AMOY)
    backend = {}
    cache = runner.enable_state_cache(backend=backend)
    cache.set("polygon_amoy", REGISTRIES[BLOXBERG], ENCLAVE_WALLET, "counter", {"another registry": 1}, 1, CID)
    assert _read(runner) == ({"network": "amoy"}, False, True)
    assert w.tasks == [AMOY] and sorted(backend) == sorted([_key(AMOY, REGISTRIES[BLOXBERG]), _key(AMOY)])


def test_the_versions_decide_only_where_a_cid_is_missing(w):
    runner = _runner(w, AMOY)
    cache = runner.enable_state_cache()
    cache.set("polygon_amoy", AMOY_REGISTRY, ENCLAVE_WALLET, "counter", {"no cid": True}, 1, None)
    answer = runner.esr_read("counter", enclave_wallet=ENCLAVE_WALLET, securelock_enclave=SECURELOCK,
                             securelock_version="v3")
    assert (answer["state"], answer["from_cache"], answer["standing"]) == ({"no cid": True}, True, SAVED)
    cache.set("polygon_amoy", AMOY_REGISTRY, ENCLAVE_WALLET, "counter", {"no cid": True}, 2, None)
    assert _read(runner) == ({"network": "amoy"}, False, True)


class _Payload(Exception):
    """What the state-fetch task of _asked raises: its payload."""


def _asked(w, key, **settings):
    """The payload of the state-fetch task esr_read runs for `key` on POLYGON AMOY with `settings`: the task is a
    stand-in that raises it."""
    runner = _runner(w, AMOY)

    def run(resources, enclave, version, code, **kwargs):
        raise _Payload(code)

    runner.run = run
    with pytest.raises(_Payload) as asked:
        runner.esr_read(key, enclave_wallet=ENCLAVE_WALLET, securelock_enclave=SECURELOCK, securelock_version="v3",
                        **settings)
    return asked.value.args[0]


@pytest.mark.parametrize("key", ["it's", 'say "hi"', "back\\slash", "two\nlines", "zürich-état-東京", "profile-7"])
def test_the_state_fetch_payload_names_the_key_as_a_string_literal_of_the_language(w, key):
    """A key with a single quote, a double quote, a backslash, a line end and one outside ASCII: the payload is
    esr_fetch(<json.dumps(key, ensure_ascii=False)>), and Python reads the literal back as the key."""
    payload = _asked(w, key)
    assert payload == f"esr_fetch({json.dumps(key, ensure_ascii=False)})"
    assert payload.startswith("esr_fetch(") and payload.endswith(")")
    assert ast.literal_eval(payload[len("esr_fetch("):-1]) == key


def test_profile_7_gives_esr_fetch_of_its_double_quoted_literal(w):
    assert _asked(w, "profile-7") == 'esr_fetch("profile-7")'


def test_a_read_code_the_caller_gives_is_the_payload_as_it_stands(w):
    assert _asked(w, "it's", read_code="read_it('x')") == "read_it('x')"


def test_a_fetched_state_the_registry_does_not_hold_is_given_with_its_standing_and_not_cached(w):
    runner = _runner(w, AMOY)
    backend = {}
    runner.enable_state_cache(backend=backend)
    w.fetched = {"version": 1, "cid": cidv1_raw(b"not the registry's")}
    answer = runner.esr_read("counter", enclave_wallet=ENCLAVE_WALLET, securelock_enclave=SECURELOCK,
                             securelock_version="v3")
    assert (answer["from_cache"], answer["checked_on_chain"], answer["standing"]) == (False, True, UNSAVED)
    assert backend == {}


# ---- the network of one esr_read ----

class MovingBackend(dict):
    """A cache backend whose first get() is the moment another thread moves `runner` to BLOXBERG TESTNET."""

    def __init__(self, runner):
        super().__init__()
        self.runner = runner
        self.moved = False

    def get(self, k, default=None):
        if not self.moved:
            self.moved = True
            _move(self.runner, BLOXBERG)
        return super().get(k, default)


def test_esr_read_checks_the_entry_of_the_network_it_was_called_on_against_that_networks_registry(w):
    runner = _runner(w, AMOY)
    backend = MovingBackend(runner)
    cache = runner.enable_state_cache(backend=backend)
    cache.set("polygon_amoy", AMOY_REGISTRY, ENCLAVE_WALLET, "counter", STATES[AMOY], 1, CID)
    del w.chain.called[:]
    assert _read(runner) == ({"network": "amoy"}, True, True)
    assert backend.moved and (runner.network_name, runner.network_type) == BLOXBERG
    assert AMOY_REGISTRY.lower() in w.chain.called
    assert REGISTRIES[BLOXBERG].lower() not in w.chain.called
    assert w.tasks == []


def test_esr_read_runs_no_state_fetch_task_on_a_network_the_runner_was_moved_to(w):
    """The entry of the network the read was called on is not current there (its CID differs from the
    registry's), and the runner is on another network when the task would be run: none is run."""
    runner = _runner(w, AMOY)
    cache = runner.enable_state_cache(backend=MovingBackend(runner))
    cache.set("polygon_amoy", AMOY_REGISTRY, ENCLAVE_WALLET, "counter", STATES[AMOY], 2, cidv1_raw(b"another"))
    with pytest.raises(RuntimeError) as refused:
        _read(runner)
    assert str(refused.value) == (
        "esr_read('counter') was called on POLYGON AMOY, and the runner was moved to BLOXBERG TESTNET before "
        "its state-fetch task: no task was run. Call esr_read again on the network meant.")
    assert w.tasks == []


def test_in_local_mode_a_results_states_are_cached_as_it_states_them_under_no_registry():
    runner = EthernityCloudRunner("LOCAL")
    envelope = {"ecld": 1, "type": "json", "data": None, "esr": {"wallet": ENCLAVE_WALLET, "entries": [
        {"key": "counter", "version": 3, "cid": CID, "state": {"local": True}}, {"key": 1, "version": 1}]}}
    result = runner._local_states(runner._apply_envelope({"success": True, "value": json.dumps(envelope)}))
    assert [item["standing"] for item in result["result_states"]] == [None, None]
    assert result["result_states"][0]["why"] == "LOCAL mode reads no chain"
    entry = runner.state_cache.get("local_testnet", "", ENCLAVE_WALLET, "counter")
    assert (entry["state"], entry["version"], entry["registry"]) == ({"local": True}, 3, "")
