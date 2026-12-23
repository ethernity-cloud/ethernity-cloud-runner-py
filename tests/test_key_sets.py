"""key_sets, the gate before the runner seals, against pox-smart-contract-litvm
spec/ at SPEC_COMMIT: key-set.json's readers' cases (K1 to K7) and the -unsafe
readers' cases (K1 to K5), the runner's outcomes for both images on the
attested road and on the -unsafe road, the images' values, and the selectors
of the views the runner reads (key-set.json registry.views, abi-selectors.json
entries). The chain reads go through ChainKeySetReads over stand-in contracts,
and through get_enclave_details over the stand-in RPC of test_set_network."""
import hashlib
from types import SimpleNamespace

import pytest
from eth_utils import function_abi_to_4byte_selector

from ethernity_cloud_runner_py import key_sets
from ethernity_cloud_runner_py.contract.abi.poxAbi import REGISTRY_ABI
from ethernity_cloud_runner_py.contract.abi.keySetAbi import (APPROVALS_ABI, KEY_STORE_ABI, POX_APPROVALS_ABI,
                                                             VALIDATOR_REGISTRY_ABI)
from ethernity_cloud_runner_py.key_sets import (ChainKeySetReads, KeySet, KeySetRefused, image_refusal,
                                                record_name, runner_key_set)

from ethernity_cloud_runner_py.enums import ECStatus

from suite2_reference import hexbytes, spec
from test_set_network import (AMOY, RECORDS, RESOURCES, SECURELOCK, SECURELOCK_KEY_SET, TESTNET_UNSAFE,
                              TRUSTEDZONE_KEY_SET, TRUSTEDZONE_PUBLIC_KEY, _run, _runner, chain)


def key_set_spec():
    return spec("key-set.json")


def value_of(case):
    """The value a case names: inline, or by its path under vectors."""
    if "valueIs" in case:
        if case["valueIs"] is None:
            return b""
        node = key_set_spec()["vectors"]
        for part in case["valueIs"].split("."):
            node = node[part]
        return hexbytes(node)
    return hexbytes(case["value"])


def record_of(record):
    return int(record["version"]), hexbytes(record["key"])


def test_the_registry_views_are_the_files_selectors():
    selectors = {view["signature"]: view["selector"] for view in key_set_spec()["registry"]["views"]}
    entries = {entry["signature"]: entry.get("selector", entry.get("value"))
               for entry in spec("abi-selectors.json")["entries"]}
    by_name = {entry["name"]: entry for entry in REGISTRY_ABI if entry.get("type") == "function"}
    for name in ("imageKeySet", "trustedZoneImageKeySet", "getImageSession", "getTrustedZoneImageSession",
                 "getLatestImageVersionPublicKey", "getLatestTrustedZoneImageCertPublicKey"):
        entry = by_name[name]
        signature = f"{name}({','.join(i['type'] for i in entry['inputs'])})"
        selector = "0x" + function_abi_to_4byte_selector(entry).hex()
        assert selector == selectors.get(signature, entries.get(signature)), signature
    for abi, signature in ((POX_APPROVALS_ABI, "approvalsAddress()"), (APPROVALS_ABI, "registry()")):
        assert "0x" + function_abi_to_4byte_selector(abi[0]).hex() == entries[signature]


def test_each_readers_case_fails_the_check_the_file_names_and_reads_no_further():
    cases = key_set_spec()["vectors"]["readers"]["cases"]
    assert len(cases) == 20
    for case in cases:
        reads = []

        def session():
            reads.append("session")
            return case["session"]

        def record(name):
            reads.append(name)
            return record_of(case["record"])

        expected = case["expected"]
        assert image_refusal(value_of(case), session, record, unsafe=False) == expected, case["name"]
        if expected in (None, "K7a", "K7b"):
            assert reads == ["session", case["session"] + key_sets.RECORD_SUFFIX], case["name"]
        elif expected == "K6":
            assert reads == ["session"], case["name"]
        else:
            assert reads == [], case["name"]


def test_each_unsafe_readers_case_fails_the_check_the_file_names_and_reads_neither_session_nor_record():
    cases = key_set_spec()["vectors"]["unsafe"]["readers"]["cases"]
    assert cases
    for case in cases:
        def unread(*_):
            raise AssertionError("read on the -unsafe road")

        assert image_refusal(value_of(case), unread, unread, unsafe=True) == case["expected"], case["name"]


def test_the_record_name_is_the_session_name_and_the_suffix_of_1_to_247_bytes_without_a_slash():
    assert record_name("spec-app") == "spec-app/keyset/2"
    assert record_name("s" * 247) == "s" * 247 + "/keyset/2"
    for refused in ("", "s" * 248, "a/b", "é" * 124):
        assert record_name(refused) is None


def test_each_image_value_is_its_public_key_at_its_version_and_its_record_its_digest():
    for name, image in key_set_spec()["vectors"]["images"].items():
        if not isinstance(image, dict):
            continue
        value = hexbytes(image["value"])
        assert key_sets.value_refusal(value) is None, name
        assert key_sets.key_set(value) == KeySet(image.get("keyVersion", 1), hexbytes(image["publicKey"])), name
        assert hashlib.sha256(value).hexdigest() == image["valueSha256"].replace("0x", ""), name
        if int(image["record"]["version"]):
            assert key_sets.record_refusal(value, record_of(image["record"])) is None, name
        else:
            assert key_sets.record_refusal(value, record_of(image["record"])) == "K7a", name


class Reads:
    """KeySetReads of one case: the values, sessions and records it gives."""

    def __init__(self, case, unsafe):
        self.case, self.unsafe, self.log = case, unsafe, []

    def securelock_value(self, image_hash):
        self.log.append(("value", image_hash))
        return value_of(self.case["securelock"])

    def trustedzone_value(self, image_hash):
        self.log.append(("value", image_hash))
        return value_of(self.case["trustedzone"])

    def securelock_session(self, image_hash):
        assert not self.unsafe
        return self.case["securelock"]["session"]

    def trustedzone_session(self, image_hash):
        assert not self.unsafe
        return self.case["trustedzone"]["session"]

    def record(self, name):
        assert not self.unsafe
        for kind in ("securelock", "trustedzone"):
            if name == self.case[kind]["session"] + key_sets.RECORD_SUFFIX:
                return record_of(self.case[kind]["record"])
        raise AssertionError(f"no record named {name}")


@pytest.mark.parametrize("road", ["attested", "unsafe"])
def test_each_runner_outcome_is_the_files(road):
    vectors = key_set_spec()["vectors"]
    cases = vectors["runner"]["cases"] if road == "attested" else vectors["unsafe"]["runner"]["cases"]
    assert cases
    for case in cases:
        reads = Reads(case, road == "unsafe")
        expected = case["expected"]
        if expected.get("refused"):
            with pytest.raises(KeySetRefused) as refused:
                runner_key_set(reads, "QmSecurelock", "QmTrustedzone", road == "unsafe", ("app", "tz"), "0xRegistry")
            assert (refused.value.securelock, refused.value.trustedzone) == (
                expected["securelock"], expected["trustedzone"]), case["name"]
            assert "No request is sent" in str(refused.value)
            for kind, check in (("securelock", expected["securelock"]), ("trustedzone", expected["trustedzone"])):
                if check is not None:
                    assert f"the {kind} image" in str(refused.value) and key_sets.CHECKS[check] in str(refused.value)
        else:
            assert expected["suite"] == key_sets.SUITE
            assert runner_key_set(reads, "QmSecurelock", "QmTrustedzone", road == "unsafe", ("app", "tz"),
                                  "0xRegistry") == KeySet(expected["keyVersion"], hexbytes(expected["key"]))
        assert reads.log == [("value", "QmSecurelock"), ("value", "QmTrustedzone")], case["name"]


class Function:
    def __init__(self, log, name, answer):
        self.log, self.name, self.answer = log, name, answer

    def __call__(self, *args):
        self.log.append((self.name, args))
        return SimpleNamespace(call=lambda: self.answer(*args) if callable(self.answer) else self.answer)


def stand_in(log, address, **answers):
    return SimpleNamespace(address=address, functions=SimpleNamespace(
        **{name: Function(log, f"{address}.{name}", answer) for name, answer in answers.items()}))


def test_the_chain_reads_reach_the_key_store_through_the_pox_once_and_read_each_view():
    log = []
    registry = stand_in(log, "registry", imageKeySet=lambda h, s: b"\x01" + h.encode() + bytes([s]),
                        trustedZoneImageKeySet=lambda h, s: b"\x02" + h.encode() + bytes([s]),
                        getImageSession=lambda h: "app-session", getTrustedZoneImageSession=lambda h: "tz-session")
    pox = stand_in(log, "pox", approvalsAddress="approvals")
    contracts = {
        ("approvals", "APPROVALS"): stand_in(log, "approvals", registry="validators"),
        ("validators", "VALIDATORS"): stand_in(log, "validators", keyStore="store"),
        ("store", "STORE"): stand_in(log, "store", identityKey=lambda name: (3, name.encode(), 9)),
    }
    abis = {id(APPROVALS_ABI): "APPROVALS", id(VALIDATOR_REGISTRY_ABI): "VALIDATORS", id(KEY_STORE_ABI): "STORE"}
    made = []
    reads = ChainKeySetReads(registry, pox, lambda address, abi: made.append(address) or contracts[(address, abis[id(abi)])],
                             lambda read: read())
    assert reads.securelock_value("QmA") == b"\x01QmA\x02"
    assert reads.trustedzone_value("QmB") == b"\x02QmB\x02"
    assert (reads.securelock_session("QmA"), reads.trustedzone_session("QmB")) == ("app-session", "tz-session")
    assert reads.record("app-session/keyset/2") == (3, b"app-session/keyset/2")
    assert reads.record("tz-session/keyset/2") == (3, b"tz-session/keyset/2")
    assert made == ["approvals", "validators", "store"]
    assert [entry[0] for entry in log] == [
        "registry.imageKeySet", "registry.trustedZoneImageKeySet", "registry.getImageSession",
        "registry.getTrustedZoneImageSession", "pox.approvalsAddress", "approvals.registry",
        "validators.keyStore", "store.identityKey", "store.identityKey"]


# ---- the gate in a run, over the stand-in RPC of test_set_network ----

def _sends(chain):
    return [step for step in chain.log if step[0] == "send"]


def test_a_run_holds_the_trustedzones_key_set_it_seals_to(chain):
    runner = _runner(AMOY)
    _run(runner)
    assert runner.trustedzone_key_set == KeySet(1, TRUSTEDZONE_PUBLIC_KEY)


@pytest.mark.parametrize("answers,securelock,trustedzone", [
    ({"imageKeySet": [b""]}, "K1", None),
    ({"trustedZoneImageKeySet": [b""]}, None, "K1"),
    ({"imageKeySet": [b""], "trustedZoneImageKeySet": [b""]}, "K1", "K1"),
    ({"trustedZoneImageKeySet": [TRUSTEDZONE_KEY_SET[:-1]]}, None, "K2"),
    ({"getImageSession": ["a/b"]}, "K6", None),
    ({"identityKey": lambda arguments: [0, b"", 0]}, "K7a", "K7a"),
    ({"identityKey": lambda arguments: [2, RECORDS[arguments[0]][1], 0]}, "K7b", "K7b"),
], ids=["securelock-K1", "trustedzone-K1", "both-K1", "trustedzone-K2", "securelock-K6", "no-records", "version-2"])
def test_a_run_whose_image_fails_the_gate_ends_before_any_transaction(chain, answers, securelock, trustedzone):
    chain.answers.update(answers)
    runner = _runner(AMOY)
    runner.run(RESOURCES, SECURELOCK, "v3", "code")
    runner.task_thread.join(10)
    assert runner.status == ECStatus.ERROR
    assert runner.last_error.startswith("No request is sent: in the Image Registry ")
    for kind, check in (("securelock", securelock), ("trustedzone", trustedzone)):
        named = f"the {kind} image" in runner.last_error
        assert named == (check is not None)
        if check is not None:
            assert f"({check}): {key_sets.CHECKS[check]}" in runner.last_error
    assert _sends(chain) == []
    assert runner.trustedzone_key_set is None


def test_an_unsafe_run_reads_no_session_and_no_record_and_holds_values_to_k1_to_k5(chain):
    runner = _runner(TESTNET_UNSAFE)
    runner.run(RESOURCES, f"{SECURELOCK}-unsafe", "v3", "code")
    runner.task_thread.join(10)
    assert runner.status == ECStatus.SUCCESS
    assert runner.trustedzone_key_set == KeySet(1, TRUSTEDZONE_PUBLIC_KEY)
    read = [step[3] for step in chain.log if step[0] == "read"]
    # approvalsAddress is read once, by the check of the PoX before the images.
    assert "getImageSession" not in read and "identityKey" not in read and read.count("approvalsAddress") == 1
    assert read.index("approvalsAddress") < read.index("imageKeySet")
    chain.answers.update({"imageKeySet": [SECURELOCK_KEY_SET[:6] + b"\x00\x00\x00\x00" + SECURELOCK_KEY_SET[10:]]})
    del chain.log[:]
    runner.run(RESOURCES, f"{SECURELOCK}-unsafe", "v3", "code")
    runner.task_thread.join(10)
    assert runner.status == ECStatus.ERROR and "the securelock image my-dapp-securelock-unsafe (K5)" in runner.last_error
    assert _sends(chain) == []
