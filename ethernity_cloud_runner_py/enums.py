from enum import Enum
from enum import IntEnum

class ECStatus(Enum):
    ERROR: str = "Error"
    SUCCESS: str = "Success"
    RUNNING: str = "Running"


class ECEvent(Enum):
    INIT: str = "Task initialized"
    CREATED: str = "Task created"
    ORDER_PLACED: str = "Order placed"
    IN_PROGRESS: str = "In Progress"
    FINISHED: str = "Finished"


ECOrderTaskStatus = {
    0: "SUCCESS",
    1: "SYSTEM_ERROR",
    2: "KEY_ERROR",
    3: "SYNTAX_WARNING",
    4: "BASE_EXCEPTION",
    5: "PAYLOAD_NOT_DEFINED",
    6: "PAYLOAD_CHECKSUM_ERROR",
    7: "INPUT_CHECKSUM_ERROR",
    8: "EXECVE",
    # Extended diagnostics emitted by newer enclave builds (canonical registry:
    # the trustedzone TaskStatus enum in etny_exec.py). 20-36 and 38 are
    # customer-side outcomes; 37, 39 and 40 are node-side faults the validator
    # refunds, listed in OPERATOR_FAULT_CODES below.
    20: "SIGNATURE_ERROR",
    21: "SYNTAX_ERROR",
    22: "MEMORY_ERROR",
    23: "NAME_ERROR",
    24: "TYPE_ERROR",
    25: "VALUE_ERROR",
    26: "INDEX_ERROR",
    27: "ATTRIBUTE_ERROR",
    28: "IMPORT_ERROR",  # serverless backend failed to import inside the enclave
    29: "OS_ERROR",
    30: "ZERO_DIVISION_ERROR",
    31: "RUNTIME_ERROR",
    32: "CONFIG_ERROR",  # required enclave config value empty in the sealed image
    33: "EXECUTION_TIMEOUT",
    34: "ESR_GAS_LIMIT_EXCEEDED",  # ESR state commits would exceed the per-order relayed-gas budget
    35: "SECURITY_VIOLATION",      # a state commit was authorized under a caller other than the
    36: "ESR_NONCE_VIOLATION",     # a commit's idempotency nonce was already used -- duplicate
                                  # task submitter (the in-enclave ownership check was bypassed);
                                  # set by the securelock and/or the trustedzone re-adjudication
    37: "ESR_RELAY_TIMEOUT",       # signed state commits did not land on the registry in time
    38: "ESR_COMMIT_LIMIT_EXCEEDED",  # more than the per-run cap of state commits
    39: "SESSION_RELAY_FAULT",     # the node withheld session input delivery or failed to relay
    # The CAS that provisioned the enclave presented a quote the enclave could
    # not bind to its own injected environment; the enclave terminated the
    # order for refund. Set by the trustedzone (etny_exec.py TaskStatus) and by
    # the securelock alike.
    40: "CAS_ATTESTATION_FAULT",
    # Codes the trustedzone alone asserts at a handover or a termination; none
    # is a refund code. 41 and 42 are result-v5.json's serviceTransferredCode
    # and serviceTransferForcedCode; 43 is the trustedzones' TaskStatus.TERMINATED.
    # The trustedzone signs 41 or 42 from the outputs it holds at the handover,
    # whichever control (close or transfer) it wrote.
    41: "SERVICE_TRANSFERRED",       # the session was handed over to the successor's window
                                     # with every forwarded input answered by its output
    42: "SERVICE_TRANSFER_FORCED",   # the session was handed over with an input unanswered
                                     # (the one in hand or any forwarded behind it)
    43: "TERMINATED",                # a plain task ended by orderTerminatedAt while running
}

# Task codes attributed to the node operator rather than the submitted code:
# the node did not relay signed state commits (37), withheld session input or
# output rows (39), or was provisioned by a CAS whose self-attestation failed
# the ValidatorRegistry checks (40). The escrow for such orders is refunded by
# the validator, so resubmitting the same task as a new DO request is safe and
# is what the runner's retry does. 38 (per-run commit cap) is a dApp-side
# fault and is not refunded.
OPERATOR_FAULT_CODES = frozenset({37, 39, 40})


def task_status_name(code: int) -> str:
    """Name for a task code, tolerant of codes newer than this runner."""
    return ECOrderTaskStatus.get(code, f"UNKNOWN_{code}")


class ECOrderTaskStatusCode(Enum):
    SUCCESS = "SUCCESS"
    SYSTEM_ERROR = "SYSTEM_ERROR"
    KEY_ERROR = "KEY_ERROR"
    SYNTAX_WARNING = "SYNTAX_WARNING"
    BASE_EXCEPTION = "BASE_EXCEPTION"
    PAYLOAD_NOT_DEFINED = "PAYLOAD_NOT_DEFINED"
    PAYLOAD_CHECKSUM_ERROR = "PAYLOAD_CHECKSUM_ERROR"
    INPUT_CHECKSUM_ERROR = "INPUT_CHECKSUM_ERROR"
    EXECVE = "EXECVE"

# An -unsafe network: a network type ending in _UNSAFE, with the chain of the
# type it is named after and the trustedzones that run without a CAS, whose
# names end in -unsafe. The runner runs an -unsafe trustedzone only on an
# -unsafe network, and no other trustedzone there.
UNSAFE_NETWORK_SUFFIX = "_UNSAFE"
UNSAFE_TRUSTEDZONE_SUFFIX = "-unsafe"


class ECNetwork:
    """The PoX 2.0 networks. An entry's PROTOCOL_ADDRESS and TOKEN_ADDRESS
    are the PoX and the token of the network's PoX 2.0 deployment, None
    where none is recorded in this release (EthernityCloudRunner takes the
    contracts of a deployment as contracts={"pox": ..., "token": ...}). The
    image registry, the pricing, the reader, the matching and the approvals
    contract of a deployment are the PoX's own (imageRegistryAddress(),
    pricingAddress(), readerAddress(), matchingAddress(),
    approvalsAddress()). SPEC_NAME is the network's name in
    pox-smart-contract-litvm's gas-table.json, None for a network it names
    no row of; CONTRACT_BLOCKS whether the network's contracts count its own
    blocks ("own") or its parent chain's ("parent", contract-blocks.json
    networks); RUN_ALLOWANCE the seconds and the blocks a program may start
    after its order's start was recorded (result-fields.json v6.run.networks,
    else v6.run.unlisted); READING_DEPTH the blocks below the head at which a
    lost send is judged, or "finalized" for the finalized block
    (contract-blocks.json readingDepth). An entry may name IPFS_GATEWAY, the
    gateway a result's object is read from after an IPFS API of the caller's
    own; where it names none the runner reads ipfs.ETHERNITY_GATEWAY. An
    -unsafe entry takes its chain's figures."""

    class BLOXBERG:

        class TESTNET:
            # The PoX 2.0 deployment of 2026-12-22: the PoX (PoxEntry,
            # VERSION() "2.0") and its token tETNY (18 decimals), whose
            # faucet() gives to a wallet below a request's escrow.
            PROTOCOL_ADDRESS = '0x692De5b4AB4f782a97CCBf795903824710D4DB71'
            TOKEN_ADDRESS = '0x02882F03097fE8cD31afbdFbB5D72a498B41112c'
            TOKEN_NAME = 'tETNY'
            RPC_URL = 'https://bloxberg.ethernity.cloud'
            CHAIN_ID = 8995
            MIDDLEWARE = 'POA'
            BLOCK_TIME = 5
            GAS_PRICE_MEASURE = 'wei'
            EIP1559 = False
            GAS_PRICE = 2000000
            MAX_FEE_PER_GAS = 0
            MAX_PRIORITY_FEE_PER_GAS = 0
            TRUSTEDZONE_IMAGE = 'etny-pynithy-testnet-pox20'
            SPEC_NAME = 'bloxberg_testnet'
            CONTRACT_BLOCKS = 'own'
            RUN_ALLOWANCE = (600, 10)
            READING_DEPTH = 8

        class TESTNET_UNSAFE(TESTNET):
            PROTOCOL_ADDRESS = None
            TOKEN_ADDRESS = None
            TRUSTEDZONE_IMAGE = 'etny-pynithy-testnet-pox20-unsafe'

    class POLYGON:

        class AMOY:
            # The token's faucet() gives 1000 tECLD to a wallet holding less
            # than TOKEN_FAUCET_BELOW tokens.
            PROTOCOL_ADDRESS = None
            TOKEN_ADDRESS = None
            TOKEN_NAME = 'tECLD'
            TOKEN_FAUCET_BELOW = 100
            RPC_URL = 'https://polygon-amoy-bor-rpc.publicnode.com'
            CHAIN_ID = 80002
            MIDDLEWARE = 'POA'
            BLOCK_TIME = 2
            GAS_PRICE_MEASURE = 'gwei'
            EIP1559 = True
            GAS_PRICE = 0
            # The ceiling of 500 gwei admits a base fee up to 425.45 gwei:
            # maxFeePerGas is int(baseFee * 1.1) plus the priority fee of 32
            # gwei.
            MAX_FEE_PER_GAS = 500
            MAX_PRIORITY_FEE_PER_GAS = 32
            TRUSTEDZONE_IMAGE = 'ecld-pynithy-amoy-pox20'
            SPEC_NAME = 'amoy'
            CONTRACT_BLOCKS = 'own'
            RUN_ALLOWANCE = (360, 180)
            READING_DEPTH = 'finalized'

        class AMOY_UNSAFE(AMOY):
            TRUSTEDZONE_IMAGE = 'ecld-pynithy-amoy-pox20-unsafe'

    class IOTEX:

        class TESTNET:
            PROTOCOL_ADDRESS = None
            TOKEN_ADDRESS = None
            TOKEN_NAME = 'tECLD'
            RPC_URL = 'https://babel-api.testnet.iotex.io'
            CHAIN_ID = 4690
            MIDDLEWARE = None
            BLOCK_TIME = 5
            GAS_PRICE_MEASURE = 'gwei'
            EIP1559 = True
            GAS_PRICE = 0
            MAX_FEE_PER_GAS = 1500
            MAX_PRIORITY_FEE_PER_GAS = 1
            TRUSTEDZONE_IMAGE = 'ecld-pynithy-iotex-testnet-pox20'
            SPEC_NAME = None
            CONTRACT_BLOCKS = 'own'
            RUN_ALLOWANCE = (360, 0)
            READING_DEPTH = 'finalized'

    class ETHEREUM:

        class SEPOLIA:
            PROTOCOL_ADDRESS = None
            TOKEN_ADDRESS = None
            TOKEN_NAME = 'tECLD'
            RPC_URL = 'https://ethereum-sepolia-rpc.publicnode.com'
            CHAIN_ID = 11155111
            MIDDLEWARE = None
            BLOCK_TIME = 30
            GAS_PRICE_MEASURE = 'gwei'
            EIP1559 = True
            GAS_PRICE = 0
            MAX_FEE_PER_GAS = 15
            MAX_PRIORITY_FEE_PER_GAS = 1
            TRUSTEDZONE_IMAGE = 'ecld-pynithy-ethereum-sepolia-pox20'
            SPEC_NAME = 'sepolia'
            CONTRACT_BLOCKS = 'own'
            RUN_ALLOWANCE = (360, 20)
            READING_DEPTH = 'finalized'

        class SEPOLIA_UNSAFE(SEPOLIA):
            TRUSTEDZONE_IMAGE = 'ecld-pynithy-ethereum-sepolia-pox20-unsafe'

    class LITVM:
        # LitVM (LiteForge): a Litecoin EVM rollup on Arbitrum Orbit, gas
        # token zkLTC, whose contracts count the blocks of its parent chain.
        class LITEFORGE:
            PROTOCOL_ADDRESS = None
            TOKEN_ADDRESS = None
            TOKEN_NAME = 'tECLD'
            # Hosted by Zeeve; its eth_getLogs serves at most 3000 blocks per
            # call, the bound runner.py's GET_LOGS_MAX_BLOCKS applies.
            RPC_URL = 'https://rpc.testnet.liteforge.zeeve.net/'
            CHAIN_ID = 4441
            MIDDLEWARE = None
            BLOCK_TIME = 1
            GAS_PRICE_MEASURE = 'gwei'
            EIP1559 = True
            GAS_PRICE = 0
            MAX_FEE_PER_GAS = 2
            MAX_PRIORITY_FEE_PER_GAS = 0
            TRUSTEDZONE_IMAGE = 'ecld-pynithy-litvm-testnet-pox20'
            SPEC_NAME = 'litvm_liteforge'
            CONTRACT_BLOCKS = 'parent'
            RUN_ALLOWANCE = (360, 0)
            READING_DEPTH = 8

        class LITEFORGE_UNSAFE(LITEFORGE):
            TRUSTEDZONE_IMAGE = 'ecld-pynithy-litvm-testnet-pox20-unsafe'


# The networks of the PoX 1.x contracts, by their names in the 1.x releases
# of this package, which serve them.
POX10_NETWORKS = frozenset({("BLOXBERG", "MAINNET"), ("POLYGON", "MAINNET"), ("BLOXBERG", "TESTNET_POX10"),
                            ("POLYGON", "AMOY_POX10")})
POX10_PACKAGE = 'pip install "ethernity-cloud-runner-py<2"'


def network_entry(network_name: str, network_type: str):
    """The ECNetwork entry of a network's name and type, in any case.
    ValueError for a PoX 1.x network, naming the package that serves it, and
    for a name or a type the table does not hold."""
    name, kind = network_name.upper(), network_type.upper()
    if (name, kind) in POX10_NETWORKS:
        raise ValueError(f"{name} {kind} is a network of the PoX 1.x contracts, which this release does not "
                         f"serve: {POX10_PACKAGE} installs the release that does.")
    network_class = getattr(ECNetwork, name, None)
    if network_class is None or name.startswith("_"):
        raise ValueError(f"Invalid network name: {network_name}")
    entry = getattr(network_class, kind, None)
    if entry is None or kind.startswith("_"):
        raise ValueError(f"Invalid network type: {network_type} for network {network_name}")
    return entry


ZERO_CHECKSUM = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


class ECLog(IntEnum):
    ERROR = 1
    WARNING = 2
    INFO = 3
    DEBUG = 4
