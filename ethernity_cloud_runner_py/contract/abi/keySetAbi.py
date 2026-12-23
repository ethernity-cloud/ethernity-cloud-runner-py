# The functions the runner reads on its road to the validators' key store
# (key_sets.ChainKeySetReads): the PoX's approvalsAddress() (IEthernityCloudV2),
# the approvals contract's registry() (IPoxApprovals), the validator registry's
# keyStore() (ethernity-cas ValidatorRegistry) and the key store's
# identityKey(string) (ethernity-cas CasKeyStore: the newest recorded version,
# its key and the time it was recorded; version 0 and an empty key for none);
# and the approvals contract's verdictHeld(uint256), whether it holds a sealed
# verdict of an order (IPoxApprovals), which an expiry and a reclaim wait for.


def _view(name, inputs, outputs):
    return {
        "inputs": [{"internalType": kind, "name": arg, "type": kind} for arg, kind in inputs],
        "name": name,
        "outputs": [{"internalType": kind, "name": arg, "type": kind} for arg, kind in outputs],
        "stateMutability": "view",
        "type": "function",
    }


POX_APPROVALS_ABI = [_view("approvalsAddress", [], [("", "address")])]
APPROVALS_ABI = [_view("registry", [], [("", "address")]),
                 _view("verdictHeld", [("orderId", "uint256")], [("", "bool")])]
VALIDATOR_REGISTRY_ABI = [_view("keyStore", [], [("", "address")])]
KEY_STORE_ABI = [_view("identityKey", [("name", "string")],
                       [("version", "uint32"), ("publicKey", "bytes"), ("recordedAt", "uint64")])]
