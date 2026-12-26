"""The fee ceiling of the runner's transactions. On a network whose table
entry says EIP1559, every send of sends.Sender is offered a maxFeePerGas of
int(baseFee * 1.1) plus the entry's priority fee (protocolContract.fee_fields),
at the base fee of the latest block it reads after its gas estimate, and the
fee is checked against the ceiling protocolContract.fee_ceiling resolves: the
value given to EthernityCloudRunner.set_max_fee_per_gas, before or after
connect(); else the environment variable ECLD_MAX_FEE_PER_GAS when it is set
and not empty, read at each send; else the entry's MAX_FEE_PER_GAS (500 gwei
on Polygon Amoy). A fee above the ceiling raises errors.FeeCeilingError before
the transaction is signed, with the base fee, the fee computed, the ceiling
and what set it; so does a variable that is the ceiling in force and holds no
positive whole number of gwei, or one of more than 30 digits. A send that is
pending is handed over again, the same bytes, while the ceiling refuses the
fee of a newer base fee.
sends.Sender, which sends a run's transactions and a session's rows, raises a
refusal as it is, so a run refused at its faucet draw, its token approval,
its request, the rejection of an order or the cancel of a request ends at
once with the refusal as its last_error, naming its request where one holds
its escrow, and a session's input and close row are raised with nothing sent.
The approval of an order is tried again after a refusal, under the ceiling in
force at each try. A network without EIP1559 sends at its fixed gas price and
reads none of the three. No chain: the contracts are real protocolContract
objects whose Web3 sends its requests to a provider that answers the
requests of a send and keeps the transactions it is sent, and a run's cases
stand on the stand-in chain of runner_world.py, whose bloxberg testnet entry
is given Polygon Amoy's fees, and a session's on session_world.py's; the key
is a throwaway one."""
import copy
from pathlib import Path

import pytest
import rlp
from eth_account import Account
from eth_utils import keccak
from requests.exceptions import Timeout
from web3 import Web3
from web3.providers.base import BaseProvider

import test_request_flow as flow
from chain_standin import Clock
from ethernity_cloud_runner_py import errors as errors_module
from ethernity_cloud_runner_py import runner as runner_module
from ethernity_cloud_runner_py.contract.operation.protocolContract import protocolContract
from ethernity_cloud_runner_py.enums import ECNetwork
from ethernity_cloud_runner_py.errors import FeeCeilingError
from ethernity_cloud_runner_py.key_sets import KeySet
from ethernity_cloud_runner_py.runner import EthernityCloudRunner
from ethernity_cloud_runner_py.sends import Send, Sender
from session_world import input_rows, session_world
from suite2_reference import hexbytes, spec

VARIABLE = "ECLD_MAX_FEE_PER_GAS"
GWEI = 10 ** 9
KEY = "0x" + "11" * 32
SIGNER = Account.from_key(KEY)
POLYGON_AMOY = ("POLYGON", "AMOY")
BLOXBERG_TESTNET = ("BLOXBERG", "TESTNET")
# The network most cases send on, with the PoX and the token of a deployment of the test's own.
FEE_NETWORK = POLYGON_AMOY
GIVEN = {"pox": Web3.to_checksum_address("0x" + "b1" * 20), "token": Web3.to_checksum_address("0x" + "c1" * 20)}
# What the stand-in chain answers a send's requests with: the wallet's count, the gas estimate and the hash it
# answers a raw transaction with.
NONCE = 7
ESTIMATE = 50_000
TX = "0x" + "ab" * 32
# A session's input row, addInput of order 7: the call most cases send through sends.Sender.
ROW = (7, b"a session's input row")
# (EIP1559, MAX_FEE_PER_GAS, MAX_PRIORITY_FEE_PER_GAS) of every entry of ECNetwork.
FEE_TABLE = {
    ("BLOXBERG", "TESTNET"): (False, 0, 0),
    ("BLOXBERG", "TESTNET_UNSAFE"): (False, 0, 0),
    ("POLYGON", "AMOY"): (True, 500, 32),
    ("POLYGON", "AMOY_UNSAFE"): (True, 500, 32),
    ("IOTEX", "TESTNET"): (True, 1500, 1),
    ("ETHEREUM", "SEPOLIA"): (True, 15, 1),
    ("ETHEREUM", "SEPOLIA_UNSAFE"): (True, 15, 1),
    ("LITVM", "LITEFORGE"): (True, 2, 0),
    ("LITVM", "LITEFORGE_UNSAFE"): (True, 2, 0),
}
# The highest base fee, in wei, whose maxFeePerGas is within Polygon Amoy's default: that fee is the ceiling.
HIGHEST_ADMITTED = 425_454_545_455
# What a send of sends.Sender asks the chain, in order, when the ceiling refuses it and when it goes out: the
# head, at which its gas is estimated; the estimate; the latest block, whose base fee its fee is computed at;
# then the pending count, the hand-over and the receipt. A network without EIP1559 reads no block for its fee.
REFUSED_SEND = ["eth_getBlockByNumber", "eth_estimateGas", "eth_getBlockByNumber"]
SEND = REFUSED_SEND + ["eth_getTransactionCount", "eth_sendRawTransaction", "eth_getTransactionReceipt"]
LEGACY_SEND = ["eth_getBlockByNumber", "eth_estimateGas", "eth_getTransactionCount", "eth_sendRawTransaction",
               "eth_getTransactionReceipt"]
# What set the ceiling, as a refusal names it.
THE_DEFAULT = "the network's default"
THE_SETTER = "set with set_max_fee_per_gas"
THE_VARIABLE = "set by the environment variable ECLD_MAX_FEE_PER_GAS"
# The refusal of a send at a base fee of 426 gwei on Polygon Amoy with nothing set, the text the README gives.
REFUSED_AT_426 = (
    "The network's base fee is 426 gwei; the maxFeePerGas computed for the transaction, 500.6 gwei (the base fee "
    "plus 10 %, plus the priority fee of 32 gwei), is above the fee ceiling of 500 gwei (the network's default), so "
    "the transaction was not sent. To send at this fee, raise the ceiling with "
    "EthernityCloudRunner.set_max_fee_per_gas(gwei) or, where that was not called, with the environment variable "
    "ECLD_MAX_FEE_PER_GAS (a whole number of gwei).")


@pytest.fixture(autouse=True)
def no_ceiling_in_the_environment(monkeypatch):
    """Every case starts without ECLD_MAX_FEE_PER_GAS, whatever the environment the suite runs in holds."""
    monkeypatch.delenv(VARIABLE, raising=False)


class _Chain(BaseProvider):
    """A provider answering the requests of a send of sends.Sender on the chain `chain_id`: the wallet's count,
    NONCE, pending and at a block; the latest block, whose base fee is the first of `base_fees` (wei) until the
    first hand-over and the next of them after each, the last of them from then on, and which holds none on a
    chain given none; the gas estimate (ESTIMATE); the raw transaction, which it keeps in `sent` and answers
    with TX, or which it does not take while one of `send_failures` is left: the next of them, raised when it
    is an exception, the JSON-RPC answer when it is a dict; and a mined receipt of a transaction it keeps.
    `handed` lists the bytes of every hand-over and `requests` the methods asked, in order, without the
    eth_chainId web3 asks of its own accord around a call."""

    def __init__(self, chain_id, *base_fees, send_failures=()):
        super().__init__()
        self.chain_id = chain_id
        self.base_fees = list(base_fees)
        self.send_failures = list(send_failures)
        self.requests = []
        self.sent = []
        self.handed = []

    def is_connected(self, show_traceback=False):
        return True

    def make_request(self, method, params):
        if method == "eth_chainId":
            return self._answer(hex(self.chain_id))
        self.requests.append(method)
        if method == "eth_getTransactionCount":
            return self._answer(hex(NONCE))
        if method == "eth_getBlockByNumber":
            block = {"number": "0x1", "timestamp": "0x1"}
            if self.base_fees:
                block["baseFeePerGas"] = hex(self.base_fees[0])
            return self._answer(block)
        if method == "eth_estimateGas":
            return self._answer(hex(ESTIMATE))
        if method == "eth_getTransactionReceipt":
            kept = params[0] in [_hash(raw) for raw in self.sent]
            return self._answer({"transactionHash": params[0], "status": "0x1", "blockNumber": "0x1", "logs": []}
                                if kept else None)
        if method == "eth_sendRawTransaction":
            raw = bytes.fromhex(params[0][2:])
            self.handed.append(raw)
            if len(self.base_fees) > 1:
                self.base_fees.pop(0)
            if self.send_failures:
                failure = self.send_failures.pop(0)
                if isinstance(failure, dict):
                    return failure
                raise failure
            self.sent.append(raw)
            return self._answer(TX)
        raise AssertionError(f"unexpected request {method}")

    @staticmethod
    def _answer(result):
        return {"jsonrpc": "2.0", "id": 1, "result": result}


# One protocolContract per network, built on first use: building one takes most of a second.
_BUILT = {}


def _given(network):
    """The contracts a test gives a runner of `network`: GIVEN where the table records no PoX of it."""
    entry = getattr(getattr(ECNetwork, network[0]), network[1])
    return GIVEN if entry.PROTOCOL_ADDRESS is None else None


def _contract(chain, network=FEE_NETWORK):
    """A protocolContract of `network` for the throwaway wallet whose Web3 sends its requests to `chain`. It is
    a copy of the network's entry in _BUILT: its attributes are its own and its Web3 is the entry's, so every
    contract of `network` this helper has given sends to the `chain` of its latest call."""
    if network not in _BUILT:
        _BUILT[network] = protocolContract(SIGNER, *network, contracts=_given(network))
    _BUILT[network].provider.provider = chain
    return copy.copy(_BUILT[network])


def _send(contract):
    """ROW sent through `contract` by a sends.Sender of the test's clock: what landed."""
    pox = contract.pox_contract
    return Sender(contract, lambda text: None, clock=Clock()).send(
        Send("The input row of session 7", lambda: pox.functions.addInput(*ROW), lambda block: True))


def _hash(raw):
    """The hash of a signed transaction."""
    return "0x" + keccak(raw).hex()


def _connect(monkeypatch, runner, chain):
    """connect() of `runner`, with the throwaway key: the protocol contract it builds sends its requests to
    `chain`. Returns the runner."""
    class Offline(protocolContract):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.provider.provider = chain

    monkeypatch.setattr(runner_module, "protocolContract", Offline)
    runner.set_private_key(KEY)
    runner.connect()
    return runner


def _holding(chain):
    """A POLYGON AMOY runner that holds a contract sending to `chain`, as connect() leaves it."""
    runner = EthernityCloudRunner(*FEE_NETWORK, contracts=GIVEN)
    runner.signer = SIGNER
    runner.contract = _contract(chain)
    return runner


def _fee(base_fee, priority_fee=32 * GWEI):
    """The maxFeePerGas offered at `base_fee`, in wei: 10 % over the base fee, plus the priority fee."""
    return int(base_fee * 1.1) + priority_fee


def _max_fee(raw):
    """The maxFeePerGas of a signed type-2 transaction."""
    assert raw[0] == 2
    return int.from_bytes(rlp.decode(raw[1:])[3], "big")


def _refusal(base_fee, fee, ceiling, source, priority_fee="32"):
    """The message of a refusal at `base_fee`, whose `fee` is above `ceiling`, set by `source`; the amounts
    are in gwei, as the message prints them."""
    return (f"The network's base fee is {base_fee} gwei; the maxFeePerGas computed for the transaction, {fee} gwei "
            f"(the base fee plus 10 %, plus the priority fee of {priority_fee} gwei), is above the fee ceiling of "
            f"{ceiling} gwei ({source}), so the transaction was not sent. To send at this fee, raise the ceiling "
            "with EthernityCloudRunner.set_max_fee_per_gas(gwei) or, where that was not called, with the "
            "environment variable ECLD_MAX_FEE_PER_GAS (a whole number of gwei).")


def _unusable(value):
    """The message of a send's refusal under a variable that holds `value`, no positive whole number of gwei."""
    return (f"The environment variable ECLD_MAX_FEE_PER_GAS is {value!r}, which is not a positive whole number of "
            "gwei, so the transaction was not sent. Set it to the fee ceiling in whole gwei, or unset it to send "
            "within the network's default.")


def _networks():
    """(network name, type name, table entry) for every entry of ECNetwork."""
    for network_name, network in vars(ECNetwork).items():
        if network_name.startswith("_"):
            continue
        for type_name, entry in vars(network).items():
            if not type_name.startswith("_"):
                yield network_name, type_name, entry


# ---- the table ----

def test_the_table_names_the_fee_ceiling_of_every_network():
    table = {(network_name, type_name): (entry.EIP1559, entry.MAX_FEE_PER_GAS, entry.MAX_PRIORITY_FEE_PER_GAS)
             for network_name, type_name, entry in _networks()}
    assert table == FEE_TABLE
    assert all(entry.GAS_PRICE_MEASURE == "gwei" for _, _, entry in _networks() if entry.EIP1559)


# ---- the network's default ----

def test_a_base_fee_of_425_gwei_is_sent_at_the_polygon_amoy_default():
    chain = _Chain(80002, 425 * GWEI)
    landed = _send(_contract(chain))
    assert chain.requests == SEND
    [raw] = chain.sent
    assert raw[0] == 2 and landed.transaction_hash == _hash(raw)
    chain_id, nonce, priority_fee, max_fee = (int.from_bytes(field, "big") for field in rlp.decode(raw[1:])[:4])
    assert (chain_id, nonce) == (80002, NONCE)
    assert max_fee == int(425e9 * 1.1) + int(32e9) == 499_500_000_000
    assert priority_fee == 32 * GWEI


def test_a_base_fee_of_426_gwei_is_refused_at_the_polygon_amoy_default():
    chain = _Chain(80002, 426 * GWEI)
    with pytest.raises(FeeCeilingError) as refused:
        _send(_contract(chain))
    assert str(refused.value) == REFUSED_AT_426 == _refusal("426", "500.6", "500", THE_DEFAULT)
    # The head, the gas estimate and the latest block are read: nothing is signed or sent.
    assert chain.requests == REFUSED_SEND
    assert chain.handed == []


def test_the_readme_gives_the_text_of_that_refusal():
    readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
    assert REFUSED_AT_426 in readme


def test_a_fee_at_the_ceiling_is_sent_and_one_a_wei_above_it_is_refused():
    assert _fee(HIGHEST_ADMITTED) == 500 * GWEI
    at_the_ceiling = _Chain(80002, HIGHEST_ADMITTED)
    _send(_contract(at_the_ceiling))
    assert _max_fee(at_the_ceiling.sent[0]) == 500 * GWEI
    assert _fee(HIGHEST_ADMITTED + 1) == 500 * GWEI + 1
    above = _Chain(80002, HIGHEST_ADMITTED + 1)
    with pytest.raises(FeeCeilingError) as refused:
        _send(_contract(above))
    # The amounts are printed to the wei.
    assert str(refused.value) == _refusal("425.454545456", "500.000000001", "500", THE_DEFAULT)
    assert above.handed == []


@pytest.mark.parametrize("network, chain_id, priority_fee, sent_at, refused_at, refusal", [
    (POLYGON_AMOY, 80002, 32, 425, 426, _refusal("426", "500.6", "500", THE_DEFAULT)),
    (("IOTEX", "TESTNET"), 4690, 1, 1362, 1363, _refusal("1363", "1500.3", "1500", THE_DEFAULT, "1")),
    (("ETHEREUM", "SEPOLIA"), 11155111, 1, 12, 13, _refusal("13", "15.3", "15", THE_DEFAULT, "1")),
    (("LITVM", "LITEFORGE"), 4441, 0, 1, 2, _refusal("2", "2.2", "2", THE_DEFAULT, "0")),
], ids=["amoy", "iotex", "sepolia", "litvm"])
def test_the_default_of_every_other_eip1559_network_is_its_table_entry(network, chain_id, priority_fee, sent_at,
                                                                       refused_at, refusal):
    chain = _Chain(chain_id, sent_at * GWEI, refused_at * GWEI)
    contract = _contract(chain, network)
    _send(contract)
    assert _max_fee(chain.sent[0]) == _fee(sent_at * GWEI, priority_fee * GWEI)
    with pytest.raises(FeeCeilingError) as refused:
        _send(contract)
    assert str(refused.value) == refusal
    assert len(chain.sent) == 1


# ---- EthernityCloudRunner.set_max_fee_per_gas ----

def test_a_ceiling_set_before_connect_is_the_ceiling_of_the_contract_connect_builds(monkeypatch):
    chain = _Chain(80002, 430 * GWEI, 520 * GWEI)
    runner = EthernityCloudRunner(*FEE_NETWORK, contracts=GIVEN)
    runner.set_max_fee_per_gas(600)
    _connect(monkeypatch, runner, chain)
    # A fee of 505 gwei, above the network's 500.
    _send(runner.contract)
    assert _max_fee(chain.sent[0]) == _fee(430 * GWEI) == 505 * GWEI
    with pytest.raises(FeeCeilingError) as refused:
        _send(runner.contract)
    assert str(refused.value) == _refusal("520", "604", "600", THE_SETTER)
    assert len(chain.sent) == 1


def test_a_ceiling_set_after_connect_is_the_ceiling_of_the_next_send(monkeypatch):
    chain = _Chain(80002, 430 * GWEI)
    runner = _connect(monkeypatch, EthernityCloudRunner(*FEE_NETWORK, contracts=GIVEN), chain)
    with pytest.raises(FeeCeilingError) as refused:
        _send(runner.contract)
    assert str(refused.value) == _refusal("430", "505", "500", THE_DEFAULT)
    runner.set_max_fee_per_gas(600)
    _send(runner.contract)
    assert _max_fee(chain.sent[0]) == 505 * GWEI
    runner.set_max_fee_per_gas(300)
    with pytest.raises(FeeCeilingError) as refused:
        _send(runner.contract)
    assert str(refused.value) == _refusal("430", "505", "300", THE_SETTER)
    assert len(chain.sent) == 1


@pytest.mark.parametrize("value", [0, -1, 1.5, 500.0, "500", "abc", None, True, False], ids=repr)
def test_the_setter_refuses_what_is_no_positive_whole_number_of_gwei(value):
    message = f"The fee ceiling is a positive whole number of gwei, given as an int, not {value!r}."
    with pytest.raises(ValueError) as before_connect:
        EthernityCloudRunner(*FEE_NETWORK, contracts=GIVEN).set_max_fee_per_gas(value)
    assert str(before_connect.value) == message
    chain = _Chain(80002, 430 * GWEI)
    runner = _holding(chain)
    runner.set_max_fee_per_gas(600)
    with pytest.raises(ValueError) as after_connect:
        runner.set_max_fee_per_gas(value)
    assert str(after_connect.value) == message
    # The ceiling given before stands: a fee of 505 gwei, above the network's 500, is sent.
    _send(runner.contract)
    assert _max_fee(chain.sent[0]) == 505 * GWEI


# ---- the environment variable ----

def test_the_environment_variable_is_the_ceiling_where_the_setter_gave_none(monkeypatch):
    monkeypatch.setenv(VARIABLE, "600")
    chain = _Chain(80002, 430 * GWEI, 520 * GWEI)
    contract = _contract(chain)
    _send(contract)
    assert _max_fee(chain.sent[0]) == 505 * GWEI
    with pytest.raises(FeeCeilingError) as refused:
        _send(contract)
    assert str(refused.value) == _refusal("520", "604", "600", THE_VARIABLE)
    assert len(chain.sent) == 1


def test_the_environment_variable_is_read_at_each_send(monkeypatch):
    chain = _Chain(80002, 430 * GWEI)
    contract = _contract(chain)
    with pytest.raises(FeeCeilingError) as refused:
        _send(contract)
    assert str(refused.value) == _refusal("430", "505", "500", THE_DEFAULT)
    monkeypatch.setenv(VARIABLE, "600")
    _send(contract)
    monkeypatch.setenv(VARIABLE, "504")
    with pytest.raises(FeeCeilingError) as refused:
        _send(contract)
    assert str(refused.value) == _refusal("430", "505", "504", THE_VARIABLE)
    monkeypatch.delenv(VARIABLE)
    with pytest.raises(FeeCeilingError) as refused:
        _send(contract)
    assert str(refused.value) == _refusal("430", "505", "500", THE_DEFAULT)
    assert len(chain.sent) == 1


def test_an_empty_environment_variable_leaves_the_networks_default(monkeypatch):
    monkeypatch.setenv(VARIABLE, "")
    chain = _Chain(80002, 425 * GWEI, 426 * GWEI)
    contract = _contract(chain)
    _send(contract)
    with pytest.raises(FeeCeilingError) as refused:
        _send(contract)
    assert str(refused.value) == REFUSED_AT_426


@pytest.mark.parametrize("value", ["abc", "0", "000", "-5", "+500", "1.5", "5e2", "0x1f4", "500 gwei", " 500",
                                   "500 ", "5_00", "\N{ARABIC-INDIC DIGIT FIVE}00"], ids=ascii)
def test_a_variable_that_holds_no_positive_whole_number_of_gwei_refuses_the_send(monkeypatch, value):
    monkeypatch.setenv(VARIABLE, value)
    # A base fee the network's default admits.
    chain = _Chain(80002, 100 * GWEI)
    with pytest.raises(FeeCeilingError) as refused:
        _send(_contract(chain))
    assert str(refused.value) == _unusable(value)
    # The head, the gas estimate and the latest block are read: nothing is signed or sent.
    assert chain.requests == REFUSED_SEND
    assert chain.handed == []


@pytest.mark.parametrize("digits", [31, 5000])
def test_a_variable_of_more_than_30_digits_refuses_the_send(monkeypatch, digits):
    # A number of 30 digits is the ceiling: a fee of 1,100,032 gwei, above the network's 500, is sent.
    monkeypatch.setenv(VARIABLE, "9" * 30)
    taken = _Chain(80002, 10 ** 6 * GWEI)
    _send(_contract(taken))
    assert _max_fee(taken.sent[0]) == _fee(10 ** 6 * GWEI)
    # A longer one, at a base fee the network's default admits.
    value = "9" * digits
    monkeypatch.setenv(VARIABLE, value)
    chain = _Chain(80002, 100 * GWEI)
    with pytest.raises(FeeCeilingError) as refused:
        _send(_contract(chain))
    assert str(refused.value) == _unusable(value)
    # The head, the gas estimate and the latest block are read: nothing is signed or sent.
    assert chain.requests == REFUSED_SEND
    assert chain.handed == []


def test_a_runner_connects_under_a_variable_that_holds_no_ceiling_and_its_first_send_is_refused(monkeypatch):
    monkeypatch.setenv(VARIABLE, "abc")
    chain = _Chain(80002, 100 * GWEI)
    runner = _connect(monkeypatch, EthernityCloudRunner(*FEE_NETWORK, contracts=GIVEN), chain)
    assert chain.requests == []
    with pytest.raises(FeeCeilingError) as refused:
        _send(runner.contract)
    assert str(refused.value) == _unusable("abc")
    assert chain.handed == []


def test_the_variables_max_fee_per_gas_max_priority_fee_per_gas_and_gas_limit_are_not_read(monkeypatch):
    for name in ("MAX_FEE_PER_GAS", "MAX_PRIORITY_FEE_PER_GAS", "GAS_LIMIT"):
        monkeypatch.setenv(name, "1")
    chain = _Chain(80002, 425 * GWEI, 426 * GWEI)
    contract = _contract(chain)
    _send(contract)
    [raw] = chain.sent
    # The network's priority fee, the fee of a base fee of 425 gwei and the gas of the send: its estimate and a
    # quarter on top.
    priority_fee, max_fee, gas = (int.from_bytes(field, "big") for field in rlp.decode(raw[1:])[2:5])
    assert (priority_fee, max_fee, gas) == (32 * GWEI, 499_500_000_000, ESTIMATE * 5 // 4)
    # A MAX_FEE_PER_GAS above the network's 500 gwei is no ceiling either.
    monkeypatch.setenv("MAX_FEE_PER_GAS", "1000")
    with pytest.raises(FeeCeilingError) as refused:
        _send(contract)
    assert str(refused.value) == REFUSED_AT_426
    assert len(chain.sent) == 1


# ---- the order: the setter, the variable, the table ----

def test_the_setters_ceiling_is_taken_ahead_of_the_environment_variable(monkeypatch):
    monkeypatch.setenv(VARIABLE, "600")
    # A fee of 560 gwei: within the variable's 600, above the setter's 550.
    chain = _Chain(80002, 480 * GWEI)
    runner = EthernityCloudRunner(*FEE_NETWORK, contracts=GIVEN)
    runner.set_max_fee_per_gas(550)
    _connect(monkeypatch, runner, chain)
    with pytest.raises(FeeCeilingError) as refused:
        _send(runner.contract)
    assert str(refused.value) == _refusal("480", "560", "550", THE_SETTER)
    # Above the variable's 300, within the setter's 700.
    monkeypatch.setenv(VARIABLE, "300")
    runner.set_max_fee_per_gas(700)
    _send(runner.contract)
    assert _max_fee(chain.sent[0]) == 560 * GWEI


def test_the_environment_variable_is_taken_ahead_of_the_networks_default(monkeypatch):
    # A fee of 308.1 gwei, within the network's 500.
    chain = _Chain(80002, 251 * GWEI)
    contract = _contract(chain)
    monkeypatch.setenv(VARIABLE, "308")
    with pytest.raises(FeeCeilingError) as refused:
        _send(contract)
    assert str(refused.value) == _refusal("251", "308.1", "308", THE_VARIABLE)
    monkeypatch.setenv(VARIABLE, "309")
    _send(contract)
    assert _max_fee(chain.sent[0]) == 308_100_000_000


def test_a_variable_that_holds_no_ceiling_is_not_read_where_the_setter_gave_one(monkeypatch):
    monkeypatch.setenv(VARIABLE, "abc")
    chain = _Chain(80002, 430 * GWEI)
    runner = EthernityCloudRunner(*FEE_NETWORK, contracts=GIVEN)
    runner.set_max_fee_per_gas(600)
    _connect(monkeypatch, runner, chain)
    _send(runner.contract)
    assert _max_fee(chain.sent[0]) == 505 * GWEI


def test_a_ceiling_above_every_amount_of_wei_a_transaction_holds_refuses_nothing():
    # 10**80 gwei is more than the 2**256 - 1 wei a fee field holds.
    chain = _Chain(80002, 10 ** 6 * GWEI)
    runner = _holding(chain)
    runner.set_max_fee_per_gas(10 ** 80)
    _send(runner.contract)
    assert [_max_fee(raw) for raw in chain.sent] == [_fee(10 ** 6 * GWEI)]


# ---- a network without EIP1559 ----

def test_a_network_without_eip1559_sends_the_same_transaction_whatever_the_setter_and_the_variable(monkeypatch):
    plain = _Chain(8995)
    _send(_contract(plain, BLOXBERG_TESTNET))
    nonce, gas_price = (int.from_bytes(field, "big") for field in rlp.decode(plain.sent[0])[:2])
    assert (nonce, gas_price) == (NONCE, 2_000_000)
    # With a ceiling from the setter and one in the variable.
    monkeypatch.setenv(VARIABLE, "1")
    ruled = _Chain(8995)
    runner = EthernityCloudRunner(*BLOXBERG_TESTNET)
    runner.set_max_fee_per_gas(1)
    _connect(monkeypatch, runner, ruled)
    _send(runner.contract)
    # With a variable that holds no ceiling.
    monkeypatch.setenv(VARIABLE, "abc")
    unusable = _Chain(8995)
    _send(_contract(unusable, BLOXBERG_TESTNET))
    assert ruled.sent == unusable.sent == plain.sent
    assert ruled.requests == unusable.requests == plain.requests == LEGACY_SEND


def test_a_network_without_eip1559_sends_at_a_gas_price_above_the_setters_and_the_variables_ceiling(monkeypatch):
    # A gas price of 3 gwei, above the 2 gwei the setter gives and the 1 gwei the variable holds.
    monkeypatch.setattr(ECNetwork.BLOXBERG.TESTNET, "GAS_PRICE", 3 * GWEI)
    monkeypatch.setenv(VARIABLE, "1")
    by_variable = _Chain(8995)
    _send(_contract(by_variable, BLOXBERG_TESTNET))
    by_setter = _Chain(8995)
    runner = EthernityCloudRunner(*BLOXBERG_TESTNET)
    runner.set_max_fee_per_gas(2)
    _connect(monkeypatch, runner, by_setter)
    _send(runner.contract)
    for chain in (by_variable, by_setter):
        nonce, gas_price = (int.from_bytes(field, "big") for field in rlp.decode(chain.sent[0])[:2])
        assert (nonce, gas_price) == (NONCE, 3 * GWEI)
        assert chain.requests == LEGACY_SEND


# ---- the refusal ----

def test_the_refusal_is_an_exception_of_its_own_named_by_the_errors_module_and_the_runner_module():
    assert FeeCeilingError.__bases__ == (Exception,)
    assert "FeeCeilingError" in errors_module.__all__
    assert runner_module.FeeCeilingError is FeeCeilingError


@pytest.mark.parametrize("setter, variable, ceiling, source", [
    (None, None, "500", THE_DEFAULT),
    (None, "650", "650", THE_VARIABLE),
    (690, "650", "690", THE_SETTER),
], ids=["default", "variable", "setter"])
def test_the_refusal_states_the_base_fee_the_fee_computed_the_ceiling_and_what_set_it(monkeypatch, setter, variable,
                                                                                      ceiling, source):
    if variable is not None:
        monkeypatch.setenv(VARIABLE, variable)
    chain = _Chain(80002, 600_250_000_000)
    runner = _holding(chain)
    if setter is not None:
        runner.set_max_fee_per_gas(setter)
    with pytest.raises(FeeCeilingError) as refused:
        _send(runner.contract)
    assert str(refused.value) == (
        "The network's base fee is 600.25 gwei; the maxFeePerGas computed for the transaction, 692.275 gwei (the "
        f"base fee plus 10 %, plus the priority fee of 32 gwei), is above the fee ceiling of {ceiling} gwei "
        f"({source}), so the transaction was not sent. To send at this fee, raise the ceiling with "
        "EthernityCloudRunner.set_max_fee_per_gas(gwei) or, where that was not called, with the environment "
        "variable ECLD_MAX_FEE_PER_GAS (a whole number of gwei).")
    assert chain.handed == []


# The calls a run's sends make (sends.Sender), by the purpose they serve.
RUN_SENDS = {
    "the faucet draw": lambda contract: contract.token_contract.functions.faucet(),
    "the token's approval": lambda contract: contract.token_contract.functions.approve(GIVEN["pox"], 1),
    "the approval of an order": lambda contract: contract.pox_contract.functions._approveOrder(9),
    "the rejection of an order": lambda contract: contract.pox_contract.functions.rejectOrder(9),
    "the cancel of a request": lambda contract: contract.pox_contract.functions._cancelDORequest(7),
}


@pytest.mark.parametrize("call", list(RUN_SENDS.values()), ids=list(RUN_SENDS))
def test_every_send_of_a_run_is_checked_against_the_ceiling_before_it_is_signed(call):
    sent_at = _Chain(80002, 425 * GWEI)
    contract = _contract(sent_at)
    landed = Sender(contract, lambda text: None, clock=Clock()).send(
        Send("the send", lambda: call(contract), lambda block: True))
    assert landed.receipt is not None and _max_fee(sent_at.sent[0]) == 499_500_000_000
    refused_at = _Chain(80002, 426 * GWEI)
    contract = _contract(refused_at)
    with pytest.raises(FeeCeilingError) as refused:
        Sender(contract, lambda text: None, clock=Clock()).send(
            Send("the send", lambda: call(contract), lambda block: True))
    assert str(refused.value) == REFUSED_AT_426
    # The gas is estimated and the fee computed: nothing is signed or sent.
    assert "eth_sendRawTransaction" not in refused_at.requests and refused_at.sent == []


def test_a_send_whose_hand_over_timed_out_hands_the_same_transaction_over_again():
    """The answer to the first hand-over did not come within the read timeout: the node may hold the
    transaction. While the send is pending the chain's base fee is 426 gwei, whose fee the ceiling refuses: the
    same signed bytes go to the node again, and no transaction is signed at that base fee."""
    chain = _Chain(80002, 100 * GWEI, 426 * GWEI, send_failures=[Timeout("read timed out")])
    landed = _send(_contract(chain))
    assert len(chain.handed) == 2 and chain.handed[0] == chain.handed[1]
    assert len(chain.sent) == 1 and _max_fee(chain.sent[0]) == _fee(100 * GWEI)
    assert landed.transaction_hash == _hash(chain.sent[0])


# ---- a run: the faucet draw, the token's approval, the request, the order and the cancel ----

def _paying_world(monkeypatch, base_fee=426 * GWEI, **kwargs):
    """The world of test_request_flow.py (its Kubo API, a node that places an order once the request is on
    chain) whose bloxberg testnet entry has Polygon Amoy's fees, and whose blocks carry `base_fee`."""
    for name, value in (("EIP1559", True), ("MAX_FEE_PER_GAS", 500), ("MAX_PRIORITY_FEE_PER_GAS", 32),
                        ("GAS_PRICE_MEASURE", "gwei")):
        monkeypatch.setattr(ECNetwork.BLOXBERG.TESTNET, name, value)
    w = flow._world(monkeypatch, base_fee=base_fee, **kwargs)
    return w


@pytest.fixture
def keys(monkeypatch, tmp_path):
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))


@pytest.mark.parametrize("funds", [{"balance": 0}, {"allowance": 0}, {"allowance": 10 ** 22}],
                         ids=["the faucet draw", "the token's approval", "the request"])
def test_a_run_whose_first_send_is_refused_ends_at_once_with_the_refusal(monkeypatch, keys, funds):
    """The first send of the run is the faucet draw (a wallet of no token), the token's approval (no
    allowance) or the request (an allowance that covers the escrow)."""
    w = _paying_world(monkeypatch, **funds)
    state = flow._run(w)
    assert (state["status"], state["progress"]) == ("ERROR", "FINISHED")
    assert state["last_error"] == REFUSED_AT_426
    assert state["processed_events"] == []
    assert w.chain.sent == [] and w.pox.requests == []


def test_an_order_approval_goes_out_under_a_ceiling_raised_between_its_tries(monkeypatch, keys, caplog):
    w = _paying_world(monkeypatch, base_fee=100 * GWEI, allowance=10 ** 22)
    original_place, rose = w.pox.place, []

    def placed_as_the_fee_rises(context, node, request_id):
        # The block of the order's placement carries a base fee of 426 gwei.
        rose.append(w.clock.now)
        w.chain.base_fee = 426 * GWEI
        return original_place(context, node, request_id)

    def ceiling_raised(now):
        # The ceiling is raised 30 s after the placement.
        if rose and now - rose[0] >= 30 and w.runner.contract.max_fee_per_gas is None:
            w.runner.set_max_fee_per_gas(501)

    w.pox.place = placed_as_the_fee_rises
    w.clock.waits.append(ceiling_raised)
    caplog.set_level("WARNING", logger="ethernity_cloud_runner_py.runner")
    w.runner.set_log_level("WARNING")
    assert flow._run(w)["status"] == "SUCCESS"
    refusals = [message for message in caplog.messages if "was not sent" in message]
    assert refusals and all(REFUSED_AT_426 in message for message in refusals)
    assert flow._sends(w) == ["addDORequestV2", "_approveOrder"]
    approval = w.chain.transactions[list(dict.fromkeys(w.chain.sent))[-1]]
    assert approval["max_fee"] == _fee(426 * GWEI) == 500_600_000_000


def test_a_refused_rejection_ends_the_run_with_the_refusal_and_names_the_request(monkeypatch, keys):
    w = _paying_world(monkeypatch, base_fee=100 * GWEI, allowance=10 ** 22)
    original_place = w.pox.place

    def placed_with_a_long_start(context, node, request_id):
        # The order declares a start time-out of the request's whole hour: it is to be rejected.
        answer = original_place(context, node, request_id)
        w.pox.orders[-1]["start_timeout"] = 3600
        w.chain.base_fee = 426 * GWEI
        return answer

    w.pox.place = placed_with_a_long_start
    state = flow._run(w)
    assert state["last_error"] == REFUSED_AT_426 + " Request 0 holds its escrow: " + runner_module.RECOVER_TASK
    assert "attach_session" not in state["last_error"]
    assert flow._sends(w) == ["addDORequestV2"] and w.pox.orders[0]["status"] == 0


def test_a_refused_cancel_ends_the_run_with_the_refusal_and_names_the_request(monkeypatch, keys):
    w = _paying_world(monkeypatch, base_fee=100 * GWEI, allowance=10 ** 22, place=False)
    w.runner.set_order_wait(60)

    def fee_rises(now):
        if w.pox.requests and w.chain.base_fee == 100 * GWEI:
            w.chain.base_fee = 426 * GWEI

    w.clock.waits.append(fee_rises)
    state = flow._run(w)
    assert state["last_error"] == REFUSED_AT_426 + " Request 0 holds its escrow: " + runner_module.RECOVER_TASK
    assert w.pox.requests[0]["status"] == 0


# ---- a session ----

def test_a_session_whose_request_is_refused_raises_the_refusal(monkeypatch, keys):
    w = _paying_world(monkeypatch, allowance=10 ** 22)
    with pytest.raises(FeeCeilingError) as refused:
        w.runner.run_session(flow.RESOURCES, flow.SECURELOCK, "v3", flow.CODE)
    assert str(refused.value) == REFUSED_AT_426
    assert w.runner.is_running() is False
    assert w.chain.sent == []


def test_a_session_whose_refused_cancel_ends_its_wait_raises_a_request_error_that_names_the_request(monkeypatch,
                                                                                                  keys):
    """No node places an order on the session's request, and the fee ceiling refuses its cancel: run_session()
    raises a RequestError of the request, the refusal's text and where the escrow is, the refusal its cause;
    the state is ERROR with that text."""
    w = _paying_world(monkeypatch, base_fee=100 * GWEI, allowance=10 ** 22, place=False)
    w.runner.set_order_wait(60)

    def fee_rises(now):
        if w.pox.requests and w.chain.base_fee == 100 * GWEI:
            w.chain.base_fee = 426 * GWEI

    w.clock.waits.append(fee_rises)
    with pytest.raises(runner_module.RequestError) as raised:
        w.runner.run_session(flow.RESOURCES, flow.SECURELOCK, "v3", flow.CODE)
    assert str(raised.value) == REFUSED_AT_426 + " Request 0 holds its escrow: " + runner_module.RECOVER
    assert "attach_task" not in str(raised.value)
    assert (raised.value.do_request_id, raised.value.order_id) == (0, None)
    assert isinstance(raised.value.__cause__, FeeCeilingError) and str(raised.value.__cause__) == REFUSED_AT_426
    assert w.pox.requests[0]["status"] == 0 and flow._sends(w) == ["addDORequestV2"]
    state = w.runner.get_state()
    assert (state["status"], state["last_error"]) == ("ERROR", str(raised.value))


def test_a_session_input_and_a_close_that_are_refused_are_raised_and_leave_the_session_as_it_was(monkeypatch):
    """A started session over the stand-in chain (session_world.py), its network's fees EIP-1559's, the base
    fee 426 gwei and the ceiling set at 1 gwei: neither the input's row nor the close row is signed or sent."""
    w = session_world(monkeypatch, spec("session-rows.json"),
                      spec("capability-record.json")["trustedzoneKey"]["publicKeyPem"],
                      key_set=KeySet(1, hexbytes(spec("key-set.json")["vectors"]["images"]["trustedzone"]["publicKey"])))
    w.start()
    w.mine()
    monkeypatch.setattr(ECNetwork.BLOXBERG.TESTNET, "EIP1559", True)
    w.chain.base_fee = 426 * GWEI
    w.mine()
    w.runner.set_max_fee_per_gas(1)
    for send in (lambda: w.session.send_input("hello"), lambda: w.session.close(wait=False)):
        with pytest.raises(FeeCeilingError) as refused:
            send()
        assert str(refused.value).startswith("The network's base fee is 426 gwei;")
    assert input_rows(w) == [] and w.chain.sent == []
    status = w.session.get_status()
    assert (status["session_status"], status["inputs"]) == (1, 0)
