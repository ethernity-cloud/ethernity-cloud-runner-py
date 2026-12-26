"""The fragments of contract/abi/poxAbi.py against pox-smart-contract-litvm at
SPEC_COMMIT: each function and event of the PoX, the pricing, the reader,
the matching, the matching's reader, the image registry and the state
registry is the entry of
spec/abi-selectors.json under its ABI file, by its signature and its
selector or topic0, and has the inputs and outputs of that entry in the ABI
file of abi/; the token's allowance, approve and balanceOf are
abi/IEthernityCloudERC20.json's, and faucet(), which no file of the
specification holds, is the selector of its signature. The approvals
contract's registry() of keySetAbi.py is held the same way."""
import pytest
from eth_utils import keccak

from ethernity_cloud_runner_py.contract.abi import poxAbi
from ethernity_cloud_runner_py.contract.abi.keySetAbi import APPROVALS_ABI
from ethernity_cloud_runner_py.request_terms import SET_LIMIT_SECONDS
from litvm_spec import SPEC_COMMIT, abi_or_skip, spec_or_skip

# Each fragment list with the ABI file abi-selectors.json names it under and
# that file's SHA-256 at SPEC_COMMIT.
HELD = [
    (poxAbi.POX_ABI, "EthernityImplementationV2_2_0.json",
     "6399eb972c0a90e18583f42a43219b83524412187bc1d86bec4f422816c2e9a1"),
    ([f for f in poxAbi.PRICING_ABI if f["name"] == "params"], "IPoxPricing.json",
     "a6efb579624491479057ca00627254cb0765cb80c65deb7072f65a8ff79a4d67"),
    ([f for f in poxAbi.PRICING_ABI if f["name"] == "hasBaseFee"], "PoxPricing.json",
     "7123436e52c07b752c6e65a8dcf7ba50ce365f4e00ec5b3ae3c7d8dd0145d490"),
    (poxAbi.READER_ABI, "IPoxReader.json", "dceae4e28876e7ccf5d58931d32bfda4afb6f27dfd11698ef57bad7005b43023"),
    (poxAbi.MATCHING_ABI, "IPoxMatching.json", "52e0579abde05de8ef5d1cfa24ba3e9e0b307be70cd85a4dbe039432aa7d621d"),
    (poxAbi.MATCH_READER_ABI, "IPoxMatchReader.json",
     "03048ce966e3a903a01784987914cddd482925434559618cce1afe81ac133af8"),
    (poxAbi.REGISTRY_ABI, "ECImageRegistryV4.json", "f9113c982deab8a4f74027aba71f69aa93c428f5bb80516a40129eb08ffd0bb3"),
    (poxAbi.STATE_REGISTRY_ABI, "EnclaveStateRegistry.json",
     "a1f1e31d2e8c9c814cb02a91bd08cbdd17b7a61fef6da1ee8282156a25c2a630"),
    (APPROVALS_ABI, "IPoxApprovals.json", "c5d636fdc30dcbe9086457da2e21c8cda1246b9897c35d098076e9be20de7315"),
]
TOKEN_FILE = ("IEthernityCloudERC20.json", "85b84248ae9378cad7c7e3acf4da72cf052020f415dfd7b55dfad3edd778620a")
# The selector of faucet(), keccak256("faucet()")'s first four bytes.
FAUCET_SELECTOR = "0xde5f72fd"
CASES = [(fragment, file, sha) for fragments, file, sha in HELD for fragment in fragments]


def _type(parameter):
    if parameter["type"].startswith("tuple"):
        return "(" + ",".join(_type(c) for c in parameter["components"]) + ")" + parameter["type"][5:]
    return parameter["type"]


def _signature(fragment):
    return f"{fragment['name']}({','.join(_type(p) for p in fragment['inputs'])})"


def _shape(parameters):
    """The names and types of `parameters`, tuples by their components, indexed where it is marked."""
    return [(p.get("name", ""), _type(p), p.get("indexed"), _shape(p.get("components", []))) for p in parameters]


def _entry_of(abi, fragment):
    entries = [e for e in (abi["abi"] if isinstance(abi, dict) else abi)
               if e.get("type") == fragment["type"] and e.get("name") == fragment["name"]
               and _signature(e) == _signature(fragment)]
    assert len(entries) == 1, f"{_signature(fragment)} is {len(entries)} entries of the ABI file"
    return entries[0]


@pytest.fixture(scope="module")
def selectors():
    return spec_or_skip("abi-selectors.json", SPEC_COMMIT)


@pytest.mark.parametrize("fragment, file, sha", CASES, ids=[f"{c[1]} {_signature(c[0])}" for c in CASES])
def test_each_fragment_is_its_entry_of_abi_selectors(selectors, fragment, file, sha):
    kind = fragment["type"]
    entries = [e for e in selectors["entries"]
               if e["abi"] == file and e["kind"] == kind and e["signature"] == _signature(fragment)]
    assert len(entries) == 1, f"abi-selectors.json holds {len(entries)} entries of {_signature(fragment)}"
    digest = "0x" + keccak(text=_signature(fragment)).hex()
    if kind == "event":
        assert entries[0]["topic0"] == digest
    else:
        assert entries[0]["selector"] == digest[:10]


@pytest.mark.parametrize("fragment, file, sha", CASES, ids=[f"{c[1]} {_signature(c[0])}" for c in CASES])
def test_each_fragment_has_the_inputs_and_outputs_of_its_abi_file(fragment, file, sha):
    entry = _entry_of(abi_or_skip(file, SPEC_COMMIT, sha), fragment)
    assert _shape(fragment["inputs"]) == _shape(entry["inputs"])
    assert _shape(fragment.get("outputs", [])) == _shape(entry.get("outputs", []))
    if fragment["type"] == "function":
        assert fragment["stateMutability"] == entry["stateMutability"]


def test_the_tokens_fragments_are_its_abi_files_and_faucet_is_its_signatures_selector():
    abi = abi_or_skip(TOKEN_FILE[0], SPEC_COMMIT, TOKEN_FILE[1])
    entries = abi["abi"] if isinstance(abi, dict) else abi
    for fragment in poxAbi.TOKEN_ABI:
        if fragment["name"] == "faucet":
            assert "0x" + keccak(text=_signature(fragment)).hex()[:8] == FAUCET_SELECTOR
            assert not [e for e in entries if e.get("name") == "faucet"]
            continue
        entry = _entry_of(abi, fragment)
        assert _shape(fragment["inputs"]) == _shape(entry["inputs"])
        assert _shape(fragment["outputs"]) == _shape(entry["outputs"])


def test_order_close_row_at_is_its_entry_and_set_limit_seconds_names_limit_seconds(selectors):
    """orderCloseRowAt(uint256), a view of one uint64, is its entry of abi-selectors.json (0x8bd01cf6) under
    EthernityImplementationV2_2_0.json and of that ABI file; the position SET_LIMIT_SECONDS is member 32 of
    PARAMETER_SET, limitSeconds, as IPoxMatching.json's parameterSet names it."""
    [fragment] = [f for f in poxAbi.POX_ABI if f["name"] == "orderCloseRowAt"]
    assert _signature(fragment) == "orderCloseRowAt(uint256)"
    [entry] = [e for e in selectors["entries"]
               if e["abi"] == HELD[0][1] and e["kind"] == "function" and e["signature"] == "orderCloseRowAt(uint256)"]
    assert entry["selector"] == "0x8bd01cf6" == "0x" + keccak(text=_signature(fragment)).hex()[:8]
    held = _entry_of(abi_or_skip(HELD[0][1], SPEC_COMMIT, HELD[0][2]), fragment)
    assert _shape(fragment["outputs"]) == _shape(held["outputs"]) == [("", "uint64", None, [])]
    assert fragment["stateMutability"] == held["stateMutability"] == "view"
    assert SET_LIMIT_SECONDS == 32 and poxAbi.PARAMETER_SET[SET_LIMIT_SECONDS][0] == "limitSeconds"
    matching = abi_or_skip("IPoxMatching.json", SPEC_COMMIT, HELD[4][2])
    [parameter_set] = [e for e in (matching["abi"] if isinstance(matching, dict) else matching)
                       if e.get("name") == "parameterSet"]
    assert parameter_set["outputs"][0]["components"][SET_LIMIT_SECONDS]["name"] == "limitSeconds"


def test_the_add_is_the_selector_of_runner_terms(selectors):
    terms = spec_or_skip("runner-terms.json", SPEC_COMMIT)
    add = next(f for f in poxAbi.POX_ABI if f["name"] == "addDORequestV2")
    assert "0x" + keccak(text=_signature(add)).hex()[:8] == terms["selectors"]["addDORequestV2"]
