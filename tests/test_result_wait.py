"""The wait for an order's result and its text, over a stand-in chain with the
release's contracts (runner_world.py) whose node starts the order and posts
its result (chain_standin.node_result), and endpoints of the test's own for
result.txt (result_standin.Endpoints). The wait reads the order's status, its
start and its result's block at one block; the stored result is the one
OrderResult log of that block, held to orderResultDigest; result.txt is asked
of the caller's API, the network's gateway and the public one in turn, its
bytes held to the CID the stored result names, until two hours of chain time
after the result."""
import hashlib
import logging

import pytest
from eth_abi import encode
from web3 import Web3

import ethernity_cloud_runner_py.ipfs as ipfs_module
import test_request_flow as flow
from chain_standin import node_result
from ethernity_cloud_runner_py import task_digest
from ethernity_cloud_runner_py.ipfs import ETHERNITY_GATEWAY, PUBLIC_GATEWAY, IPFSClient, unixfs_cid
from ethernity_cloud_runner_py.result_keys import new_request_keys
from ethernity_cloud_runner_py.result_report import NO_RESULT_KEY_TEXT
from ethernity_cloud_runner_py.runner import NO_RESULT_KEY, NO_RESULT_TEXT, NOT_SERVED, RESULT_READ_SECONDS, STARTED
from ethernity_cloud_runner_py.stored_result import read_stored
from result_standin import field2_of, install, result_string, signed_stored, stored_of, task_key
from runner_world import POX, WALLET, world

API = "http://kubo.invalid:5001/api/v0"
NODE = Web3.to_checksum_address("0x" + "22" * 20)
CHAIN = 8995


@pytest.fixture(autouse=True)
def folders(monkeypatch, tmp_path):
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))


def _order(monkeypatch):
    """(world, endpoints, keys): order 0 of request 0 of the wallet, PROCESSING, on a runner that holds the
    request's keys and the caller's API."""
    w = world(monkeypatch)
    endpoints = install(monkeypatch, ipfs_module)
    w.runner.set_storage_ipfs(API)
    keys = new_request_keys()
    w.runner.request_keys = keys
    now = w.chain.blocks[-1]["timestamp"]
    w.pox.requests.append({"owner": WALLET, "hours": 1, "status": 1, "created_at": now, "created_block": 1,
                           "escrow": 10 ** 18, "strings": ("", "", "", ""), "order": 0})
    w.pox.orders.append({"owner": WALLET, "node": NODE, "request": 0, "status": 1, "placed_at": now,
                         "approved_at": now, "outcome": 0})
    w.chain.mine()
    w.runner.order_id, w.runner.running = 0, True
    return w, endpoints, keys


def _at(w, seconds, action):
    """`action()` once the test's clock is `seconds` past its time now."""
    when = w.clock.now + seconds
    done = []

    def wait(now):
        if now >= when and not done:
            done.append(True)
            action()

    w.clock.waits.append(wait)


def _posts(w, keys, stored=None, after=30, **kwargs):
    """The node starts order 0 after 10 s and posts its result `after` s on: the stored result of `keys`
    stored_of makes of `kwargs`, or `stored`. Returns (stored, result.txt, CID)."""
    made = stored_of(keys, 0, CHAIN, POX, **kwargs) if stored is None else (stored, None, None)
    wallet = Web3.to_checksum_address("0x" + "56" * 20)
    _at(w, 10, lambda: w.chain.actions.append((POX, NODE, "start", (0, wallet))))
    _at(w, after, lambda: node_result(w.chain, POX, NODE, 0, made[0]))
    return made


def test_the_result_is_read_from_its_log_and_its_text_from_the_callers_api(monkeypatch, caplog):
    w, endpoints, keys = _order(monkeypatch)
    caplog.set_level(logging.INFO, logger="ethernity_cloud_runner_py.runner")
    stored, result_txt, cid = _posts(w, keys)
    assert read_stored(stored, 0).result.split(":")[2] == field2_of(keys, 0, CHAIN, POX, "Hello, World!")
    endpoints.served[API] = {cid: (200, result_txt)}
    result = w.runner.get_result_from_order(0)
    order = w.pox.orders[0]
    assert (result["success"], result["value"], result["result_task_code_int"], result["result_hash"]) == (
        True, "Hello, World!", 0, cid)
    assert result["result_reading"] is None and result["result_note"] is None
    assert result["result_timestamp"] == order["result_at"] and result["result_task_code"] == "SUCCESS"
    assert endpoints.asked == [f"{API}/cat?arg={cid}"]
    assert sum(STARTED in message for message in caplog.messages) == 1


@pytest.mark.parametrize("answer", ["none", "doubled", "another digest"])
def test_a_log_that_is_absent_doubled_or_of_another_digest_is_no_answer_and_is_read_again(monkeypatch, answer):
    w, endpoints, keys = _order(monkeypatch)
    stored, result_txt, cid = _posts(w, keys)
    endpoints.served[API] = {cid: (200, result_txt)}
    altered = []

    def logs_of(found):
        if not found or len(altered) >= 3:
            return found
        altered.append(True)
        if answer == "none":
            return []
        if answer == "doubled":
            return found + found
        return [dict(found[0], data="0x" + encode(["bytes"], [stored + b"x"]).hex())]

    for replica in w.chain.replicas:
        replica.logs_of = logs_of
    result = w.runner.get_result_from_order(0)
    assert len(altered) == 3
    assert result["value"] == "Hello, World!" and result["result_reading"] is None


def test_an_endpoint_that_answers_a_page_of_its_own_is_passed_over_for_the_next(monkeypatch):
    w, endpoints, keys = _order(monkeypatch)
    stored, result_txt, cid = _posts(w, keys)
    endpoints.served[API] = {cid: (200, b"<html>the API's own page</html>")}
    endpoints.served[ETHERNITY_GATEWAY] = {cid: (404, b"")}
    endpoints.served[PUBLIC_GATEWAY] = {cid: (200, result_txt)}
    result = w.runner.get_result_from_order(0)
    assert result["value"] == "Hello, World!"
    assert endpoints.asked == [f"{API}/cat?arg={cid}", f"{ETHERNITY_GATEWAY}/{cid}", f"{PUBLIC_GATEWAY}/{cid}"]


def test_the_networks_gateway_is_the_one_its_entry_names(monkeypatch):
    w, endpoints, keys = _order(monkeypatch)
    stored, result_txt, cid = _posts(w, keys)
    gateway = "https://gateway.invalid/ipfs"
    monkeypatch.setattr(w.runner.network_config, "IPFS_GATEWAY", gateway, raising=False)
    endpoints.served[gateway] = {cid: (200, result_txt)}
    assert w.runner.get_result_from_order(0)["value"] == "Hello, World!"
    assert endpoints.asked == [f"{API}/cat?arg={cid}", f"{gateway}/{cid}"]


def test_a_text_no_endpoint_serves_is_asked_for_two_hours_of_chain_time_and_the_code_given(monkeypatch):
    w, endpoints, keys = _order(monkeypatch)
    stored, result_txt, cid = _posts(w, keys)
    result = w.runner.get_result_from_order(0)
    head = w.chain.blocks[w.chain.head]["timestamp"]
    assert head - w.pox.orders[0]["result_at"] >= RESULT_READ_SECONDS
    assert (result["success"], result["result_task_code_int"], result["value"]) == (True, 0, None)
    assert result["result_note"] == NOT_SERVED.format(s=RESULT_READ_SECONDS, order=0)
    assert len(endpoints.asked) >= 3 * (RESULT_READ_SECONDS // 5)


def test_a_text_that_does_not_open_is_told_with_its_test_and_the_code_stands(monkeypatch):
    """result.txt sealed to another request's result key, its CID the one the order's tag covers."""
    w, endpoints, keys = _order(monkeypatch)
    _, result_txt, cid = stored_of(new_request_keys(), 0, CHAIN, POX)
    result = result_string(keys, 0, CHAIN, POX, 0, field2_of(keys, 0, CHAIN, POX, "Hello, World!"), cid)
    _posts(w, keys, stored=signed_stored(result, task_key(keys.client_challenge), CHAIN, POX, 0, cid))
    endpoints.served[API] = {cid: (200, result_txt)}
    read = w.runner.get_result_from_order(0)
    assert read["result_reading"] is None and read["result_task_code_int"] == 0
    assert read["value"] is None and read["result_note"] == "its result.txt does not open (aead)"


def test_a_text_of_code_0_whose_field_2_is_its_sha256_does_not_open_and_success_stands_by_the_code(monkeypatch):
    """The field 2 a trustedzone of the older rule signs: the SHA-256 of the text, under code 0."""
    w, endpoints, keys = _order(monkeypatch)
    _, result_txt, cid = stored_of(keys, 0, CHAIN, POX)
    result = result_string(keys, 0, CHAIN, POX, 0, hashlib.sha256(b"Hello, World!").hexdigest(), cid)
    _posts(w, keys, stored=signed_stored(result, task_key(keys.client_challenge), CHAIN, POX, 0, cid))
    endpoints.served[API] = {cid: (200, result_txt)}
    read = w.runner.get_result_from_order(0)
    assert read["result_reading"] is None and read["result_task_code_int"] == 0
    assert (read["value"], read["result_note"], read["success"]) == (
        None, "its result.txt does not open (checksum)", True)


def test_a_result_that_names_no_object_is_told_by_its_code(monkeypatch):
    w, endpoints, keys = _order(monkeypatch)
    _posts(w, keys, code=32, text=NO_RESULT_KEY_TEXT, stored_object=False, fixed_text=True)
    read = w.runner.get_result_from_order(0)
    assert (read["result_task_code_int"], read["value"], read["result_note"]) == (32, None, NO_RESULT_KEY)
    assert endpoints.asked == []
    w, endpoints, keys = _order(monkeypatch)
    _posts(w, keys, code=1, text="ENCLAVE ERROR: lost", stored_object=False)
    read = w.runner.get_result_from_order(0)
    assert (read["result_task_code_int"], read["result_note"]) == (1, NO_RESULT_TEXT)


def test_a_result_another_wallet_signed_is_refused_and_its_text_not_read(monkeypatch):
    w, endpoints, keys = _order(monkeypatch)
    stored, result_txt, cid = _posts(w, keys, key="0x" + "77" * 32)
    endpoints.served[API] = {cid: (200, result_txt)}
    read = w.runner.get_result_from_order(0)
    assert (read["result_reading"], read["success"], read["value"]) == ("signer", False, None)
    assert endpoints.asked == []


def test_an_envelope_of_code_0_is_read_bound_to_its_order(monkeypatch):
    for order_id, bound in ((0, True), (9, False)):
        w, endpoints, keys = _order(monkeypatch)
        text = ('{"ecld":1,"type":"json","data":{"n":4},"esr":null,"order_id":' + str(order_id)
                + ',"challenge":"k7p2x9qv4m1zr8t3hw6n"}')
        stored, result_txt, cid = _posts(w, keys, text=text)
        endpoints.served[API] = {cid: (200, result_txt)}
        read = w.runner.get_result_from_order(0)
        assert read["result_data"] == ({"n": 4} if bound else text), order_id


def test_an_order_canceled_without_a_result_is_told_by_its_outcome(monkeypatch):
    w, endpoints, keys = _order(monkeypatch)

    def expired():
        w.pox.orders[0]["status"], w.pox.orders[0]["outcome"] = 3, 3

    _at(w, 30, expired)
    read = w.runner.get_result_from_order(0)
    assert (read["ended"], read["outcome"], read["result_task_code_int"]) == ("it expired", 3, None)


def test_without_the_keys_of_the_request_nothing_is_read(monkeypatch):
    w, endpoints, keys = _order(monkeypatch)
    served = len(w.chain.served)
    assert w.runner.get_result_from_order(0, request={"challenge_cid": unixfs_cid(b"another challenge")}) is None
    w.runner.request_keys = None
    assert w.runner.get_result_from_order(0) is None
    assert len(w.chain.served) == served


def test_the_keys_of_another_processs_request_are_the_key_stores(monkeypatch):
    w, endpoints, keys = _order(monkeypatch)
    stored, result_txt, cid = _posts(w, keys)
    endpoints.served[API] = {cid: (200, result_txt)}
    challenge = unixfs_cid(b"the request's challenge")
    w.runner.key_ring.keep(challenge, keys)
    w.runner.request_keys = None
    request = {"challenge_cid": challenge, "input_transaction_hash": "0x" + "a1" * 32}
    read = w.runner.get_result_from_order(0, request=request)
    assert read["value"] == "Hello, World!" and read["input_transaction_hash"] == "0x" + "a1" * 32


def _a_run(monkeypatch):
    """(world, the run's state, [(the CID of result.txt, the stored result)]): the whole run, the request, the
    node's order and its approval, then the result its node posts once the order is PROCESSING."""
    w = flow._world(monkeypatch)
    del w.runner.process_task
    endpoints = install(monkeypatch, ipfs_module)
    monkeypatch.setattr(ipfs_module.requests, "post", lambda url, **kwargs: (
        endpoints.post(url, **kwargs) if url.endswith("/cat") else w.kubo.post(url, **kwargs)))
    posted = []

    def post(now):
        if w.pox.orders and w.pox.orders[0]["status"] == 1 and not posted and w.runner.request_keys:
            stored, result_txt, cid = stored_of(w.runner.request_keys, 0, CHAIN, POX, text="hello")
            endpoints.served["http://kubo.invalid:5001/api/v0"] = {cid: (200, result_txt)}
            posted.append((cid, stored))
            node_result(w.chain, POX, NODE, 0, stored, task_wallet=WALLET)

    w.clock.waits.append(post)
    return w, flow._run(w), posted


def test_a_run_reads_its_orders_result(monkeypatch):
    """The whole run: the request, the node's order and its approval, then the result its node posts once
    the order is PROCESSING."""
    w, state, posted = _a_run(monkeypatch)
    assert state["status"] == "SUCCESS" and w.runner.get_result()["value"] == "hello"
    assert w.runner.get_result()["result_hash"] == posted[0][0]


def test_the_result_digest_key_a_runner_exports_holds_the_runs_text_to_field_2_with_the_orders_public_values(
        monkeypatch):
    """The key export_result_digest_key gives for the run's request, the order's chain id, PoX and id, and the
    task wallet the signer of the stored transaction: the value is field 2's text, and another text is not."""
    w, state, posted = _a_run(monkeypatch)
    value = w.runner.get_result()["value"]
    assert state["status"] == "SUCCESS" and value == "hello"
    read = read_stored(posted[0][1], 0)
    key = w.runner.export_result_digest_key(w.runner.challenge_ipfs_hash)
    field2 = read.result.split(":")[2]
    assert task_digest.text_is_field2(value, field2, key, CHAIN, POX, 0, read.signer)
    assert not task_digest.text_is_field2("hello!", field2, key, CHAIN, POX, 0, read.signer)
    assert not task_digest.text_is_field2(value, field2, key, CHAIN, POX, 1, read.signer)


def test_one_round_asks_each_endpoint_once_in_its_order_and_holds_the_bytes_to_the_cid(monkeypatch):
    endpoints = install(monkeypatch, ipfs_module)
    body = b"the object"
    cid = unixfs_cid(body)
    own = IPFSClient(API)
    assert own.get_file_content(cid) is None
    assert endpoints.asked == [f"{API}/cat?arg={cid}", f"{ETHERNITY_GATEWAY}/{cid}", f"{PUBLIC_GATEWAY}/{cid}"]
    endpoints.served[PUBLIC_GATEWAY] = {cid: (200, body)}
    assert own.get_file_content(cid) == body
    assert own.get_file_content(cid, max_bytes=len(body) - 1) is None
    del endpoints.asked[:]
    intake = IPFSClient(f"{ETHERNITY_GATEWAY}/api/v0", intake_url="https://ipfs.ethernity.cloud", network="n")
    assert intake.get_file_content(cid) == body
    assert endpoints.asked == [f"{ETHERNITY_GATEWAY}/{cid}", f"{PUBLIC_GATEWAY}/{cid}"]
