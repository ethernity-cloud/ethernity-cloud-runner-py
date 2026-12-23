"""A session handle's outputs and its summary. poll_outputs reads the rows in
one thread at a time, so on_output, wait_output and close in other threads
take each message once. close(wait=True) reads the summary with the keys and
the fields of the handle's request: those run_session() holds, or the CID of
the challenge alone, under which the runner's key store gives the keys, for a
handle attach_session() made. No chain: the reads, the rows and the runner's
result read are stand-ins."""
import logging
import threading
from types import SimpleNamespace

from ethernity_cloud_runner_py.result_keys import new_request_keys
from ethernity_cloud_runner_py.session import EthernityCloudSession

KEY = "0x" + "11" * 32
ORDER = 7
NODE = "0x" + "22" * 20
TASK_WALLET = "0x" + "33" * 20
ORDER_STRUCT = [None, NODE, 12, 9, 1]
SUMMARY = {"success": True, "value": "the session summary"}
REQUEST = {"input_transaction_hash": "0x" + "a1" * 32, "image_hash": "QmImage:securelock", "script_hash": "QmPayload",
           "file_set_hash": ""}


class _Reads:
    """The reads of session order ORDER on request 12 and DP request 9: PROCESSING within its hour until
    `settled`, with one output row on the DP request."""

    def __init__(self):
        self.settled = False

    def _getOrder(self, order_id):
        return ORDER_STRUCT[:4] + [2 if self.settled else 1]

    def _getDORequest(self, do_req):
        return [None, 1, 1, 10, 1, 1, 3, 1]

    def _getMetadataCountForRequest(self, do_req):
        return 0

    def _getMetadataCountForDPRequest(self, dp_req):
        return 1

    def _getMetadataValueForDPRequest(self, dp_req, index):
        return ["etny-so", "the output row"]


def _handle(keys=None, request=None):
    """(handle, runner, reads): a handle of ORDER, of `keys` and `request`, that attested TASK_WALLET, over a
    stand-in runner whose close row settles the order and whose get_result_from_order records what it is asked
    for and answers SUMMARY."""
    reads = _Reads()
    asked = []

    def get_result_from_order(order_id, keys=None, request=None):
        asked.append((order_id, keys, request))
        return dict(SUMMARY)

    def close_row(do_req, key, value):
        reads.settled = True
        return "0x" + "ab" * 32

    runner = SimpleNamespace(
        protocol_contract=SimpleNamespace(caller=lambda: reads),
        retry_operation=lambda read: read(),
        contract=SimpleNamespace(add_metadata_to_request=close_row,
                                 get_provider=lambda: SimpleNamespace(eth=SimpleNamespace())),
        enclave_public_key="certificate",
        trustedzone_key_set=None,
        network_config=SimpleNamespace(CHAIN_ID=80002),
        private_key=KEY,
        logger=logging.getLogger("test"),
        _poll_receipt=lambda provider, tx_hash, max_attempts, in_progress: {"status": 1},
        get_result_from_order=get_result_from_order,
        _release_session=lambda session: None,
        asked=asked)
    handle = EthernityCloudSession(runner, ORDER, keys=keys, request=request)
    handle._attested_wallet = TASK_WALLET
    return handle, runner, reads


def test_two_threads_polling_the_outputs_take_a_message_once():
    """The first poll is held while it verifies the row; a second poll of another thread meanwhile takes
    nothing, the row being the first poll's."""
    handle, _, _ = _handle()
    entered, release = threading.Event(), threading.Event()
    verified = []

    def verify(value):
        verified.append(value)
        if len(verified) == 1:
            entered.set()
            release.wait(2)
        return {"seq": 0, "ack": 0, "status": "ok", "code": 0, "data": "the answer"}

    handle._verify_output_row = verify
    taken = []
    first = threading.Thread(target=lambda: taken.extend(handle.poll_outputs()))
    first.start()
    assert entered.wait(5)
    second = threading.Thread(target=lambda: taken.extend(handle.poll_outputs()))
    second.start()
    second.join(0.3)
    release.set()
    first.join(5)
    second.join(5)
    assert [message["data"] for message in taken] == ["the answer"]
    assert len(handle.outputs) == 1
    assert verified == ["the output row"]


def test_close_reads_the_summary_with_the_keys_and_the_fields_of_the_handles_request():
    """The handle of run_session() holds its request's keys; the handle of attach_session() the CID of its
    challenge alone, and no task wallet stands in the place of the keys."""
    keys = new_request_keys()
    for given, request in ((keys, dict(REQUEST, challenge_cid="bafkreichallenge")),
                           (None, {"challenge_cid": "bafkreichallenge"})):
        handle, runner, _ = _handle(given, request)
        handle._verify_output_row = lambda value: None
        assert handle.close(wait=True, timeout=5) == SUMMARY
        assert runner.asked == [(ORDER, given, request)]
