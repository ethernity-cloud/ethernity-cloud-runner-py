"""One RPC call of the runner is one HTTP request, bounded in time: the
providers of the protocol contract (whose provider the state registry's
reads go through) and the image registry carry rpc.RPC_TIMEOUT and web3
sends each request once, so a call to an RPC that accepts the connection and
never answers ends after the read timeout, well inside RUN_END_WAIT_SECONDS.
What is tried again is tried by the runner: the image registry read, a
send's reads, a session handle's reads and the wait for a state's version
read again after a read the RPC did not answer; a session handle's wait
whose reads the RPC never answers reads again until the runner's close()
ends it. The hanging RPC is a socket on 127.0.0.1 that accepts and never
answers; every other provider is a stand-in (a session handle's chain is
session_world.py's)."""
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
import requests
from eth_abi import encode
from eth_account import Account
from eth_utils import keccak
from web3.providers.base import BaseProvider

import ethernity_cloud_runner_py.rpc as rpc_module
from chain_standin import Clock, state_commit
from ethernity_cloud_runner_py.chain_reads import ChainReads
from ethernity_cloud_runner_py.contract.operation.imageRegistryContract import ImageRegistryContract
from ethernity_cloud_runner_py.contract.operation.protocolContract import protocolContract
from ethernity_cloud_runner_py.enums import ECNetwork
from ethernity_cloud_runner_py.ipfs import cidv1_raw
from ethernity_cloud_runner_py.rpc import RPC_CONNECT_RETRIES, RPC_REQUEST_MAX_SECONDS, RPC_TIMEOUT
from ethernity_cloud_runner_py.runner import CHAIN_POLL_SECONDS, RUN_END_WAIT_SECONDS, EthernityCloudRunner
from ethernity_cloud_runner_py.sends import POLL_SECONDS, Send, Sender
from ethernity_cloud_runner_py.session import SessionError
from ethernity_cloud_runner_py.session_rows import close_row
from ethernity_cloud_runner_py.state_registry import StateRegistry
from runner_world import ADDRESSES, world
from session_world import session_world
from suite2_reference import spec

from test_set_network import (  # noqa: F401 (chain is the fixture a case asks for)
    AMOY, DEPLOYMENTS, ORDER, REGISTRY, _runner, _switch, chain)

GIVEN = DEPLOYMENTS[AMOY]

SIGNER = Account.from_key("0x" + "11" * 32)
NOT_ANSWERED = requests.exceptions.ReadTimeout("Read timed out. (read timeout=10)")


def _contracts():
    return protocolContract(SIGNER, *AMOY, contracts=GIVEN), ImageRegistryContract(*AMOY, REGISTRY)


# ---- the providers ----

def test_every_provider_sends_each_request_once_with_the_rpc_timeout_through_the_rpc_session():
    for contract in _contracts():
        provider = contract.provider.provider
        assert provider.exception_retry_configuration is None
        assert provider.global_ccip_read_enabled is False
        assert provider.cache_allowed_requests is True and provider.cacheable_requests == {"eth_chainId"}
        assert dict(provider.get_request_kwargs())["timeout"] == RPC_TIMEOUT == (5, 10)
        session = provider._request_session_manager.cache_and_return_session(provider.endpoint_uri)
        assert session.get_adapter(provider.endpoint_uri).max_retries.connect == RPC_CONNECT_RETRIES


def test_one_request_at_its_longest_and_a_poll_interval_fit_in_the_wait_for_a_closed_run():
    """A connect timeout of 5 s, which a slow TLS handshake passes, tried twice: 2 * 5 s + 0 s + 10 s."""
    assert RPC_REQUEST_MAX_SECONDS == 2 * 5 + 0 + 10 == 20
    assert RUN_END_WAIT_SECONDS > RPC_REQUEST_MAX_SECONDS + CHAIN_POLL_SECONDS


@pytest.fixture
def hanging_rpc(monkeypatch):
    """POLYGON AMOY's RPC is a socket on 127.0.0.1 that accepts every connection and never answers; the
    list given lists the connections it accepted."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(16)
    accepted = []

    def accept():
        while True:
            try:
                connection, _ = server.accept()
            except OSError:
                return
            accepted.append(connection)

    threading.Thread(target=accept, daemon=True).start()
    monkeypatch.setattr(ECNetwork.POLYGON.AMOY, "RPC_URL", f"http://127.0.0.1:{server.getsockname()[1]}")
    yield accepted
    server.close()
    for connection in accepted:
        connection.close()


# Each read: what it is made through, built of the requests arguments, and the read made through it.
READS = {
    "the protocol contract": (
        lambda kwargs: protocolContract(SIGNER, *AMOY, request_kwargs=kwargs, contracts=GIVEN),
        lambda contract: contract.token_contract.functions.balanceOf(SIGNER.address).call()),
    "the state registry": (
        lambda kwargs: StateRegistry(ChainReads(protocolContract(
            SIGNER, *AMOY, request_kwargs=kwargs, contracts=GIVEN).get_provider()), GIVEN["pox"]),
        lambda registry: registry.state(1, SIGNER.address, "counter")),
    "the image registry": (
        lambda kwargs: ImageRegistryContract(*AMOY, REGISTRY, request_kwargs=kwargs),
        lambda registry: registry.get_enclave_details_v3("ecld-pynithy-amoy-pox20")),
}


@pytest.mark.parametrize("read", list(READS))
def test_a_read_of_an_rpc_that_never_answers_is_one_request_and_ends_at_the_read_timeout(hanging_rpc, read):
    """A read timeout of 0.3 s: web3 does not send the request again, and the timeout is raised. The time is
    the read's, from the contract built."""
    build, made = READS[read]
    through = build({"timeout": (2, 0.3)})
    started = time.monotonic()
    with pytest.raises(requests.exceptions.ReadTimeout):
        made(through)
    took = time.monotonic() - started
    assert len(hanging_rpc) == 1
    assert took < 1.5


@pytest.fixture
def answering_rpc(monkeypatch):
    """POLYGON AMOY's RPC is a JSON-RPC server on 127.0.0.1 answering eth_chainId (80002), web3_clientVersion
    and eth_call (a zero word); the list given lists the methods asked, in order."""
    asked = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *arguments):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            asked.append(request["method"])
            result = {"eth_chainId": hex(80002), "web3_clientVersion": "test/1.0"}.get(
                request["method"], "0x" + "00" * 32)
            body = json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(ECNetwork.POLYGON.AMOY, "RPC_URL", f"http://127.0.0.1:{server.server_address[1]}")
    yield asked
    server.shutdown()
    server.server_close()


def test_a_provider_keeps_the_chain_id_and_asks_every_other_request_each_time(answering_rpc):
    """web3 asks eth_chainId before every eth_call; the provider asks it at its first call (and once more, as
    web3 sets up its cache) and keeps the answer, while web3_clientVersion, the question whether the RPC
    answers, is asked each time."""
    contract = protocolContract(SIGNER, *AMOY, contracts=GIVEN)
    for _ in range(5):
        assert contract.pox_contract.functions._getDORequestsCount().call() == 0
    for _ in range(3):
        assert contract.get_provider().is_connected() is True
    assert answering_rpc.count("eth_call") == 5
    assert answering_rpc.count("eth_chainId") <= 2
    assert answering_rpc.count("web3_clientVersion") == 3


# ---- the question whether the RPC answers ----

@pytest.fixture
def short_questions(monkeypatch):
    """A question takes a read timeout of 0.3 s at most, and none waits for the next."""
    monkeypatch.setattr(rpc_module, "RPC_TIMEOUT", (2, 0.3))
    monkeypatch.setattr(rpc_module, "RPC_READ_RETRY_SECONDS", 0)


def _keyed(network=AMOY):
    runner = EthernityCloudRunner(*network, contracts=DEPLOYMENTS.get(network))
    runner.set_private_key("0x" + "11" * 32)
    return runner


QUESTIONS = {
    "connect()": lambda runner: runner.connect(),
    # A connected runner moved to POLYGON AMOY; the stand-in is the contract it holds.
    "set_network()": lambda runner: (setattr(runner, "contract", SimpleNamespace()),
                                     _switch(runner, AMOY)),
}


@pytest.mark.parametrize("call", list(QUESTIONS))
def test_a_call_that_asks_an_rpc_that_does_not_answer_asks_once(hanging_rpc, short_questions, call):
    """The question timed out: the RPC had the whole timeout, and is not asked again."""
    runner = _keyed(("BLOXBERG", "TESTNET") if call == "set_network()" else AMOY)
    started = time.monotonic()
    with pytest.raises(ConnectionError):
        QUESTIONS[call](runner)
    assert len(hanging_rpc) == 1
    assert time.monotonic() - started < 1.5


@pytest.fixture
def refusing_rpc(monkeypatch):
    """POLYGON AMOY's RPC is an HTTP server on 127.0.0.1 that answers every request 503; the list given lists
    the methods asked."""
    asked = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *arguments):
            pass

        def do_POST(self):
            asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"])))["method"])
            body = b"Service Unavailable"
            self.send_response(503)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(ECNetwork.POLYGON.AMOY, "RPC_URL", f"http://127.0.0.1:{server.server_address[1]}")
    yield asked
    server.shutdown()
    server.server_close()


def test_a_connect_to_an_rpc_that_refuses_asks_again(refusing_rpc, short_questions):
    with pytest.raises(ConnectionError):
        _keyed().connect()
    assert refusing_rpc == ["web3_clientVersion"] * rpc_module.RPC_READ_ATTEMPTS


# ---- what the runner reads again ----

class _Flaky(BaseProvider):
    """An RPC whose first eth_call is not answered (requests.ConnectionError) and whose later ones answer
    `result`."""

    def __init__(self, result):
        super().__init__()
        self.result = result
        self.calls = 0

    def make_request(self, method, params):
        if method == "eth_chainId":
            return {"jsonrpc": "2.0", "id": 1, "result": hex(80002)}
        assert method == "eth_call"
        self.calls += 1
        if self.calls == 1:
            raise requests.exceptions.ConnectionError("Failed to establish a new connection")
        return {"jsonrpc": "2.0", "id": 1, "result": self.result}


def test_the_image_registry_read_is_made_again_after_a_read_the_rpc_did_not_answer():
    registry = ImageRegistryContract(*AMOY, REGISTRY)
    flaky = _Flaky("0x" + encode(["string", "string", "string"], ["QmImage", "certificate", "QmCompose"]).hex())
    registry.provider.provider = flaky
    runner = EthernityCloudRunner(*AMOY)
    runner.running, runner.block_time = True, 0.01
    runner.image_registry_contract = registry
    runner.securelock_enclave, runner.securelock_version = runner.trustedZoneImage, "v3"
    # The key sets' gate is test_key_sets.py's: here it records the two
    # images' hashes it is given.
    runner._read_key_set = lambda securelock_hash, trustedzone_hash: (securelock_hash, trustedzone_hash)
    assert runner.get_enclave_details() is True
    assert (runner.enclave_image_ipfs_hash, runner.enclave_public_key, runner.enclave_docker_compose_ipfs_hash) == (
        "QmImage", "certificate", "QmCompose")
    assert runner.trustedzone_key_set == ("QmImage", "QmImage")
    assert flaky.calls == 2


def test_a_send_reads_again_after_a_read_the_rpc_did_not_serve(chain):
    """The pending count a send's nonce is chosen from is answered 429 once: the sender reads it again at its
    next poll and sends the close row of ORDER once."""
    runner = _runner(AMOY)
    refused = []

    def rate_limited(url, method, params):
        if method == "eth_getTransactionCount" and not refused:
            refused.append(method)
            raise requests.exceptions.HTTPError("429 Client Error: Too Many Requests")

    chain.hooks.append(rate_limited)
    pox, clock = runner.contract.pox_contract, Clock()
    landed = Sender(runner.contract, lambda text: None, clock=clock).send(Send(
        "The close row", lambda: pox.functions.addInput(ORDER, close_row(ORDER)), lambda block: True))
    assert landed.receipt is not None and refused == ["eth_getTransactionCount"] and clock.slept == [POLL_SECONDS]
    assert [entry[4] for entry in chain.log if entry[0] == "send"] == ["addInput"]


def _session_world(monkeypatch, **settings):
    """The world of session_world.py at spec/session-rows.json's order, its trustedzone build's certificate the
    capability record's."""
    return session_world(monkeypatch, spec("session-rows.json"),
                         spec("capability-record.json")["trustedzoneKey"]["publicKeyPem"], **settings)


def _not_answered(w, times):
    """The first `count` eth_calls to the world's PoX of each function of `times` ({signature: count}) are not
    answered (a read timeout); the list given names each call not answered, by its signature."""
    left = {keccak(text=signature)[:4]: [signature, count] for signature, count in times.items()}
    missed = []

    def hook(method, tx):
        data = bytes.fromhex((tx.get("data") or tx.get("input"))[2:])
        entry = left.get(data[:4]) if tx["to"].lower() == w.pox_address.lower() else None
        if method == "eth_call" and entry is not None and entry[1] > 0:
            entry[1] -= 1
            missed.append(entry[0])
            raise NOT_ANSWERED
    w.chain.call_hooks.append(hook)
    return missed


def test_a_session_handle_reads_its_orders_figures_again_after_reads_the_rpc_did_not_answer(monkeypatch):
    """The first reads of the order and of its request's stamp are not answered: the handle reads its figures
    again and holds the session's hours and end."""
    w = _session_world(monkeypatch, hours=2, create=False)
    missed = _not_answered(w, {"_getOrder(uint256)": 1, "getDORequestStamp(uint256)": 1})
    session = w.make()
    assert (session.duration_hours, session.end) == (2, w.placed_at + 2 * 3600)
    assert missed == ["_getOrder(uint256)", "getDORequestStamp(uint256)"]


def test_a_session_handle_keeps_its_state_through_a_read_the_rpc_did_not_answer_and_reads_it_again(monkeypatch):
    w = _session_world(monkeypatch)
    w.start()
    w.mine()
    assert w.session.is_running() is True
    held = w.session.state
    w.mine(10)
    missed = _not_answered(w, {"sessionOf(uint256)": 1})
    assert w.session.is_running() is True and w.session.state is held
    w.session.read()
    assert missed == ["sessionOf(uint256)"] and w.session.state.block > held.block


def test_a_session_wait_whose_reads_the_rpc_never_answers_reads_again_until_the_runners_close(monkeypatch):
    """No sessionOf is answered: no read stands, so the wait's time-out of 60 s does not run, and the wait reads
    again every CHAIN_POLL_SECONDS of the runner's clock until the runner's close() ends it with the handle's
    SessionError."""
    w = _session_world(monkeypatch)
    w.start()
    w.mine()
    missed = _not_answered(w, {"sessionOf(uint256)": float("inf")})
    at = w.clock.now + 120

    def close_once(now):
        if now >= at and w.runner.contract is not None:
            w.runner.close()

    w.clock.waits.append(close_once)
    with pytest.raises(SessionError, match="^The runner was closed with close()"):
        w.session.wait_output(w.handle(0), 60)
    assert w.clock.now >= at and len(missed) >= 120 // CHAIN_POLL_SECONDS
    assert w.session.state is None


def test_the_wait_for_a_states_version_reads_again_after_a_read_the_rpc_did_not_answer(monkeypatch):
    """The state registry the world's PoX names holds the key at version 1; the wait's first read of it is not
    answered, its second answers version 1, and the third, once the key's second save landed, version 2."""
    w = world(monkeypatch)
    registry = ADDRESSES["state_registry"]
    state_commit(w.chain, registry, SIGNER.address, "counter", cidv1_raw(b"version 1"))
    w.chain.mine()
    w.runner.verify_protocol()
    started, missed, saved = w.clock.now, [], []

    def unserved(method, tx):
        if method == "eth_call" and tx["to"].lower() == registry.lower() and not missed:
            missed.append(method)
            raise NOT_ANSWERED

    def second_save(now):
        if now - started >= 10 and not saved:
            saved.append(now)
            state_commit(w.chain, registry, SIGNER.address, "counter", cidv1_raw(b"version 2"))
            w.chain.mine()

    w.chain.call_hooks.append(unserved)
    w.clock.waits.append(second_save)
    answer = w.runner.esr_wait_for_version("counter", 1, enclave_wallet=SIGNER.address, timeout=60, interval=5)
    assert (answer["version"], answer["cid"]) == (2, cidv1_raw(b"version 2"))
    assert missed == ["eth_call"] and w.clock.now - started == 10
