"""The start of a suite-2 session and its output rows on EthernityCloudSession:
the start of spec/session-rows.json suite2Session, verified under
capability-record.json's trustedzone key and the order's proof key, and the
rows of output-seal.json, each used once its tag verifies at its position; no
reader tests a row's signature. A start that fails a test leaves every row
unused and refuses inputs; a row that fails is not used. The chain is the
stand-in (session_world.py)."""
import pytest
from eth_abi import encode
from eth_account import Account
from eth_account.messages import encode_defunct
from eth_utils import keccak, to_checksum_address

from ethernity_cloud_runner_py.session import SessionError
from runner_world import TRUSTEDZONE, TRUSTEDZONE_TREE
from session_world import session_world, texts
from suite2_reference import hexbytes, spec


def _fixtures():
    """(session-rows.json, output-seal.json, the trustedzone key of the starts, the result key's seed)."""
    return (spec("session-rows.json"), spec("output-seal.json"),
            spec("capability-record.json")["trustedzoneKey"]["publicKeyPem"],
            hexbytes(spec("challenge-blob.json")["vectors"]["resultKey"]["seed"]))


def test_the_start_of_suite2_session_is_verified_and_the_rows_are_given_with_their_ack_status_code_and_text(
        monkeypatch):
    sr, os_, key_pem, seed = _fixtures()
    w = session_world(monkeypatch, sr, key_pem, seed=seed)
    w.start()
    rows = [vector for vector in os_["vectors"]["rows"] if vector["position"] <= 4]
    for vector in rows:
        w.output(hexbytes(vector["row"]["row"]), hexbytes(vector["row"]["signature"]))
        if vector.get("storedObject"):
            w.kubo.serve(vector["pointer"]["cid"], vector["storedObject"].encode("ascii"))
    w.mine()
    given = w.session.poll_outputs()
    assert w.session.start.task_wallet.lower() == sr["session"]["taskWallet"]
    assert [(o["position"], o["ack"], o["row_ack"], o["status"], o["code"], o["data"], o["cid"], o["block"])
            for o in given] == [
        (v["position"], -1 if v["ack"] == "18446744073709551615" else int(v["ack"]), v["ack"], v["status"],
         v["code"], v.get("plaintext"), v["pointer"]["cid"] if v.get("storedObject") else None, v["block"])
        for v in rows]
    assert next(o for o in given if o["position"] == 4)["name"] == "handler-not-defined"
    assert w.session.poll_outputs() == [], "a row is given once"
    assert (f"Session: task wallet attested by the trustedzone {TRUSTEDZONE} build {TRUSTEDZONE_TREE}: "
            f"{to_checksum_address(sr['session']['taskWallet'])}") in texts(w)


@pytest.mark.parametrize("case", range(5))
def test_a_start_of_suite2_starts_refused_leaves_every_row_unused_and_refuses_inputs(monkeypatch, case):
    sr, _, key_pem, _ = _fixtures()
    refused = sr["suite2Starts"]["refused"][case]
    w = session_world(monkeypatch, sr, key_pem)
    w.start(refused["attestation"])
    for vector in sr["suite2Session"]["outputs"]:
        w.output(hexbytes(vector["row"]), hexbytes(vector["signature"]))
    w.mine()
    assert w.session.poll_outputs() == []
    assert w.session.start_refusal == refused["expected"]["why"]
    assert (f"Session {sr['orderId']}: the start fails its {refused['expected']['why']} test; no row and no result "
            "of this session is used") in texts(w)
    with pytest.raises(SessionError) as raised:
        w.session.send_input("x")
    assert str(raised.value) == f"The session's start fails its {refused['expected']['why']} test: nothing was sent."


def test_a_row_that_fails_its_tag_is_not_used_and_a_row_that_carries_commits_is_used(monkeypatch):
    """output-seal.json's rows of positions 0 to 2, then its late row at its position 3, signed by the task wallet
    over the fold of the commits it carries (session-rows.json signature.digestRule), which the OutputRow log does
    not hold; then the same row at position 4, where its tag fails."""
    sr, os_, key_pem, seed = _fixtures()
    commits_hash = hexbytes(spec("session-commits.json")["saves"]["cases"][0]["rows"][0]["commitsHash"])
    w = session_world(monkeypatch, sr, key_pem, seed=seed)
    w.start()
    late = next(vector for vector in os_["vectors"]["rows"] if vector["name"] == "late")
    row = hexbytes(late["row"]["row"])
    digest = keccak(encode(["string", "uint256", "address", "uint256", "uint256", "bytes32", "bytes32"],
                           ["PoxSessions.output", sr["chainId"], to_checksum_address(sr["pox"]), sr["orderId"],
                            late["position"], keccak(row), commits_hash]))
    for filler in [vector for vector in os_["vectors"]["rows"] if vector["position"] < late["position"]]:
        w.output(hexbytes(filler["row"]["row"]), hexbytes(filler["row"]["signature"]))
        if filler.get("storedObject"):
            w.kubo.serve(filler["pointer"]["cid"], filler["storedObject"].encode("ascii"))
    signature = Account.sign_message(encode_defunct(digest), sr["session"]["taskWalletPrivateKey"]).signature
    w.output(row, signature)
    w.output(row, hexbytes(late["row"]["signature"]))
    w.mine()
    given = w.session.poll_outputs()
    assert [(o["position"], o["ack"], o["status"], o["code"]) for o in given] == [
        (0, 0, "ok", 0), (1, 0, "ok", 0), (2, 1, "error", 50), (3, 2, "late", 0)]
    assert "Session output 4: the row fails its tag test -- not used" in texts(w)


def test_rows_before_the_start_are_not_read_and_the_start_is_read_once_it_lands(monkeypatch):
    sr, os_, key_pem, seed = _fixtures()
    w = session_world(monkeypatch, sr, key_pem, seed=seed)
    assert w.session.poll_outputs() == []
    assert w.session.start is None
    w.start()
    first = os_["vectors"]["rows"][0]
    w.output(hexbytes(first["row"]["row"]), hexbytes(first["row"]["signature"]))
    w.kubo.serve(first["pointer"]["cid"], first["storedObject"].encode("ascii"))
    w.mine()
    assert [(o["position"], o["ack"], o["status"], o["code"], o["cid"], o["data"])
            for o in w.session.poll_outputs()] == [(0, 0, "ok", 0, first["pointer"]["cid"], first["plaintext"])]
