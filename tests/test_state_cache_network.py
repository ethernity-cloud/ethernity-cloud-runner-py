"""The ESR state cache keeps each network's entries under that network: each
network's PoX names a state registry of its own, which holds its own state
for a wallet and a key, so esr_read on one network serves no state cached on
another, in a runner moved with set_network and in a cache file two runners
share. One esr_read reads the network once: its cache key, its free check
and its state-fetch task are those of the network the call began on. An
entry ethernity-cloud-runner-py 0.5.38 wrote under the wallet and the key
alone is served when the registry holds its cid. Over a stand-in chain with
the release's contracts (runner_world.py), the runners on BLOXBERG TESTNET
and on POLYGON AMOY with the deployment's contracts: the state registry
holds the key "counter" of the wallet at version 1 with CID, and the
state-fetch task is a stand-in whose result carries the state of the network
the runner is on."""
import json

import pytest
from web3 import Web3

from chain_standin import Pox, StateRegistry, state_commit
from ethernity_cloud_runner_py.ipfs import cidv1_raw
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
ENCLAVE_WALLET = "0x" + "5E" * 20
SECURELOCK = "my-dapp-securelock"
CID = cidv1_raw(b"counter at version 1")
# The state each network's enclave holds under the key "counter".
STATES = {BLOXBERG: {"network": "bloxberg"}, AMOY: {"network": "amoy"}}


@pytest.fixture
def w(monkeypatch):
    """The world with POLYGON AMOY's PoX and state registry beside BLOXBERG TESTNET's; each registry holds
    "counter" of the wallet at version 1 with CID. `tasks` lists the networks the state-fetch tasks ran on, in
    order."""
    made = world(monkeypatch)
    made.chain.deploy(AMOY_POX, Pox(TOKEN, dict(ADDRESSES, state_registry=AMOY_REGISTRY)))
    made.chain.deploy(AMOY_REGISTRY, StateRegistry())
    for registry in REGISTRIES.values():
        state_commit(made.chain, registry, ENCLAVE_WALLET, "counter", CID)
    made.chain.mine()
    made.tasks = []
    return made


def _runner(w, network):
    """A connected `network` runner on the world's chain whose run() is the state-fetch task: its result is an
    envelope carrying the state of the network the runner is on, at version 1 with CID."""
    runner = EthernityCloudRunner(*network, contracts=CONTRACTS[network])
    runner._clock = w.clock
    runner.set_private_key(KEY)
    runner.connect()

    def run(resources, enclave, version, code, **kwargs):
        on = (runner.network_name, runner.network_type)
        w.tasks.append(on)
        envelope = {"ecld": 1, "type": "json", "data": None, "esr": {"wallet": ENCLAVE_WALLET, "entries": [
            {"key": "counter", "state": STATES[on], "version": 1, "cid": CID}]}}
        runner.result = runner._apply_envelope({"success": True, "value": json.dumps(envelope)})

    runner.run = run
    return runner


def _move(runner, network):
    runner.set_network(*network, contracts=CONTRACTS[network])


def _read(runner):
    answer = runner.esr_read("counter", enclave_wallet=ENCLAVE_WALLET, securelock_enclave=SECURELOCK,
                             securelock_version="v3")
    return answer["state"], answer["from_cache"], answer["checked_on_chain"]


def test_a_state_cached_on_one_network_is_not_served_on_the_network_set(w):
    runner = _runner(w,AMOY)
    assert _read(runner) == ({"network": "amoy"}, False, False)
    assert _read(runner) == ({"network": "amoy"}, True, True)
    assert w.tasks == [AMOY]
    _move(runner, BLOXBERG)
    assert _read(runner) == ({"network": "bloxberg"}, False, False)
    assert w.tasks == [AMOY, BLOXBERG]
    assert _read(runner) == ({"network": "bloxberg"}, True, True)
    # Each network's entry is kept: back on the first, its state is served without a task.
    _move(runner, AMOY)
    assert _read(runner) == ({"network": "amoy"}, True, True)
    assert w.tasks == [AMOY, BLOXBERG]


def test_a_cache_file_two_runners_share_keeps_each_networks_state_apart(w,tmp_path):
    file = str(tmp_path / "state.json")
    first = _runner(w,AMOY)
    first.enable_state_cache(file=file)
    assert _read(first) == ({"network": "amoy"}, False, False)
    second = _runner(w,BLOXBERG)
    second.enable_state_cache(file=file)
    assert _read(second) == ({"network": "bloxberg"}, False, False)
    assert w.tasks == [AMOY, BLOXBERG]
    third = _runner(w,AMOY)
    third.enable_state_cache(file=file)
    assert _read(third) == ({"network": "amoy"}, True, True)
    assert w.tasks == [AMOY, BLOXBERG]
    with open(file, encoding="utf-8") as stored:
        assert sorted(json.load(stored)) == [
            f"bloxberg_testnet|{ENCLAVE_WALLET.lower()}|counter", f"polygon_amoy|{ENCLAVE_WALLET.lower()}|counter"]


def test_the_runners_key_for_a_network_is_its_name_and_type_in_lower_case():
    assert EthernityCloudRunner("ETHEREUM", "SEPOLIA")._state_network() == "ethereum_sepolia"
    assert EthernityCloudRunner(*BLOXBERG)._state_network() == "bloxberg_testnet"


def test_the_cache_finds_an_entry_under_the_network_it_was_set_under_alone():
    cache = StateCache()
    cache.set(ENCLAVE_WALLET, "counter", {"n": 1}, 1, CID, network="polygon_amoy")
    assert cache.get(ENCLAVE_WALLET, "counter", network="polygon_amoy")["state"] == {"n": 1}
    assert cache.get(ENCLAVE_WALLET.lower(), "counter", network="polygon_amoy")["network"] == "polygon_amoy"
    assert cache.get(ENCLAVE_WALLET, "counter", network="ethereum_sepolia") is None
    assert cache.get(ENCLAVE_WALLET, "counter") is None
    cache.invalidate(ENCLAVE_WALLET, "counter", network="ethereum_sepolia")
    assert cache.get(ENCLAVE_WALLET, "counter", network="polygon_amoy") is not None
    cache.invalidate(ENCLAVE_WALLET, "counter", network="polygon_amoy")
    assert cache.get(ENCLAVE_WALLET, "counter", network="polygon_amoy") is None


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
    runner = _runner(w,AMOY)
    backend = MovingBackend(runner)
    cache = runner.enable_state_cache(backend=backend)
    cache.set(ENCLAVE_WALLET, "counter", STATES[AMOY], 1, CID, network="polygon_amoy")
    del w.chain.called[:]
    assert _read(runner) == ({"network": "amoy"}, True, True)
    assert backend.moved and (runner.network_name, runner.network_type) == BLOXBERG
    assert AMOY_REGISTRY.lower() in w.chain.called
    assert REGISTRIES[BLOXBERG].lower() not in w.chain.called
    assert w.tasks == []


def test_esr_read_runs_no_state_fetch_task_on_a_network_the_runner_was_moved_to(w):
    """The entry of the network the read was called on is not current there (its CID differs from the
    registry's), and the runner is on another network when the task would be run: none is run."""
    runner = _runner(w,AMOY)
    cache = runner.enable_state_cache(backend=MovingBackend(runner))
    cache.set(ENCLAVE_WALLET, "counter", STATES[AMOY], 2, cidv1_raw(b"another"), network="polygon_amoy")
    with pytest.raises(RuntimeError) as refused:
        _read(runner)
    assert str(refused.value) == (
        "esr_read('counter') was called on POLYGON AMOY, and the runner was moved to BLOXBERG TESTNET before "
        "its state-fetch task: no task was run. Call esr_read again on the network meant.")
    assert w.tasks == []


# ---- the entries ethernity-cloud-runner-py 0.5.38 wrote ----

LEGACY_KEY = f"{ENCLAVE_WALLET.lower()}|counter"


def _legacy(cid):
    """A backend holding what 0.5.38 cached for the key "counter": version 1 with `cid`, keyed by the wallet
    and the key."""
    return {LEGACY_KEY: {"state": {"network": "written by 0.5.38"}, "version": 1, "cid": cid,
                         "wallet": ENCLAVE_WALLET, "savedAt": 1}}


def test_an_entry_of_0_5_38_whose_cid_the_registry_holds_is_served_and_cached_under_the_network(w):
    runner = _runner(w,AMOY)
    backend = _legacy(CID)
    runner.enable_state_cache(backend=backend)
    assert _read(runner) == ({"network": "written by 0.5.38"}, True, True)
    assert w.tasks == []
    assert sorted(backend) == [LEGACY_KEY, f"polygon_amoy|{ENCLAVE_WALLET.lower()}|counter"]
    assert backend[f"polygon_amoy|{ENCLAVE_WALLET.lower()}|counter"]["cid"] == CID
    # The entry under the network's key serves the next read.
    del backend[LEGACY_KEY]
    assert _read(runner) == ({"network": "written by 0.5.38"}, True, True)
    assert w.tasks == []


def test_an_entry_of_0_5_38_in_a_cache_file_is_served(w,tmp_path):
    file = tmp_path / "state.json"
    file.write_text(json.dumps(_legacy(CID)), encoding="utf-8")
    runner = _runner(w,AMOY)
    runner.enable_state_cache(file=str(file))
    assert _read(runner) == ({"network": "written by 0.5.38"}, True, True)
    assert w.tasks == []
    assert sorted(json.loads(file.read_text(encoding="utf-8"))) == [
        LEGACY_KEY, f"polygon_amoy|{ENCLAVE_WALLET.lower()}|counter"]


@pytest.mark.parametrize("cid", ["", None, cidv1_raw(b"another")], ids=["empty", "none", "another"])
def test_an_entry_of_0_5_38_is_served_only_for_the_cid_the_registry_holds(w,cid):
    """Its version, 1, is the registry's: a version alone serves no entry of 0.5.38."""
    runner = _runner(w,AMOY)
    runner.enable_state_cache(backend=_legacy(cid))
    assert _read(runner) == ({"network": "amoy"}, False, cid is not None and cid != "")
    assert w.tasks == [AMOY]


def test_an_entry_of_the_network_is_read_before_an_entry_of_0_5_38(w):
    runner = _runner(w,AMOY)
    backend = _legacy(CID)
    cache = runner.enable_state_cache(backend=backend)
    cache.set(ENCLAVE_WALLET, "counter", STATES[AMOY], 1, CID, network="polygon_amoy")
    assert _read(runner) == ({"network": "amoy"}, True, True)


def test_an_entry_set_without_a_network_is_kept_under_the_wallet_and_the_key():
    backend = {}
    cache = StateCache(backend=backend)
    cache.set(ENCLAVE_WALLET, "counter", {"n": 3}, 3, CID)
    assert list(backend) == [f"{ENCLAVE_WALLET.lower()}|counter"]
    assert "network" not in backend[f"{ENCLAVE_WALLET.lower()}|counter"]
    assert cache.get(ENCLAVE_WALLET, "counter")["version"] == 3
    assert cache.get(ENCLAVE_WALLET, "counter", network="polygon_amoy") is None
