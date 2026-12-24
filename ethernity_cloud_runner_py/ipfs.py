import base64
import hashlib
import secrets
import threading
import time
from typing import Hashable, Optional, Tuple

import requests  # type: ignore

from .chain_reads import Clock

# Every blob the runner adds (challenge, code, input, session rows) is stored
# as Kubo's `add --cid-version=1 --raw-leaves` stores it with its default
# chunker: in raw sha256 blocks of BLOCK_SIZE bytes (the last one shorter), a
# single block as it is, several under a balanced UnixFS tree of at most
# LINKS_PER_NODE blocks per node. unixfs_cid() computes the resulting CID from
# the bytes alone, without an IPFS node, and an IPFS node adding the same
# bytes with its default settings names them the same; the chunker is passed
# all the same, for a node whose default was changed. The node adds with the
# same parameters (mvp-pox-node utils.py add_bytes_raw).
BLOCK_SIZE = 262144
LINKS_PER_NODE = 174
RAW_BLOCK_PARAMS = {"cid-version": "1", "raw-leaves": "true", "chunker": f"size-{BLOCK_SIZE}"}

# The bootnode's payload intake: a runner with no IPFS API of its own delivers
# each artefact to POST {intake}/payload/<network>/<doRequestId>/<cid> after
# the DO request is on chain; the intake accepts it only when that request
# names the CID and the bytes hash to it (mvp-pox-node ipfs_intake.py).
PUBLIC_INTAKE = "https://ipfs.ethernity.cloud"
# The intake answers 403 with this text while its own RPC replica has not yet
# seen the row that names the cid; the answer changes within seconds.
from .held_cache import HeldCache

INTAKE_NOT_NAMED = "does not name this cid"
INTAKE_NOT_NAMED_ATTEMPTS = 12
# A blob the DO request does not name yet is lodged with the intake under the
# request owner's EIP-191 signature of owner_signature_message(network,
# do_request) (this header; one signature serves every blob of the request),
# so the bytes are at the bootnode before the row that names them is
# committed: a runner that stops between the two leaves no row without bytes,
# and the node reads the bytes the moment it reads the row (mvp-pox-node
# ipfs_intake.py). An intake without the signed path answers a lodged blob
# with the 403 INTAKE_NOT_NAMED; its row path still delivers, after the row.
OWNER_SIGNATURE_HEADER = "X-Etny-Owner-Signature"
# What the public intake takes per blob (mvp-pox-node ipfs_intake.py,
# max_bytes); the limit of an intake of the application's own is given to
# IPFSClient. A blob above it is not sent to the intake: it is held in the
# runner's held cache (held_cache.py, files under ~/.ethernity-cloud/held),
# upload_to_ipfs raises StorageLimitError before any transaction names it,
# upload_held() uploads the held blobs once an IPFS endpoint of the
# application's own is set (EthernityCloudRunner.set_storage_ipfs calls it),
# and release_held() forgets a blob once a transaction on chain names it.
INTAKE_MAX_BYTES = 100 * 1024 * 1024


# How long an add to an IPFS API goes on while the storage takes no chunk of
# it: the connection, each chunk's send and each read of the answer are
# bounded by it, and the tries again of an answer of RETRIED_STATUSES or of
# 5xx end once the waits between them reach it.
NO_PROGRESS_SECONDS = 600
RETRIED_STATUSES = (408, 409, 429)
UPLOAD_RETRY_SECONDS = 5


class StorageRefused(RuntimeError):
    """An IPFS API that refused an add, took no byte of it for
    NO_PROGRESS_SECONDS, or named its bytes otherwise than the pointer rule
    does: nothing names the file, and nothing of the request was sent."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"The storage did not take a file: {reason}. Nothing was sent.")
        self.reason = reason


def _multipart(content, boundary: str):
    """The multipart/form-data body of an add of `content` (bytes, or an open
    file read as it goes), as chunks of BLOCK_SIZE."""
    yield (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"file\"\r\n"
           "Content-Type: application/octet-stream\r\n\r\n").encode("ascii")
    if isinstance(content, (bytes, bytearray)):
        for i in range(0, len(content), BLOCK_SIZE):
            yield bytes(content[i:i + BLOCK_SIZE])
    else:
        while True:
            chunk = content.read(BLOCK_SIZE)
            if not chunk:
                break
            yield chunk
    yield f"\r\n--{boundary}--\r\n".encode("ascii")


class StorageLimitError(RuntimeError):
    """A blob above what the intake takes; held in the runner's held cache."""

    def __init__(self, cid: str, size: int, limit: int, location: str) -> None:
        super().__init__(
            f"the intake takes a blob of up to {limit} bytes and this one is {size} bytes; it is held in "
            f"{location} as {cid} and is uploaded when an IPFS endpoint of the application's own is set "
            f"(set_storage_ipfs(url, token)); then run or send again")
        self.cid = cid
        self.size = size
        self.limit = limit


def owner_signature_message(network: str, do_request: int) -> str:
    """The text the owner of DO request `do_request` on `network` signs to
    lodge blobs with the intake before the request names them."""
    return f"etny-intake|{network}|{int(do_request)}"

# The gateways an object is read from after an API of the caller's own: the
# network's, ETHERNITY_GATEWAY where its table entry names none, then
# PUBLIC_GATEWAY; each is reached without credentials.
ETHERNITY_GATEWAY = "https://ipfs.ethernity.cloud/ipfs"
PUBLIC_GATEWAY = "https://ipfs.io/ipfs"

# (connect, read) timeout of one read request; a request past it is abandoned
# and the next endpoint tried.
READ_TIMEOUT = (10, 60)


def _bounded_body(response, max_bytes: Optional[int]) -> Optional[bytes]:
    """The body of `response` read in chunks, None once it passes
    `max_bytes` bytes where that is given."""
    chunks, total = [], 0
    for chunk in response.iter_content(BLOCK_SIZE):
        total += len(chunk)
        if max_bytes is not None and total > max_bytes:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _b32(cid: bytes) -> str:
    return "b" + base64.b32encode(cid).decode("ascii").lower().rstrip("=")


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        if n:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _field(number: int, wire: int, payload: bytes) -> bytes:
    """A protobuf field: varint (wire 0) or length-delimited (wire 2)."""
    tag = _varint((number << 3) | wire)
    return tag + (_varint(len(payload)) + payload if wire == 2 else payload)


def _raw_cid(content: bytes) -> bytes:
    """CIDv1, codec raw (0x55), sha2-256 (0x12, 32 bytes)."""
    return bytes([0x01, 0x55, 0x12, 0x20]) + hashlib.sha256(content).digest()


def _file_node(children):
    """A dag-pb UnixFS File node over `children`, each (cid, tsize, filesize);
    returns (cid, tsize, filesize). Links come before Data in dag-pb; a link
    carries the child's CID, an empty Name and its Tsize, the size of the
    child's subtree; Data is UnixFS Type=File(2), filesize, blocksizes."""
    links = b"".join(
        _field(2, 2, _field(1, 2, cid) + _field(2, 2, b"") + _field(3, 0, _varint(tsize)))
        for cid, tsize, _ in children)
    filesize = sum(size for _, _, size in children)
    data = _field(1, 0, _varint(2)) + _field(3, 0, _varint(filesize))
    data += b"".join(_field(4, 0, _varint(size)) for _, _, size in children)
    block = links + _field(1, 2, data)
    cid = bytes([0x01, 0x70, 0x12, 0x20]) + hashlib.sha256(block).digest()
    return cid, len(block) + sum(tsize for _, tsize, _ in children), filesize


def unixfs_cid(content: bytes, block_size: int = BLOCK_SIZE) -> str:
    """The CID Kubo gives `content` for `add` with RAW_BLOCK_PARAMS: the raw
    block's CID up to one block, else the root of the balanced UnixFS tree
    over the blocks, LINKS_PER_NODE to a node, every node full but the last."""
    if len(content) <= block_size:
        return _b32(_raw_cid(content))
    nodes = [(_raw_cid(content[i:i + block_size]), len(content[i:i + block_size]), len(content[i:i + block_size]))
             for i in range(0, len(content), block_size)]
    while len(nodes) > 1:
        nodes = [_file_node(nodes[i:i + LINKS_PER_NODE]) for i in range(0, len(nodes), LINKS_PER_NODE)]
    return _b32(nodes[0][0])


def cidv1_raw(content: bytes) -> str:
    """The CID of `content` as one raw block: its CID through RAW_BLOCK_PARAMS
    up to BLOCK_SIZE bytes."""
    return _b32(_raw_cid(content))


# The kinds of a state's pointer (session-rows.json pointerKinds), each a CID
# whose multihash is sha2-256 (0x12 0x20 and a digest of 32 bytes): a CIDv0,
# the multihash in base58btc; a CIDv1 of codec raw (0x55) or dag-pb (0x70),
# 0x01, the codec and the multihash in lower-case base32 behind a b, with no
# padding. The state registry holds a pointer as its kind and its digest.
KIND_CIDV0 = 1
KIND_CIDV1_RAW = 2
KIND_CIDV1_DAG_PB = 3
_CODEC_OF_KIND = {KIND_CIDV1_RAW: 0x55, KIND_CIDV1_DAG_PB: 0x70}
_KIND_OF_CODEC = {codec: kind for kind, codec in _CODEC_OF_KIND.items()}
_BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_SHA256_MULTIHASH = b"\x12\x20"


def _base58(data: bytes) -> str:
    n = int.from_bytes(data, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _BASE58[r] + out
    return "1" * (len(data) - len(data.lstrip(b"\x00"))) + out


def _from_base58(text: str) -> bytes:
    n = 0
    for c in text:
        digit = _BASE58.find(c)
        if digit < 0:
            raise ValueError("not base58btc")
        n = n * 58 + digit
    return b"\x00" * (len(text) - len(text.lstrip("1"))) + n.to_bytes((n.bit_length() + 7) // 8, "big")


def cid_pointer(cid: str) -> Tuple[int, bytes]:
    """(kind, digest) of `cid`, the pointer the state registry holds for it.
    ValueError for a text that is no CID of a pointer kind in its canonical
    spelling: a CIDv0 of 46 characters, a CIDv1 of 59, each whose bytes,
    encoded again, are the text (no upper case, no padding, no bits set past
    the 36 bytes of a CIDv1)."""
    if isinstance(cid, str) and len(cid) == 46 and cid.startswith("Qm"):
        raw = _from_base58(cid)
        if len(raw) == 34 and raw[:2] == _SHA256_MULTIHASH and _base58(raw) == cid:
            return KIND_CIDV0, raw[2:]
    elif isinstance(cid, str) and len(cid) == 59 and cid.startswith("b"):
        try:
            raw = base64.b32decode(cid[1:].upper() + "=" * (-len(cid[1:]) % 8))
        except ValueError:
            raw = b""
        if (len(raw) == 36 and raw[0] == 0x01 and raw[1] in _KIND_OF_CODEC and raw[2:4] == _SHA256_MULTIHASH
                and _b32(raw) == cid):
            return _KIND_OF_CODEC[raw[1]], raw[4:]
    raise ValueError(f"{cid!r} is no CID of a pointer kind in its canonical spelling")


def pointer_cid(kind: int, digest: bytes) -> str:
    """The CID text of the pointer (`kind`, `digest`) in its canonical
    spelling. ValueError for a kind that is none of the three and for a
    digest that is not 32 bytes."""
    digest = bytes(digest)
    if len(digest) != 32:
        raise ValueError(f"a pointer's digest is 32 bytes, not {len(digest)}")
    if kind == KIND_CIDV0:
        return _base58(_SHA256_MULTIHASH + digest)
    if kind in _CODEC_OF_KIND:
        return _b32(bytes([0x01, _CODEC_OF_KIND[kind]]) + _SHA256_MULTIHASH + digest)
    raise ValueError(f"{kind!r} is no pointer kind")


class IPFSClient:
    """Uploads go to the Kubo RPC API at `api_url`, with `token` as the
    Authorization header of every request, or, when `intake_url` is set, are
    computed locally and delivered to the public intake once the DO request
    exists (`flush_pending`). Reads always use `api_url`.

    Each blob queued for the intake belongs to the operation that queued it,
    the `operation` key given to upload_to_ipfs (the runner gives a task's
    creation one and each session handle one; None when none is given):
    flush_pending, deliver_signed and drop_pending act on the blobs of one
    operation, so no operation posts or drops another's."""

    def __init__(
        self, api_url: str, token: str = "", intake_url: str = "", network: str = "",
        intake_max_bytes: int = INTAKE_MAX_BYTES, held_cache: Optional[HeldCache] = None,
    ) -> None:
        self.api_url = api_url
        self.headers = {}
        if token:
            self.headers = {"authorization": token}
        self.intake_url = intake_url.rstrip("/")
        self.network = network
        self.intake_max_bytes = intake_max_bytes
        # operation -> {cid -> bytes awaiting delivery to the intake}; an
        # operation whose blobs have all left is not listed.
        self.pending = {}
        # Held while the queue is read or changed.
        self._pending_lock = threading.Lock()
        # The blobs the intake does not take (above intake_max_bytes), held on
        # disk for the upload through an API of the application's own.
        self.held_cache = held_cache or HeldCache()
        # The steady clock and the waits of an add's tries.
        self.clock = Clock()

    def _data_bytes(self, data):
        return data if isinstance(data, bytes) else str(data).encode("utf-8")

    def upload_to_ipfs(self, data: str, held_key: Optional[str] = None, operation: Hashable = None,
                       held_challenge: Optional[dict] = None) -> str:
        """Add one blob and return its CID. Through the client's API (_add)
        the CID the API answers is held to unixfs_cid of the bytes before
        anything names it: another CID is StorageRefused, since no bytes give
        a node that CID by the pointer rule.

        Through the intake the CID is computed here (unixfs_cid) and the bytes
        are queued under `operation`, for flush_pending or deliver_signed of
        that operation to deliver once the request names the CID; a blob
        above intake_max_bytes is held in the held cache under `held_key` (the
        artefact key, or its CID) with `held_challenge` and raised as
        StorageLimitError."""
        content = self._data_bytes(data)
        if self.intake_url:
            cid = unixfs_cid(content)
            if len(content) > self.intake_max_bytes:
                self.held_cache.put(held_key or cid, cid, content, hashlib.sha256(content).hexdigest(),
                                    held_challenge)
                raise StorageLimitError(cid, len(content), self.intake_max_bytes, self.held_cache.location())
            with self._pending_lock:
                self.pending.setdefault(operation, {})[cid] = content
            return cid
        answered, own = self._add(content), unixfs_cid(content)
        if answered != own:
            raise StorageRefused(f"the API named the bytes {answered}, and the pointer rule gives them {own}")
        return own

    def _queued(self, operation: Hashable, cids=None) -> list:
        """(cid, bytes) of the blobs `operation` has queued, those among
        `cids` when given, in the order they were queued."""
        with self._pending_lock:
            queue = self.pending.get(operation, {})
            return [(cid, content) for cid, content in queue.items() if cids is None or cid in cids]

    def _delivered(self, operation: Hashable, cid: str) -> None:
        """Takes the blob `cid` of `operation` out of the queue."""
        with self._pending_lock:
            queue = self.pending.get(operation)
            if queue is not None:
                queue.pop(cid, None)
                if not queue:
                    del self.pending[operation]

    def _add(self, content) -> str:
        """The API's add of `content` (bytes, or an open file read as it
        goes) and its CID. The body goes out in chunks of BLOCK_SIZE, each
        chunk's send bounded by NO_PROGRESS_SECONDS, as are the connection
        and each read of the answer (urllib3 holds the connect timeout on the
        socket while the body is sent, the read timeout while the answer is
        read): an upload whose bytes run is not ended, and one in which the
        storage takes no chunk for NO_PROGRESS_SECONDS ends. A try that ends
        without an answer and the answers of RETRIED_STATUSES and of 5xx are
        tried again, UPLOAD_RETRY_SECONDS apart, until the waits between the
        tries and the tries without an answer add up to NO_PROGRESS_SECONDS;
        every other answer but 200 is the refusal. StorageRefused for each
        end."""
        add_url = f"{self.api_url}/add"
        quiet = 0.0
        last = "no answer"
        while True:
            boundary = secrets.token_hex(16)
            if hasattr(content, "seek"):
                content.seek(0)
            started = self.clock.monotonic()
            try:
                response = requests.post(
                    add_url, params=RAW_BLOCK_PARAMS, data=_multipart(content, boundary),
                    headers={**self.headers, "Content-Type": f"multipart/form-data; boundary={boundary}"},
                    timeout=(NO_PROGRESS_SECONDS, NO_PROGRESS_SECONDS))
            except requests.Timeout as e:
                raise StorageRefused(f"{add_url} took no byte of the add for {NO_PROGRESS_SECONDS} s ({e})") from e
            except requests.RequestException as e:
                last = str(e)
                quiet += self.clock.monotonic() - started
            else:
                if response.status_code == 200:
                    try:
                        return response.json()["Hash"]
                    except Exception as e:
                        raise StorageRefused(f"{add_url} answered the add with no CID ({response.text[:200]})") from e
                if response.status_code in (401, 403):
                    raise StorageRefused(
                        f"{add_url} refused the add ({response.status_code}): this API's add "
                        "takes a writer token, passed as the second argument of "
                        "set_storage_ipfs(url, token) and sent as the Authorization header")
                if response.status_code not in RETRIED_STATUSES and response.status_code < 500:
                    raise StorageRefused(
                        f"{add_url} refused the add ({response.status_code} {response.text[:200]})")
                last = f"{response.status_code} {response.text[:200]}"
            if quiet >= NO_PROGRESS_SECONDS:
                raise StorageRefused(f"{add_url} took no add for {NO_PROGRESS_SECONDS} s (the last answer: {last})")
            self.clock.sleep(UPLOAD_RETRY_SECONDS)
            quiet += UPLOAD_RETRY_SECONDS

    def flush_pending(self, do_request: int, attempts: int = 3, delay: float = 5.0,
                      operation: Hashable = None) -> None:
        """Deliver the blobs `operation` queued to the intake for
        `do_request`; the blobs of every other operation stay as they are. A
        blob the intake confirms (200) leaves the queue; one it refuses (4xx)
        raises at once, since retrying the same bytes cannot change the
        answer, except the 403 INTAKE_NOT_NAMED, which the intake answers
        while its own RPC replica has not yet seen the row that names the cid
        (the row is on chain, its receipt came back before the delivery) and
        which is retried up to INTAKE_NOT_NAMED_ATTEMPTS times; the 404 for a
        network the intake does not serve names the storage such a network
        needs; a connection failure or 5xx is retried `attempts` times. No-op
        without an intake."""
        if not self.intake_url:
            return
        for cid, content in self._queued(operation):
            url = f"{self.intake_url}/payload/{self.network}/{do_request}/{cid}"
            last = None
            allowed = attempts
            attempt = 0
            while attempt < allowed:
                try:
                    response = requests.post(url, data=content, timeout=120,
                                             headers={"Content-Type": "application/octet-stream"})
                except requests.RequestException as e:
                    last = f"{e}"
                else:
                    if response.status_code == 200:
                        self._delivered(operation, cid)
                        break
                    if response.status_code == 404 and "unknown network" in response.text:
                        raise RuntimeError(
                            f"{self.intake_url} does not serve network {self.network} (the "
                            "intake serves the networks the bootnode's agent runs), so "
                            f"{cid} for request {do_request} stays undelivered: on this "
                            "network deliver through set_storage_ipfs(url, token), a Kubo "
                            "RPC API of your own or the public API with a writer token.")
                    not_named_yet = response.status_code == 403 and INTAKE_NOT_NAMED in response.text
                    if not_named_yet:
                        allowed = max(allowed, INTAKE_NOT_NAMED_ATTEMPTS)
                    if 400 <= response.status_code < 500 and response.status_code != 409 and not not_named_yet:
                        raise RuntimeError(
                            f"intake refused {cid} for request {do_request}: "
                            f"{response.status_code} {response.text[:200]}")
                    last = f"{response.status_code} {response.text[:200]}"
                attempt += 1
                if attempt < allowed:
                    time.sleep(delay)
            else:
                raise RuntimeError(
                    f"intake did not accept {cid} for request {do_request} after "
                    f"{allowed} attempts: {last}")

    def drop_pending(self, operation: Hashable = None, cids=None) -> None:
        """Take the blobs `operation` queued, those among `cids` when given,
        out of the intake queue, undelivered: those of a request that was not
        sent, or of a row that was not committed, which no request names. A
        CID the operation has not queued, and None, are passed over."""
        with self._pending_lock:
            queue = self.pending.get(operation)
            if queue is None:
                return
            for cid in list(queue if cids is None else cids):
                queue.pop(cid, None)
            if not queue:
                del self.pending[operation]

    def upload_held(self):
        """Upload the held blobs through this client's API, each read from its
        file as it goes; each one the API takes is marked uploaded and stays
        held until release_held, so the run that references it finds it.
        Returns (uploaded, failed): the CIDs uploaded and, per CID not
        uploaded, the reason. Nothing while this client delivers through an
        intake, which does not take them."""
        uploaded, failed = [], {}
        if self.intake_url:
            return uploaded, failed
        for entry in self.held_cache.entries():
            cid = entry["cid"]
            if entry["uploaded"]:
                continue
            try:
                with open(self.held_cache.path(cid), "rb") as fh:
                    added = self._add(fh)
            except Exception as e:
                failed[cid] = str(e)
                continue
            if added != cid:
                failed[cid] = f"the API named the bytes {added}"
                continue
            self.held_cache.mark_uploaded(cid)
            uploaded.append(cid)
        return uploaded, failed

    def held_entry(self, key: str):
        """The held cache's entry under the artefact `key`, or None."""
        return self.held_cache.get(key)

    def release_held(self, cids) -> None:
        """Forget the held blobs among `cids`: a transaction names them now."""
        for cid in cids:
            if cid and self.held_cache.by_cid(cid) is not None:
                self.held_cache.release(cid)

    def deliver_signed(self, do_request: int, signature: str, cids=None, attempts: int = 3,
                       delay: float = 5.0, operation: Hashable = None):
        """Deliver the blobs `operation` queued (those among `cids`, or every
        one) to the intake for `do_request` before the request names them,
        under the request owner's `signature` (OWNER_SIGNATURE_HEADER), each
        tried `attempts` times `delay` seconds apart through connection
        failures and 5xx. Returns (delivered, refused): the CIDs the intake
        took leave the queue; one it did not take stays queued for
        flush_pending of the operation after the row, with the answer in
        `refused` (cid -> text). Never raises for an intake answer. Nothing
        without an intake."""
        delivered, refused = [], {}
        if not self.intake_url:
            return delivered, refused
        for cid, content in self._queued(operation, cids):
            url = f"{self.intake_url}/payload/{self.network}/{do_request}/{cid}"
            for attempt in range(1, attempts + 1):
                try:
                    response = requests.post(url, data=content, timeout=120,
                                             headers={"Content-Type": "application/octet-stream",
                                                      OWNER_SIGNATURE_HEADER: signature})
                except requests.RequestException as e:
                    refused[cid] = str(e)
                else:
                    if response.status_code == 200:
                        self._delivered(operation, cid)
                        delivered.append(cid)
                        refused.pop(cid, None)
                        break
                    refused[cid] = f"{response.status_code} {response.text[:200]}"
                    if response.status_code < 500:
                        break
                if attempt < attempts:
                    time.sleep(delay)
        return delivered, refused

    def get_file_content(self, cid: str, gateway: str = ETHERNITY_GATEWAY,
                         max_bytes: Optional[int] = None) -> Optional[bytes]:
        """One round of reads of the object `cid`, in this order: the
        client's API where it is the caller's own (no intake), POST
        <api>/cat?arg=<cid> with its token; the gateway `gateway`;
        PUBLIC_GATEWAY; each request streamed and bounded by READ_TIMEOUT.
        The first answer of 200 whose body, of at most `max_bytes` bytes
        where that is given, gives `cid` by the pointer rule (unixfs_cid) is
        the object's bytes; an answer of another status, other bytes, a
        longer body and a request that fails are the endpoint's not serving
        the object yet, and the next one is asked. None where none served it
        in the round: the caller decides whether to ask again."""
        for read in self._reads(cid, gateway):
            try:
                response = read()
                try:
                    body = _bounded_body(response, max_bytes) if response.status_code == 200 else None
                finally:
                    response.close()
            except requests.RequestException:
                continue
            if body is not None and unixfs_cid(body) == cid:
                return body
        return None

    def _reads(self, cid: str, gateway: str) -> list:
        """The requests of the object `cid`, in get_file_content's order."""
        reads = []
        if not self.intake_url:
            reads.append(lambda: requests.post(f"{self.api_url}/cat", params={"arg": cid}, timeout=READ_TIMEOUT,
                                               headers=self.headers, stream=True))
        for base in (gateway, PUBLIC_GATEWAY):
            reads.append(lambda base=base: requests.get(f"{base.rstrip('/')}/{cid}", timeout=READ_TIMEOUT,
                                                        stream=True))
        return reads

    def serves(self, cid: str, gateway: str = ETHERNITY_GATEWAY) -> bool:
        """Whether an endpoint of get_file_content's order serves the object
        `cid`: an answer of 200 whose first bytes come within READ_TIMEOUT;
        nothing more of it is read."""
        for read in self._reads(cid, gateway):
            try:
                response = read()
                try:
                    if response.status_code == 200 and next(iter(response.iter_content(BLOCK_SIZE)), b""):
                        return True
                finally:
                    response.close()
            except requests.RequestException:
                continue
        return False
