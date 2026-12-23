"""The intake queue of the blobs of each operation: a delivery, a signed
lodge and a drop take the blobs of their own operation alone. A session input
whose row was not sent, or was mined as reverted, leaves no blob queued. The
intake refuses a blob the request it is posted for does not name, which fails
the delivery of the request that does exist. A task's files go to an IPFS
API of the caller's own before its request names them (test_request_flow.py,
test_suite2_request.py): no intake serves a network of this release.

No chain and no intake: a session's stand-in runner seals with a marker, and
requests is replaced by a recorder."""
import logging
from types import SimpleNamespace

import pytest

from ethernity_cloud_runner_py import ipfs
from ethernity_cloud_runner_py.errors import FeeCeilingError
from ethernity_cloud_runner_py.ipfs import IPFSClient
from ethernity_cloud_runner_py.session import EthernityCloudSession, SessionError

from ethernity_cloud_runner_py.key_sets import KeySet

from test_ipfs_client import Response, post_answering, record_sleeps
from test_set_network import TRUSTEDZONE_PUBLIC_KEY

INTAKE = "https://intake.invalid"
TX = "0x" + "ab" * 32
KEY = "0x" + "11" * 32
REQUEST = 12
ORDER = 7


@pytest.fixture
def sealed(monkeypatch, tmp_path):
    """The held cache and the key store of the request's keys are directories of the test's own."""
    monkeypatch.setenv("ETHERNITY_CLOUD_HELD_DIR", str(tmp_path / "held"))
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))


def _refused(*arguments):
    raise FeeCeilingError("the fee is above the ceiling")


def _sent(*arguments):
    return TX


def _posted(calls):
    """The CIDs the intake was posted, with the request each was posted for."""
    return [tuple(url.rsplit("/", 2)[1:]) for url, _ in calls]


def test_drop_pending_passes_over_what_is_not_queued():
    client = IPFSClient(f"{INTAKE}/api/v0", intake_url=INTAKE, network="polygon_amoy")
    kept, dropped = client.upload_to_ipfs(b"kept"), client.upload_to_ipfs(b"dropped")
    client.drop_pending(None, [dropped, None, "", "bafynotqueued"])
    client.drop_pending("an operation that queued nothing")
    assert client.pending == {None: {kept: b"kept"}}


# ---- the blobs of one operation ----

def _client():
    return IPFSClient(f"{INTAKE}/api/v0", intake_url=INTAKE, network="polygon_amoy")


def test_a_delivery_posts_the_blobs_of_its_own_operation_alone(monkeypatch):
    calls = post_answering(monkeypatch, Response(200), Response(200))
    client = _client()
    task, session = object(), object()
    challenge, code = client.upload_to_ipfs(b"challenge", operation=task), client.upload_to_ipfs(b"code", operation=task)
    held_input = client.upload_to_ipfs(b"input", operation=session)
    client.flush_pending(REQUEST, operation=task)
    assert _posted(calls) == [(str(REQUEST), challenge), (str(REQUEST), code)]
    assert client.pending == {session: {held_input: b"input"}}


def test_a_signed_lodge_and_a_drop_take_the_blobs_of_their_own_operation_alone(monkeypatch):
    calls = post_answering(monkeypatch, Response(200))
    client = _client()
    task, session = object(), object()
    challenge = client.upload_to_ipfs(b"challenge", operation=task)
    lodged = client.upload_to_ipfs(b"input", operation=session)
    # Neither names the other's blob, even when it is asked for by its CID.
    assert client.deliver_signed(REQUEST, "0xsignature", [challenge, lodged], operation=session) == ([lodged], {})
    client.drop_pending(session, [challenge])
    assert _posted(calls) == [(str(REQUEST), lodged)]
    assert client.pending == {task: {challenge: b"challenge"}}
    client.drop_pending(task)
    assert client.pending == {}


def test_flush_pending_takes_the_attempts_and_the_delay_where_0_5_38_took_them(monkeypatch):
    """flush_pending(do_request, attempts, delay), positional, delivers the blobs queued without an
    operation."""
    calls = post_answering(monkeypatch, Response(503, text="unavailable"), Response(503, text="unavailable"))
    slept = record_sleeps(monkeypatch)
    client = _client()
    cid = client.upload_to_ipfs(b"queued without an operation")
    with pytest.raises(RuntimeError, match=f"^intake did not accept {cid} for request {REQUEST} after 2 attempts"):
        client.flush_pending(REQUEST, 2, 7)
    assert len(calls) == 2 and slept == [7]


def test_a_blob_another_thread_delivered_meanwhile_is_passed_over(monkeypatch):
    """The delivery's list of its operation's blobs was taken before another thread delivered one of them:
    that blob is not posted again, and nothing is raised."""
    client = _client()
    operation = object()
    first, second = client.upload_to_ipfs(b"first", operation=operation), client.upload_to_ipfs(b"second", operation=operation)
    posted = []

    def post(url, **kwargs):
        posted.append(url.rsplit("/", 1)[1])
        if len(posted) == 1:
            client._delivered(operation, second)
        return Response(200)

    monkeypatch.setattr(ipfs.requests, "post", post)
    client.flush_pending(REQUEST, operation=operation)
    assert posted == [first, second]
    assert client.pending == {}


# ---- a session input ----

class Caller:
    """The reads of a session of order ORDER on request REQUEST, PROCESSING within its hour."""

    def _getOrder(self, order_id):
        return [None, None, REQUEST, 9, 1]

    def _getDORequest(self, do_req):
        return [None, 1, 1, 10, 1, 1, 3, 1]

    def _getMetadataCountForRequest(self, do_req):
        return 0


def _session(send, receipt=None):
    """(session, client): a session whose rows are `send` and whose receipts are `receipt` (a mined one by
    default), over an intake client that queues what the session seals."""
    client = IPFSClient(f"{INTAKE}/api/v0", intake_url=INTAKE, network="polygon_amoy")
    caller = Caller()
    eth = SimpleNamespace()
    runner = SimpleNamespace(
        protocol_contract=SimpleNamespace(caller=lambda: caller),
        retry_operation=lambda read: read(),
        contract=SimpleNamespace(add_metadata_to_request=send, get_provider=lambda: SimpleNamespace(eth=eth),
                                 get_protocol_address=lambda: "0x" + "00" * 20),
        enclave_public_key="certificate",
        trustedzone_key_set=KeySet(1, TRUSTEDZONE_PUBLIC_KEY),
        network_config=SimpleNamespace(CHAIN_ID=80002),
        _seal_artefact=lambda plaintext, seal, operation: (
            client.upload_to_ipfs(b"sealed:" + plaintext, operation=operation), "digest"),
        _poll_receipt=lambda provider, tx_hash, max_attempts, in_progress: receipt or {"status": 1},
        storage=lambda: client,
        private_key=KEY,
        logger=logging.getLogger("test"))
    return EthernityCloudSession(runner, ORDER), client


NOT_NAMED = Response(403, text='{"error": "the DO request does not name this cid"}')


def test_an_input_the_intake_does_not_lodge_leaves_no_blob_queued(sealed, monkeypatch):
    calls = post_answering(monkeypatch, Response(413, text="too large"))
    rows = []
    session, client = _session(lambda *arguments: rows.append(arguments) or TX)
    with pytest.raises(SessionError, match="not committed, send it again"):
        session.send_input("hello")
    assert client.pending == {}
    assert rows == [] and len(calls) == 1


def test_the_input_sent_again_delivers_its_own_blob_alone(sealed, monkeypatch):
    """The intake has no signed path, so a blob goes after its row: the first input's row is refused by the
    fee ceiling, and the delivery after the second input's row posts the second blob alone."""
    calls = post_answering(monkeypatch, NOT_NAMED, NOT_NAMED, Response(200))
    record_sleeps(monkeypatch)
    session, client = _session(_refused)
    with pytest.raises(FeeCeilingError):
        session.send_input("hello")
    first = ipfs.unixfs_cid(b"sealed:hello")
    assert client.pending == {}
    session._contract.add_metadata_to_request = _sent
    assert session.send_input("hello again") == 0
    second = ipfs.unixfs_cid(b"sealed:hello again")
    assert _posted(calls) == [(str(REQUEST), first), (str(REQUEST), second), (str(REQUEST), second)]
    assert client.pending == {}


def test_an_input_whose_row_is_mined_as_reverted_leaves_no_blob_queued(sealed, monkeypatch):
    post_answering(monkeypatch, NOT_NAMED)
    session, client = _session(_sent, {"status": 0})
    with pytest.raises(SessionError, match="input row transaction failed"):
        session.send_input("hello")
    assert client.pending == {}


def test_an_input_whose_row_has_no_receipt_yet_keeps_its_blob_for_the_delivery_after_the_row(sealed, monkeypatch):
    """The row may still be mined, and names the blob then."""
    post_answering(monkeypatch, NOT_NAMED)
    session, client = _session(_sent)
    session.runner._poll_receipt = lambda provider, tx_hash, max_attempts, in_progress: None
    with pytest.raises(SessionError, match="input row transaction failed"):
        session.send_input("hello")
    assert client.pending == {session._blobs: {ipfs.unixfs_cid(b"sealed:hello"): b"sealed:hello"}}


def test_an_input_kept_for_the_delivery_after_its_row_goes_out_with_the_next_input_of_its_handle(sealed, monkeypatch):
    """The first input's row had no receipt; the next input's delivery after its row posts both, under the
    session's request: both rows name their blobs there."""
    calls = post_answering(monkeypatch, NOT_NAMED, NOT_NAMED, Response(200), Response(200))
    record_sleeps(monkeypatch)
    session, client = _session(_sent)
    session.runner._poll_receipt = lambda provider, tx_hash, max_attempts, in_progress: None
    with pytest.raises(SessionError, match="input row transaction failed"):
        session.send_input("hello")
    session.runner._poll_receipt = lambda provider, tx_hash, max_attempts, in_progress: {"status": 1}
    assert session.send_input("hello again") == 0
    first, second = ipfs.unixfs_cid(b"sealed:hello"), ipfs.unixfs_cid(b"sealed:hello again")
    assert _posted(calls)[2:] == [(str(REQUEST), first), (str(REQUEST), second)]
    assert client.pending == {}


def test_a_second_session_of_the_runner_does_not_post_the_first_ones_input(sealed, monkeypatch):
    """Each handle queues under a key of its own: the second handle's delivery after its row posts its own
    input alone, and the first handle's input stays queued for its own delivery."""
    calls = post_answering(monkeypatch, NOT_NAMED, NOT_NAMED, Response(200))
    record_sleeps(monkeypatch)
    first, client = _session(_sent)
    first.runner._poll_receipt = lambda provider, tx_hash, max_attempts, in_progress: None
    with pytest.raises(SessionError, match="input row transaction failed"):
        first.send_input("to the first session")
    second = EthernityCloudSession(first.runner, ORDER)
    first.runner._poll_receipt = lambda provider, tx_hash, max_attempts, in_progress: {"status": 1}
    assert second.send_input("to the second session") == 0
    kept, sent = ipfs.unixfs_cid(b"sealed:to the first session"), ipfs.unixfs_cid(b"sealed:to the second session")
    assert _posted(calls)[2:] == [(str(REQUEST), sent)]
    assert client.pending == {first._blobs: {kept: b"sealed:to the first session"}}
