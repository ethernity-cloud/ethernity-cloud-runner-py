"""result_keys and entry_seal: a request's keys are drawn fresh and nothing of
them comes from an account; an entry of the key store is sealed under a key
made from the wallet's signature over a fixed text, or not sealed where the
store's seal is "none". The vectors of tests/vectors/result-key-file.json,
which the JavaScript runner takes as they stand: the text, r and s of both
wallets, the entry's key, the sealed entry and the not-sealed one. Then each
byte of the entry changed, another name, another wallet, signers that sign
differently, refuse or give another length or account, entries exchanged,
a wallet that signs differently than its entries were written with, the
entry the other runner writes and an exported one, the result digest key a
runner exports of a kept request (pox-smart-contract-litvm
spec/proof-tags.json vectors.resultDigestKey at SPEC_COMMIT), the flush of
file and folder, and a run whose wallet signs differently: no request
sent."""
import hashlib
import itertools
import json
import os
import re
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_account import Account
from eth_account.messages import encode_defunct
from eth_keys.backends.native.jacobian import fast_multiply, inv
from eth_keys.constants import SECPK1_G, SECPK1_N
from eth_utils import keccak

from ethernity_cloud_runner_py import entry_seal, result_keys
from ethernity_cloud_runner_py.entry_seal import EntryRefused, open_entry, plain_entry, sealed_entry, seal_text
from ethernity_cloud_runner_py.ipfs import cidv1_raw
from ethernity_cloud_runner_py.request_strings import raw_cid_digest
from ethernity_cloud_runner_py.result_keys import (SIGNS_DIFFERENTLY, FileKeyStore, KeyRing, KeyStoreError,
                                                   RequestKeys, default_directory, new_request_keys)
from ethernity_cloud_runner_py.runner import EthernityCloudRunner
from ethernity_cloud_runner_py.suite2_kem import KEM, XWING_PUBLIC_KEY_BYTES

import test_request_flow as flow
from suite2_reference import hexbytes, spec

VECTORS = json.loads((Path(__file__).resolve().parent / "vectors" / "result-key-file.json").read_text("utf-8"))
CID = cidv1_raw(b"a stored challenge line")
OTHER = cidv1_raw(b"another stored challenge line")


def _wallet(index):
    wallet = VECTORS["wallets"][index]
    return Account.from_key(keccak(text=wallet["keyLabel"])), wallet


def _sign(account):
    return lambda text: bytes(account.sign_message(encode_defunct(text=text)).signature)


def _sign_with_nonce(account, nonces):
    """The EIP-191 signature of `account` a wallet makes with an ECDSA nonce
    of its own choosing, the next of `nonces` each time: valid, and of the
    account, as a deterministic one is."""
    def sign(text):
        k, data = next(nonces), text.encode()
        z = int.from_bytes(keccak(b"\x19Ethereum Signed Message:\n" + str(len(data)).encode() + data), "big")
        r = fast_multiply(SECPK1_G, k)[0] % SECPK1_N
        s = inv(k, SECPK1_N) * (z + r * int.from_bytes(account.key, "big")) % SECPK1_N
        for v in (27, 28):
            signature = r.to_bytes(32, "big") + s.to_bytes(32, "big") + bytes([v])
            if Account.recover_message(encode_defunct(text=text), signature=signature) == account.address:
                return signature
        raise AssertionError("no v recovers the account")
    return sign


def _entry():
    e = VECTORS["entry"]
    return (e, keccak(text=e["saltLabel"]), keccak(text=e["nonceLabel"])[:12],
            hashlib.sha256(e["digestLabel"].encode()).digest())


def _ring(tmp_path, index=0, seal="wallet", sign=None, told=None):
    account, _ = _wallet(index)
    return KeyRing(FileKeyStore(str(tmp_path), seal), account.address, sign or _sign(account),
                   told or (lambda text: None))


# ---- the vectors ----

def test_each_wallets_text_r_and_s_are_the_files():
    assert VECTORS["textForm"].replace("<the account, 0x and 40 lower-case hex digits>", "0x" + "ab" * 20) == \
        seal_text("0x" + "AB" * 20)
    for index in (0, 1):
        account, wallet = _wallet(index)
        assert account.address.lower() == wallet["account"]
        text = seal_text(account.address)
        assert len(text.encode()) == wallet["textBytes"] and hashlib.sha256(text.encode()).hexdigest() == \
            wallet["textSha256"]
        secret = entry_seal.signature_secret(_sign(account)(text), account.address)
        assert secret.hex() == wallet["r"] + wallet["s"]


def test_the_entrys_key_and_the_sealed_and_the_not_sealed_entry_are_the_files():
    account, wallet = _wallet(0)
    e, salt, nonce, digest = _entry()
    assert keccak(text=e["challengeLabel"]).hex() == e["challenge"] and keccak(text=e["seedLabel"]).hex() == e["seed"]
    assert raw_cid_digest(e["cid"]) == digest
    secret = bytes.fromhex(wallet["r"] + wallet["s"])
    assert entry_seal.entry_key(secret, salt, account.address).hex() == e["entryKey"]
    sealed = sealed_entry(account.address, e["challenge"], bytes.fromhex(e["seed"]), digest, secret, salt, nonce)
    assert sealed == e["sealed"] and len(bytes.fromhex(sealed)) == e["sealedBytes"]
    plain = plain_entry(account.address, e["challenge"], bytes.fromhex(e["seed"]))
    assert len(bytes.fromhex(plain)) == e["notSealedBytes"]
    assert hashlib.sha256(plain.encode()).hexdigest() == e["notSealedTextSha256"]
    opened = open_entry(e["sealed"], account.address, digest, secret)
    assert (opened.client_challenge, opened.result_key_seed.hex(), opened.sealed) == (e["challenge"], e["seed"], True)


def test_a_reader_takes_one_line_end_behind_the_hex_and_nothing_else():
    account, wallet = _wallet(0)
    e, _, _, digest = _entry()
    secret = bytes.fromhex(wallet["r"] + wallet["s"])
    for text in (e["sealed"] + "\n", e["sealed"] + "\r\n"):
        assert open_entry(text, account.address, digest, secret).client_challenge == e["challenge"]
    for text in (e["sealed"] + "\n\n", " " + e["sealed"], e["sealed"].upper(), e["sealed"] + "0"):
        with pytest.raises(EntryRefused):
            open_entry(text, account.address, digest, secret)


def test_each_byte_of_the_entry_changed_in_turn_does_not_open():
    account, wallet = _wallet(0)
    e, _, _, digest = _entry()
    secret = bytes.fromhex(wallet["r"] + wallet["s"])
    data = bytes.fromhex(e["sealed"])
    for index in range(len(data)):
        changed = bytearray(data)
        changed[index] ^= 0x01
        with pytest.raises(EntryRefused):
            open_entry(changed.hex(), account.address, digest, secret)


def test_another_name_and_another_wallet_do_not_open_the_entry():
    account, wallet = _wallet(0)
    other, other_wallet = _wallet(1)
    e, _, _, digest = _entry()
    secret = bytes.fromhex(wallet["r"] + wallet["s"])
    with pytest.raises(EntryRefused) as refused:
        open_entry(e["sealed"], account.address, raw_cid_digest(OTHER), secret)
    assert str(refused.value) == entry_seal.NOT_OPENED
    with pytest.raises(EntryRefused) as refused:
        open_entry(e["sealed"], other.address, digest, bytes.fromhex(other_wallet["r"] + other_wallet["s"]))
    assert str(refused.value) == entry_seal.OTHER_ACCOUNT.format(entry=wallet["account"],
                                                                  runner=other_wallet["account"])


# ---- the key ring ----

@pytest.mark.parametrize("signer, why", [
    ("differently", "signs the text of the result keys differently"),
    ("refuses", "did not sign the text of the result keys"),
    ("66 bytes", "not 65 bytes"),
    ("another account", "is of the account"),
])
def test_a_signer_that_signs_differently_refuses_or_gives_another_form_keeps_no_entry(tmp_path, signer, why):
    account, _ = _wallet(0)
    other, _ = _wallet(1)
    answers = {"differently": _sign_with_nonce(account, itertools.count(2 ** 200)), "another account": _sign(other)}

    def sign(text):
        if signer == "refuses":
            raise RuntimeError("the wallet refused")
        if signer == "66 bytes":
            return _sign(account)(text) + b"\x00"
        return answers[signer](text)

    ring = _ring(tmp_path, sign=sign)
    with pytest.raises(KeyStoreError) as refused:
        ring.keep(CID, new_request_keys())
    assert why in str(refused.value) and os.listdir(tmp_path) == []
    if signer == "differently":
        assert str(refused.value) == SIGNS_DIFFERENTLY.format(account=account.address.lower())
        assert 'FileKeyStore(seal="none")' in str(refused.value)


def test_a_wallet_that_signs_differently_is_asked_twice_once_and_one_that_does_not_sign_each_time(tmp_path):
    account, _ = _wallet(0)
    asked = []
    differently = _sign_with_nonce(account, itertools.count(2 ** 200))

    def sign(text):
        asked.append(text)
        return differently(text)

    ring = _ring(tmp_path, sign=sign)
    steps = (lambda: ring.keep(CID, new_request_keys()), ring.secret, lambda: ring.keep(OTHER, new_request_keys()))
    for step in steps:
        with pytest.raises(KeyStoreError) as refused:
            step()
        assert str(refused.value) == SIGNS_DIFFERENTLY.format(account=account.address.lower())
    assert len(asked) == 2 and os.listdir(tmp_path) == []
    refusals = []

    def refusing(text):
        refusals.append(text)
        raise RuntimeError("the wallet refused")

    ring = _ring(tmp_path, sign=refusing)
    for _ in range(2):
        with pytest.raises(KeyStoreError):
            ring.secret()
    assert len(refusals) == 2


def test_the_signature_is_asked_twice_once_and_held_in_memory(tmp_path):
    account, _ = _wallet(0)
    asked = []

    def sign(text):
        asked.append(text)
        return _sign(account)(text)

    ring = _ring(tmp_path, sign=sign)
    keys = new_request_keys()
    ring.keep(CID, keys)
    ring.keep(OTHER, new_request_keys())
    assert ring.find(CID) == keys and asked == [seal_text(account.address)] * 2


def test_a_sealed_entry_is_kept_as_its_text_under_its_cid_and_found_again_by_a_new_ring(tmp_path):
    keys = new_request_keys()
    _ring(tmp_path).keep(CID, keys)
    assert sorted(os.listdir(tmp_path)) == [f"{CID}.key"]
    text = (tmp_path / f"{CID}.key").read_text("ascii")
    assert len(text) == 300 and entry_seal.entry_sealed(text) is True
    assert keys.client_challenge not in text and keys.result_key_seed.hex() not in text
    assert _ring(tmp_path).find(CID) == keys and _ring(tmp_path).find(OTHER) is None


def test_with_the_seal_none_entries_are_kept_not_sealed_and_no_signature_is_asked(tmp_path):
    keys = new_request_keys()

    def sign(text):
        raise AssertionError("a signature was asked")

    ring = _ring(tmp_path, seal="none", sign=sign)
    ring.keep(CID, keys)
    text = (tmp_path / f"{CID}.key").read_text("ascii")
    assert len(text) == 180 and entry_seal.entry_sealed(text) is False
    assert ring.find(CID) == keys
    with pytest.raises(ValueError):
        FileKeyStore(str(tmp_path), seal="plain")


def test_two_entries_of_one_wallet_exchanged_and_another_wallets_entry_under_its_name_do_not_open(tmp_path):
    ring = _ring(tmp_path)
    ring.keep(CID, new_request_keys())
    ring.keep(OTHER, new_request_keys())
    first, second = (tmp_path / f"{CID}.key").read_text(), (tmp_path / f"{OTHER}.key").read_text()
    (tmp_path / f"{CID}.key").write_text(second)
    (tmp_path / f"{OTHER}.key").write_text(first)
    for name in (CID, OTHER):
        with pytest.raises(KeyStoreError) as refused:
            ring.find(name)
        assert str(refused.value) == entry_seal.NOT_OPENED
    other_store = tmp_path / "wallet 2"
    _ring(other_store, index=1).keep(CID, new_request_keys())
    (tmp_path / f"{CID}.key").write_text((other_store / f"{CID}.key").read_text())
    with pytest.raises(KeyStoreError) as refused:
        ring.find(CID)
    assert "This entry is sealed for the wallet" in str(refused.value)


def test_a_wallet_that_signs_differently_than_its_entries_were_written_with_is_told_and_they_stay(tmp_path):
    account, _ = _wallet(0)
    _ring(tmp_path).keep(CID, new_request_keys())
    _ring(tmp_path).keep(OTHER, new_request_keys())
    before = {name: (tmp_path / name).read_bytes() for name in os.listdir(tmp_path)}
    told = []
    changed = _sign_with_nonce(account, itertools.repeat(2 ** 200 + 1))
    assert changed(seal_text(account.address)) != _sign(account)(seal_text(account.address))
    ring = KeyRing(FileKeyStore(str(tmp_path)), account.address, changed, told.append)
    with pytest.raises(KeyStoreError) as refused:
        ring.find(CID)
    assert str(refused.value) == entry_seal.NOT_OPENED
    assert told == [result_keys.OTHER_SIGNATURE.format(count=2, account=account.address.lower(),
                                                       location=str(tmp_path))]
    assert {name: (tmp_path / name).read_bytes() for name in os.listdir(tmp_path)} == before


def test_the_entry_the_other_runner_writes_and_an_exported_one_are_read(tmp_path):
    e, _, _, _ = _entry()
    store = FileKeyStore(str(tmp_path))
    store.put(e["cid"], e["sealed"])
    ring = _ring(tmp_path)
    keys = RequestKeys(e["challenge"], bytes.fromhex(e["seed"]))
    assert ring.find(e["cid"]) == keys
    exported = ring.export(e["cid"])
    assert hashlib.sha256(exported.encode()).hexdigest() == e["notSealedTextSha256"]
    elsewhere = FileKeyStore(str(tmp_path / "elsewhere"))
    elsewhere.put(e["cid"], exported + "\n")
    assert _ring(tmp_path / "elsewhere").find(e["cid"]) == keys
    with pytest.raises(KeyStoreError):
        ring.export(CID)


def test_export_result_digest_key_gives_the_result_digest_key_of_the_kept_challenge_and_no_other_key(tmp_path):
    """proof-tags.json vectors.proofKey.challenge kept under a CID: the runner exports vectors.resultDigestKey.key,
    and neither vectors.requestDigestKey.key nor vectors.proofKey.proofKey; the key ring's errors as
    export_result_key raises them."""
    vectors = spec("proof-tags.json")["vectors"]
    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    with pytest.raises(RuntimeError):
        runner.export_result_digest_key(CID)
    runner.set_private_key("0x" + "11" * 32)
    runner.set_key_store(FileKeyStore(str(tmp_path / "kept")))
    runner.key_ring.keep(CID, RequestKeys(vectors["proofKey"]["challenge"], new_request_keys().result_key_seed))
    exported = runner.export_result_digest_key(CID)
    assert re.fullmatch(r"[0-9a-f]{64}", exported)
    assert bytes.fromhex(exported) == hexbytes(vectors["resultDigestKey"]["key"])
    assert bytes.fromhex(exported) not in (hexbytes(vectors["requestDigestKey"]["key"]),
                                           hexbytes(vectors["proofKey"]["proofKey"]))
    with pytest.raises(KeyStoreError) as refused:
        runner.export_result_digest_key(OTHER)
    assert str(refused.value) == f"{tmp_path / 'kept'} holds no keys of the request of {OTHER}."
    with pytest.raises(ValueError):
        runner.export_result_digest_key("not a challenge cid")


def test_export_result_key_gives_the_not_sealed_text_a_store_gives_back_as_the_keys(tmp_path):
    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    runner.set_private_key("0x" + "11" * 32)
    runner.set_key_store(FileKeyStore(str(tmp_path / "kept")))
    keys = new_request_keys()
    runner.key_ring.keep(CID, keys)
    exported = runner.export_result_key(CID)
    assert entry_seal.entry_sealed(exported) is False
    elsewhere = FileKeyStore(str(tmp_path / "elsewhere"))
    elsewhere.put(CID, exported + "\n")
    runner.set_key_store(elsewhere)
    assert runner.key_ring.find(CID) == keys
    with pytest.raises(KeyStoreError):
        runner.export_result_key(OTHER)


def test_a_kept_entry_that_does_not_come_back_is_refused(tmp_path):
    ring = _ring(tmp_path)
    ring.store.get = lambda name: None
    with pytest.raises(KeyStoreError) as refused:
        ring.keep(CID, new_request_keys())
    assert "do not come back" in str(refused.value)


# ---- the file store ----

def test_the_file_and_the_folder_are_flushed_before_put_returns(tmp_path, monkeypatch):
    flushed, moved = [], []
    fsync, move = os.fsync, result_keys._move_file_ex

    def recording(fd):
        flushed.append(fd)
        fsync(fd)

    def moving(source, target, flags):
        moved.append(flags)
        move(source, target, flags)

    monkeypatch.setattr(result_keys.os, "fsync", recording)
    monkeypatch.setattr(result_keys, "_move_file_ex", moving)
    store = FileKeyStore(str(tmp_path))
    store.put(CID, "ab")
    store.put(CID, "cd")
    if sys.platform == "win32":
        through = result_keys.MOVEFILE_REPLACE_EXISTING | result_keys.MOVEFILE_WRITE_THROUGH
        assert len(flushed) == 2 and moved == [through, through]
    else:
        assert len(flushed) == 4 and moved == []
    assert os.listdir(tmp_path) == [f"{CID}.key"] and store.get(CID) == "cd"


@pytest.mark.skipif(sys.platform != "win32", reason="MoveFileExW is Windows'")
def test_a_move_that_fails_raises_the_systems_error(tmp_path):
    with pytest.raises(OSError):
        result_keys._move_file_ex(str(tmp_path / "absent"), str(tmp_path / "there"),
                                  result_keys.MOVEFILE_REPLACE_EXISTING | result_keys.MOVEFILE_WRITE_THROUGH)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_an_entry_is_readable_and_writable_by_its_owner_alone(tmp_path):
    _ring(tmp_path).keep(CID, new_request_keys())
    assert stat.S_IMODE(os.stat(tmp_path / f"{CID}.key").st_mode) == 0o600


def test_a_name_that_is_no_challenge_cid_is_refused(tmp_path):
    ring = _ring(tmp_path)
    for name in ("../" + CID, CID.upper(), "Qm" + CID[2:], "", CID + "/x", CID[:-1] + "b"):
        with pytest.raises(ValueError):
            ring.keep(name, new_request_keys())
        with pytest.raises(ValueError):
            ring.find(name)


def test_a_directory_that_cannot_be_written_raises(tmp_path):
    blocked = tmp_path / "file-not-dir"
    blocked.write_text("x")
    with pytest.raises(KeyStoreError):
        FileKeyStore(str(blocked)).put(CID, "ab")


def test_the_store_lists_deletes_and_names_its_place(tmp_path, monkeypatch):
    store = FileKeyStore(str(tmp_path))
    store.put(CID, "ab")
    store.put(OTHER, "cd")
    (tmp_path / "notes.txt").write_text("x")
    assert store.names() == sorted([CID, OTHER]) and store.get(CID) == "ab"
    store.delete(CID)
    assert store.names() == [OTHER] and store.get(CID) is None
    monkeypatch.delenv("ETHERNITY_CLOUD_KEY_DIR", raising=False)
    assert default_directory() == os.path.join(os.path.expanduser("~"), ".ethernity-cloud", "keys")
    assert FileKeyStore().location() == default_directory() and FileKeyStore().seal == "wallet"
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))
    assert FileKeyStore().location() == str(tmp_path / "keys")


def test_request_keys_are_drawn_fresh_in_their_forms():
    first, second = new_request_keys(), new_request_keys()
    for keys in (first, second):
        assert len(keys.client_challenge) == 64 and keys.client_challenge == keys.client_challenge.lower()
        int(keys.client_challenge, 16)
        assert len(keys.result_key_seed) == 32
        assert len(KEM.result_key_pair(keys.result_key_seed)[1]) == XWING_PUBLIC_KEY_BYTES
    assert first.client_challenge != second.client_challenge
    assert first.result_key_seed != second.result_key_seed


# ---- the runner ----

def test_a_run_whose_wallet_signs_differently_sends_no_request_until_the_seal_none_is_chosen(monkeypatch, tmp_path):
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))
    w = flow._world(monkeypatch)
    nonces = itertools.count(2 ** 200)
    signer = w.runner.signer
    monkeypatch.setattr(type(signer), "sign_message", lambda self, message: SimpleNamespace(
        signature=_sign_with_nonce(self, nonces)(message.body.decode())), raising=True)
    state = flow._run(w)
    assert state["status"] == "ERROR" and "signs the text of the result keys differently" in state["last_error"]
    assert w.chain.sent == [] and w.pox.requests == []
    w.runner.set_key_store(FileKeyStore(str(tmp_path / "not sealed"), seal="none"))
    assert flow._run(w)["status"] == "SUCCESS" and len(w.pox.requests) == 1
    [name] = os.listdir(tmp_path / "not sealed")
    assert entry_seal.entry_sealed((tmp_path / "not sealed" / name).read_text()) is False
