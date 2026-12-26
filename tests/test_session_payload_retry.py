"""The objects of a suite-2 session's output rows on EthernityCloudSession: a
row whose object is not served yet waits with the rows after it, and is given
as not served (why pointer) OBJECT_WAIT_SECONDS of chain time after the read
that first found it so; an object of no plaintext bytes gives the empty text;
bytes above OUTPUT_OBJECT_MAX_BYTES are not taken as a row's object; an object
that does not open is given with the reader's test it fails. The rows and
objects are spec/output-seal.json's, opened with challenge-blob.json's result
key; the chain is the stand-in (session_world.py), the storage the caller's
Kubo API stand-in."""
from ethernity_cloud_runner_py.ipfs import unixfs_cid
from ethernity_cloud_runner_py.output_seal import OUTPUT_OBJECT_MAX_BYTES
from ethernity_cloud_runner_py.session import OBJECT_WAIT_SECONDS
from session_world import session_world, texts
from suite2_reference import hexbytes, spec


def _world(monkeypatch, positions=range(3), served=range(1, 3)):
    """A started session whose output rows are output-seal.json's at `positions` and whose API serves the
    objects of the rows at `served`."""
    os_ = spec("output-seal.json")
    w = session_world(monkeypatch, spec("session-rows.json"),
                      spec("capability-record.json")["trustedzoneKey"]["publicKeyPem"],
                      seed=hexbytes(spec("challenge-blob.json")["vectors"]["resultKey"]["seed"]))
    w.start()
    w.rows = [vector for vector in os_["vectors"]["rows"] if vector["position"] in positions]
    for vector in w.rows:
        w.output(hexbytes(vector["row"]["row"]), hexbytes(vector["row"]["signature"]))
    for vector in w.rows:
        if vector["position"] in served:
            w.kubo.serve(vector["pointer"]["cid"], vector["storedObject"].encode("ascii"))
    w.mine()
    return w


def test_a_row_whose_object_is_not_served_waits_with_the_rows_after_it_and_is_given_once_served(monkeypatch):
    w = _world(monkeypatch)
    assert w.session.poll_outputs() == [], "row 0 waits, and rows 1 and 2 behind it"
    w.kubo.serve(w.rows[0]["pointer"]["cid"], w.rows[0]["storedObject"].encode("ascii"))
    assert [(o["position"], o["data"], o["why"]) for o in w.session.poll_outputs()] == [
        (vector["position"], vector["plaintext"], None) for vector in w.rows]


def test_an_object_never_served_is_given_as_not_served_object_wait_seconds_of_chain_time_after(monkeypatch):
    assert OBJECT_WAIT_SECONDS == 600
    w = _world(monkeypatch)
    assert w.session.poll_outputs() == []
    found = w.chain.blocks[-1]["timestamp"]
    w.mine(found + OBJECT_WAIT_SECONDS - 1 - w.clock.now)
    assert w.session.poll_outputs() == [], "the wait is counted on the chain's time"
    w.mine(1)
    given = w.session.poll_outputs()
    assert [(o["position"], o["data"], o["why"], o["cid"]) for o in given] == [
        (0, None, "pointer", w.rows[0]["pointer"]["cid"]), (1, w.rows[1]["plaintext"], None, w.rows[1]["pointer"]["cid"]),
        (2, w.rows[2]["plaintext"], None, w.rows[2]["pointer"]["cid"])]
    assert "Session output 0: its object was not served" in texts(w)


def test_an_object_of_no_plaintext_bytes_gives_the_empty_text(monkeypatch):
    w = _world(monkeypatch, positions=range(2), served=range(2))
    given = w.session.poll_outputs()
    assert given[1]["data"] == "" and given[1]["why"] is None
    assert w.rows[1]["name"] == "empty"


def test_bytes_above_the_bound_of_an_object_are_not_taken_as_a_rows_object(monkeypatch):
    """The API serves bytes above OUTPUT_OBJECT_MAX_BYTES under row 0's CID: the read stops at the bound and
    the row waits as not served."""
    w = _world(monkeypatch, positions=range(1), served=())
    w.kubo.serve(w.rows[0]["pointer"]["cid"], b"0" * (OUTPUT_OBJECT_MAX_BYTES + 1))
    assert w.session.poll_outputs() == []
    assert unixfs_cid(w.rows[0]["storedObject"].encode("ascii")) == w.rows[0]["pointer"]["cid"]


def test_a_row_whose_bytes_47_to_78_are_the_sha256_of_its_plaintext_gives_an_output_that_fails_checksum(
        monkeypatch):
    """output-seal.json vectors.readings.refused plaintext-sha256: output-0's row with the SHA-256 of its
    plaintext in its bytes 47 to 78, its object output-0's, served."""
    os_ = spec("output-seal.json")
    w = session_world(monkeypatch, spec("session-rows.json"),
                      spec("capability-record.json")["trustedzoneKey"]["publicKeyPem"],
                      seed=hexbytes(spec("challenge-blob.json")["vectors"]["resultKey"]["seed"]))
    [case] = [case for case in os_["vectors"]["readings"]["refused"] if case["name"] == "plaintext-sha256"]
    first = os_["vectors"]["rows"][0]
    assert (first["name"], case["position"]) == ("output-0", 0)
    w.start()
    w.output(hexbytes(case["row"]))
    w.kubo.serve(first["pointer"]["cid"], first["storedObject"].encode("ascii"))
    w.mine()
    [given] = w.session.poll_outputs()
    assert (given["why"], given["data"], given["ack"]) == ("checksum", None, 0)
    assert "Session output 0: its object does not open (checksum)" in texts(w)


def test_an_object_that_does_not_open_is_given_with_the_readers_test_it_fails(monkeypatch):
    """The result key of another seed: row 0's object fails aead."""
    os_ = spec("output-seal.json")
    w = session_world(monkeypatch, spec("session-rows.json"),
                      spec("capability-record.json")["trustedzoneKey"]["publicKeyPem"], seed=b"\x01" * 32)
    first = os_["vectors"]["rows"][0]
    w.start()
    w.output(hexbytes(first["row"]["row"]), hexbytes(first["row"]["signature"]))
    w.kubo.serve(first["pointer"]["cid"], first["storedObject"].encode("ascii"))
    w.mine()
    [given] = w.session.poll_outputs()
    assert (given["why"], given["data"], given["ack"]) == ("aead", None, 0)
    assert "Session output 0: its object does not open (aead)" in texts(w)
