"""A connected BLOXBERG TESTNET runner over a stand-in chain
(chain_standin.py) that holds the release's contracts: the token, the PoX,
the pricing, the reader, the matching (where `matching` is true) and its
reader, the image registry with a securelock and a trustedzone certified,
the state registry, and the approvals contract, the validator registry and
the key store the key sets' gate reads. The runner's clock is the test's."""
from types import SimpleNamespace

from eth_account import Account
from web3 import Web3

import ethernity_cloud_runner_py.runner as runner_module
from chain_standin import Chain, Clock, Matching, MatchReader, Pox, Pricing, Reader, Registry, StateRegistry, Token
from ethernity_cloud_runner_py.contract.operation.imageRegistryContract import ImageRegistryContract
from ethernity_cloud_runner_py.contract.operation.protocolContract import protocolContract
from ethernity_cloud_runner_py.enums import ECNetwork
from ethernity_cloud_runner_py.runner import EthernityCloudRunner

KEY = "0x" + "11" * 32
WALLET = Account.from_key(KEY).address
POX = ECNetwork.BLOXBERG.TESTNET.PROTOCOL_ADDRESS
TOKEN = ECNetwork.BLOXBERG.TESTNET.TOKEN_ADDRESS
TRUSTEDZONE = ECNetwork.BLOXBERG.TESTNET.TRUSTEDZONE_IMAGE
SECURELOCK = "my-dapp-securelock"
SECURELOCK_TREE, TRUSTEDZONE_TREE, COMPOSE = "QmSecurelockTree", "QmTrustedzoneTree", "QmSecurelockCompose"
ADDRESSES = {name: Web3.to_checksum_address("0x" + byte * 20) for name, byte in (
    ("image_registry", "e1"), ("state_registry", "e2"), ("approvals", "e3"), ("matching", "e4"), ("pricing", "e5"),
    ("reader", "e6"), ("reservation_broker", "e7"), ("match_reader", "e8"))}


def world(monkeypatch, matching=True, balance=10 ** 22, allowance=0, base_fee=None):
    """The chain, its contracts' models and the connected runner of WALLET; the chain's blocks carry
    `base_fee` where one is given."""
    clock = Clock()
    chain = Chain(clock, base_fee=base_fee)
    token = chain.deploy(TOKEN, Token())
    token.balances[WALLET.lower()] = balance
    token.allowances[(WALLET.lower(), POX.lower())] = allowance
    named = dict(ADDRESSES)
    if not matching:
        named["matching"] = "0x" + "00" * 20
    pox = chain.deploy(POX, Pox(TOKEN, named))
    pox.escrow_wei = None
    pricing = chain.deploy(ADDRESSES["pricing"], Pricing())
    reader = chain.deploy(ADDRESSES["reader"], Reader(pricing, pox=POX))
    match = chain.deploy(ADDRESSES["matching"], Matching(ADDRESSES["match_reader"])) if matching else None
    match_reader = chain.deploy(ADDRESSES["match_reader"], MatchReader()) if matching else None
    registry = chain.deploy(ADDRESSES["image_registry"], Registry())
    registry.images[SECURELOCK] = (SECURELOCK_TREE, "securelock certificate", COMPOSE)
    registry.trustedzones[TRUSTEDZONE] = (TRUSTEDZONE_TREE, "trustedzone certificate", "QmTrustedzoneCompose")
    registry.records[SECURELOCK_TREE] = (3, 0, True, 1, False, 0, b"\x00" * 32, b"\x00" * 32)
    registry.epc[SECURELOCK_TREE] = 1
    pox.publisher[(TRUSTEDZONE, SECURELOCK_TREE)] = (10, 0)
    state_registry = chain.deploy(ADDRESSES["state_registry"], StateRegistry())
    chain.mine()

    class Offline(protocolContract):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.provider.provider = chain.provider()

    class OfflineRegistry(ImageRegistryContract):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.provider.provider = chain.provider()

    monkeypatch.setattr(runner_module, "protocolContract", Offline)
    monkeypatch.setattr(runner_module, "ImageRegistryContract", OfflineRegistry)
    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    runner._clock = clock
    runner.set_private_key(KEY)
    runner.connect()
    chain.every = 5
    return SimpleNamespace(chain=chain, clock=clock, runner=runner, token=token, pox=pox, pricing=pricing,
                           reader=reader, matching=match, match_reader=match_reader, registry=registry,
                           state_registry=state_registry)
