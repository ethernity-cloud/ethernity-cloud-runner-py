"""Stand-ins for the making of a task's request with no chain: a Kubo RPC
API of the caller's own behind requests.post, and a BLOXBERG TESTNET runner
that seals to test_set_network's trustedzone key set, adds its files to that
API and hands the request's strings to a stand-in of the add."""
import re
from types import SimpleNamespace

from eth_account import Account

from ethernity_cloud_runner_py.ipfs import unixfs_cid
from ethernity_cloud_runner_py.key_sets import KeySet
from ethernity_cloud_runner_py.runner import EthernityCloudRunner
from result_standin import Response
from suite2_reference import hybrid_key_pair

API = "http://kubo.invalid:5001/api/v0"
KEY = "0x" + "11" * 32
TRUSTEDZONE_PUBLIC_KEY = hybrid_key_pair(b"\x02" * 32)[1]


class Kubo:
    """The caller's Kubo API: each add answered with the CID of the bytes it took, or as `answers` say,
    in turn (an int is the HTTP status, a str the CID answered). `added` keeps the files it took, in
    order. Its cat answers the objects `served` holds by their CID, which serve() adds to, and 404 for any
    other; get, a gateway's read, answers 404."""

    def __init__(self):
        self.added = []
        self.answers = []
        self.served = {}

    def serve(self, cid, content):
        self.served[cid] = bytes(content)

    def get(self, url, timeout=None, stream=False, **kwargs):
        return Response(404, b"not found")

    def post(self, url, params=None, data=None, headers=None, timeout=None, **kwargs):
        if url.endswith("/cat"):
            held = self.served.get(params["arg"])
            return Response(200, held) if held is not None else Response(404, b"not found")
        body = b"".join(data)
        boundary = re.search(r"boundary=(\w+)", headers["Content-Type"]).group(1).encode()
        content = body.split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n--" + boundary + b"--", 1)[0]
        answer = self.answers.pop(0) if self.answers else None
        if isinstance(answer, int):
            return SimpleNamespace(status_code=answer, text="busy", json=lambda: {})
        self.added.append(content)
        cid = answer or unixfs_cid(content)
        return SimpleNamespace(status_code=200, text="", json=lambda: {"Hash": cid})

    def files(self):
        """The files the API took, by their CID."""
        return {unixfs_cid(content): content for content in self.added}


def task_runner(add):
    """A BLOXBERG TESTNET runner of KEY whose storage is the API at API and whose request's add is
    `add`, called with the request's strings [metadata1, metadata2, metadata3, metadata4]; the
    trustedzone's key set the gate took is TRUSTEDZONE_PUBLIC_KEY's."""
    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    runner.set_storage_ipfs(API)
    runner.private_key, runner.signer = KEY, Account.from_key(KEY)
    runner.trustedzone_key_set = KeySet(1, TRUSTEDZONE_PUBLIC_KEY)
    runner.running = True
    runner.contract = SimpleNamespace(get_protocol_address=lambda: runner.network_config.PROTOCOL_ADDRESS)
    runner._add_request = add
    return runner
