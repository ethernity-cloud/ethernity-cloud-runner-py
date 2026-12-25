"""EthernityCloudRunner.verify_protocol, the check of the PoX before anything
of a run is sent: the head is read, and VERSION(), erc20Address(),
suitesAdmitted() and the contracts the PoX names are read at that block, the
reads tried PRE_REQUEST_READ_ATTEMPTS times, PRE_REQUEST_READ_RETRY_SECONDS
apart. A PoX of another version, of another token or that does not admit
suite 2 is refused with what was read, and so is a read no try answers;
nothing is sent. The PoX's image registry is the one the runner reads the
images from. No chain: the protocol contract is the real one over a provider
that answers each read from the ABI of the function called and keeps it, at
the block it names."""
from types import SimpleNamespace

import pytest
from eth_abi import decode, encode
from eth_account import Account
from eth_utils import function_abi_to_4byte_selector
from eth_utils.abi import get_abi_input_types, get_abi_output_types
from web3 import Web3
from web3.providers.base import BaseProvider

from ethernity_cloud_runner_py import runner as runner_module
from ethernity_cloud_runner_py.contract.abi.poxAbi import POX_ABI
from ethernity_cloud_runner_py.contract.operation.protocolContract import protocolContract
from ethernity_cloud_runner_py.runner import (EthernityCloudRunner, PRE_REQUEST_READ_ATTEMPTS,
                                              PRE_REQUEST_READ_RETRY_SECONDS)

KEY = "0x" + "11" * 32
POX = "0x692De5b4AB4f782a97CCBf795903824710D4DB71"
TOKEN = "0x02882F03097fE8cD31afbdFbB5D72a498B41112c"
HEAD = 30_950_001
NAMED = {name: Web3.to_checksum_address("0x" + f"{n:02x}" * 20) for n, name in enumerate(
    ["imageRegistryAddress", "stateRegistryAddress", "approvalsAddress", "matchingAddress", "pricingAddress",
     "readerAddress", "reservationBrokerAddress"], start=0xa1)}
FUNCTIONS = {bytes(function_abi_to_4byte_selector(f)): f for f in POX_ABI if f["type"] == "function"}
CHECK = ["VERSION", "erc20Address", "suitesAdmitted"] + list(NAMED)


class _Rpc(BaseProvider):
    """The bloxberg testnet's RPC: the head HEAD, and each read of the PoX answered from `answers` by the
    function's name (an exception is raised), else as the PoX of the bloxberg testnet's PoX 2.0 deployment of
    2026-12-22 answers it; `reads` keeps (function, block) of each read and `methods` every method asked, but
    eth_chainId."""

    def __init__(self, answers):
        super().__init__()
        self.answers = answers
        self.reads, self.methods = [], []

    def is_connected(self, show_traceback=False):
        return True

    def make_request(self, method, params):
        if method == "eth_chainId":
            return {"jsonrpc": "2.0", "id": 1, "result": hex(8995)}
        self.methods.append(method)
        if method == "eth_blockNumber":
            return {"jsonrpc": "2.0", "id": 1, "result": hex(HEAD)}
        assert method == "eth_call", method
        data = bytes.fromhex(params[0]["data"][2:])
        function = FUNCTIONS[data[:4]]
        decode(get_abi_input_types(function), data[4:])
        self.reads.append((function["name"], int(params[1], 16)))
        answer = self.answers.get(function["name"])
        if isinstance(answer, list):
            if answer:
                raise answer.pop(0)
            answer = None
        if answer is None:
            answer = {"VERSION": "2.0", "erc20Address": TOKEN, "suitesAdmitted": 2}.get(
                function["name"], NAMED.get(function["name"]))
        return {"jsonrpc": "2.0", "id": 1,
                "result": "0x" + encode(get_abi_output_types(function), [answer]).hex()}


def _runner(monkeypatch, **answers):
    """A connected BLOXBERG TESTNET runner whose PoX answers as `answers` say; runner.sleeps keeps the sleeps
    asked for, none slept."""
    rpc = _Rpc(answers)

    class Offline(protocolContract):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.provider.provider = rpc

    monkeypatch.setattr(runner_module, "protocolContract", Offline)
    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    runner.set_private_key(KEY)
    runner.connect()
    runner.sleeps = []
    monkeypatch.setattr(runner_module.time, "sleep", runner.sleeps.append)
    return runner, rpc


def test_the_pox_of_the_deployment_of_2026_12_22_passes_and_its_contracts_are_kept(monkeypatch):
    runner, rpc = _runner(monkeypatch)
    named = runner.verify_protocol()
    assert named == runner.release_contracts == {
        "image_registry": NAMED["imageRegistryAddress"], "state_registry": NAMED["stateRegistryAddress"],
        "approvals": NAMED["approvalsAddress"], "matching": NAMED["matchingAddress"],
        "pricing": NAMED["pricingAddress"], "reader": NAMED["readerAddress"],
        "reservation_broker": NAMED["reservationBrokerAddress"]}
    assert rpc.methods == ["eth_blockNumber"] + ["eth_call"] * len(CHECK)


def test_every_read_of_the_check_is_made_at_the_head_read_first(monkeypatch):
    runner, rpc = _runner(monkeypatch)
    runner.verify_protocol()
    assert rpc.reads == [(name, HEAD) for name in CHECK]


def test_the_image_registry_the_runner_reads_is_the_one_the_pox_names(monkeypatch):
    runner, _ = _runner(monkeypatch)
    runner.verify_protocol()
    assert runner._image_registry().get_contract().address == NAMED["imageRegistryAddress"]


@pytest.mark.parametrize("version", ["1.2", "2.0.0", "", "2"])
def test_a_pox_of_another_version_is_refused(monkeypatch, version):
    runner, rpc = _runner(monkeypatch, VERSION=version)
    with pytest.raises(RuntimeError) as refusal:
        runner.verify_protocol()
    assert str(refusal.value) == (f"The PoX {POX} answers VERSION() {version!r}, not '2.0': it is no PoX of this "
                                  "release. Nothing was sent.")
    assert runner.release_contracts is None
    assert "eth_sendRawTransaction" not in rpc.methods


def test_a_pox_of_another_token_is_refused(monkeypatch):
    other = Web3.to_checksum_address("0x" + "dd" * 20)
    runner, _ = _runner(monkeypatch, erc20Address=other)
    with pytest.raises(RuntimeError) as refusal:
        runner.verify_protocol()
    assert str(refusal.value) == (f"The PoX {POX} names the token {other} (erc20Address()), not {TOKEN}, the token "
                                  "of BLOXBERG TESTNET. Nothing was sent.")


@pytest.mark.parametrize("suites", [0, 1, 4, 0xfd])
def test_a_pox_that_does_not_admit_suite_2_is_refused(monkeypatch, suites):
    runner, _ = _runner(monkeypatch, suitesAdmitted=suites)
    with pytest.raises(RuntimeError) as refusal:
        runner.verify_protocol()
    assert str(refusal.value) == (f"The PoX {POX} admits the suites {suites:#04x} (suitesAdmitted()), and not "
                                  "suite 2, which this release seals. Nothing was sent.")


@pytest.mark.parametrize("suites", [2, 3, 6, 0xff])
def test_a_pox_that_admits_suite_2_among_others_passes(monkeypatch, suites):
    runner, _ = _runner(monkeypatch, suitesAdmitted=suites)
    assert runner.verify_protocol()["image_registry"] == NAMED["imageRegistryAddress"]


def test_a_read_that_fails_and_then_answers_passes_after_the_waits(monkeypatch):
    from requests.exceptions import ConnectionError as Dropped
    runner, rpc = _runner(monkeypatch, VERSION=[Dropped("Failed to fetch"), Dropped("Failed to fetch")])
    runner.verify_protocol()
    assert runner.sleeps == [PRE_REQUEST_READ_RETRY_SECONDS] * 2
    assert rpc.methods.count("eth_blockNumber") == 3


def test_a_read_no_try_answers_names_the_pox_and_the_providers_message(monkeypatch):
    from requests.exceptions import ConnectionError as Dropped
    runner, rpc = _runner(monkeypatch, suitesAdmitted=[Dropped("Failed to fetch")] * PRE_REQUEST_READ_ATTEMPTS)
    with pytest.raises(RuntimeError) as refusal:
        runner.verify_protocol()
    assert str(refusal.value) == (f"The PoX {POX} did not answer the reads of its version, its token and its "
                                  "suites (Failed to fetch). Nothing was sent.")
    assert runner.sleeps == [PRE_REQUEST_READ_RETRY_SECONDS] * (PRE_REQUEST_READ_ATTEMPTS - 1)
    assert "eth_sendRawTransaction" not in rpc.methods


def test_the_check_is_made_first_and_then_the_images_and_the_terms_with_the_pinned_node(monkeypatch):
    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    runner.running = True
    calls = []
    runner.signer = Account.from_key(KEY)
    runner.verify_protocol = lambda: calls.append("check") or {}
    runner._image_registry = lambda: SimpleNamespace()
    runner.check_web3_connection = lambda: True
    runner.get_enclave_details = lambda: calls.append("images") or True

    def refused(session):
        calls.append("terms")
        raise ValueError("stop")

    runner._check_terms = refused
    runner.event_queue.put(runner_module.ECEvent.INIT)
    with pytest.raises(ValueError, match="stop"):
        runner._run_attempt("code", "0x" + "22" * 20, {})
    assert calls == ["check", "images", "terms"]
