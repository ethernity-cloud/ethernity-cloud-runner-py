"""EthernityCloudRunner: the storage client its uploads and reads go through,
the client of the payload intake, which takes no file, and the refusal of a
run whose storage is no IPFS API of the caller's own.

The runner is constructed without a key or a connection; nothing here reaches
a chain or a storage endpoint."""
from types import SimpleNamespace

import pytest

from ethernity_cloud_runner_py import ipfs
from ethernity_cloud_runner_py.enums import ECNetwork
from ethernity_cloud_runner_py.ipfs import INTAKE_TAKES_NO_FILE, IPFSClient, PUBLIC_INTAKE, StorageRefused
from ethernity_cloud_runner_py.runner import NO_STORAGE, EthernityCloudRunner

RESOURCES = {"taskPrice": 1, "cpu": 1, "memory": 1, "storage": 1,
             "bandwidth": 1, "duration": 1, "validators": 1}


def test_intake_is_built_on_first_use():
    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    assert runner.ipfs_client is None
    client = runner.storage()
    assert isinstance(client, IPFSClient)
    assert client.intake_url == PUBLIC_INTAKE
    assert client.api_url == f"{PUBLIC_INTAKE}/api/v0"
    assert client.network == "bloxberg_testnet"
    assert client.headers == {}
    assert runner.storage() is client


def test_the_default_storage_takes_no_file_and_makes_no_request(monkeypatch):
    asked = []
    for method in ("post", "get"):
        monkeypatch.setattr(ipfs.requests, method, lambda url, *arguments, **keywords: asked.append(url))
    runner = EthernityCloudRunner()
    with pytest.raises(StorageRefused) as refused:
        runner.storage().upload_to_ipfs(b"challenge")
    assert refused.value.reason == INTAKE_TAKES_NO_FILE and asked == []
    assert not hasattr(runner.storage(), "pending")


def test_set_storage_ipfs_answers_none_and_makes_no_request(monkeypatch):
    asked = []
    for method in ("post", "get"):
        monkeypatch.setattr(ipfs.requests, method, lambda url, *arguments, **keywords: asked.append(url))
    runner = EthernityCloudRunner()
    assert runner.set_storage_ipfs("http://kubo.invalid:5001/api/v0", "writer-token") is None
    assert asked == []
    client = runner.storage()
    assert (client.api_url, client.headers, client.intake_url) == (
        "http://kubo.invalid:5001/api/v0", {"authorization": "writer-token"}, "")


def test_set_network_rebuilds_the_intake_network_key():
    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    runner.set_public_intake()
    runner.set_network("BLOXBERG", "TESTNET_UNSAFE")
    client = runner.storage()
    assert client.network == "bloxberg_testnet_unsafe"
    assert client.intake_url == PUBLIC_INTAKE


def test_set_network_rebuilds_the_default_intake():
    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    before = runner.storage()
    runner.set_network("POLYGON", "AMOY")
    after = runner.storage()
    assert after is not before
    assert after.network == "polygon_amoy"


def test_set_network_keeps_the_intake_base_url():
    runner = EthernityCloudRunner()
    runner.set_public_intake("https://intake.example/")
    runner.set_network("IOTEX", "TESTNET")
    client = runner.storage()
    assert client.intake_url == "https://intake.example"
    assert client.api_url == "https://intake.example/api/v0"
    assert client.network == "iotex_testnet"


def test_set_network_leaves_an_own_kubo_client_alone():
    runner = EthernityCloudRunner()
    runner.set_storage_ipfs("http://kubo:5001/api/v0", "writer-token")
    own = runner.storage()
    runner.set_network("IOTEX", "TESTNET")
    assert runner.storage() is own
    assert own.intake_url == ""
    assert own.headers == {"authorization": "writer-token"}


def test_close_drops_the_storage_and_the_next_use_rebuilds_it():
    runner = EthernityCloudRunner()
    first = runner.storage()
    runner.close()
    assert runner.ipfs_client is None
    assert runner.storage() is not first


NETWORKS = [(name, kind) for name, network in vars(ECNetwork).items() if not name.startswith("_")
            for kind in vars(network) if not kind.startswith("_")]
STORAGES = {
    "none set": lambda runner: None,
    "the bootnode's intake": lambda runner: runner.set_public_intake(),
    "an intake of one's own": lambda runner: runner.set_public_intake("https://intake.example"),
}
CALLS = {
    "run()": lambda runner: runner.run(RESOURCES, "my-dapp-securelock", "v3", '___etny_result___("x")'),
    "run_session()": lambda runner: runner.run_session(RESOURCES, "my-dapp-securelock", "v3",
                                                       '___etny_result___("x")'),
}


@pytest.mark.parametrize("call", list(CALLS))
@pytest.mark.parametrize("storage", list(STORAGES))
@pytest.mark.parametrize("network", NETWORKS, ids=[f"{name} {kind}" for name, kind in NETWORKS])
def test_a_run_without_an_api_of_the_callers_own_is_refused_before_anything_is_sent(network, storage, call):
    """No payload intake serves a network of this release: a connected runner (its contract a stand-in that
    nothing reaches) whose storage is no API of its own is refused, naming the setting that names one."""
    runner = EthernityCloudRunner(*network)
    runner.contract = SimpleNamespace()
    STORAGES[storage](runner)
    with pytest.raises(RuntimeError) as refused:
        CALLS[call](runner)
    assert str(refused.value) == NO_STORAGE
    assert "set_storage_ipfs(url, token)" in NO_STORAGE
    assert not runner.is_running() and runner.task_thread is None


def test_a_runner_with_its_own_kubo_resolves_it():
    runner = EthernityCloudRunner("IOTEX", "TESTNET")
    runner.set_storage_ipfs("http://kubo:5001/api/v0", "writer-token")
    runner._resolve_storage()
    assert runner.storage().intake_url == ""
    assert runner.storage().headers == {"authorization": "writer-token"}


def test_a_runner_reads_through_the_default_client():
    client = EthernityCloudRunner("IOTEX", "TESTNET").storage()
    assert client.api_url == f"{PUBLIC_INTAKE}/api/v0"
    assert client.headers == {}
