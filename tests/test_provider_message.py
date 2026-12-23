"""errors.provider_message, the text a failed RPC call is reported with: a
revert by its message, not by the tuple of message and revert data web3
prints; an RPC error that is no revert by the node's error.message; any other
error by its own text. The errors are those web3 7.6 and requests raise
(ContractLogicError for a reverted eth_call, Web3RPCError for an RPC error
that is no revert, requests' ConnectionError for a dropped connection)."""
import pytest
from requests.exceptions import ConnectionError as RequestsConnectionError
from web3.exceptions import ContractLogicError, Web3RPCError

from ethernity_cloud_runner_py.errors import provider_message

GUARD = "execution reverted: Allowed caller: caller is not allowed"


def test_a_revert_is_reported_by_its_message_not_by_the_tuple_web3_prints():
    reverted = ContractLogicError(GUARD, "Reverted 0x08c379a0" + "00" * 100)
    assert str(reverted).startswith("('execution reverted")
    assert provider_message(reverted) == GUARD


@pytest.mark.parametrize("error, message", [
    (Web3RPCError("{'code': -32000, 'message': 'header not found'}",
                  rpc_response={"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "header not found"}}),
     "header not found"),
    (RequestsConnectionError("Failed to fetch"), "Failed to fetch"),
], ids=["an RPC error", "a dropped connection"])
def test_an_rpc_error_and_any_other_error_are_reported_by_their_message(error, message):
    assert provider_message(error) == message
