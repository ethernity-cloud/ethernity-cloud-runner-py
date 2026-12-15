"""result_keys: a request's keys are drawn fresh (a client challenge of 64
lower-case hex digits, a 32-byte result key seed) and nothing of them comes
from an account; FileKeyStore keeps them as one file a challenge CID, owner
alone, and gives them back in a new instance (a new process); a name that is
no CID, a directory that cannot be written and a record of another form are
refused."""
import json
import os
import stat
import sys

import pytest

from ethernity_cloud_runner_py.result_keys import (FileKeyStore, KeyStoreError, RequestKeys, default_directory,
                                                   new_request_keys)
from ethernity_cloud_runner_py.ipfs import cidv1_raw
from ethernity_cloud_runner_py.suite2_kem import KEM, XWING_PUBLIC_KEY_BYTES

CID = cidv1_raw(b"a stored challenge line")
OTHER = cidv1_raw(b"another stored challenge line")


def test_request_keys_are_drawn_fresh_in_their_forms():
    first, second = new_request_keys(), new_request_keys()
    for keys in (first, second):
        assert len(keys.client_challenge) == 64 and keys.client_challenge == keys.client_challenge.lower()
        int(keys.client_challenge, 16)
        assert len(keys.result_key_seed) == 32
        assert len(KEM.result_key_pair(keys.result_key_seed)[1]) == XWING_PUBLIC_KEY_BYTES
    assert first.client_challenge != second.client_challenge
    assert first.result_key_seed != second.result_key_seed


def test_keys_are_kept_by_challenge_cid_and_found_again_in_a_new_instance(tmp_path):
    keys = new_request_keys()
    FileKeyStore(str(tmp_path)).keep(CID, keys)
    store = FileKeyStore(str(tmp_path))
    assert store.find(CID) == keys
    assert store.find(OTHER) is None
    record = json.loads((tmp_path / f"{CID}.json").read_text())
    assert record == {"challenge": keys.client_challenge, "resultKeySeed": keys.result_key_seed.hex()}
    assert sorted(os.listdir(tmp_path)) == [f"{CID}.json"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_a_record_is_readable_and_writable_by_its_owner_alone(tmp_path):
    FileKeyStore(str(tmp_path)).keep(CID, new_request_keys())
    assert stat.S_IMODE(os.stat(tmp_path / f"{CID}.json").st_mode) == 0o600


def test_a_name_that_is_no_challenge_cid_is_refused(tmp_path):
    store = FileKeyStore(str(tmp_path))
    for name in ("../" + CID, CID.upper(), "Qm" + CID[2:], "", CID + "/x"):
        with pytest.raises(ValueError):
            store.keep(name, new_request_keys())
        with pytest.raises(ValueError):
            store.find(name)


def test_a_directory_that_cannot_be_written_raises(tmp_path):
    blocked = tmp_path / "file-not-dir"
    blocked.write_text("x")
    with pytest.raises(KeyStoreError):
        FileKeyStore(str(blocked)).keep(CID, new_request_keys())


def test_a_record_of_another_form_raises(tmp_path):
    store = FileKeyStore(str(tmp_path))
    (tmp_path / f"{CID}.json").write_text(json.dumps({"challenge": "zz", "resultKeySeed": "00" * 32}))
    with pytest.raises(KeyStoreError):
        store.find(CID)
    (tmp_path / f"{OTHER}.json").write_text("not json")
    with pytest.raises(KeyStoreError):
        store.find(OTHER)


def test_the_default_directory_is_under_the_home_or_the_environment(monkeypatch, tmp_path):
    monkeypatch.delenv("ETHERNITY_CLOUD_KEY_DIR", raising=False)
    assert default_directory() == os.path.join(os.path.expanduser("~"), ".ethernity-cloud", "keys")
    assert FileKeyStore().location() == default_directory()
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))
    assert FileKeyStore().location() == str(tmp_path / "keys")
    keys = RequestKeys("ab" * 32, b"\x01" * 32)
    FileKeyStore().keep(CID, keys)
    assert FileKeyStore().find(CID) == keys
