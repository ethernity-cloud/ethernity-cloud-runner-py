# The fragments of the PoX 2.0 release the runner calls: the PoX
# (EthernityImplementationV2_2_0), its token (IEthernityCloudERC20 and the
# testnet tokens' faucet()), the pricing (IPoxPricing, PoxPricing's
# hasBaseFee), the reader (IPoxReader), the matching (IPoxMatching), the
# matching's reader (IPoxMatchReader), the image registry
# (ECImageRegistryV4) and the state registry (EnclaveStateRegistry), each in
# the form of pox-smart-contract-litvm's abi/ files
# (tests/test_release_abi.py holds each to abi-selectors.json).


def _parameter(name, kind):
    """A parameter: (name, type), or (name, [components]) for a tuple."""
    if isinstance(kind, list):
        return {"components": [_parameter(*component) for component in kind], "internalType": "tuple",
                "name": name, "type": "tuple"}
    return {"internalType": kind, "name": name, "type": kind}


def _function(name, inputs=(), outputs=(), mutability="view"):
    return {"inputs": [_parameter(*p) for p in inputs], "name": name,
            "outputs": [_parameter(*p) for p in outputs], "stateMutability": mutability, "type": "function"}


def _send(name, inputs, outputs=()):
    return _function(name, inputs, outputs, "nonpayable")


def _event(name, inputs):
    return {"anonymous": False, "name": name, "type": "event",
            "inputs": [dict(_parameter(arg, kind), indexed=indexed) for arg, kind, indexed in inputs]}


_ORDER = [("orderId", "uint256")]
_ID = [("id", "uint256")]
_ADDRESS = [("", "address")]
RESOURCES = [("cpu", "uint16"), ("memGB", "uint16"), ("storageGB", "uint16"), ("bandwidthMbps", "uint16"),
             ("enclaveGiB", "uint16"), ("epcUnits", "uint16"), ("gflops", "uint32")]
PRICING_PARAMS = [("baseMinWei", "uint256"), ("baseRefWei", "uint256"), ("uRef", "uint256"), ("alpha", "uint256"),
                  ("growth", "uint256"), ("decay", "uint256"), ("k", "uint8"), ("beta", "uint8"),
                  ("cRef", "uint32"), ("gflopsMax", "uint32"), ("epochSeconds", "uint32"),
                  ("maxOrderHours", "uint16"), ("gasEmaWindowEpochs", "uint32"), ("priorityFeeWei", "uint64"),
                  ("oracleStaleSeconds", "uint32"), ("divergenceBoundPercent", "uint8"),
                  ("emaWindowEpochs", "uint32"), ("gflopsMaxDefault", "uint32")]
PARAMETER_SET = [("effectAt", "uint32"), ("claims", "bool"), ("fitPercent", "uint8"), ("maxSteps", "uint8"),
                 ("maxRounds", "uint8"), ("fullBlockPercent", "uint8"), ("settleMax", "uint8"),
                 ("pendingMax", "uint8"), ("correctionMaxEntries", "uint8"), ("stepBlocks", "uint16"),
                 ("leadBlocks", "uint16"), ("banSlots", "uint16"), ("gain", "uint16"), ("missUnits", "uint16"),
                 ("lateUnits", "uint16"), ("bandWidth", "uint16"), ("minListedSeconds", "uint32"),
                 ("maxRequestAgeSeconds", "uint32"), ("startTimeoutSeconds", "uint32"),
                 ("minPauseSeconds", "uint32"), ("servingGraceSeconds", "uint32"),
                 ("correctionWindowSeconds", "uint32"), ("correctionAskSeconds", "uint32"),
                 ("fullWindowSeconds", "uint32"), ("fetchTrySeconds", "uint32"), ("heldMarginSeconds", "uint32"),
                 ("nodeFaultCodes", "uint64"), ("defaultFaultCodes", "uint64"), ("ambiguousCodes", "uint64"),
                 ("runBilledCodes", "uint64"), ("messageMaxBytes", "uint32"), ("fileMaxBytes", "uint32"),
                 ("limitSeconds", "uint16"), ("limitBlocks", "uint16"), ("inputSeconds", "uint16"),
                 ("inputBlocks", "uint16"), ("allowanceSeconds", "uint16"), ("allowanceBlocks", "uint16"),
                 ("membersSeconds", "uint16"), ("membersBlocks", "uint16")]
IMAGE_RECORDS = [("kind", "uint8"), ("release", "uint32"), ("networkOn", "bool"), ("enclaveMemoryGiB", "uint8"),
                 ("minScoreSet", "bool"), ("minScore", "uint16"), ("bundleCiphertextSha256", "bytes32"),
                 ("bundlePlaintextSha256", "bytes32")]

POX_ABI = [
    _function("VERSION", [], [("", "string")]),
    _function("erc20Address", [], _ADDRESS),
    _function("suitesAdmitted", [], [("", "uint8")]),
    _function("imageRegistryAddress", [], _ADDRESS),
    _function("stateRegistryAddress", [], _ADDRESS),
    _function("approvalsAddress", [], _ADDRESS),
    _function("matchingAddress", [], _ADDRESS),
    _function("pricingAddress", [], _ADDRESS),
    _function("readerAddress", [], _ADDRESS),
    _function("reservationBrokerAddress", [], _ADDRESS),
    _function("balanceOfLedger", [("account", "address")], [("", "uint256")]),
    _function("NETWORK_FEE_PERCENT", [], [("", "uint8")]),
    _function("VALIDATOR_FEE_PERCENT", [], [("", "uint8")]),
    _function("publisherFees", [("metadata1", "string")], [("trustedZoneFee", "uint8"), ("secureLockFee", "uint8")]),
    _function("chainFeeOf", [("relaysPerHour", "uint16"), ("durationHours", "uint16"), ("gasLevel", "uint256"),
                             ("session", "bool"), ("commits", "uint16"), ("newKeys", "uint16")],
              [("feeWei", "uint256"), ("gasPriceCapWei", "uint256"), ("servingGas", "uint256")]),
    _function("epochWords", [], [("price", "uint256"), ("tokenPerPol", "uint256"), ("avgGasPriceWei", "uint256"),
                                 ("epoch", "uint16")]),
    _function("endTerms", [], [("bondPerOffer", "uint256"), ("noticeSeconds", "uint32"),
                               ("judgingSeconds", "uint32"), ("unbondSeconds", "uint32"),
                               ("graceSeconds", "uint32")]),
    _function("_getDORequestsCount", [], [("_length", "uint256")]),
    _function("_getDPRequestsCount", [], [("_length", "uint256")]),
    _function("_getDORequest", [("_requestListItem", "uint256")],
              [("downer", "address"), ("cpuRequest", "uint8"), ("memoryRequest", "uint8"),
               ("storageRequest", "uint8"), ("bandwidthRequest", "uint8"), ("duration", "uint16"),
               ("maxPrice", "uint8"), ("status", "uint256")]),
    _function("getDORequestStamp", _ID,
              [("cpuCores", "uint8"), ("ramMemoryGB", "uint16"), ("storageGB", "uint8"), ("bandwidthMbps", "uint8"),
               ("durationSec", "uint32"), ("instances", "uint8"), ("createdAt", "uint32"),
               ("createdBlock", "uint48"), ("seedStamp", "bytes22"), ("status", "uint8")]),
    _function("getDORequestImages", _ID,
              [("trustedZoneIndex", "uint32"), ("secureLockIndex", "uint32"), ("trustedZoneKey", "bytes32"),
               ("session", "bool"), ("pinnedNode", "address")]),
    _function("doTerms", _ID,
              [("maxPricePerCuHourWei", "uint256"), ("reservedPricePerCuHourWei", "uint256"),
               ("maxGflops", "uint32"), ("relaysPerHour", "uint16"), ("gasLevel", "uint256"),
               ("chainFeeWei", "uint256"), ("instances", "uint8"), ("reserved", "bool"), ("recorded", "bool")]),
    _function("escrowOf", [("doRequestId", "uint256")], [("", "uint256")]),
    _function("orderOfDORequest", [("doRequestId", "uint256")], [("booked", "bool"), ("orderId", "uint256")]),
    _function("_getOrder", [("_orderItem", "uint256")],
              [("downer", "address"), ("dproc", "address"), ("doRequest", "uint256"), ("dpRequest", "uint256"),
               ("status", "uint256")]),
    _function("getOrderStatus", _ORDER, [("status", "uint8")]),
    _function("orderPlacedAt", _ORDER, [("", "uint64")]),
    _function("orderApprovedAt", _ORDER, [("", "uint64")]),
    _function("orderDeclared", _ORDER, [("commits", "uint16"), ("newKeys", "uint16"),
                                        ("startTimeoutSeconds", "uint32")]),
    _function("orderStartedAt", _ORDER, [("", "uint64")]),
    _function("orderResultAt", _ORDER, [("at", "uint64"), ("blockNumber", "uint64")]),
    _function("orderResultDigest", _ORDER, [("", "bytes32")]),
    _function("orderTerminatedAt", _ORDER, [("", "uint64")]),
    _function("orderCloseRowAt", _ORDER, [("", "uint64")]),
    _function("orderTerms", _ORDER, [("pricePerCuHourWei", "uint256"), ("gflops", "uint32"),
                                     ("chainFeeWei", "uint256"), ("gasPriceCapWei", "uint256"),
                                     ("gasAllocated", "uint256"), ("tokenPerPol", "uint256")]),
    _function("settlementOutcome", _ORDER, [("", "uint8")]),
    _function("verdictOf", _ORDER, [("word", "uint24"), ("judgedAt", "uint40")]),
    _function("sessionOf", _ORDER,
              [("taskWallet", "address"), ("startedAt", "uint64"), ("startBlock", "uint64"), ("status", "uint8"),
               ("outputs", "uint32"), ("inputs", "uint32"), ("lastOutputBlock", "uint64"),
               ("lastInputBlock", "uint64"), ("lastOutputAt", "uint64"), ("admitted", "uint32"),
               ("outputHead", "bytes32"), ("inputHead", "bytes32"), ("node", "address"), ("requester", "address")]),
    _function("recordOf", [("node", "address")],
              [("word", "uint128"), ("expiresAt", "uint64"), ("eventBlock", "uint64"), ("version", "uint16"),
               ("admitted", "bool"), ("reason", "uint8"), ("digest", "bytes32"), ("offerIds", "uint256[]")]),
    _function("nodeTermsOf", [("node", "address")],
              [("recordInForce", "bool"), ("bonded_", "bool"), ("since", "uint64"), ("live", "uint8"),
               ("found", "bool"), ("lastOrderId", "uint256"), ("freedAt", "uint64"), ("paused", "bool")]),
    _send("addDORequestV2", [("resources", RESOURCES), ("maxGflops", "uint32"), ("duration", "uint16"),
                             ("instances", "uint8"), ("maxPricePerCuHourWei", "uint256"),
                             ("relaysPerHour", "uint16"), ("gasLevel", "uint256"), ("commits", "uint16"),
                             ("newKeys", "uint16"), ("metadata1", "string"), ("metadata2", "string"),
                             ("metadata3", "string"), ("metadata4", "string")], [("requestId", "uint256")]),
    _send("_approveOrder", [("_orderItem", "uint256")], [("success", "bool")]),
    _send("rejectOrder", _ORDER),
    _send("_cancelDORequest", [("_requestListItem", "uint256")]),
    _send("terminateOrder", _ORDER),
    _send("notice", _ORDER),
    _send("expire", _ORDER),
    _send("reclaim", _ORDER),
    _send("withdraw", [("amount", "uint256")]),
    _send("addInput", [("orderId", "uint256"), ("row", "bytes")], [("position", "uint256")]),
    _event("_addDORequestEV", [("_from", "address", True), ("_rowNumber", "uint256", False)]),
    _event("DORequestData", [("doRequestId", "uint256", True), ("metadata1", "string", False),
                             ("metadata2", "string", False), ("metadata3", "string", False),
                             ("metadata4", "string", False)]),
    _event("_placeOrderEV", [("_from", "address", True), ("_orderNumber", "uint256", False)]),
    _event("_orderPlacedEV", [("_orderNumber", "uint256", False), ("_doRequestId", "uint256", False),
                              ("_dpRequestId", "uint256", False)]),
    _event("_orderApprovedEV", [("_downer", "address", True), ("_dproc", "address", False),
                                ("_orderNumber", "uint256", False)]),
    _event("OrderRejected", [("orderId", "uint256", True), ("doRequestId", "uint256", True)]),
    _event("OrderResult", [("orderId", "uint256", True), ("result", "string", False)]),
    _event("OrderNoticed", [("orderId", "uint256", True), ("sender", "address", True)]),
    _event("OrderExpired", [("orderId", "uint256", True), ("refundWei", "uint256", False)]),
    _event("OrderReclaimed", [("orderId", "uint256", True), ("refundWei", "uint256", False)]),
    _event("CommitRefused", [("orderId", "uint256", True), ("enclave", "address", True), ("key", "bytes32", True),
                             ("position", "uint32", False)]),
    _event("SessionStarted", [("orderId", "uint256", True), ("taskWallet", "address", False),
                              ("attestation", "bytes", False)]),
    _event("OutputRow", [("orderId", "uint256", True), ("position", "uint32", False),
                         ("previousBlock", "uint64", False), ("previousHead", "bytes32", False), ("row", "bytes", False),
                         ("signature", "bytes", False)]),
    _event("InputRow", [("orderId", "uint256", True), ("position", "uint32", False), ("previousBlock", "uint64", False),
                        ("previousHead", "bytes32", False), ("row", "bytes", False)]),
]

TOKEN_ABI = [
    _function("allowance", [("owner", "address"), ("spender", "address")], [("", "uint256")]),
    _send("approve", [("spender", "address"), ("amount", "uint256")], [("", "bool")]),
    _function("balanceOf", [("account", "address")], [("", "uint256")]),
    _send("faucet", [], [("success", "bool")]),
]

PRICING_ABI = [
    _function("params", [], [("", PRICING_PARAMS)]),
    _function("hasBaseFee", [], [("", "bool")]),
]

READER_ABI = [
    _function("quote", [], [("pricePerCuHourWei", "uint256"), ("tokenPerPol", "uint256"),
                            ("avgGasPriceWei", "uint256"), ("smoothedUtilization", "uint256"),
                            ("capacityGflops", "uint256"), ("loadGflops", "uint256"), ("epochIndex", "uint256"),
                            ("params", PRICING_PARAMS)]),
    _function("keysOf", [("metadata1", "string")], [("trustedZoneKey", "bytes32"), ("imageKey", "bytes32")],
              "pure"),
    _function("settlementOf", _ORDER, [("hoursBilled", "uint16"), ("workWei", "uint256"), ("feesWei", "uint256"),
                                       ("chainPaidWei", "uint256"), ("refundWei", "uint256"),
                                       ("outcome", "uint8")]),
    _function("cheapestOffer", [("fromId", "uint256"), ("count", "uint256"), ("ask", RESOURCES),
                                ("maxGflops", "uint32")],
              [("id", "uint256"), ("tipPerCuHourWei", "uint256"), ("gflops", "uint32")]),
]

MATCHING_ABI = [
    _function("claimsOn", [], [("", "bool")]),
    _function("imageHealth", [("image", "bytes31")], [("s7", "uint16"), ("f7", "uint16"), ("nodes", "uint8"),
                                                      ("owners", "uint8"), ("marked", "bool")]),
    _function("nodeStanding", [("node", "address")], [("score", "uint16"), ("beatAgeSlots", "uint32"),
                                                      ("bannedUntil", "uint32")]),
    _function("parameterSetCount", [], [("", "uint256")]),
    _function("parameterSet", [("index", "uint256")], [("", PARAMETER_SET)]),
    _function("reader", [], _ADDRESS),
]

MATCH_READER_ABI = [
    _function("bidQuoteFor", [("cpu", "uint8"), ("memGB", "uint8"), ("storageGB", "uint8"), ("bandwidth", "uint8"),
                              ("hoursWanted", "uint16"), ("needGflops", "uint16"), ("ceilGflops", "uint16"),
                              ("epcUnits", "uint16"), ("templateHash", "bytes32"), ("minScore", "uint16"),
                              ("fromBand", "uint8"), ("from", "uint256"), ("count", "uint256"),
                              ("carry", "uint256")],
              [("counted", "uint32"), ("minBidWei", "uint256"), ("baseNowWei", "uint256"), ("nextBand", "uint8"),
               ("nextFrom", "uint256"), ("done", "bool")]),
]

_HASH = [("ipfsHash", "string")]
_IMAGE = [("imageName", "string"), ("version", "string")]
_LATEST = [("", "string"), ("", "string"), ("", "string")]

REGISTRY_ABI = [
    _function("imageRecords", _HASH, [("", IMAGE_RECORDS)]),
    _function("imageEpcUnits", _HASH, [("", "uint16")]),
    _function("imageKeySet", _HASH + [("suite", "uint8")], [("", "bytes")]),
    _function("trustedZoneImageKeySet", _HASH + [("suite", "uint8")], [("", "bytes")]),
    _function("getImageSession", _HASH, [("", "string")]),
    _function("getTrustedZoneImageSession", _HASH, [("", "string")]),
    _function("getLatestImageVersionPublicKey", _IMAGE, _LATEST),
    _function("getLatestTrustedZoneImageCertPublicKey", _IMAGE, _LATEST),
    _function("trustedZoneVersionsHash", [("", "string"), ("", "string"), ("", "uint256")], [("", "string")]),
    _function("getTrustedZoneImageCertPublicKey", _HASH, [("", "string")]),
]

STATE_REGISTRY_ABI = [
    _function("getState", [("enclave", "address"), ("key", "bytes32")],
              [("kind", "uint8"), ("digest", "bytes32"), ("version", "uint64"), ("committedBlock", "uint64")]),
    _event("StateCommitted", [("enclave", "address", True), ("key", "bytes32", True), ("kind", "uint8", False),
                              ("digest", "bytes32", False), ("version", "uint64", False),
                              ("sequence", "uint256", False), ("previousKeyBlock", "uint64", False),
                              ("previousCommitBlock", "uint64", False)]),
]
