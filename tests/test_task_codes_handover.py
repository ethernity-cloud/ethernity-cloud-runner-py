"""The task codes the trustedzone asserts at a handover or a termination
(41, 42, 43) and the session notice 54 are named, as the constants of
pox-smart-contract-litvm spec/result-v5.json at SPEC_COMMIT name them
(tests/litvm_spec.py; the tests that read it skip where no checkout holds the
commit)."""
import pytest

from ethernity_cloud_runner_py.enums import (
    ECOrderTaskStatus,
    task_status_name,
)
from ethernity_cloud_runner_py.session import SESSION_ERROR_CODE_NAMES, SESSION_STATUS_NAMES
from litvm_spec import SPEC_COMMIT, spec_or_skip


@pytest.fixture
def result_v5():
    return spec_or_skip("result-v5.json", SPEC_COMMIT)


def test_handover_and_termination_codes_are_named():
    assert task_status_name(41) == "SERVICE_TRANSFERRED"
    assert task_status_name(42) == "SERVICE_TRANSFER_FORCED"
    assert task_status_name(43) == "TERMINATED"


def test_the_codes_of_the_release_are_named_and_37_is_not():
    names = {44: "TRUSTEDZONE_FAILURE", 45: "PAYLOAD_DELIVERY_FAULT", 46: "INPUT_DELIVERY_FAULT",
             47: "CHAIN_UNAVAILABLE", 59: "NETWORK_UNAVAILABLE", 60: "PAYLOAD_CRASHED", 61: "CONTENT_TOO_LARGE",
             62: "SECURELOCK_SILENT", 63: "PAYLOAD_LOST"}
    assert {code: task_status_name(code) for code in names} == names
    assert task_status_name(37) == "UNKNOWN_37"


def test_the_table_matches_the_fixture_constants(result_v5):
    constants = result_v5["constants"]
    assert ECOrderTaskStatus[constants["serviceTransferredCode"]] == "SERVICE_TRANSFERRED"
    assert ECOrderTaskStatus[constants["serviceTransferForcedCode"]] == "SERVICE_TRANSFER_FORCED"


def test_session_notice_54_and_the_session_statuses_are_named(result_v5):
    assert SESSION_ERROR_CODE_NAMES[54] == "session-replay-unavailable"
    codes = result_v5["constants"]["sessionStatusCodes"]
    assert codes["transferred"] == 6 and codes["transfer-forced"] == 7
    assert {code: name for name, code in codes.items()} == SESSION_STATUS_NAMES


def test_the_transfer_examples_carry_the_handover_codes(result_v5):
    codes = {name: int(ex["inputs"]["taskCode"]) for name, ex in result_v5["examples"].items()}
    assert codes["transferred"] == 41
    assert codes["forced"] == 42
    assert task_status_name(codes["transferred"]) == "SERVICE_TRANSFERRED"
    assert task_status_name(codes["forced"]) == "SERVICE_TRANSFER_FORCED"
