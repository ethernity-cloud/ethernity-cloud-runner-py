# The call protocolContract.add_metadata_to_request makes on the PoX address
# that the PoX 2.0 release's PoX does not hold (abi-selectors.json removed),
# in the form of the PoX 1.x contracts.


def _function(name, inputs, outputs, mutability="view"):
    return {
        "inputs": [{"internalType": kind, "name": arg, "type": kind} for arg, kind in inputs],
        "name": name,
        "outputs": [{"internalType": kind, "name": arg, "type": kind} for arg, kind in outputs],
        "stateMutability": mutability,
        "type": "function",
    }


OLDER_CALLS_ABI = [
    _function("_addMetadataToRequest", [("_requestListItem", "uint256"), ("_key", "string"), ("_value", "string")],
              [("_rowNumber", "uint256")], "nonpayable"),
]
