"""The terms of a request on a PoX 2.0 network, held before anything is sent.

- The settings: the keys of a run's resources (SETTINGS; the flat keys of
  the releases before, LEGACY, are read as execution-spec.json's
  normalization reads them) and its execution object, held to
  execution-spec.json's schema in its order (execution_object). A key the
  release does not read is refused by its name: the escrow is counted from
  the settings, and a key passed over would price another run than the
  caller wrote.
- The add: addDORequestV2's arguments of the settings (add_terms), refused
  before anything is sent with the PoX's revert string where the PoX would
  revert (runner-terms.json; the bounds of the pricing's params()).
- The escrow at one block, in integers (escrow_of): W = bid x G x hours /
  100 with one floor, G the ceiling or the pricing's gflopsMaxDefault; the
  network's and the validators' fee percent and the two publishers' fee
  percent of W, each floored by itself; and the chain fee. The PoX takes it
  from the wallet's balance inside the PoX first and pulls the rest
  (ledger_charge).
- The reads of the terms at one block (TermsReads): the price, the
  pricing's bounds, the fees, the chain fee and its serving gas, the lowest
  bid of a listed node, the images' records, a pinned node's standing, the
  parameter set's bound of a file, the wallet's open requests, and the
  cheapest AVAILABLE offer that covers a request (offer_ask, the reader's
  cheapestOffer).
"""
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from web3 import Web3

from .chain_reads import ChainReads

# The keys of a run's resources this release reads.
SETTINGS = ("cpu", "memory", "storage", "bandwidth", "execution", "max_price_per_cu_hour_wei", "max_gflops",
            "required_gflops", "relays_per_hour", "gas_level", "commits", "new_keys", "epc_mib", "escrow_wei",
            "allow_marked_image", "allow_large_files")
# The flat keys of the releases before: taskPrice and validators of 1 are
# passed over, which is told, and duration is execution.durationHours.
LEGACY = ("taskPrice", "duration", "validators")
# The resources a run gives none of.
DEFAULT_RESOURCES = {"cpu": 1, "memory": 1, "storage": 40, "bandwidth": 1}

MAX_RESOURCE = 255
MAX_PRICE = 2 ** 88 - 1
MAX_ESCROW = 2 ** 96 - 1
MAX_GAS_LEVEL = 2 ** 128 - 1
MIN_GAS_LEVEL = 10 ** 18
MAX_DECLARED = 256
MAX_EPC_UNITS = 65535
EPC_UNIT_MIB = 64
MAX_NEED_WITHOUT_CEILING = 65535
# The GFLOPS a request that states none needs where its ceiling is none or
# DEFAULT_NEED_GFLOPS or more (spec matching.md section 4, need).
DEFAULT_NEED_GFLOPS = 100
METADATA_MAX_BYTES = 2048
# A file's bound where the PoX names no PoxMatching or no parameter set
# stands (verdict-word.json memberRecords.sizeLimit).
DEFAULT_FILE_MAX_BYTES = 104_857_600
# Where bidQuoteFor starts its walk: the highest band.
FIRST_BAND = 49
# The entries a page of bidQuoteFor reads, by the network's SPEC_NAME (spec/matching.md).
QUOTE_PAGE = {"bloxberg_testnet": 650, "bloxberg_mainnet": 650, "amoy": 800, "polygon": 800,
              "litvm_liteforge": 1450}
QUOTE_PAGE_DEFAULT = 650
# minBidWei while no node is counted.
NO_NODE = 2 ** 256 - 1
# The fields of IPoxMatching.ParameterSet the runner reads, by position.
SET_EFFECT_AT, SET_MESSAGE_MAX_BYTES, SET_FILE_MAX_BYTES = 0, 30, 31
SET_LIMIT_SECONDS = 32
SET_INPUT_SECONDS = 34
SET_ALLOWANCE_SECONDS, SET_ALLOWANCE_BLOCKS = 36, 37
# A request's and an order's states.
REQUEST_AVAILABLE, REQUEST_BOOKED, REQUEST_CANCELED = 0, 1, 2
ORDER_OPEN, ORDER_PROCESSING, ORDER_CLOSED, ORDER_CANCELED = 0, 1, 2, 3
# The kinds of an image's records (ECImageRegistryV4).
KIND_DEFAULT_RELEASE, KIND_NATIVE_PYTHON, KIND_CUSTOM = 1, 2, 3

CLAIMS_ON = "This network serves requests by claims, which this release does not read; nothing was sent."
LARGE_FILE = ("This file is larger than 100 MB (104,857,600 bytes). Its checksum is not checked against the file the "
              "operator delivers. If a checksum error shows, the task is paid as run and the operator is not "
              "charged.")
PAID_ENDS = "A task of this dApp whose program began and that ends under code 20 or 62 is paid."
STILL_OPEN = ("Request {id} of this wallet is still open with an escrow of {e} wei: attach_task or cancel_request. "
              "This run adds another one.")
# Told before the add of a run that declares no commits (Settings.commits 0).
NO_COMMITS = ("This run declares no commits (execution.esr.expectedCommits 0): a dApp that commits state ends under "
              "code 34.")


class TermsRefused(ValueError):
    """A run's terms refused before anything is sent: `reason` is the PoX's
    revert string where the PoX would revert, else the runner's own."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{detail + ': ' if detail else ''}{reason}. Nothing was sent.")
        self.reason = reason


# ---- the execution object (execution-spec.json) ----

EXECUTION_DEFAULTS = {"mode": "task", "durationHours": 1, "parallelism": 1, "maxGflops": 0, "headroomPercent": 25,
                      "session": {"expectedInputs": 1, "keepOpen": False, "renew": False, "maxRenewals": 0},
                      "esr": {"expectedCommits": 0, "expectedNewKeys": 0}}


def _whole(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _unknown(given: Any, defaults: dict, where: str) -> None:
    if not isinstance(given, dict):
        raise TermsRefused(f"{where} must be an object")
    for key, value in given.items():
        if key not in defaults:
            raise TermsRefused(f'{where} has an unknown key "{key}"')
        if isinstance(defaults[key], dict):
            _unknown(value, defaults[key], f"{where}.{key}")


def execution_object(given: Optional[dict], duration: Optional[int] = None) -> dict:
    """The execution object of a run: `given` with the defaults for what it
    leaves out, and the flat `duration` as its durationHours where it gives
    none (execution-spec.json normalization). TermsRefused, naming the first
    check of the schema's order that fails, with the schema's message."""
    given = {} if given is None else given
    _unknown(given, EXECUTION_DEFAULTS, "execution")
    execution = {key: (dict(value, **given.get(key, {})) if isinstance(value, dict) else given.get(key, value))
                 for key, value in EXECUTION_DEFAULTS.items()}
    if "durationHours" not in given and duration is not None:
        execution["durationHours"] = duration
    session, esr = execution["session"], execution["esr"]
    checks = [
        (execution["mode"] in ("task", "session"), 'execution.mode must be "task" or "session"'),
        (_whole(execution["durationHours"]) and 1 <= execution["durationHours"] <= 65535,
         "execution.durationHours must be an integer between 1 and 65535"),
        (_whole(execution["parallelism"]) and execution["parallelism"] >= 1,
         "execution.parallelism must be an integer >= 1"),
        (_whole(execution["maxGflops"]) and execution["maxGflops"] >= 0,
         "execution.maxGflops must be an integer >= 0 (GFLOPS; 0 = any node)"),
        (_whole(execution["headroomPercent"]) and 0 <= execution["headroomPercent"] <= 100,
         "execution.headroomPercent must be an integer between 0 and 100"),
        (_whole(session["expectedInputs"]) and 1 <= session["expectedInputs"] <= 256,
         "execution.session.expectedInputs must be an integer between 1 and 256"),
        (isinstance(session["keepOpen"], bool), "execution.session.keepOpen must be true or false"),
        (isinstance(session["renew"], bool), "execution.session.renew must be true or false"),
        (_whole(session["maxRenewals"]) and session["maxRenewals"] >= 0,
         "execution.session.maxRenewals must be an integer >= 0"),
        (not session["renew"] or session["maxRenewals"] >= 1,
         "execution.session.maxRenewals must be >= 1 when execution.session.renew is true"),
        (_whole(esr["expectedCommits"]) and 0 <= esr["expectedCommits"] <= MAX_DECLARED,
         "execution.esr.expectedCommits must be an integer between 0 and 256"),
        (_whole(esr["expectedNewKeys"]) and 0 <= esr["expectedNewKeys"] <= esr["expectedCommits"],
         "execution.esr.expectedNewKeys must be an integer between 0 and execution.esr.expectedCommits"),
    ]
    for passed, message in checks:
        if not passed:
            raise TermsRefused(message)
    return execution


def relays_per_hour(mode: str, hours: int, expected_inputs: int, expected_commits: int) -> int:
    """addDORequestV2's relaysPerHour (execution-spec.json relays.rule): in
    mode task 0 without a commit, else ceil(commits / hours) and at least 1;
    in mode session ceil((expectedInputs + 1 + floor(commits / 16)) / hours)."""
    if mode == "session":
        return -(-(expected_inputs + 1 + expected_commits // 16) // hours)
    if expected_commits == 0:
        return 0
    return max(1, -(-expected_commits // hours))


# ---- the settings ----

class Settings(NamedTuple):
    cpu: int
    memory: int
    storage: int
    bandwidth: int
    instances: int
    hours: int
    session: bool
    headroom: int
    bid: Optional[int]
    max_gflops: int
    required_gflops: int
    relays_per_hour: int
    gas_level: int
    commits: int
    new_keys: int
    epc_mib: int
    escrow_wei: Optional[int]
    allow_marked_image: bool
    allow_large_files: bool
    passed_over: Tuple[str, ...]
    # The execution object's mode, "task" or "session".
    mode: str = "task"


def _setting(resources: dict, key: str, default: Optional[int]) -> Optional[int]:
    value = resources.get(key, default)
    if value is None:
        return None
    if not _whole(value) or value < 0:
        raise TermsRefused(f"the setting {key} is a whole number of 0 or more, not {value!r}")
    return value


def settings(resources: Optional[dict], session: bool) -> Settings:
    """The Settings of a run's `resources` (None: the defaults), for a
    session's request where `session` is true. TermsRefused for a key the
    release does not read, by its name, for an execution object outside its
    schema and for a setting that is no whole number of 0 or more. A
    setting given stands before the execution object's value of it."""
    resources = dict(resources or {})
    for key in resources:
        if key not in SETTINGS and key not in LEGACY:
            raise TermsRefused(f'resources holds "{key}", which this release does not read')
    duration = resources.get("duration")
    execution = execution_object(resources.get("execution"), duration)
    passed_over = tuple(key for key in ("taskPrice", "validators") if key in resources)
    for key in ("allow_marked_image", "allow_large_files"):
        if not isinstance(resources.get(key, False), bool):
            raise TermsRefused(f"the setting {key} is true or false, not {resources[key]!r}")
    commits = _setting(resources, "commits", execution["esr"]["expectedCommits"])
    new_keys = _setting(resources, "new_keys", execution["esr"]["expectedNewKeys"])
    hours = execution["durationHours"]
    relays = _setting(resources, "relays_per_hour", None)
    if relays is None:
        relays = relays_per_hour("session" if session else "task", hours,
                                 execution["session"]["expectedInputs"], commits)
    return Settings(
        cpu=_setting(resources, "cpu", DEFAULT_RESOURCES["cpu"]),
        memory=_setting(resources, "memory", DEFAULT_RESOURCES["memory"]),
        storage=_setting(resources, "storage", DEFAULT_RESOURCES["storage"]),
        bandwidth=_setting(resources, "bandwidth", DEFAULT_RESOURCES["bandwidth"]),
        instances=_setting(resources, "validators", 1), hours=hours, session=session,
        headroom=execution["headroomPercent"], bid=_setting(resources, "max_price_per_cu_hour_wei", None),
        max_gflops=_setting(resources, "max_gflops", execution["maxGflops"]),
        required_gflops=_setting(resources, "required_gflops", 0), relays_per_hour=relays,
        gas_level=_setting(resources, "gas_level", MIN_GAS_LEVEL), commits=commits, new_keys=new_keys,
        epc_mib=_setting(resources, "epc_mib", 0), escrow_wei=_setting(resources, "escrow_wei", None),
        allow_marked_image=resources.get("allow_marked_image", False),
        allow_large_files=resources.get("allow_large_files", False), passed_over=passed_over,
        mode=execution["mode"])


def epc_units(image_units: int, client_mib: int) -> int:
    """The EPC minimum of a request (runner-terms.json rules.epc): the
    largest of 1, the image's units and the client's MiB in whole units of
    64 MiB, rounded up; above MAX_EPC_UNITS refused."""
    units = max(1, int(image_units), -(-int(client_mib) // EPC_UNIT_MIB))
    if units > MAX_EPC_UNITS:
        raise TermsRefused("EPC above 65,535 units")
    return units


def bid_of_quote(price: int, headroom: int) -> int:
    """The bid where none is given: the quote's price and `headroom` per cent
    of it on top, rounded down (execution-spec.json headroomPercent)."""
    return price * (100 + headroom) // 100


def add_terms(terms: Settings, epc: int, memory: int, bid: int, metadata: List[str], claims: bool,
              gflops_max: int, max_order_hours: int) -> dict:
    """addDORequestV2's arguments but the strings, of `terms` with the EPC
    minimum `epc`, the request's memory `memory` (its enclave memory too)
    and the bid `bid`; TermsRefused, in the PoX's order and with its revert
    strings, where the PoX would refuse the add (runner-terms.json; the
    pricing's gflopsMax and maxOrderHours), and for more than one instance
    under claims."""
    if terms.instances != 1:
        raise TermsRefused("validators above 1 under claims" if claims else "instance invalid")
    if terms.commits > MAX_DECLARED or terms.new_keys > MAX_DECLARED:
        raise TermsRefused("commits invalid")
    if not 1 <= bid <= MAX_PRICE:
        raise TermsRefused("price invalid")
    if terms.gas_level > MAX_GAS_LEVEL:
        raise TermsRefused("gasLevel invalid")
    if not 1 <= terms.hours <= max_order_hours:
        raise TermsRefused("duration invalid")
    if terms.max_gflops > gflops_max or terms.required_gflops > (terms.max_gflops or MAX_NEED_WITHOUT_CEILING):
        raise TermsRefused("maxGflops invalid")
    if terms.gas_level < MIN_GAS_LEVEL:
        raise TermsRefused("gasLevel below average")
    for value, reason in ((terms.cpu, "cpu invalid"), (memory, "mem invalid"), (terms.bandwidth, "bw invalid"),
                          (terms.storage, "strg invalid")):
        if not 1 <= value <= MAX_RESOURCE:
            raise TermsRefused(reason)
    if len(metadata[0].encode("utf-8")) > METADATA_MAX_BYTES:
        raise TermsRefused("metadata1 too long")
    if any(len(text.encode("utf-8")) > METADATA_MAX_BYTES for text in metadata[1:]):
        raise TermsRefused("metadata too long")
    return {"resources": {"cpu": terms.cpu, "memGB": memory, "storageGB": terms.storage,
                          "bandwidthMbps": terms.bandwidth, "enclaveGiB": memory, "epcUnits": epc,
                          "gflops": terms.required_gflops},
            "maxGflops": terms.max_gflops, "duration": terms.hours, "instances": 1, "maxPricePerCuHourWei": bid,
            "relaysPerHour": terms.relays_per_hour, "gasLevel": terms.gas_level, "commits": terms.commits,
            "newKeys": terms.new_keys}


def need_gflops(required: int, ceiling: int) -> int:
    """The GFLOPS an offer holds at the least to cover a request (spec
    matching.md section 4, need; the node agent and PoxMatching hold an
    offer to it): the figure the request states, `required`; where it states
    none, its `ceiling` where that is 1 to DEFAULT_NEED_GFLOPS - 1, else
    DEFAULT_NEED_GFLOPS."""
    if required:
        return int(required)
    return int(ceiling) if 0 < int(ceiling) < DEFAULT_NEED_GFLOPS else DEFAULT_NEED_GFLOPS


def offer_ask(terms: dict) -> Tuple[tuple, int]:
    """(ask, ceiling) of add_terms' dict, what the reader's cheapestOffer is
    asked of offers: the add's resources with the GFLOPS of need_gflops, and
    the add's ceiling alone (0 for none)."""
    r = terms["resources"]
    return ((r["cpu"], r["memGB"], r["storageGB"], r["bandwidthMbps"], r["enclaveGiB"], r["epcUnits"],
             need_gflops(r["gflops"], terms["maxGflops"])), terms["maxGflops"])


def add_arguments(terms: dict, metadata: List[str]) -> tuple:
    """addDORequestV2's arguments in their order, from add_terms' dict and the four strings."""
    r = terms["resources"]
    return ((r["cpu"], r["memGB"], r["storageGB"], r["bandwidthMbps"], r["enclaveGiB"], r["epcUnits"], r["gflops"]),
            terms["maxGflops"], terms["duration"], terms["instances"], terms["maxPricePerCuHourWei"],
            terms["relaysPerHour"], terms["gasLevel"], terms["commits"], terms["newKeys"], *metadata)


# ---- the escrow and the ledger ----

def escrow_of(bid: int, ceiling: int, default_gflops: int, hours: int, network_fee: int, validator_fee: int,
              publisher_fees: Tuple[int, int], chain_fee: int) -> Tuple[int, Dict[str, int]]:
    """(escrow, parts) of an add: the work W = bid x G x hours / 100 with one
    floor, G `ceiling` or `default_gflops` where it is 0; the network's, the
    validators', the template's and the securelock's fee percent of W, each
    floored by itself; the chain fee. TermsRefused ("escrow invalid") above
    MAX_ESCROW."""
    gflops = ceiling or default_gflops
    work = bid * gflops * hours // 100
    parts = {"work": work, "network": work * network_fee // 100, "validators": work * validator_fee // 100,
             "trustedzone": work * publisher_fees[0] // 100, "securelock": work * publisher_fees[1] // 100,
             "chain": chain_fee}
    escrow = sum(parts.values())
    if escrow > MAX_ESCROW:
        raise TermsRefused("escrow invalid")
    return escrow, parts


def ledger_charge(balance: int, amount: int) -> Tuple[int, int]:
    """(taken, pulled) of a charge of `amount` on a wallet whose balance
    inside the PoX is `balance` (ledger.json rules.charge): the balance pays
    as far as it goes, the rest is pulled from the token."""
    taken = min(balance, amount)
    return taken, amount - taken


def set_in_force(sets: List[tuple], approved: int) -> Optional[tuple]:
    """The parameter set of `sets` an order approved at `approved` is held
    to: the newest whose effectAt is at or before it; None where none is."""
    in_force = [s for s in sets if int(s[SET_EFFECT_AT]) <= approved]
    if not in_force:
        return None
    return max(in_force, key=lambda s: int(s[SET_EFFECT_AT]))


def file_max_bytes(sets: List[tuple], now: int) -> int:
    """The bound of a file: the smaller of fileMaxBytes of the parameter set
    in force at `now` (the newest whose effectAt is at or before it) and of
    each set that waits (effectAt after it); DEFAULT_FILE_MAX_BYTES where no
    set stands."""
    in_force = [s for s in sets if int(s[SET_EFFECT_AT]) <= now]
    held = ([max(in_force, key=lambda s: int(s[SET_EFFECT_AT]))] if in_force else []) + [
        s for s in sets if int(s[SET_EFFECT_AT]) > now]
    return min((int(s[SET_FILE_MAX_BYTES]) for s in held), default=DEFAULT_FILE_MAX_BYTES)


def image_key(image_cid: str) -> bytes:
    """The key PoxMatching's imageHealth takes: the first 31 bytes of keccak256 of the image's CID."""
    return bytes(Web3.keccak(text=image_cid))[:31]


def records_text(image_cid: str, records: tuple) -> str:
    """What the image registry records of a securelock image (imageRecords):
    its kind, whether its network is on, its enclave memory and its minimum
    score; for native Python and a custom securelock also PAID_ENDS."""
    kind, release, network_on, memory, score_set, score = records[:6]
    if int(kind) == 0:
        return f"The image registry holds no records of the image {image_cid}."
    named = {KIND_DEFAULT_RELEASE: f"default release {release}", KIND_NATIVE_PYTHON: "native Python",
             KIND_CUSTOM: "a custom securelock"}.get(int(kind), f"kind {kind}")
    text = (f"The image registry records the image {image_cid} as {named}: its network is "
            f"{'on' if network_on else 'off'}, its enclave memory {memory} GiB, and its minimum score "
            f"{f'{int(score) / 10000:.4f}' if score_set else 'not set'}.")
    if int(kind) in (KIND_NATIVE_PYTHON, KIND_CUSTOM):
        text += " " + PAID_ENDS
    return text


# ---- the reads at one block ----

class TermsReads:
    """The reads of a request's terms through `reads` (ChainReads), at the
    block each call names: `pox` the PoX's web3 contract, `token` the
    token's, `contract_at(address, abi)` a contract on the same provider,
    `named` the contracts the PoX names (EthernityCloudRunner.verify_protocol)."""

    def __init__(self, reads: ChainReads, pox, token, contract_at, named: Dict[str, str]) -> None:
        from .contract.abi import poxAbi
        self.reads = reads
        self.pox = pox
        self.token = token
        self.pricing = contract_at(named["pricing"], poxAbi.PRICING_ABI)
        self.reader = contract_at(named["reader"], poxAbi.READER_ABI)
        self.matching = None if int(named["matching"], 16) == 0 else contract_at(named["matching"],
                                                                               poxAbi.MATCHING_ABI)
        self._contract_at = contract_at
        self._abi = poxAbi

    def at(self, block: int, function) -> Any:
        return self.reads.call_at(block, function)

    def params(self, block: int) -> tuple:
        """The pricing's params() at `block`."""
        return tuple(self.at(block, self.pricing.functions.params()))

    def price(self, block: int) -> int:
        """The first value of the reader's quote(): the price per CU-hour."""
        return int(self.at(block, self.reader.functions.quote())[0])

    def claims_on(self, block: int) -> bool:
        return self.matching is not None and bool(self.at(block, self.matching.functions.claimsOn()))

    def parameter_sets(self, block: int) -> List[tuple]:
        if self.matching is None:
            return []
        count = int(self.at(block, self.matching.functions.parameterSetCount()))
        return [tuple(self.at(block, self.matching.functions.parameterSet(i))) for i in range(count)]

    def fees(self, block: int, metadata1: str) -> Tuple[int, int, Tuple[int, int]]:
        """(the network's fee percent, the validators', (the template's, the securelock's))."""
        functions = self.pox.functions
        return (int(self.at(block, functions.NETWORK_FEE_PERCENT())),
                int(self.at(block, functions.VALIDATOR_FEE_PERCENT())),
                tuple(int(v) for v in self.at(block, functions.publisherFees(metadata1))))

    def chain_fee(self, block: int, terms: Settings) -> Tuple[int, int]:
        """(the chain fee, its serving gas in gas units) of chainFeeOf."""
        fee, _, serving = self.at(block, self.pox.functions.chainFeeOf(
            terms.relays_per_hour, terms.hours, terms.gas_level, terms.session, terms.commits, terms.new_keys))
        return int(fee), int(serving)

    def lowest_bid(self, block: int, terms: Settings, memory: int, epc: int, trustedzone: str,
                   page: int) -> Optional[int]:
        """The lowest bid at which a listed node matches (bidQuoteFor of the
        reader the PoxMatching names, every page); None where the PoX names
        no PoxMatching or no node is counted."""
        if self.matching is None:
            return None
        reader = self._contract_at(self.at(block, self.matching.functions.reader()), self._abi.MATCH_READER_ABI)
        template = bytes(Web3.keccak(text=trustedzone))
        band, start, carry = FIRST_BAND, 0, 0
        while True:
            counted, least, _, band, start, done = self.at(block, reader.functions.bidQuoteFor(
                min(terms.cpu, 255), min(memory, 255), min(terms.storage, 255), min(terms.bandwidth, 255),
                terms.hours, terms.required_gflops, terms.max_gflops, epc, template, 0, band, start, page, carry))
            carry = int(least)
            if done:
                return None if carry == NO_NODE else carry

    def dp_requests(self, block: int) -> int:
        """The PoX's count of DP requests (_getDPRequestsCount), every offer
        ever added."""
        return int(self.at(block, self.pox.functions._getDPRequestsCount()))

    def cheapest_offer(self, block: int, ask: tuple, max_gflops: int, first: int, last: int,
                       window: int) -> Optional[Tuple[int, int, int]]:
        """(id, tip per CU-hour, GFLOPS) of the cheapest AVAILABLE offer among
        DP requests `first` to `last` - 1 that covers `ask` and whose GFLOPS
        are at most `max_gflops` (0: any), the reader's cheapestOffer of each
        window of `window` ids: the lowest tip, between equal tips the lowest
        id; None where none does."""
        best = None
        for start in range(first, last, window):
            found_id, tip, gflops = self.at(block, self.reader.functions.cheapestOffer(
                start, min(window, last - start), ask, max_gflops))
            if int(gflops) and (best is None or (int(tip), int(found_id)) < (best[1], best[0])):
                best = (int(found_id), int(tip), int(gflops))
        return best

    def ledger_balance(self, block: int, wallet: str) -> int:
        return int(self.at(block, self.pox.functions.balanceOfLedger(wallet)))

    def token_balance(self, block: int, wallet: str) -> int:
        return int(self.at(block, self.token.functions.balanceOf(wallet)))

    def allowance(self, block: int, wallet: str) -> int:
        return int(self.at(block, self.token.functions.allowance(wallet, self.pox.address)))

    def image(self, block: int, registry, image_cid: str) -> Tuple[tuple, int]:
        """(imageRecords, imageEpcUnits) of a securelock image; NotHeld where
        either is no answer."""
        return (tuple(self.at(block, registry.functions.imageRecords(image_cid))),
                int(self.at(block, registry.functions.imageEpcUnits(image_cid))))

    def marked(self, block: int, image_cid: str) -> bool:
        """Whether PoxMatching marks the image (imageHealth), False where the PoX names none."""
        if self.matching is None:
            return False
        return bool(self.at(block, self.matching.functions.imageHealth(image_key(image_cid)))[4])

    def node_refusal(self, block: int, node: str, now: int) -> Optional[str]:
        """Why a request pinned to `node` gets no order, or None: no record in
        force, no offer, no bond, paused, or banned until a time."""
        terms = self.at(block, self.pox.functions.nodeTermsOf(node))
        record = self.at(block, self.pox.functions.recordOf(node))
        if not terms[0]:
            return f"the node {node} holds no record in force"
        if not record[7]:
            return f"the node {node} holds no offer"
        if not terms[1]:
            return f"the node {node} holds no bond"
        if terms[7]:
            return f"the node {node} is paused"
        if self.matching is not None:
            banned_until = int(self.at(block, self.matching.functions.nodeStanding(node))[2])
            if banned_until > now:
                return f"the node {node} is banned until {banned_until}"
        return None

    def open_requests(self, block: int, wallet: str, ids: List[int], held: set) -> List[Tuple[int, int]]:
        """(id, escrow) of each request of `ids`, which `wallet` added, that is
        AVAILABLE or whose order is OPEN at `block`, but those in `held`."""
        found = []
        for request_id in ids:
            if request_id in held:
                continue
            status = int(self.at(block, self.pox.functions.getDORequestStamp(request_id))[9])
            if status == REQUEST_BOOKED:
                booked, order_id = self.at(block, self.pox.functions.orderOfDORequest(request_id))
                if not booked or int(self.at(block, self.pox.functions.getOrderStatus(order_id))) != ORDER_OPEN:
                    continue
            elif status != REQUEST_AVAILABLE:
                continue
            found.append((request_id, int(self.at(block, self.pox.functions.escrowOf(request_id)))))
        return found


def block_at_time(reads: ChainReads, timestamp: int, head) -> int:
    """The first block whose time is at or past `timestamp`, by bisection
    over the block times up to `head` (a chain_reads.Block)."""
    low, high = 0, head.number
    while low < high:
        middle = (low + high) // 2
        if reads.block(middle).timestamp < timestamp:
            low = middle + 1
        else:
            high = middle
    return low


def added_by(pox, wallet: str, from_block: int, to_block: int, ranges: int) -> List[int]:
    """The ids of the _addDORequestEV logs of `wallet` from `from_block` to
    `to_block`, in queries of at most `ranges` blocks: what a replica holds,
    which may be less than the chain does."""
    ids = []
    start = from_block
    while start <= to_block:
        end = min(start + ranges - 1, to_block)
        for log in pox.events._addDORequestEV.get_logs(from_block=start, to_block=end,
                                                       argument_filters={"_from": wallet}):
            ids.append(int(log["args"]["_rowNumber"]))
        start = end + 1
    return sorted(set(ids))
