"""EthernityCloudRunner: a task the enclave reports with a non-zero task code
ends in ERROR, with its error report kept as the result; the run's input
dataset is sent with the request. The LOCAL-mode runs talk to a stand-in for
the ecld-test API; the input metadata is built against a stand-in storage."""
import hashlib
import io
import json
import urllib.request
from types import SimpleNamespace

import pytest
from cryptography.exceptions import InvalidTag
from eth_account import Account

from ethernity_cloud_runner_py.enums import ZERO_CHECKSUM
from ethernity_cloud_runner_py.ipfs import cidv1_raw
from ethernity_cloud_runner_py.key_sets import KeySet
from ethernity_cloud_runner_py.request_strings import raw_cid_digest
from ethernity_cloud_runner_py.runner import EthernityCloudRunner

from suite2_reference import open_envelope
from test_set_network import KEY, TRUSTEDZONE_PRIVATE_KEY, TRUSTEDZONE_PUBLIC_KEY

CHALLENGE_CID = cidv1_raw(b"the challenge's line")


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _local_api(monkeypatch, task_code, task_code_name, result):
    """Serve /v1/health and /v1/task; returns the list of task request bodies."""
    bodies = []

    def urlopen(req, timeout=None):
        if isinstance(req, str):
            return _Response(json.dumps({"backend": []}).encode())
        bodies.append(json.loads(req.data))
        return _Response(json.dumps({
            "task_code": task_code, "task_code_name": task_code_name,
            "result": result, "checksum": hashlib.sha256(result.encode()).hexdigest(),
        }).encode())
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return bodies


def _run_local(**kwargs):
    r = EthernityCloudRunner("LOCAL", "LOCAL")
    r.run(None, "demo", "v3", "f()", **kwargs)
    r.task_thread.join(10)
    return r


def test_a_task_with_task_code_zero_succeeds(monkeypatch):
    _local_api(monkeypatch, 0, "SUCCESS", "ok")
    r = _run_local()
    state = r.get_state()
    assert state["status"] == "SUCCESS"
    assert state["last_error"] is None
    assert r.get_result()["success"] is True


def test_a_task_that_raised_in_the_enclave_is_an_error_with_its_report(monkeypatch):
    report = "BASE_EXCEPTION: RuntimeError('boom')\nTraceback ..."
    _local_api(monkeypatch, 4, "BASE_EXCEPTION", report)
    r = _run_local()
    state = r.get_state()
    assert state["status"] == "ERROR"
    assert "BASE_EXCEPTION (4)" in state["last_error"]
    result = r.get_result()
    assert result["success"] is False
    assert result["result_task_code_int"] == 4
    assert result["value"] == report


def test_the_input_dataset_reaches_the_task(monkeypatch):
    bodies = _local_api(monkeypatch, 0, "SUCCESS", "ok")
    _run_local(input_data="a,b,c\n1,2,3")
    assert bodies == [{"payload": "f()", "input": "a,b,c\n1,2,3"}]


def test_a_task_without_input_sends_none(monkeypatch):
    bodies = _local_api(monkeypatch, 0, "SUCCESS", "ok")
    _run_local()
    assert bodies[0]["input"] is None


class _Storage:
    """An IPFS client stand-in: an API (no intake), nothing held."""
    intake_url = ""

    def __init__(self):
        self.uploads = []

    def held_entry(self, key):
        return None

    def upload_to_ipfs(self, data, held_key=None, operation=None, held_challenge=None):
        self.uploads.append(data)
        return "QmInput"


def _metadata_runner(input_data, session=False):
    """A BLOXBERG TESTNET runner of KEY's wallet, with the key set of test_set_network's trustedzone and a
    request's challenge CID, over a stand-in storage."""
    r = EthernityCloudRunner("BLOXBERG", "TESTNET")
    storage = _Storage()
    r.storage = lambda: storage
    r.signer = Account.from_key(KEY)
    r.trustedzone_key_set = KeySet(1, TRUSTEDZONE_PUBLIC_KEY)
    r.contract = SimpleNamespace(get_protocol_address=lambda: r.network_config.PROTOCOL_ADDRESS)
    r.challenge_ipfs_hash, r.challenge_line = CHALLENGE_CID, "the challenge's line"
    r.input_data = input_data
    r._session_request = session
    return r, storage


def test_an_input_dataset_is_uploaded_sealed_and_named_with_its_sha256():
    """The input is sealed as kind 0x03, bound to the wallet, the network's chain and PoX and the digest
    of the request's challenge CID: it opens under the trustedzone's key with those values."""
    data = "the dataset"
    r, storage = _metadata_runner(data)
    assert r.input_metadata() == f"v4:QmInput:{hashlib.sha256(data.encode()).hexdigest()}"
    assert r.file_set_hash == "QmInput"
    [envelope] = storage.uploads
    assert envelope[:4] == b"ECE2" and envelope[12] == 0x03
    entry = r.network_config
    assert open_envelope(envelope, TRUSTEDZONE_PRIVATE_KEY, entry.CHAIN_ID, entry.PROTOCOL_ADDRESS,
                         r.signer.address, raw_cid_digest(CHALLENGE_CID)) == data.encode()
    with pytest.raises(InvalidTag):
        open_envelope(envelope, TRUSTEDZONE_PRIVATE_KEY, entry.CHAIN_ID, entry.PROTOCOL_ADDRESS,
                      Account.from_key("0x" + "22" * 32).address, raw_cid_digest(CHALLENGE_CID))


def test_no_input_is_the_empty_metadata():
    for empty in (None, ""):
        r, storage = _metadata_runner(empty)
        assert r.input_metadata() == f"v4::{ZERO_CHECKSUM}"
        assert storage.uploads == []


def test_a_session_request_carries_no_input():
    r, storage = _metadata_runner("ignored", session=True)
    assert r.input_metadata() == f"v4s::{ZERO_CHECKSUM}"
    assert storage.uploads == []


def test_input_data_must_be_a_string(monkeypatch):
    _local_api(monkeypatch, 0, "SUCCESS", "ok")
    r = EthernityCloudRunner("LOCAL", "LOCAL")
    try:
        r.run(None, "demo", "v3", "f()", input_data=b"bytes")
    except TypeError as e:
        assert "input_data" in str(e)
    else:
        raise AssertionError("bytes input_data was accepted")
