from typing import Any

from eth_utils.address import to_checksum_address
from web3 import Web3
from web3.contract.contract import Contract
from web3.middleware import ExtraDataToPOAMiddleware

from ...contract.abi.poxAbi import REGISTRY_ABI
from ...enums import network_entry
from ...rpc import rpc_provider


class ImageRegistryContract:
    """The image registry of a network's PoX: the ECImageRegistryV4 at
    `address`, the PoX's imageRegistryAddress()."""

    def __init__(self, network_name: str, network_type: str, address: str, signer: Any = None,
                 request_kwargs=None):
        self.signer = signer
        self.network_config = network_entry(network_name, network_type)
        self.provider = Web3(rpc_provider(self.network_config.RPC_URL, request_kwargs))
        if self.network_config.MIDDLEWARE == "POA":
            self.provider.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
        self.contract = self.provider.eth.contract(address=to_checksum_address(address), abi=REGISTRY_ABI)

    def get_signer(self) -> Any:
        return self.signer

    def get_contract(self) -> Contract:
        return self.contract

    def get_provider(self) -> Web3:
        return self.provider

    def get_enclave_details_v3(self, secureLockImage: str, trustedZoneImage: str = "") -> list:
        """[the securelock image's hash, the trustedzone's certificate, the
        compose's hash, the trustedzone image's hash], read from the newest
        certified image of each name at the protocol version "v3", under
        which the registry keeps every image's latest pointer; an image that
        is its own trustedzone gives its hash twice. A read that fails, the
        registry's "Image not found" among them, is raised."""
        PROTOCOL_VERSION = "v3"
        functions = self.contract.functions
        if not trustedZoneImage or secureLockImage == trustedZoneImage:
            details = functions.getLatestTrustedZoneImageCertPublicKey(secureLockImage, PROTOCOL_VERSION).call()
            return [details[0], details[1], details[2], details[0]]
        trustedzone = functions.getLatestTrustedZoneImageCertPublicKey(trustedZoneImage, PROTOCOL_VERSION).call()
        image = functions.getLatestImageVersionPublicKey(secureLockImage, PROTOCOL_VERSION).call()
        return [image[0], trustedzone[1], image[2], trustedzone[0]]
