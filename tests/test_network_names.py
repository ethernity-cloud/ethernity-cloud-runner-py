"""The network table, held by value: the PoX 2.0 networks alone, every field
of every ECNetwork entry, the PoX and the token of the bloxberg testnet's
deployment, None on every other entry, the figures held to pox-smart-contract-
litvm at SPEC_COMMIT (result-fields.json v6.run, contract-blocks.json
networks and readingDepth), the default trustedzones, the words of the PoX
1.x networks, a deployment's contracts given to the runner, the esrAbi
address table, ipfs.INTAKE_NETWORKS and what the runner derives from an entry
(its intake key, is_unsafe, its default trustedzone and its Enclave State
Registry). No chain: the runners are constructed without a key, and the ones
that connect have a provider that answers nothing."""
import pytest
from web3 import Web3

from ethernity_cloud_runner_py import ipfs
from ethernity_cloud_runner_py.contract.abi.esrAbi import contract as esr_abi
from ethernity_cloud_runner_py.contract.operation.esrContract import ESRContract
from ethernity_cloud_runner_py.contract.operation.protocolContract import deployment
from ethernity_cloud_runner_py.enums import (ECNetwork, POX10_NETWORKS, POX10_PACKAGE, UNSAFE_NETWORK_SUFFIX,
                                             UNSAFE_TRUSTEDZONE_SUFFIX, network_entry)
from ethernity_cloud_runner_py.runner import EthernityCloudRunner
from litvm_spec import SPEC_COMMIT, spec_or_skip

# The network names and, under each, its types, in the order ECNetwork defines them.
NETWORKS = {
    "BLOXBERG": ["TESTNET", "TESTNET_UNSAFE"],
    "POLYGON": ["AMOY", "AMOY_UNSAFE"],
    "IOTEX": ["TESTNET"],
    "ETHEREUM": ["SEPOLIA", "SEPOLIA_UNSAFE"],
    "LITVM": ["LITEFORGE", "LITEFORGE_UNSAFE"],
}
# The PoX and the token of the bloxberg testnet's PoX 2.0 deployment of 2026-12-22.
BLOXBERG_POX = "0x692De5b4AB4f782a97CCBf795903824710D4DB71"
BLOXBERG_TOKEN = "0x02882F03097fE8cD31afbdFbB5D72a498B41112c"

BLOXBERG_TESTNET = {
    "PROTOCOL_ADDRESS": BLOXBERG_POX, "TOKEN_ADDRESS": BLOXBERG_TOKEN, "TOKEN_NAME": "tETNY",
    "RPC_URL": "https://bloxberg.ethernity.cloud", "CHAIN_ID": 8995, "MIDDLEWARE": "POA", "BLOCK_TIME": 5,
    "GAS_PRICE_MEASURE": "wei", "EIP1559": False, "GAS_PRICE": 2000000, "MAX_FEE_PER_GAS": 0,
    "MAX_PRIORITY_FEE_PER_GAS": 0, "TRUSTEDZONE_IMAGE": "etny-pynithy-testnet-pox20",
    "SPEC_NAME": "bloxberg_testnet", "CONTRACT_BLOCKS": "own", "RUN_ALLOWANCE": (600, 10), "READING_DEPTH": 8,
}
POLYGON_AMOY = {
    "PROTOCOL_ADDRESS": None, "TOKEN_ADDRESS": None, "TOKEN_NAME": "tECLD", "TOKEN_FAUCET_BELOW": 100,
    "RPC_URL": "https://polygon-amoy-bor-rpc.publicnode.com", "CHAIN_ID": 80002, "MIDDLEWARE": "POA",
    "BLOCK_TIME": 2, "GAS_PRICE_MEASURE": "gwei", "EIP1559": True, "GAS_PRICE": 0, "MAX_FEE_PER_GAS": 500,
    "MAX_PRIORITY_FEE_PER_GAS": 32, "TRUSTEDZONE_IMAGE": "ecld-pynithy-amoy-pox20", "SPEC_NAME": "amoy",
    "CONTRACT_BLOCKS": "own", "RUN_ALLOWANCE": (360, 180), "READING_DEPTH": "finalized",
}
IOTEX_TESTNET = {
    "PROTOCOL_ADDRESS": None, "TOKEN_ADDRESS": None, "TOKEN_NAME": "tECLD",
    "RPC_URL": "https://babel-api.testnet.iotex.io", "CHAIN_ID": 4690, "MIDDLEWARE": None, "BLOCK_TIME": 5,
    "GAS_PRICE_MEASURE": "gwei", "EIP1559": True, "GAS_PRICE": 0, "MAX_FEE_PER_GAS": 1500,
    "MAX_PRIORITY_FEE_PER_GAS": 1, "TRUSTEDZONE_IMAGE": "ecld-pynithy-iotex-testnet-pox20", "SPEC_NAME": None,
    "CONTRACT_BLOCKS": "own", "RUN_ALLOWANCE": (360, 0), "READING_DEPTH": "finalized",
}
ETHEREUM_SEPOLIA = {
    "PROTOCOL_ADDRESS": None, "TOKEN_ADDRESS": None, "TOKEN_NAME": "tECLD",
    "RPC_URL": "https://ethereum-sepolia-rpc.publicnode.com", "CHAIN_ID": 11155111, "MIDDLEWARE": None,
    "BLOCK_TIME": 30, "GAS_PRICE_MEASURE": "gwei", "EIP1559": True, "GAS_PRICE": 0, "MAX_FEE_PER_GAS": 15,
    "MAX_PRIORITY_FEE_PER_GAS": 1, "TRUSTEDZONE_IMAGE": "ecld-pynithy-ethereum-sepolia-pox20",
    "SPEC_NAME": "sepolia", "CONTRACT_BLOCKS": "own", "RUN_ALLOWANCE": (360, 20), "READING_DEPTH": "finalized",
}
LITVM_LITEFORGE = {
    "PROTOCOL_ADDRESS": None, "TOKEN_ADDRESS": None, "TOKEN_NAME": "tECLD",
    "RPC_URL": "https://rpc.testnet.liteforge.zeeve.net/", "CHAIN_ID": 4441, "MIDDLEWARE": None, "BLOCK_TIME": 1,
    "GAS_PRICE_MEASURE": "gwei", "EIP1559": True, "GAS_PRICE": 0, "MAX_FEE_PER_GAS": 2,
    "MAX_PRIORITY_FEE_PER_GAS": 0, "TRUSTEDZONE_IMAGE": "ecld-pynithy-litvm-testnet-pox20",
    "SPEC_NAME": "litvm_liteforge", "CONTRACT_BLOCKS": "parent", "RUN_ALLOWANCE": (360, 0), "READING_DEPTH": 8,
}


def _twin(entry, **changes):
    """An -unsafe twin's fields: its chain's, with its own trustedzone."""
    return dict(entry, TRUSTEDZONE_IMAGE=entry["TRUSTEDZONE_IMAGE"] + "-unsafe", **changes)


TABLE = {
    ("BLOXBERG", "TESTNET"): BLOXBERG_TESTNET,
    ("BLOXBERG", "TESTNET_UNSAFE"): _twin(BLOXBERG_TESTNET, PROTOCOL_ADDRESS=None, TOKEN_ADDRESS=None),
    ("POLYGON", "AMOY"): POLYGON_AMOY,
    ("POLYGON", "AMOY_UNSAFE"): _twin(POLYGON_AMOY),
    ("IOTEX", "TESTNET"): IOTEX_TESTNET,
    ("ETHEREUM", "SEPOLIA"): ETHEREUM_SEPOLIA,
    ("ETHEREUM", "SEPOLIA_UNSAFE"): _twin(ETHEREUM_SEPOLIA),
    ("LITVM", "LITEFORGE"): LITVM_LITEFORGE,
    ("LITVM", "LITEFORGE_UNSAFE"): _twin(LITVM_LITEFORGE),
}

BLOXBERG_TESTNET_ESR = "0x0Ea1728EAE108FD3B9340ae91451348E2Cc6b4E4"
LITVM_ESR = "0x709052Fe77Af543d3d9FE2Ac06a15c635c8D4Be5"
SEPOLIA_ESR = "0x9927809B61122B2af3f3b3A3303875e0687b8eE3"
AMOY_ESR = "0x1DC58496ed1cA66FD1E0b51fA28A9E7451970843"
# The address entries of the esrAbi table.
ESR_TABLE = {
    "address_bloxberg": "0x4Bf5cDE3BFD73dd10B707f8B123Ba631D2EBEAD2",
    "address_bloxberg_testnet": BLOXBERG_TESTNET_ESR,
    "address_bloxberg_testnet_unsafe": BLOXBERG_TESTNET_ESR,
    "address_bloxberg_testnet_pox10": BLOXBERG_TESTNET_ESR,
    "address_litvm_liteforge": LITVM_ESR,
    "address_litvm_liteforge_unsafe": LITVM_ESR,
    "address_ethereum_sepolia": SEPOLIA_ESR,
    "address_ethereum_sepolia_unsafe": SEPOLIA_ESR,
    "address_polygon_amoy": AMOY_ESR,
    "address_polygon_amoy_unsafe": AMOY_ESR,
}

# The networks the bootnode's payload intake serves, by their intake key.
INTAKE_NETWORKS = ("bloxberg_testnet", "bloxberg_testnet_unsafe", "polygon_amoy", "polygon_amoy_unsafe",
                   "litvm_liteforge", "litvm_liteforge_unsafe", "ethereum_sepolia", "ethereum_sepolia_unsafe")

# What the runner derives from each entry: its intake key, is_unsafe() and the Enclave State Registry its
# free ESR reads go to (None: the network has none).
DERIVED = {
    ("BLOXBERG", "TESTNET"): ("bloxberg_testnet", False, BLOXBERG_TESTNET_ESR),
    ("BLOXBERG", "TESTNET_UNSAFE"): ("bloxberg_testnet_unsafe", True, BLOXBERG_TESTNET_ESR),
    ("POLYGON", "AMOY"): ("polygon_amoy", False, AMOY_ESR),
    ("POLYGON", "AMOY_UNSAFE"): ("polygon_amoy_unsafe", True, AMOY_ESR),
    ("IOTEX", "TESTNET"): ("iotex_testnet", False, None),
    ("ETHEREUM", "SEPOLIA"): ("ethereum_sepolia", False, SEPOLIA_ESR),
    ("ETHEREUM", "SEPOLIA_UNSAFE"): ("ethereum_sepolia_unsafe", True, SEPOLIA_ESR),
    ("LITVM", "LITEFORGE"): ("litvm_liteforge", False, LITVM_ESR),
    ("LITVM", "LITEFORGE_UNSAFE"): ("litvm_liteforge_unsafe", True, LITVM_ESR),
}

ENTRIES = pytest.mark.parametrize("network_name, network_type", list(TABLE),
                                  ids=[f"{name} {kind}" for name, kind in TABLE])
GIVEN = {"pox": Web3.to_checksum_address("0x" + "b1" * 20), "token": Web3.to_checksum_address("0x" + "c1" * 20)}


def _defined(holder):
    """The names `holder`'s class body defines, in its order, without the dunder ones."""
    return [name for name in vars(holder) if not name.startswith("_")]


def _fields(entry):
    """Every field of a table entry, those of the entry it extends included."""
    return {name: getattr(entry, name) for name in dir(entry) if name.isupper()}


def test_the_networks_and_their_types():
    assert _defined(ECNetwork) == list(NETWORKS)
    for network_name, types in NETWORKS.items():
        assert _defined(getattr(ECNetwork, network_name)) == types, network_name


def test_the_tables_of_this_file_name_the_same_entries():
    entries = [(network_name, kind) for network_name, types in NETWORKS.items() for kind in types]
    assert list(TABLE) == entries
    assert list(DERIVED) == entries


@ENTRIES
def test_every_field_of_the_entry(network_name, network_type):
    entry = getattr(getattr(ECNetwork, network_name), network_type)
    assert _fields(entry) == TABLE[(network_name, network_type)]


def test_the_bloxberg_testnet_alone_holds_a_deployment():
    held = [network for network in TABLE if TABLE[network]["PROTOCOL_ADDRESS"] is not None]
    assert held == [("BLOXBERG", "TESTNET")]
    assert deployment("BLOXBERG", "TESTNET") == (BLOXBERG_POX, BLOXBERG_TOKEN)


@ENTRIES
def test_the_run_allowance_is_result_fields_row_of_the_network(network_name, network_type):
    run = spec_or_skip("result-fields.json", SPEC_COMMIT)["v6"]["run"]
    entry = network_entry(network_name, network_type)
    row = next((r for r in run["networks"] if r["network"] == entry.SPEC_NAME), run["unlisted"])
    assert entry.RUN_ALLOWANCE == (row["allowanceSeconds"], row["allowanceBlocks"])


@ENTRIES
def test_the_contract_blocks_and_the_reading_depth_are_contract_blocks_json(network_name, network_type):
    blocks = spec_or_skip("contract-blocks.json", SPEC_COMMIT)
    entry = network_entry(network_name, network_type)
    assert entry.CONTRACT_BLOCKS == blocks["networks"].get(entry.SPEC_NAME, "own")
    assert entry.READING_DEPTH == blocks["readingDepth"].get(entry.SPEC_NAME, "finalized")


def test_the_spec_names_are_the_gas_tables():
    networks = spec_or_skip("gas-table.json", SPEC_COMMIT)["networks"]
    for network in TABLE:
        name = network_entry(*network).SPEC_NAME
        assert name is None or name in networks, network
    assert network_entry("IOTEX", "TESTNET").SPEC_NAME is None


@ENTRIES
def test_the_default_trustedzone_names_the_pox_2_0_line(network_name, network_type):
    image = network_entry(network_name, network_type).TRUSTEDZONE_IMAGE
    if network_type.endswith(UNSAFE_NETWORK_SUFFIX):
        twin = network_entry(network_name, network_type[:-len(UNSAFE_NETWORK_SUFFIX)])
        assert image == twin.TRUSTEDZONE_IMAGE + UNSAFE_TRUSTEDZONE_SUFFIX
    else:
        assert image.endswith("-pox20")


@pytest.mark.parametrize("network_name, network_type", sorted(POX10_NETWORKS))
def test_a_word_of_the_pox_1_x_networks_names_the_package_that_serves_it(network_name, network_type):
    with pytest.raises(ValueError) as refusal:
        EthernityCloudRunner(network_name, network_type)
    assert str(refusal.value) == (f"{network_name} {network_type} is a network of the PoX 1.x contracts, which "
                                  f"this release does not serve: {POX10_PACKAGE} installs the release that does.")
    assert POX10_PACKAGE == 'pip install "ethernity-cloud-runner-py<2"'


@pytest.mark.parametrize("network", [n for n in TABLE if TABLE[n]["PROTOCOL_ADDRESS"] is None],
                         ids=[f"{n[0]} {n[1]}" for n in TABLE if TABLE[n]["PROTOCOL_ADDRESS"] is None])
def test_a_network_without_a_deployment_takes_no_connection_and_reads_nothing(network, monkeypatch):
    asked = []
    monkeypatch.setattr(Web3.HTTPProvider, "make_request", lambda self, method, params: asked.append(method))
    runner = EthernityCloudRunner(*network)
    runner.set_private_key("0x" + "11" * 32)
    with pytest.raises(ValueError) as refusal:
        runner.connect()
    assert str(refusal.value).startswith(f"This release holds no PoX 2.0 contract of {network[0]} {network[1]}.")
    assert runner.contract is None
    assert asked == []


def test_the_contracts_given_are_the_runners():
    runner = EthernityCloudRunner("POLYGON", "AMOY", contracts=GIVEN)
    runner.set_private_key("0x" + "11" * 32)
    contract = runner._protocol_contract("POLYGON", "AMOY", runner.signer, runner.contracts)
    assert (contract.get_protocol_address(), contract.get_token_address()) == (GIVEN["pox"], GIVEN["token"])
    assert contract.pox_contract.address == GIVEN["pox"]
    assert contract.token_contract.address == GIVEN["token"]


@pytest.mark.parametrize("contracts", [{"pox": GIVEN["pox"]}, {"token": GIVEN["token"]},
                                       dict(GIVEN, broker=GIVEN["pox"]), {"pox": "0x12", "token": GIVEN["token"]}],
                         ids=["no token", "no pox", "another key", "no address"])
def test_contracts_of_another_form_are_refused(contracts):
    with pytest.raises(ValueError, match="contracts"):
        EthernityCloudRunner("POLYGON", "AMOY", contracts=contracts)


def test_the_esr_address_table():
    assert {key: value for key, value in esr_abi.items() if key != "abi"} == ESR_TABLE


def test_the_intake_networks():
    assert ipfs.INTAKE_NETWORKS == INTAKE_NETWORKS
    assert ipfs.PUBLIC_INTAKE == "https://ipfs.ethernity.cloud"


def test_the_unsafe_suffixes():
    assert UNSAFE_NETWORK_SUFFIX == "_UNSAFE"
    assert UNSAFE_TRUSTEDZONE_SUFFIX == "-unsafe"


@ENTRIES
def test_what_the_runner_derives_from_the_entry(network_name, network_type):
    intake_key, unsafe, esr = DERIVED[(network_name, network_type)]
    runner = EthernityCloudRunner(network_name, network_type)
    assert (runner.network_name, runner.network_type) == (network_name, network_type)
    assert runner._intake_network() == intake_key
    assert runner.is_unsafe() is unsafe
    assert runner.trustedZoneImage == TABLE[(network_name, network_type)]["TRUSTEDZONE_IMAGE"]
    assert runner.block_time == TABLE[(network_name, network_type)]["BLOCK_TIME"]
    if esr is None:
        with pytest.raises(ValueError, match=f"{network_name}/{network_type}"):
            ESRContract.registry_address_for(network_name, network_type)
    else:
        assert ESRContract.registry_address_for(network_name, network_type) == esr


@ENTRIES
def test_the_names_are_taken_in_any_case(network_name, network_type):
    runner = EthernityCloudRunner(network_name.lower(), network_type.lower())
    assert (runner.network_name, runner.network_type) == (network_name, network_type)
    assert runner.network_config is getattr(getattr(ECNetwork, network_name), network_type)


def test_the_default_network_is_the_bloxberg_testnet():
    runner = EthernityCloudRunner()
    assert (runner.network_name, runner.network_type) == ("BLOXBERG", "TESTNET")


@pytest.mark.parametrize("network_name, network_type, message", [
    ("BLOXBERG", "AMOY", "Invalid network type: AMOY for network BLOXBERG"),
    ("POLYGON", "TESTNET", "Invalid network type: TESTNET for network POLYGON"),
    ("AMOY", "TESTNET", "Invalid network name: AMOY"),
])
def test_a_type_is_taken_under_its_own_network_only(network_name, network_type, message):
    with pytest.raises(ValueError, match=f"^{message}$"):
        EthernityCloudRunner(network_name, network_type)
