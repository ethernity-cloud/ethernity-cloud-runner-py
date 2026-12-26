"""Stand-ins for an order's result: what a trustedzone and its node store for
it, and the endpoints that serve its result.txt.

- stored_of(keys, ...): the stored result a node adds for an order of a
  request whose keys are `keys`: a result string of twenty-two fields (the
  task code, field 2, the enclave challenge, ..., the run's block, the tag
  under the order's proof key over the pointer of its object), signed by the
  task wallet the client challenge and the enclave challenge derive as the
  call _addResultToOrder, v3:, the transaction and the CID of result.txt, the
  text sealed to the request's result key. Field 2 is what a trustedzone
  signs (result-fields.json v6t.field2): the result's digest of the text
  under the result digest key of the keys' client challenge with the order's
  head and the task wallet (field2_of), and the SHA-256 of the text only
  where the caller says the trustedzone itself ended the order over an entry
  of result_report.FIXED_TEXTS under the code.
- output_head(...): an order's output head, its start head folded over its
  rows, which a plain task's result states as its field 9.
- Endpoints: requests.post and requests.get of ipfs.py, each endpoint (the
  caller's API, a gateway) answering from a dict of its own; `asked` keeps
  the URLs in the order they were asked."""
import hashlib

from eth_abi import encode
from eth_account import Account
from eth_utils import keccak
from web3 import Web3

from ethernity_cloud_runner_py import proof_tags, task_digest
from ethernity_cloud_runner_py.ipfs import unixfs_cid
from ethernity_cloud_runner_py.stored_result import ADD_RESULT_SELECTOR, pointer_of
from ethernity_cloud_runner_py.suite2_kem import KEM

from suite2_reference import seal_result

ENCLAVE_CHALLENGE = "k7p2x9qv4m1zr8t3hw6n"


def task_key(client_challenge, enclave_challenge=ENCLAVE_CHALLENGE):
    """The task wallet's key a trustedzone derives from the two challenges."""
    inner = hashlib.sha256((client_challenge + enclave_challenge).encode()).hexdigest()
    return "0x" + hashlib.sha256(inner.encode()).hexdigest()


def output_head(chain_id, pox, order_id, task_wallet, attestation, rows):
    """The output head of an order's session (session-rows.json heads): the start head of the start of
    `task_wallet` with `attestation`, folded over the bytes of each row of `rows`."""
    head = keccak(encode(["string", "uint256", "address", "uint256", "address", "bytes32"],
                         ["PoxSessions.start", chain_id, Web3.to_checksum_address(pox), order_id,
                          Web3.to_checksum_address(task_wallet), keccak(attestation)]))
    for row in rows:
        head = keccak(head + keccak(row))
    return head


def result_string(keys, order_id, chain_id, pox, code, field2, cid, run_block="30001190", status="0f",
                  key=None, outputs="0", head="1" * 64, landed_at="0"):
    """The v6t result string of `code` whose field 2 is `field2`, tagged for the order over `cid`'s pointer
    (None: no object) by the task wallet of `key` (the derived one where None); fields 10, 9 and 15 `outputs`,
    `head` and `landed_at`."""
    key = key or task_key(keys.client_challenge)
    body = ":".join(["v6t", str(code), field2, ENCLAVE_CHALLENGE, "0" * 64, "00", "", "0" * 64, "0", head,
                     outputs, status, "etny-esr-commits=0", "etny-cu-delivered-gflops=", "etny-esr-gas=0", landed_at,
                     "1795464060", "0", "0", "0", run_block])
    order = proof_tags.OrderOf(chain_id, pox, order_id, Account.from_key(key).address)
    tag = proof_tags.tag(proof_tags.proof_key(keys.client_challenge),
                         proof_tags.result_tag_message(order, body.encode(), pointer_of(cid)))
    return f"{body}:{tag.hex()}"


def signed_stored(result, key, chain_id, pox, order_id, cid):
    """v3:, the hex of the legacy transaction `key` signs for _addResultToOrder(order_id, result) to `pox`,
    and the CID after a colon where `cid` is given."""
    data = ADD_RESULT_SELECTOR + encode(["uint256", "string"], [order_id, result])
    signed = Account.sign_transaction({"nonce": 0, "gasPrice": 1_000_000, "gas": 1_000_000,
                                       "to": Web3.to_checksum_address(pox), "value": 0, "data": data,
                                       "chainId": chain_id}, key)
    text = b"v3:0x" + bytes(signed.raw_transaction).hex().encode("ascii")
    return text if cid is None else text + b":" + cid.encode("ascii")


def field2_of(keys, order_id, chain_id, pox, text, key=None):
    """The keyed field 2 of `text` for the order: the result's digest under the result digest key of the keys'
    client challenge with the order's head and the task wallet of `key` (the derived one where None)."""
    wallet = Account.from_key(key or task_key(keys.client_challenge)).address
    return task_digest.result_digest(task_digest.result_digest_key(keys.client_challenge),
                                     proof_tags.OrderOf(chain_id, pox, order_id, wallet), text.encode("utf-8")).hex()


def stored_of(keys, order_id, chain_id, pox, code=0, text="Hello, World!", stored_object=True, key=None,
              run_block="30001190", fixed_text=False, **fields):
    """(stored result, result.txt, its CID) of an order whose enclave ended under `code` over `text`; with
    `stored_object` False no result.txt is stored (None, None); with `fixed_text` the trustedzone itself ended
    the order over `text`, an entry of the fixed texts under `code`, and field 2 is the text's SHA-256, else the
    keyed one (field2_of); `fields` the result_string's status and output rows' fields."""
    plain = text.encode("utf-8")
    result_txt = cid = None
    if stored_object:
        result_txt = seal_result(plain, KEM.result_key_pair(keys.result_key_seed)[1], order_id, chain_id,
                                 pox).encode("ascii")
        cid = unixfs_cid(result_txt)
    key = key or task_key(keys.client_challenge)
    field2 = hashlib.sha256(plain).hexdigest() if fixed_text else field2_of(keys, order_id, chain_id, pox, text, key)
    result = result_string(keys, order_id, chain_id, pox, code, field2, cid, run_block=run_block, key=key, **fields)
    return signed_stored(result, key, chain_id, pox, order_id, cid), result_txt, cid


class Response:
    """An answer of `status` whose body is `body`, read in chunks."""

    def __init__(self, status, body=b""):
        self.status_code = status
        self.body = body
        self.closed = False

    def iter_content(self, size):
        for at in range(0, len(self.body), size):
            yield self.body[at:at + size]

    def close(self):
        self.closed = True


class Endpoints:
    """The caller's API (post) and the gateways (get): `served` maps an endpoint's base (the API's
    /api/v0 URL or a gateway's /ipfs URL) to {cid: (status, body)}; a CID an endpoint does not hold is a
    404. `asked` keeps each URL asked, the API's as <api>/cat?arg=<cid>."""

    def __init__(self):
        self.served = {}
        self.asked = []

    def _answer(self, base, cid):
        status, body = self.served.get(base, {}).get(cid, (404, b"not found"))
        return Response(status, body)

    def post(self, url, params=None, timeout=None, headers=None, stream=False, **kwargs):
        base = url.rsplit("/cat", 1)[0]
        self.asked.append(f"{url}?arg={params['arg']}")
        return self._answer(base, params["arg"])

    def get(self, url, timeout=None, stream=False, **kwargs):
        self.asked.append(url)
        base, cid = url.rsplit("/", 1)
        return self._answer(base, cid)


def install(monkeypatch, module):
    """Endpoints in the place of `module`'s requests.post and requests.get."""
    endpoints = Endpoints()
    monkeypatch.setattr(module.requests, "post", endpoints.post)
    monkeypatch.setattr(module.requests, "get", endpoints.get)
    return endpoints
