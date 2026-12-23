"""A suite-2 request as create_task makes it: the image string names the
challenge's CID in field 4 and leaves field 5 empty; the payload and the
input strings name suite 2; the challenge's line opens to the blob of the
request's own keys, which the key store keeps under the CID; the payload and
the input are bound to the runner's wallet, the network's chain and PoX and
the digest of the challenge CID, and every file is added to the caller's
API. A payload held above an intake's limit with the challenge it was sealed
for is uploaded once an API of the caller's own is set, and the next request
of the same code takes that challenge and names the held payload. A
session's request names a session by its prefix, and list_sessions tells a
session by the prefix rule.

No chain: the runner and the API of request_standin.py, the runner sealing
to test_set_network's trustedzone key set."""
import base64
import hashlib
from types import SimpleNamespace

import pytest

from ethernity_cloud_runner_py import ipfs
from ethernity_cloud_runner_py.challenge_blob import read_blob
from ethernity_cloud_runner_py.enums import ZERO_CHECKSUM
from ethernity_cloud_runner_py.ipfs import StorageLimitError, cidv1_raw
from ethernity_cloud_runner_py.request_strings import raw_cid_digest, suite_of
from ethernity_cloud_runner_py.result_keys import FileKeyStore
from ethernity_cloud_runner_py.session import EthernityCloudSession, SessionError
from ethernity_cloud_runner_py.suite2_kem import KEM

from request_standin import API, Kubo, task_runner
from suite2_reference import open_envelope
from test_pending_blobs import sealed  # noqa: F401 (sealed is the fixture the cases ask for)
from test_set_network import TRUSTEDZONE_PRIVATE_KEY


def _requested(monkeypatch):
    """(runner, sent, kubo): a runner of request_standin over the API `kubo`, whose adds keep the request's
    strings in `sent`."""
    kubo = Kubo()
    monkeypatch.setattr(ipfs.requests, "post", kubo.post)
    sent = []
    runner = task_runner(lambda metadata: sent.append(tuple(metadata)) or True)
    return runner, sent, kubo


def _held_above_the_intakes_limit(runner, code):
    """The runner's storage an intake whose limit `code`'s sealed payload is above: create_task holds it
    and raises; the runner's storage is then its API again, which takes the held payload."""
    runner.set_public_intake("https://intake.invalid")
    runner.storage().intake_max_bytes = 4800
    with pytest.raises(StorageLimitError) as held:
        runner.create_task(code)
    return held.value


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
    assert payload.split(":")[1:] == [runner.script_hash, hashlib.sha256(b"the code").hexdigest()]
    entry = runner.network_config
    challenge, result_key = read_blob(open_envelope(base64.b64decode(runner.challenge_line), TRUSTEDZONE_PRIVATE_KEY,
                                                    entry.CHAIN_ID, entry.PROTOCOL_ADDRESS).decode("utf-8"))
    keys = runner.key_ring.find(cid)
    assert keys == runner.request_keys and challenge == keys.client_challenge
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
    assert sent[0][2] == f"v4s::{ZERO_CHECKSUM}" and suite_of(sent[0][2]) == (2, True)


def test_a_payload_held_above_the_intakes_limit_is_named_by_the_next_request_with_its_challenge(
        sealed, monkeypatch):
    runner, sent, kubo = _requested(monkeypatch)
    code = "c" * 5000
    held = _held_above_the_intakes_limit(runner, code)
    first_challenge, first_keys = runner.challenge_ipfs_hash, runner.request_keys
    entry = runner.storage().held_cache.by_cid(held.cid)
    assert entry["challenge"] == {"cid": first_challenge, "line": runner.challenge_line}
    assert sent == []
    assert runner.set_storage_ipfs(API) == ([held.cid], {})
    assert runner.create_task(code) is True
    assert runner.challenge_ipfs_hash == first_challenge and runner.request_keys == first_keys
    assert runner.script_hash == held.cid
    assert sent[0][0].split(":")[4] == first_challenge and sent[0][1].split(":")[1] == held.cid


def test_a_held_payload_whose_keys_the_store_does_not_hold_is_sealed_again_for_a_new_challenge(
        sealed, monkeypatch, tmp_path):
    runner, sent, kubo = _requested(monkeypatch)
    held = _held_above_the_intakes_limit(runner, "c" * 5000)
    first = runner.challenge_ipfs_hash
    runner.set_storage_ipfs(API)
    runner.set_key_store(FileKeyStore(str(tmp_path / "another store")))
    assert runner.create_task("c" * 5000) is True
    assert runner.challenge_ipfs_hash != first and runner.script_hash != held.cid


def test_list_sessions_tells_a_session_by_the_prefix_rule():
    runner = task_runner(None)
    strings = {1: "v4s::00", 2: "v4::00", 3: "v3s::00", 4: "V4s::00", 5: "v4ss:x"}
    caller = SimpleNamespace(_getOrder=lambda oid: [None, None, oid, 9, 1],
                             _getDORequestMetadata=lambda request: [None, "", "", strings[request], ""])
    runner.signer = SimpleNamespace(address="0x" + "11" * 20)
    runner.protocol_contract = SimpleNamespace(
        caller=lambda: caller,
        functions=SimpleNamespace(_getMyDOOrders=lambda: SimpleNamespace(call=lambda tx: [1, 2, 3, 4, 5])))
    assert runner.list_sessions() == [1, 3]


def test_a_handle_without_a_key_set_seals_no_input():
    caller = SimpleNamespace(_getOrder=lambda oid: [None, None, 12, 9, 1],
                             _getDORequest=lambda request: [None, 1, 1, 10, 1, 1, 3, 1],
                             _getMetadataCountForRequest=lambda request: 0)
    runner = SimpleNamespace(protocol_contract=SimpleNamespace(caller=lambda: caller), contract=None,
                             retry_operation=lambda read: read(), enclave_public_key="", private_key="",
                             trustedzone_key_set=None, network_config=SimpleNamespace(CHAIN_ID=80002),
                             logger=None)
    handle = EthernityCloudSession(runner, 7)
    with pytest.raises(SessionError, match="no key set of the trustedzone"):
        handle.send_input("hello")
