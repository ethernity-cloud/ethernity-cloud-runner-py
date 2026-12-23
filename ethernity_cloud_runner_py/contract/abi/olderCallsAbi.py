# The calls session.py, EthernityCloudRunner.attach_session and list_sessions
# make on the PoX address that the PoX 2.0 release's PoX does not hold
# (abi-selectors.json removed), in the form of the PoX 1.x contracts.


def _function(name, inputs, outputs, mutability="view"):
    return {
        "inputs": [{"internalType": kind, "name": arg, "type": kind} for arg, kind in inputs],
        "name": name,
        "outputs": [{"internalType": kind, "name": arg, "type": kind} for arg, kind in outputs],
        "stateMutability": mutability,
        "type": "function",
    }


_ROW = [("_requestListItem", "uint256"), ("_metadataItem", "uint256")]
_METADATA = [("metadata1", "string"), ("metadata2", "string"), ("metadata3", "string"), ("metadata4", "string")]

OLDER_CALLS_ABI = [
    _function("_getDORequestMetadata", [("_requestListItem", "uint256")], [("downer", "address")] + _METADATA),
    _function("_getMetadataCountForRequest", [("_requestListItem", "uint256")], [("_length", "uint256")]),
    _function("_getMetadataValueForRequest", _ROW, [("key", "string"), ("value", "string")]),
    _function("_getMetadataCountForDPRequest", [("_requestListItem", "uint256")], [("_length", "uint256")]),
    _function("_getMetadataValueForDPRequest", _ROW, [("key", "string"), ("value", "string")]),
    _function("_getMyDOOrders", [], [("req", "uint256[]")]),
    _function("_addMetadataToRequest", [("_requestListItem", "uint256"), ("_key", "string"), ("_value", "string")],
              [("_rowNumber", "uint256")], "nonpayable"),
]
