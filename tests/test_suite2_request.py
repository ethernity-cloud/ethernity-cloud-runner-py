"""A suite-2 request as create_task makes it: the image string names the
challenge's CID in field 4 and leaves field 5 empty; the payload and the
input strings name suite 2; the challenge's line opens to the blob of the
request's own keys, which the key store keeps under the CID; the payload and
the input are bound to the runner's wallet, the network's chain and PoX and
the digest of the challenge CID, and every file is added to the caller's
API; the strings hold the payload's and the input's digest under the request
digest key of the keys the key store kept for the request. A runner whose storage is a payload intake's takes no file: create_task
ends with ipfs.StorageRefused, nothing added and nothing sent. A session's
request names a session by its prefix.

No chain: the runner and the API of request_standin.py, the runner sealing
to test_set_network's trustedzone key set."""
import base64
import hashlib

import pytest

from ethernity_cloud_runner_py import ipfs, task_digest
from ethernity_cloud_runner_py.ipfs import INTAKE_TAKES_NO_FILE, StorageRefused, cidv1_raw
from ethernity_cloud_runner_py.request_strings import raw_cid_digest, suite_of
from ethernity_cloud_runner_py.suite2_kem import KEM

from request_standin import Kubo, task_runner
from suite2_reference import open_envelope, read_blob
from test_set_network import TRUSTEDZONE_PRIVATE_KEY


@pytest.fixture
def sealed(monkeypatch, tmp_path):
    """The key store of the request's keys is a directory of the test's own."""
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))


def _requested(monkeypatch):
    """(runner, sent, kubo): a runner of request_standin over the API `kubo`, whose adds keep the request's
    strings in `sent`."""
    kubo = Kubo()
    monkeypatch.setattr(ipfs.requests, "post", kubo.post)
    sent = []
    runner = task_runner(lambda metadata: sent.append(tuple(metadata)) or True)
    return runner, sent, kubo


def test_a_request_names_suite_2_and_its_challenge_and_binds_its_objects(sealed, monkeypatch):
    runner, sent, kubo = _requested(monkeypatch)
    runner.input_data = "the input"
    assert runner.create_task("the code") is True
    image, payload, input_string, node = sent[0]
    fields = image.split(":")
    cid = runner.challenge_ipfs_hash
    assert fields[0] == "v3" and fields[4] == cid and fields[5] == "" and len(fields) == 6
    assert cid == cidv1_raw(runner.challenge_line.encode("ascii"))
    assert suite_of(payload) == suite_of(input_string) == (2, False)
    entry = runner.network_config
    challenge, result_key = read_blob(open_envelope(base64.b64decode(runner.challenge_line), TRUSTEDZONE_PRIVATE_KEY,
                                                    entry.CHAIN_ID, entry.PROTOCOL_ADDRESS).decode("utf-8"))
    keys = runner.key_ring.find(cid)
    assert keys == runner.request_keys and challenge == keys.client_challenge
    digest_key = task_digest.request_digest_key(keys.client_challenge)
    assert payload.split(":")[1:] == [runner.script_hash,
                                      task_digest.request_digest(digest_key, "payload", b"the code").hex()]
    assert input_string.split(":")[1:] == [runner.file_set_hash,
                                           task_digest.request_digest(digest_key, "input", b"the input").hex()]
    assert payload.split(":")[2] != hashlib.sha256(b"the code").hexdigest()
    assert result_key == KEM.result_key_pair(keys.result_key_seed)[1]
    added = kubo.files()
    for object_cid, plaintext in ((runner.script_hash, b"the code"), (runner.file_set_hash, b"the input")):
        assert open_envelope(added[object_cid], TRUSTEDZONE_PRIVATE_KEY, entry.CHAIN_ID, entry.PROTOCOL_ADDRESS,
                             runner.signer.address, raw_cid_digest(cid)) == plaintext
    assert added[cid] == runner.challenge_line.encode("ascii")


def test_a_session_request_names_a_session_by_its_prefix(sealed, monkeypatch):
    runner, sent, _ = _requested(monkeypatch)
    runner._session_request = True
    assert runner.create_task("the code") is True
    keys = runner.key_ring.find(runner.challenge_ipfs_hash)
    empty = task_digest.request_digest(task_digest.request_digest_key(keys.client_challenge), "input", b"").hex()
    assert sent[0][2] == f"v4s::{empty}" and suite_of(sent[0][2]) == (2, True)


def test_a_task_created_through_a_storage_of_the_intake_takes_no_file_and_sends_nothing(sealed, monkeypatch):
    """create_task called by itself on a runner whose storage is a payload intake's: the add of the
    challenge is refused before any request to the storage, and no request is sent."""
    runner, sent, kubo = _requested(monkeypatch)
    asked = []
    for method in ("post", "get"):
        monkeypatch.setattr(ipfs.requests, method, lambda url, *arguments, **keywords: asked.append(url))
    runner.set_public_intake("https://intake.invalid")
    with pytest.raises(StorageRefused) as refused:
        runner.create_task("the code")
    assert refused.value.reason == INTAKE_TAKES_NO_FILE
    assert str(refused.value) == f"The storage did not take a file: {INTAKE_TAKES_NO_FILE}. Nothing was sent."
    assert asked == [] and kubo.files() == {} and sent == []

