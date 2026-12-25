import os
import re
import threading
from typing import Any, Optional
from eth_account.messages import encode_defunct
from eth_typing import Address
from web3 import Web3
from web3.contract.contract import Contract
from web3.middleware import ExtraDataToPOAMiddleware
from ..abi.poxAbi import POX_ABI, TOKEN_ABI
from ...enums import network_entry
from ...errors import FeeCeilingError, RunEndedError
from ...rpc import rpc_provider

# What a runner is told for a network whose PoX 2.0 contracts it does not
# hold: its table entry records none and no contracts were given.
NO_POX = ("This release holds no PoX 2.0 contract of {network}. EthernityCloudRunner(network_name, network_type, "
          "contracts={{\"pox\": ..., \"token\": ...}}) takes the PoX and the token of a deployment.")


def deployment(network_name: str, network_type: str, contracts: Optional[dict] = None) -> tuple:
    """(PoX, token) of a network: `contracts`' "pox" and "token" where
    given, else the table entry's PROTOCOL_ADDRESS and TOKEN_ADDRESS, each
    in its EIP-55 form. ValueError (NO_POX) where neither names a PoX, and
    for contracts that name a PoX and no token, or an address that is no
    address."""
    entry = network_entry(network_name, network_type)
    network = f"{network_name.upper()} {network_type.upper()}"
    if contracts is not None:
        unknown = sorted(set(contracts) - {"pox", "token"})
        if unknown or not contracts.get("pox") or not contracts.get("token"):
            raise ValueError(f"contracts names the PoX and the token of a deployment of {network}, as "
                             "{\"pox\": <address>, \"token\": <address>}, and nothing else; given "
                             f"{sorted(contracts)}.")
        pox, token = contracts["pox"], contracts["token"]
    else:
        pox, token = entry.PROTOCOL_ADDRESS, entry.TOKEN_ADDRESS
    if pox is None or token is None:
        raise ValueError(NO_POX.format(network=network))
    try:
        return Web3.to_checksum_address(pox), Web3.to_checksum_address(token)
    except ValueError as error:
        raise ValueError(f"contracts of {network}: {pox!r} or {token!r} is no address ({error})") from error

# The environment variable that names the fee ceiling, a positive whole number
# of gwei, where EthernityCloudRunner.set_max_fee_per_gas gave none
# (protocolContract.fee_ceiling).
MAX_FEE_PER_GAS_ENV = "ECLD_MAX_FEE_PER_GAS"


def _gwei(wei: int) -> str:
    """`wei` in gwei as exact decimal text, without trailing zeros."""
    whole, fraction = divmod(wei, 10**9)
    return f"{whole}.{fraction:09d}".rstrip("0").rstrip(".")


class protocolContract:

    def __init__(
        self, signer: Any, network_name="BLOXBERG", network_type="TESTNET", request_kwargs=None,
        max_fee_per_gas=None, contracts: Optional[dict] = None,
    ) -> None:
        """The contracts of a network's PoX 2.0 deployment for `signer`: the
        PoX and the token of `contracts`, else of the table entry
        (deployment, which raises ValueError where neither names them)."""
        self.network_config = network_entry(network_name, network_type)
        self.chain_id = self.network_config.CHAIN_ID
        self.protocol_address, self.token_address = deployment(network_name, network_type, contracts)
        # The fee ceiling EthernityCloudRunner.set_max_fee_per_gas gave, in
        # gwei; None where it gave none (fee_ceiling).
        self.max_fee_per_gas = max_fee_per_gas
        self.max_priority_fee_per_gas = self.network_config.MAX_PRIORITY_FEE_PER_GAS
        self.provider = Web3(rpc_provider(self.network_config.RPC_URL, request_kwargs))
        if self.network_config.MIDDLEWARE == "POA":
            self.provider.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
        self.signer = signer
        # What retire() was given: why this contract sends nothing more. None
        # while it sends.
        self.retired = None
        # Held across the last retirement check of a send and the hand-over of
        # the signed transaction to the node, and by retire(): a send that
        # passed the check is handed over before retire() returns, and one
        # that has not is refused.
        self._send_lock = threading.Lock()
        self.protocol_contract = self.provider.eth.contract(address=self.protocol_address, abi=POX_ABI)
        self.token_contract = self.provider.eth.contract(address=self.token_address, abi=TOKEN_ABI)

    @property
    def pox_contract(self) -> Contract:
        """The PoX's web3 contract, protocol_contract."""
        return self.protocol_contract
    def retire(self, reason: str) -> None:
        """Ends this contract's sends. `reason` says what its runner did (it
        was closed, moved to another network, given another wallet): every
        transaction asked of the contract after it raises
        errors.RunEndedError with that reason and is not sent
        (sends.Sender). A transaction being handed to the node when it is
        called is handed over first: retire() waits for that one request
        (rpc.RPC_REQUEST_MAX_SECONDS at most). The reads go on."""
        with self._send_lock:
            if self.retired is None:
                self.retired = reason
    def _refuse_retired(self, handed_hash: Optional[str] = None) -> None:
        """Raises errors.RunEndedError on a contract retire() ended.
        `handed_hash` is the hash of a transaction handed to the node before
        (sends.Sender._hand_over): the error names it as one the node may
        hold and mine, in its message and its transaction_hash."""
        if self.retired is None:
            return
        stopped = f"{self.retired}, and the protocol contract it held until then sends nothing after that: "
        if handed_hash is None:
            raise RunEndedError(stopped + "the transaction was not sent.")
        raise RunEndedError(
            stopped + f"the transaction {handed_hash}, a hand-over of which to the node went unanswered, is not "
            "handed over again, and the node may hold it and mine it.", transaction_hash=handed_hash)
    def get_token_address(self) -> Address:
        return self.token_address
    def get_protocol_address(self) -> Address:
        return self.protocol_address
    def fee_ceiling(self) -> tuple:
        """(wei, source): the ceiling a transaction's maxFeePerGas is checked
        against on a network whose table entry says EIP1559, and what set it,
        in the words the refusal's message gives it. In this order: the value
        EthernityCloudRunner.set_max_fee_per_gas gave (self.max_fee_per_gas,
        gwei); the environment variable ECLD_MAX_FEE_PER_GAS when it is set
        and not empty, read at each send, a positive whole number of gwei in
        ASCII digits alone, at most 30 of them, as ethernity-cloud-sdk-py
        reads the same variable (any other value raises FeeCeilingError
        naming the variable and the value); the table entry's
        MAX_FEE_PER_GAS."""
        if self.max_fee_per_gas is not None:
            return self.max_fee_per_gas * 10**9, "set with set_max_fee_per_gas"
        value = os.environ.get(MAX_FEE_PER_GAS_ENV)
        if value:
            gwei = int(value) if re.fullmatch(r"[0-9]{1,30}", value) else 0
            if not gwei:
                raise FeeCeilingError(
                    f"The environment variable {MAX_FEE_PER_GAS_ENV} is {value!r}, which is not a positive "
                    "whole number of gwei, so the transaction was not sent. Set it to the fee ceiling in "
                    "whole gwei, or unset it to send within the network's default.")
            return gwei * 10**9, f"set by the environment variable {MAX_FEE_PER_GAS_ENV}"
        return (Web3.to_wei(self.network_config.MAX_FEE_PER_GAS, self.network_config.GAS_PRICE_MEASURE),
                "the network's default")

    def priority_fee(self) -> int:
        """The entry's MAX_PRIORITY_FEE_PER_GAS in wei."""
        return self.provider.to_wei(self.network_config.MAX_PRIORITY_FEE_PER_GAS, self.network_config.GAS_PRICE_MEASURE)

    def fee_fields(self, base_fee: Optional[int] = None) -> dict:
        """The fee fields of a transaction. On a network whose table entry
        says EIP1559: type "0x2", the priority fee and a maxFeePerGas of
        int(base fee * 1.1) plus the priority fee, at the base fee
        `base_fee`, which the send read (sends.Sender); a maxFeePerGas above
        fee_ceiling() raises FeeCeilingError. Elsewhere the entry's
        GAS_PRICE, and neither `base_fee` nor the ceiling is read."""
        if self.network_config.EIP1559 != True:
            return {"gasPrice": self.provider.to_wei(self.network_config.GAS_PRICE,
                                                     self.network_config.GAS_PRICE_MEASURE)}
        ceiling, source = self.fee_ceiling()
        priority_fee = self.priority_fee()
        max_fee_per_gas = int(base_fee * 1.1) + priority_fee
        if max_fee_per_gas > ceiling:
            raise FeeCeilingError(
                f"The network's base fee is {_gwei(base_fee)} gwei; the maxFeePerGas "
                f"computed for the transaction, {_gwei(max_fee_per_gas)} gwei (the base fee plus 10 %, "
                f"plus the priority fee of {_gwei(priority_fee)} gwei), is above the fee ceiling of "
                f"{_gwei(ceiling)} gwei ({source}), so the transaction was not sent. To send at this fee, "
                "raise the ceiling with EthernityCloudRunner.set_max_fee_per_gas(gwei) or, where that was "
                f"not called, with the environment variable {MAX_FEE_PER_GAS_ENV} (a whole number of gwei).")
        return {"type": "0x2", "maxFeePerGas": max_fee_per_gas, "maxPriorityFeePerGas": priority_fee}

    def get_signer(self) -> Any:
        return self.signer
    def get_contract(self) -> Contract:
        return self.protocol_contract
    def get_provider(self) -> Web3:
        return self.provider
    def get_current_wallet(self) -> Any:
        return self.signer

    def sign_message(self, message: str) -> Any:
        if isinstance(message, bytes):
            message = message.decode("utf-8")
        return self.provider.eth.account.sign_message(
            encode_defunct(text=message), self.signer._private_key
        )