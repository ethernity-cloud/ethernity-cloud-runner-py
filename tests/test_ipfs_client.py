"""IPFSClient: its construction, the add's answer handling, the intake queue.

requests is replaced by a recorder, but in the cases of a slow line, whose
storage is a socket of the test's own on a port the system gives."""
import json
import socket
import threading
import time

import pytest
import urllib3.connection

from chain_standin import Clock
from ethernity_cloud_runner_py import ipfs
from ethernity_cloud_runner_py.ipfs import IPFSClient, RAW_BLOCK_PARAMS, StorageRefused, cidv1_raw, unixfs_cid


class Response:
    def __init__(self, status_code, body=None, text=""):
        self.status_code = status_code
        self._body = body
        self.text = text

    def json(self):
        return self._body


def post_answering(monkeypatch, *responses):
    """requests.post answers with `responses` in turn and records each call."""
    calls = []
    answers = list(responses)

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return answers.pop(0)

    monkeypatch.setattr(ipfs.requests, "post", post)
    return calls


def record_sleeps(monkeypatch):
    slept = []
    monkeypatch.setattr(ipfs.time, "sleep", slept.append)
    return slept


def _client(*args, **kwargs):
    client = IPFSClient(*args, **kwargs)
    client.clock = Clock()
    return client


OWN = Response(200, body={"Hash": unixfs_cid(b"payload")})


def test_api_url_is_required():
    with pytest.raises(TypeError):
        IPFSClient()


def test_token_is_the_authorization_header():
    assert IPFSClient("http://kubo:5001/api/v0", "writer-token").headers == {
        "authorization": "writer-token"}
    assert IPFSClient("http://kubo:5001/api/v0").headers == {}


def test_add_403_stops_at_once_and_names_the_writer_token(monkeypatch):
    calls = post_answering(monkeypatch, Response(403, text="forbidden"))
    client = _client("https://ipfs.ethernity.cloud/api/v0")
    with pytest.raises(StorageRefused) as failure:
        client.upload_to_ipfs(b"payload")
    message = str(failure.value)
    assert "https://ipfs.ethernity.cloud/api/v0/add" in message
    assert "403" in message
    assert "writer token" in message
    assert "set_storage_ipfs(url, token)" in message
    assert message.endswith("Nothing was sent.")
    assert len(calls) == 1
    assert client.clock.slept == []


def test_add_401_stops_at_once(monkeypatch):
    calls = post_answering(monkeypatch, Response(401))
    with pytest.raises(StorageRefused):
        _client("http://kubo:5001/api/v0", "stale").upload_to_ipfs(b"payload")
    assert len(calls) == 1


@pytest.mark.parametrize("status", [400, 404, 413])
def test_every_other_4xx_is_the_refusal(monkeypatch, status):
    calls = post_answering(monkeypatch, Response(status, text="no"))
    client = _client("http://kubo:5001/api/v0")
    with pytest.raises(StorageRefused, match=f"refused the add \\({status} no\\)"):
        client.upload_to_ipfs(b"payload")
    assert len(calls) == 1 and client.clock.slept == []


@pytest.mark.parametrize("status", [408, 409, 429, 500, 502, 503])
def test_a_status_of_the_tries_again_is_tried_again(monkeypatch, status):
    calls = post_answering(monkeypatch, Response(status, text="busy"), OWN)
    client = _client("http://kubo:5001/api/v0")
    assert client.upload_to_ipfs(b"payload") == unixfs_cid(b"payload")
    assert len(calls) == 2 and client.clock.slept == [ipfs.UPLOAD_RETRY_SECONDS]


def test_the_tries_again_end_once_their_waits_reach_the_bound(monkeypatch):
    tries = ipfs.NO_PROGRESS_SECONDS // ipfs.UPLOAD_RETRY_SECONDS + 1
    calls = post_answering(monkeypatch, *[Response(503, text="busy")] * tries)
    client = _client("http://kubo:5001/api/v0")
    with pytest.raises(StorageRefused, match=f"took no add for {ipfs.NO_PROGRESS_SECONDS} s"):
        client.upload_to_ipfs(b"payload")
    assert len(calls) == tries
    assert sum(client.clock.slept) == ipfs.NO_PROGRESS_SECONDS


def test_a_connection_that_is_not_made_is_tried_again(monkeypatch):
    answers = [ipfs.requests.ConnectionError("refused"), OWN]

    def post(url, **kwargs):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(ipfs.requests, "post", post)
    client = _client("http://kubo:5001/api/v0")
    assert client.upload_to_ipfs(b"payload") == unixfs_cid(b"payload")
    assert answers == []


def test_add_returns_the_cid_the_api_answers_where_it_is_the_runners_own(monkeypatch):
    calls = post_answering(monkeypatch, OWN)
    client = _client("http://kubo:5001/api/v0", "writer-token")
    assert client.upload_to_ipfs(b"payload") == unixfs_cid(b"payload")
    url, kwargs = calls[0]
    assert url == "http://kubo:5001/api/v0/add"
    assert kwargs["headers"]["authorization"] == "writer-token"
    assert kwargs["headers"]["Content-Type"].startswith("multipart/form-data; boundary=")
    assert kwargs["params"] == RAW_BLOCK_PARAMS
    assert kwargs["timeout"] == (ipfs.NO_PROGRESS_SECONDS, ipfs.NO_PROGRESS_SECONDS)


def test_an_api_that_answers_another_cid_is_refused(monkeypatch):
    post_answering(monkeypatch, Response(200, body={"Hash": unixfs_cid(b"other")}))
    with pytest.raises(StorageRefused) as refused:
        _client("http://kubo:5001/api/v0").upload_to_ipfs(b"payload")
    assert refused.value.reason == (f"the API named the bytes {unixfs_cid(b'other')}, and the pointer rule gives "
                                    f"them {unixfs_cid(b'payload')}")


def test_an_answer_with_no_cid_is_refused(monkeypatch):
    post_answering(monkeypatch, Response(200, body={}, text="{}"))
    with pytest.raises(StorageRefused, match="answered the add with no CID"):
        _client("http://kubo:5001/api/v0").upload_to_ipfs(b"payload")


class SlowStorage:
    """An IPFS API on a socket of the test's own that reads the add READ
    bytes at a time, PAUSE seconds apart, and after `stall_after` bytes
    reads nothing for `stall` seconds; once the body has come it answers the
    CID of the file the body carries."""

    READ = 65536
    PAUSE = 0.05

    def __init__(self, stall_after=None, stall=0.0):
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, self.READ)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.url = f"http://127.0.0.1:{self.listener.getsockname()[1]}/api/v0"
        self.stall_after, self.stall = stall_after, stall
        self.taken = b""
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        connection, _ = self.listener.accept()
        with connection:
            stalled = False
            while not self.taken.endswith(b"\r\n0\r\n\r\n"):
                if self.stall_after is not None and not stalled and len(self.taken) >= self.stall_after:
                    stalled = True
                    time.sleep(self.stall)
                    return
                try:
                    data = connection.recv(self.READ)
                except OSError:
                    return
                if not data:
                    return
                self.taken += data
                time.sleep(self.PAUSE)
            answer = json.dumps({"Hash": unixfs_cid(self.content())}).encode()
            connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                               + str(len(answer)).encode() + b"\r\nConnection: close\r\n\r\n" + answer)

    def content(self):
        """The file of the multipart body, its chunked framing taken off."""
        head, rest = self.taken.split(b"\r\n\r\n", 1)
        body = b""
        while True:
            size, rest = rest.split(b"\r\n", 1)
            if int(size, 16) == 0:
                break
            body, rest = body + rest[:int(size, 16)], rest[int(size, 16) + 2:]
        boundary = head.split(b"boundary=", 1)[1].split(b"\r\n", 1)[0]
        return body.split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n--" + boundary + b"--", 1)[0]

    def close(self):
        self.listener.close()


@pytest.fixture
def slow_line(monkeypatch):
    """The bound at 1 s, the client's send buffer at 64 KiB and no proxy for the test's own socket."""
    monkeypatch.setattr(ipfs, "NO_PROGRESS_SECONDS", 1.0)
    monkeypatch.setattr(urllib3.connection.HTTPConnection, "default_socket_options",
                        urllib3.connection.HTTPConnection.default_socket_options
                        + [(socket.SOL_SOCKET, socket.SO_SNDBUF, 65536)])
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "127.0.0.1")
    storages = []
    yield storages
    for storage in storages:
        storage.close()


def test_a_slow_line_whose_bytes_run_past_the_bound_is_not_ended(slow_line):
    storage = SlowStorage()
    slow_line.append(storage)
    content = pattern(4 * 1024 * 1024)
    started = time.monotonic()
    assert IPFSClient(storage.url).upload_to_ipfs(content) == unixfs_cid(content)
    assert time.monotonic() - started > 2 * ipfs.NO_PROGRESS_SECONDS
    assert storage.content() == content


def test_a_storage_that_takes_no_byte_for_the_bound_ends_the_add(slow_line):
    storage = SlowStorage(stall_after=4 * SlowStorage.READ, stall=6.0)
    slow_line.append(storage)
    started = time.monotonic()
    with pytest.raises(StorageRefused):
        IPFSClient(storage.url).upload_to_ipfs(pattern(4 * 1024 * 1024))
    assert time.monotonic() - started < 6.0


def test_intake_client_queues_the_bytes_without_a_request(monkeypatch):
    calls = post_answering(monkeypatch)
    client = IPFSClient("https://ipfs.ethernity.cloud/api/v0",
                        intake_url="https://ipfs.ethernity.cloud", network="bloxberg_testnet")
    cid = client.upload_to_ipfs(b"payload")
    assert cid == cidv1_raw(b"payload")
    # Queued under the operation None, the one an upload names when it names none.
    assert client.pending == {None: {cid: b"payload"}}
    assert calls == []


def test_adds_use_kubos_default_chunk_size():
    assert ipfs.BLOCK_SIZE == 262144
    assert RAW_BLOCK_PARAMS["chunker"] == "size-262144"


def pattern(n):
    """The first n bytes of the byte values 0..250 repeated: the files Kubo
    0.36.0 and 0.42.0 named the CIDs below, through `add --cid-version=1
    --raw-leaves`, with the default chunker and with the chunker passed."""
    unit = bytes(range(251))
    return (unit * (n // len(unit) + 1))[:n]


def test_content_up_to_one_block_is_named_by_its_raw_cid():
    content = pattern(ipfs.BLOCK_SIZE)
    assert unixfs_cid(content) == cidv1_raw(content) == "bafkreibruh455iawsviqslif5c7uurdcfdemh22mtnytyzvnzn75kpejxy"


def test_content_above_one_block_is_named_by_its_unixfs_root():
    assert unixfs_cid(pattern(ipfs.BLOCK_SIZE + 1)) == "bafybeiexg2oqkfnj56l7fcmawswqbijt5shq4b5rg6a546uwpkqqzwjioi"
    assert unixfs_cid(pattern(648000)) == "bafybeicnawjqvxvtindqftaj5acjkqb6lh5sove2uqkdrzjkwooypl56zu"
    assert unixfs_cid(pattern(1048576)) == "bafybeiedpcapwld4tkgtzwahfofgn4wex5ryysf4se6hwpmlrsh4ntnrau"
    assert unixfs_cid(pattern(2621440)) == "bafybeichq3thyi62tokqze6l4467yvja3nw7w34y7w52vn6h7lyo7qgxoy"


def test_more_blocks_than_a_node_links_make_a_second_level():
    """184330 bytes in 1 KiB blocks are 181 leaves: 174 under one node and 7
    under another, both under the root (Kubo, chunker=size-1024)."""
    assert unixfs_cid(pattern(184330), block_size=1024) == "bafybeids2yxkrcqqq6cpa7lgs6hv5xpsfn2bctwvljcrq73hhhzhszxkvy"


def test_the_intake_queues_an_artefact_of_any_size_under_its_cid(monkeypatch):
    calls = post_answering(monkeypatch)
    client = IPFSClient("https://ipfs.ethernity.cloud/api/v0",
                        intake_url="https://ipfs.ethernity.cloud", network="bloxberg_testnet")
    content = pattern(648000)
    assert client.upload_to_ipfs(content) == "bafybeicnawjqvxvtindqftaj5acjkqb6lh5sove2uqkdrzjkwooypl56zu"
    assert client.pending == {None: {"bafybeicnawjqvxvtindqftaj5acjkqb6lh5sove2uqkdrzjkwooypl56zu": content}}
    assert calls == []


def test_flush_pending_posts_to_the_intake_without_a_token(monkeypatch):
    calls = post_answering(monkeypatch, Response(200))
    client = IPFSClient("https://ipfs.ethernity.cloud/api/v0",
                        intake_url="https://ipfs.ethernity.cloud/", network="bloxberg_testnet")
    cid = client.upload_to_ipfs(b"payload")
    client.flush_pending(42)
    url, kwargs = calls[0]
    assert url == f"https://ipfs.ethernity.cloud/payload/bloxberg_testnet/42/{cid}"
    assert kwargs["data"] == b"payload"
    assert "authorization" not in {name.lower() for name in kwargs["headers"]}
    assert client.pending == {}


def test_flush_pending_names_the_storage_an_unserved_network_needs(monkeypatch):
    calls = post_answering(
        monkeypatch, Response(404, text='{"error": "unknown network polygon_mainnet"}'))
    slept = record_sleeps(monkeypatch)
    client = IPFSClient("https://ipfs.ethernity.cloud/api/v0",
                        intake_url="https://ipfs.ethernity.cloud", network="polygon_mainnet")
    cid = client.upload_to_ipfs(b"payload")
    with pytest.raises(RuntimeError) as failure:
        client.flush_pending(7)
    message = str(failure.value)
    assert "https://ipfs.ethernity.cloud does not serve network polygon_mainnet" in message
    assert f"{cid} for request 7" in message
    assert "set_storage_ipfs(url, token)" in message
    assert "writer token" in message
    assert len(calls) == 1
    assert slept == []


def test_flush_pending_reports_any_other_refusal_as_the_intake_answered(monkeypatch):
    post_answering(
        monkeypatch, Response(400, text='{"error": "the bytes do not hash to the cid"}'))
    slept = record_sleeps(monkeypatch)
    client = IPFSClient("https://ipfs.ethernity.cloud/api/v0",
                        intake_url="https://ipfs.ethernity.cloud", network="bloxberg_testnet")
    cid = client.upload_to_ipfs(b"payload")
    with pytest.raises(RuntimeError) as failure:
        client.flush_pending(7)
    assert str(failure.value).startswith(f"intake refused {cid} for request 7: 400 ")
    assert slept == []


NOT_NAMED = Response(403, text='{"error": "the DO request does not name this cid"}')


def test_flush_pending_waits_through_the_403_the_intake_answers_before_its_replica_sees_the_row(monkeypatch):
    calls = post_answering(monkeypatch, NOT_NAMED, NOT_NAMED, Response(200))
    slept = record_sleeps(monkeypatch)
    client = IPFSClient("https://ipfs.ethernity.cloud/api/v0",
                        intake_url="https://ipfs.ethernity.cloud", network="bloxberg_testnet")
    client.upload_to_ipfs(b"payload")
    client.flush_pending(7)
    assert len(calls) == 3
    assert slept == [5.0, 5.0]
    assert client.pending == {}


def test_a_403_that_persists_past_the_attempts_allowed_for_it_is_reported_with_the_attempts_made(monkeypatch):
    calls = post_answering(monkeypatch, *([NOT_NAMED] * ipfs.INTAKE_NOT_NAMED_ATTEMPTS))
    record_sleeps(monkeypatch)
    client = IPFSClient("https://ipfs.ethernity.cloud/api/v0",
                        intake_url="https://ipfs.ethernity.cloud", network="bloxberg_testnet")
    cid = client.upload_to_ipfs(b"payload")
    with pytest.raises(RuntimeError) as failure:
        client.flush_pending(7)
    assert str(failure.value).startswith(
        f"intake did not accept {cid} for request 7 after {ipfs.INTAKE_NOT_NAMED_ATTEMPTS} attempts: 403 ")
    assert len(calls) == ipfs.INTAKE_NOT_NAMED_ATTEMPTS
