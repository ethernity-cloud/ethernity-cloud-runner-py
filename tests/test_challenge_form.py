"""The stored form of a task's client challenge.

The bytes the runner uploads for a challenge, which the request's image
metadata (metadata1) names by their CID in its field 4, are the stored
challenge. A node agent takes a stored challenge in one form alone
(mvp-pox-node node/utils.py order_challenge), the form the validators hold
(ethernity-cas rust/src/client_challenge.rs, clause 1): at most
STORED_MAX_BYTES bytes of strict standard base64 (RFC 4648 section 4) and
nothing else, that is a length that is a multiple of 4, every byte one of the
64 characters of the alphabet but for at most two '=' that end the text, and
zero bits under the padding. form_refusal below is that form, written from its
text.

The bytes are made by the runner's own code: create_task draws the request's
keys (result_keys.new_request_keys), image_metadata seals the blob of the
challenge and the result key as the envelope ECE2 of kind 0x01 to the
trustedzone's key set, encodes its line (challenge_blob.challenge_line) and
hands it to the storage (IPFSClient.upload_to_ipfs), and create_do_request
delivers what the intake queued (IPFSClient.flush_pending). run() and
run_session() submit through create_task. Both roads of the storage are
driven: the intake, whose POST carries the bytes as its body, and an IPFS
API, whose add carries them as the file part of a multipart body
(IPFSClient._add).

requests.post is a stand-in that prepares each request as requests prepares it
(requests.Request.prepare, which sends nothing), records the bytes its body
carries and answers it: no request leaves the process. The chain is the
stand-in of test_pending_blobs._runner, whose trustedzone key set is
test_set_network's; the held cache and the key store are directories of the
test's own."""
import base64
import re
from types import SimpleNamespace

import pytest
import requests

from ethernity_cloud_runner_py import ipfs
from ethernity_cloud_runner_py import suite2_envelope
from ethernity_cloud_runner_py.challenge_blob import challenge_line, read_blob
from ethernity_cloud_runner_py.ipfs import unixfs_cid
from ethernity_cloud_runner_py.suite2_envelope import KIND_CHALLENGE
from ethernity_cloud_runner_py.suite2_kem import KEM

from suite2_reference import open_envelope
from test_ipfs_client import Response
from test_pending_blobs import INTAKE, REQUEST, TX, _runner
from test_set_network import TRUSTEDZONE_PRIVATE_KEY, TRUSTEDZONE_PUBLIC_KEY

API = "http://ipfs-api.invalid:5001/api/v0"
NETWORK = "bloxberg_testnet"
# The tasks each road is checked over.
TASKS = 64

# ---- the form ----

# The most bytes of a stored challenge (client_challenge.rs MAX_STORED,
# order_challenge's CHALLENGE_MAX_BYTES).
STORED_MAX_BYTES = 65536
# The 64 characters of the standard base64 alphabet (RFC 4648 section 4).
ALPHABET = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
LENGTH_REFUSAL = "a length that is not a multiple of 4"


def form_refusal(stored: bytes):
    """What puts the bytes `stored` outside the stored form, None when they are in it: more than
    STORED_MAX_BYTES bytes; a length that is not a multiple of 4; more than two '=' at the end;
    before the '=' that end the text, a byte that is not one of the 64 characters of ALPHABET (a
    '=' among them); a bit set under the padding, the low 2 bits of the character before one '=' or
    the low 4 bits of the character before two."""
    if len(stored) > STORED_MAX_BYTES:
        return f"more than {STORED_MAX_BYTES} bytes"
    if len(stored) % 4:
        return LENGTH_REFUSAL
    padding = len(stored) - len(stored.rstrip(b"="))
    if padding > 2:
        return "more than two = at the end"
    body = stored[:len(stored) - padding]
    for at, byte in enumerate(body):
        if byte not in ALPHABET:
            return f"byte {byte} at {at} is not one of the alphabet"
    if padding and ALPHABET.index(body[-1]) & ((1 << (2 * padding)) - 1):
        return "a bit set under the padding"
    return None


# ---- the stand-ins ----

def _file_part(body: bytes, content_type: str) -> bytes:
    """The content of the one file part of the multipart body `body` of an add (urllib3
    encode_multipart_formdata, which requests prepares it with): the bytes between the blank line
    that ends the part's headers and the closing boundary, which ends the body."""
    boundary = re.search(r"boundary=(\S+)$", content_type).group(1).encode("ascii")
    opening, closing = b"--" + boundary + b"\r\n", b"\r\n--" + boundary + b"--\r\n"
    assert body.startswith(opening), "the body opens with its boundary"
    assert body.endswith(closing), "the body ends with its closing boundary"
    assert body.find(b"--" + boundary, len(opening)) == len(body) - len(closing) + 2, "the body holds one part"
    return body[body.index(b"\r\n\r\n", len(opening)) + 4:len(body) - len(closing)]


def _recorded_posts(monkeypatch):
    """requests.post prepares each request and records, in order, (road, url, bytes): `bytes` the
    content it carries, an intake POST's body or the file part of an add. An add is answered with
    the CID of its content, an intake POST with 200."""
    uploads = []

    def post(url, params=None, data=None, files=None, headers=None, timeout=None):
        prepared = requests.Request("POST", url, params=params, data=data, files=files, headers=headers).prepare()
        if url == f"{API}/add":
            content = _file_part(prepared.body, prepared.headers["Content-Type"])
            uploads.append(SimpleNamespace(road="api", url=prepared.url, bytes=content))
            return Response(200, {"Hash": unixfs_cid(content)})
        if url.startswith(f"{INTAKE}/payload/"):
            uploads.append(SimpleNamespace(road="intake", url=prepared.url, bytes=prepared.body))
            return Response(200)
        raise AssertionError(f"the stand-in for requests.post answers no request to {url}")

    monkeypatch.setattr(ipfs.requests, "post", post)
    return uploads


def _opened(stored: bytes, runner) -> str:
    """The text the trustedzone opens of a stored challenge: the line's bytes, the envelope ECE2 of kind
    0x01 under the trustedzone's key with the info of the runner's network."""
    envelope = base64.b64decode(stored, validate=True)
    assert envelope[:4] == b"ECE2" and envelope[12] == 0x01
    entry = runner.network_config
    return open_envelope(envelope, TRUSTEDZONE_PRIVATE_KEY, entry.CHAIN_ID, entry.PROTOCOL_ADDRESS).decode("utf-8")


# ---- the tests ----

@pytest.mark.parametrize("road", ["intake", "api"])
def test_each_task_stores_its_challenge_in_the_stored_form(road, monkeypatch, tmp_path):
    """Each task create_task makes, on the road `road`: the bytes the road carries for the CID that
    field 4 of the request's metadata1 names are the task's challenge line (challenge_line), byte for
    byte, in the stored form, and open under the trustedzone's key to the blob of the task's challenge
    and the result key of its own keys; every task draws a challenge of its own.

    The test does not drive the other roads: the held cache's upload (IPFSClient.upload_held), which
    takes a blob the intake refused, and a session's input lodged under the owner's signature
    (IPFSClient.deliver_signed). It sees the body requests prepares, not what urllib3 writes to a
    socket, and not what the intake or the IPFS API stores of the bytes."""
    monkeypatch.setenv("ETHERNITY_CLOUD_HELD_DIR", str(tmp_path / "held"))
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))
    uploads = _recorded_posts(monkeypatch)
    requests_made = []
    runner = _runner(lambda *arguments: requests_made.append(arguments) or TX)
    if road == "api":
        assert runner.set_storage_ipfs(API) == ([], {})
    challenges = set()
    for task in range(TASKS):
        first = len(uploads)
        assert runner.create_task("code") is True
        challenge = runner.challenge_hash
        challenges.add(challenge)
        cid = requests_made[task][0].split(":")[4]
        assert cid == runner.challenge_ipfs_hash, "field 4 of metadata1 names the challenge"
        carried = [upload for upload in uploads[first:] if unixfs_cid(upload.bytes) == cid]
        assert len(carried) == 1, "one upload carries the bytes the request names"
        assert carried[0].road == road
        if road == "intake":
            assert carried[0].url == f"{INTAKE}/payload/{NETWORK}/{REQUEST}/{cid}"
        stored = carried[0].bytes
        assert stored == runner.challenge_line.encode("ascii"), "the bytes carried are the challenge's line"
        assert form_refusal(stored) is None, stored
        result_key = KEM.result_key_pair(runner.request_keys.result_key_seed)[1]
        assert read_blob(_opened(stored, runner)) == (challenge.decode("ascii"), result_key)
        assert runner.key_store.find(cid) == runner.request_keys
    assert len(challenges) == TASKS, "every task draws a challenge of its own"


def test_the_check_of_the_stored_form_takes_the_texts_in_it_and_refuses_the_texts_outside_it():
    """The check itself: it takes the texts in the stored form (a sealed text, texts ending in one, two
    and no '=', a text holding '+' and '/', the empty text, STORED_MAX_BYTES bytes) and refuses each
    text outside it. The texts built to keep a length that is a multiple of 4 are refused by a clause
    other than the length's. The cases are those this test builds; it does not compare the check with
    client_challenge.rs or order_challenge."""
    envelope = suite2_envelope.seal(KIND_CHALLENGE, b"a" * 64, TRUSTEDZONE_PUBLIC_KEY, 1, 80002,
                                    "0x" + "5f" * 20)
    sealed = challenge_line(envelope).encode("ascii")

    def ending_in(residue):
        """The base64 of the longest start of the envelope whose length is `residue` modulo 3: it ends
        in two '=' for 1, one for 2, none for 0."""
        return base64.b64encode(envelope[:len(envelope) - (len(envelope) - residue) % 3])

    one_pad, two_pad = ending_in(2), ending_in(1)
    assert re.fullmatch(rb".*[^=]=", one_pad) and re.fullmatch(rb".*[^=]==", two_pad)
    # 0xfb 0xff 0xbf are the sextets 62 63 62 63: '+/+/'.
    plus_slash = base64.b64encode(bytes([0xfb, 0xff, 0xbf]) + envelope)
    assert plus_slash.startswith(b"+/+/")

    def swap(text, at, character):
        return text[:at] + character + text[at + 1:]

    def low_bit_set(text):
        """`text` with the character before its '=' given the low bit set."""
        at = text.index(b"=") - 1
        return swap(text, at, bytes([ALPHABET[ALPHABET.index(text[at]) | 1]]))

    middle = len(sealed) // 2
    in_form = {
        "a sealed text": sealed,
        "a text ending in one =": one_pad,
        "a text ending in two =": two_pad,
        "a text ending in no =": ending_in(0),
        "a text holding + and /": plus_slash,
        "the empty text": b"",
        f"{STORED_MAX_BYTES} bytes": b"A" * STORED_MAX_BYTES,
    }
    for name, text in in_form.items():
        assert form_refusal(text) is None, name

    outside_any_length = {
        "a line feed after the text": sealed + b"\n",
        "a carriage return and a line feed after the text": sealed + b"\r\n",
        "a line feed every 76 characters": b"\n".join(sealed[at:at + 76] for at in range(0, len(sealed), 76)),
        "one = missing": one_pad[:-1],
        "two = missing": two_pad[:-2],
    }
    outside_length_kept = {
        "a space inside the text": swap(sealed, middle, b" "),
        "a = inside the text": swap(sealed, middle, b"="),
        "- and _ in place of + and /": plus_slash.replace(b"+", b"-").replace(b"/", b"_"),
        "three = at the end": swap(two_pad, len(two_pad) - 3, b"="),
        "a bit set under one =": low_bit_set(one_pad),
        "a bit set under two =": low_bit_set(two_pad),
        f"{STORED_MAX_BYTES + 4} bytes": b"A" * (STORED_MAX_BYTES + 4),
    }
    for name, text in {**outside_any_length, **outside_length_kept}.items():
        assert form_refusal(text) is not None, name
    for name, text in outside_length_kept.items():
        assert len(text) % 4 == 0, name
        assert form_refusal(text) != LENGTH_REFUSAL, name
