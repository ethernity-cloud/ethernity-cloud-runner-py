"""EthernityCloudRunner: a task the enclave reports with a non-zero task code
ends in ERROR, with its error report kept as the result; the run's input
dataset is sent with the request; the payload and input strings hold the
digests under the request digest key of the request's client challenge,
against pox-smart-contract-litvm spec/reserved-prefixes.json requestStrings
at SPEC_COMMIT (its vectors and its cases). The LOCAL-mode runs talk to a
stand-in for the ecld-test API; the input metadata is built against a
stand-in storage."""
import hashlib
import io
import json
import urllib.request
from types import SimpleNamespace

import pytest
from cryptography.exceptions import InvalidTag
from eth_account import Account

from ethernity_cloud_runner_py import task_digest
from ethernity_cloud_runner_py.ipfs import cidv1_raw
from ethernity_cloud_runner_py.key_sets import KeySet
from ethernity_cloud_runner_py.request_strings import raw_cid_digest
from ethernity_cloud_runner_py.result_keys import RequestKeys, new_request_keys
from ethernity_cloud_runner_py.runner import NO_REQUEST_KEYS, EthernityCloudRunner
from ethernity_cloud_runner_py.task_digest import DIGEST_HEX

from suite2_reference import open_envelope, spec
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
    """An IPFS client stand-in: an API of the caller's own (no intake) that keeps what it is given and answers
    `cid`."""
    intake_url = ""

    def __init__(self, cid="QmInput"):
        self.uploads = []
        self.cid = cid

    def upload_to_ipfs(self, data):
        self.uploads.append(data)
        return self.cid


def _metadata_runner(input_data, session=False, client_challenge=None, cid="QmInput"):
    """A BLOXBERG TESTNET runner of KEY's wallet, with the key set of test_set_network's trustedzone and the keys
    and the challenge CID of a request, its client challenge `client_challenge` (one drawn where None), over a
    stand-in storage that answers `cid`."""
    r = EthernityCloudRunner("BLOXBERG", "TESTNET")
    storage = _Storage(cid)
    r.storage = lambda: storage
    r.signer = Account.from_key(KEY)
    r.trustedzone_key_set = KeySet(1, TRUSTEDZONE_PUBLIC_KEY)
    r.contract = SimpleNamespace(get_protocol_address=lambda: r.network_config.PROTOCOL_ADDRESS)
    r.challenge_ipfs_hash, r.challenge_line = CHALLENGE_CID, "the challenge's line"
    keys = new_request_keys()
    r.request_keys = keys if client_challenge is None else RequestKeys(client_challenge, keys.result_key_seed)
    r.input_data = input_data
    r._session_request = session
    return r, storage


def _digest(r, role, plaintext):
    """The request's digest of `plaintext` for `role` under the request digest key of the runner's keys."""
    key = task_digest.request_digest_key(r.request_keys.client_challenge)
    return task_digest.request_digest(key, role, plaintext).hex()


def test_an_input_dataset_is_uploaded_sealed_and_named_with_its_digest_under_the_request_digest_key():
    """The input is sealed as kind 0x03, bound to the wallet, the network's chain and PoX and the digest
    of the request's challenge CID: it opens under the trustedzone's key with those values."""
    data = "the dataset"
    r, storage = _metadata_runner(data)
    assert r.input_metadata() == f"v4:QmInput:{_digest(r, 'input', data.encode())}"
    assert _digest(r, "input", data.encode()) != hashlib.sha256(data.encode()).hexdigest()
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
        assert r.input_metadata() == f"v4::{_digest(r, 'input', b'')}"
        assert storage.uploads == []


def test_a_session_request_carries_no_input():
    r, storage = _metadata_runner("ignored", session=True)
    assert r.input_metadata() == f"v4s::{_digest(r, 'input', b'')}"
    assert storage.uploads == []


def _vectors():
    """(the vectors' client challenge, reserved-prefixes.json requestStrings.vectors by name)."""
    challenge = spec("proof-tags.json")["vectors"]["proofKey"]["challenge"]
    return challenge, {vector["name"]: vector for vector in spec("reserved-prefixes.json")["requestStrings"]["vectors"]}


def _written():
    """The strings the runner writes, with the vectors' client challenge, for the vectors' payload and input, for
    a task with no input and for a session's request."""
    challenge, vectors = _vectors()
    payload, given = vectors["payload"], vectors["input"]
    r, _ = _metadata_runner(None, client_challenge=challenge, cid=payload["cid"])
    written = {"payload": r.payload_metadata(payload["plaintext"])}
    r, _ = _metadata_runner(given["plaintext"], client_challenge=challenge, cid=given["cid"])
    written["input"] = r.input_metadata()
    written["no-input"] = _metadata_runner(None, client_challenge=challenge)[0].input_metadata()
    written["session"] = _metadata_runner("ignored", session=True, client_challenge=challenge)[0].input_metadata()
    return written


def test_the_runner_writes_the_four_request_strings_of_the_vectors_letter_for_letter():
    """reserved-prefixes.json requestStrings.vectors, the client challenge proof-tags.json's vectors.proofKey's:
    the payload's and the input's digest of its plaintext under the request digest key, and of the empty
    plaintext for a task with no input and a session's request."""
    _, vectors = _vectors()
    assert list(vectors) == ["payload", "input", "no-input", "session"]
    written = _written()
    for name, vector in vectors.items():
        assert written[name] == vector["string"], name
        assert written[name].split(":")[2] == vector["checksum"], name


def test_a_runner_that_holds_no_keys_of_a_request_writes_no_string_and_its_storage_takes_nothing():
    for session, data in ((False, "the dataset"), (False, None), (True, None)):
        r, storage = _metadata_runner(data, session=session)
        r.request_keys = None
        with pytest.raises(RuntimeError) as refused:
            r.input_metadata()
        assert str(refused.value) == NO_REQUEST_KEYS
        with pytest.raises(RuntimeError) as refused:
            r.payload_metadata("code")
        assert str(refused.value) == NO_REQUEST_KEYS
        assert storage.uploads == []
    assert NO_REQUEST_KEYS == ("The payload and input strings of a request hold digests under the keys of its "
                               "challenge, and this runner holds none: image_metadata() draws them. Nothing was "
                               "sealed or added.")


def test_the_strings_of_the_trustedzones_cases_are_the_runners_but_those_of_the_sha256_rule():
    """reserved-prefixes.json requestStrings.cases: a payload string of three fields whose third is 64 lower-case
    hex digits is the one the runner writes for the vectors' payload, and an input string that names a CID with
    such a third field the one it writes for the vectors' input; but payload-sha256-of-its-plaintext, whose
    payload string is the SHA-256 rule's and ends under 6, and the input strings v4::<64 hex digits> of
    input-another-checksum and input-sha256-of-the-empty-string (the SHA-256 rule's, ending under 7), which are
    not the string the runner writes for a task with no input."""
    _, vectors = _vectors()
    cases = spec("reserved-prefixes.json")["requestStrings"]["cases"]["cases"]
    assert len(cases) == 14
    written = _written()
    by_name = {case["name"]: case for case in cases}
    for case in cases:
        payload, given = case["payload"].split(":"), case["input"].split(":")
        if len(payload) == 3 and DIGEST_HEX.fullmatch(payload[2]):
            if case["name"] == "payload-sha256-of-its-plaintext":
                assert case["payload"] != written["payload"]
            else:
                assert case["payload"] == written["payload"], case["name"]
        if len(given) == 3 and given[1] and DIGEST_HEX.fullmatch(given[2]):
            assert case["input"] == written["input"], case["name"]
        if given[:2] == ["v4", ""] and len(given) == 3 and DIGEST_HEX.fullmatch(given[2]):
            assert case["name"] in ("input-another-checksum", "input-sha256-of-the-empty-string"), case["name"]
            assert case["input"] != written["no-input"], case["name"]
    older = by_name["payload-sha256-of-its-plaintext"]
    payload = vectors["payload"]
    assert older["payload"] == (f"v4:{payload['cid']}:"
                                f"{hashlib.sha256(payload['plaintext'].encode('utf-8')).hexdigest()}")
    assert older["ends"] == {"code": 6, "text": "PAYLOAD CHECKSUM DOESN'T MATCH"}
    empty = by_name["input-sha256-of-the-empty-string"]
    assert empty["input"] == f"v4::{hashlib.sha256(b'').hexdigest()}"
    assert empty["ends"] == {"code": 7, "text": "INPUT CHECKSUM DOESN'T MATCH"}


def test_input_data_must_be_a_string(monkeypatch):
    _local_api(monkeypatch, 0, "SUCCESS", "ok")
    r = EthernityCloudRunner("LOCAL", "LOCAL")
    try:
        r.run(None, "demo", "v3", "f()", input_data=b"bytes")
    except TypeError as e:
        assert "input_data" in str(e)
    else:
        raise AssertionError("bytes input_data was accepted")
