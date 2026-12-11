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

The bytes are made by the runner's own code: create_task draws the challenge
(utils.generate_client_challenge), get_v3_image_metadata seals it for the
trustedzone's certificate (_seal_artefact, crypto.encrypt) and hands the
sealed text to the storage (IPFSClient.upload_to_ipfs), and create_do_request
delivers what the intake queued (IPFSClient.flush_pending). run() and
run_session() submit through create_task. Both roads of the storage are
driven: the intake, whose POST carries the bytes as its body, and an IPFS
API, whose add carries them as the file part of a multipart body
(IPFSClient._add).

requests.post is a stand-in that prepares each request as requests prepares it
(requests.Request.prepare, which sends nothing), records the bytes its body
carries and answers it: no request leaves the process. The runner's encrypt is
crypto.encrypt behind a recorder of each plaintext and the text it seals it
to. The chain is the stand-in of test_pending_blobs._runner; the
trustedzone's key and certificate are generated (test_client_challenge
_trustedzone_key), and the held cache is a directory of the test's own."""
import base64
import re
from types import SimpleNamespace

import pytest
import requests

from ethernity_cloud_runner_py import crypto
from ethernity_cloud_runner_py import ipfs
from ethernity_cloud_runner_py import runner as runner_module
from ethernity_cloud_runner_py.ipfs import unixfs_cid

from test_client_challenge import _open, _trustedzone_key
from test_ipfs_client import Response
from test_pending_blobs import INTAKE, REQUEST, TX, _runner

API = "http://ipfs-api.invalid:5001/api/v0"
NETWORK = "polygon_amoy"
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


def _recorded_seals(monkeypatch):
    """The runner's encrypt is crypto.encrypt, each (plaintext, sealed text) recorded in order."""
    seals = []

    def encrypt(plaintext, certificate):
        sealed = crypto.encrypt(plaintext, certificate)
        seals.append((plaintext, sealed))
        return sealed

    monkeypatch.setattr(runner_module, "encrypt", encrypt)
    return seals


# ---- the tests ----

@pytest.mark.parametrize("road", ["intake", "api"])
def test_each_task_stores_its_challenge_in_the_stored_form(road, monkeypatch, tmp_path):
    """Each task create_task makes, on the road `road`: the bytes the road carries for the CID that
    field 4 of the request's metadata1 names are the text crypto.encrypt sealed the task's challenge
    to, byte for byte, in the stored form, and open under the trustedzone's key to the challenge;
    every task draws a challenge of its own.

    The test does not drive the other roads: the held cache's upload (IPFSClient.upload_held), which
    takes a blob the intake refused, and a session's input lodged under the owner's signature
    (IPFSClient.deliver_signed). It sees the body requests prepares, not what urllib3 writes to a
    socket, and not what the intake or the IPFS API stores of the bytes."""
    monkeypatch.setenv("ETHERNITY_CLOUD_HELD_DIR", str(tmp_path / "held"))
    uploads = _recorded_posts(monkeypatch)
    seals = _recorded_seals(monkeypatch)
    scalar, certificate = _trustedzone_key()
    requests_made = []
    runner = _runner(lambda *arguments: requests_made.append(arguments) or TX)
    runner.enclave_public_key = certificate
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
        sealed = [text for plaintext, text in seals if plaintext == challenge]
        assert len(sealed) == 1, "the challenge is sealed once"
        assert stored == sealed[0], "the bytes carried are the sealed text's"
        assert form_refusal(stored) is None, stored
        assert _open(stored, scalar) == challenge
    assert len(challenges) == TASKS, "every task draws a challenge of its own"


def test_the_check_of_the_stored_form_takes_the_texts_in_it_and_refuses_the_texts_outside_it():
    """The check itself: it takes the texts in the stored form (a sealed text, texts ending in one, two
    and no '=', a text holding '+' and '/', the empty text, STORED_MAX_BYTES bytes) and refuses each
    text outside it. The texts built to keep a length that is a multiple of 4 are refused by a clause
    other than the length's. The cases are those this test builds; it does not compare the check with
    client_challenge.rs or order_challenge."""
    _, certificate = _trustedzone_key()
    sealed = crypto.encrypt(b"a" * 64, certificate)
    envelope = base64.b64decode(sealed)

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
