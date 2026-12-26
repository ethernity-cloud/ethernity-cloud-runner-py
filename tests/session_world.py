"""A suite-2 session on the stand-in chain (runner_world.py) at the order, the
chain and the PoX of spec/session-rows.json's vectors: order `orderId` of
request 0 of the runner's wallet, PROCESSING (or OPEN), placed and approved
at the chain's time, its request a session's of `hours`, its strings logged
in its createdBlock; the node's start of the session and its output rows,
input rows of the order, its termination and its result, each landing in the
next block; and the handle of the session (EthernityCloudSession) of a
request whose keys are the vectors' challenge and `seed` and whose
trustedzone build's certificate is `key_pem`, on a runner whose storage is a
Kubo API of the caller's own (request_standin.Kubo) that serves the objects
it holds."""
import logging

from eth_utils import to_checksum_address
from hexbytes import HexBytes
from web3.datastructures import AttributeDict

import ethernity_cloud_runner_py.ipfs as ipfs_module
from ethernity_cloud_runner_py import proof_tags, session_rows, task_digest
from ethernity_cloud_runner_py.enums import ZERO_CHECKSUM
from ethernity_cloud_runner_py.ipfs import cidv1_raw
from ethernity_cloud_runner_py.request_strings import image_string, input_string
from ethernity_cloud_runner_py.result_keys import RequestKeys
from ethernity_cloud_runner_py.session import PROGRAM_ENDED_TEXT, Build, EthernityCloudSession
from chain_standin import Approvals, KeyStore, Validators
from request_standin import API, Kubo
from runner_world import ADDRESSES, COMPOSE, SECURELOCK_TREE, TRUSTEDZONE, TRUSTEDZONE_TREE, WALLET, world

NODE = to_checksum_address("0x" + "22" * 20)
OTHER = to_checksum_address("0x" + "44" * 20)
STATUS = {name: number for number, name in session_rows.OUTPUT_STATUS.items()}
# The ack of an output row that answers no input (spec/output-seal.json rows.noInputAck), which
# tests/test_session_rows.py holds to the file.
NO_INPUT_ACK = 2 ** 64 - 1
# The CID of the challenge line the session's request names.
CHALLENGE_CID = cidv1_raw(b"the challenge line")


class Logged(logging.Handler):
    """The records of the runner's logger, (level name, message) in order."""

    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append((record.levelname, record.getMessage()))

    def texts(self):
        return "\n".join(message for _, message in self.records)


def session_world(monkeypatch, sr, key_pem, seed=bytes(32), hours=1, admitted=16, key_set=None, matching=True,
                  status=1, create=True):
    """The world of order sr["orderId"]'s session: `key_set` the trustedzone's key set its inputs are sealed to
    (key_sets.KeySet, None for none held); `matching` whether the PoX names a PoxMatching; `status` the order's
    (1 PROCESSING, 0 OPEN). With `create` w.session is the handle."""
    w = world(monkeypatch, matching=matching, chain_id=sr["chainId"], pox_address=sr["pox"])
    order_id = sr["orderId"]
    w.kubo = Kubo()
    monkeypatch.setattr(ipfs_module.requests, "post", w.kubo.post)
    monkeypatch.setattr(ipfs_module.requests, "get", w.kubo.get)
    w.runner.set_storage_ipfs(API)
    w.logged = Logged()
    w.runner.logger.addHandler(w.logged)
    w.runner.set_log_level("DEBUG")
    now = w.chain.blocks[-1]["timestamp"]
    strings = (image_string(SECURELOCK_TREE, TRUSTEDZONE, COMPOSE, CHALLENGE_CID), f"v4:{CHALLENGE_CID}:{'0' * 64}",
               input_string("", ZERO_CHECKSUM, True), "")
    w.chain.actions.append((w.pox_address, "0x" + "00" * 20, "add_request", (WALLET, hours, strings, order_id)))
    for _ in range(order_id):
        w.pox.orders.append({"owner": OTHER, "node": NODE, "request": 0, "status": 2, "placed_at": now,
                             "approved_at": now, "start_timeout": 900, "outcome": 0})
    w.pox.orders.append({"owner": WALLET, "node": NODE, "request": 0, "status": status, "placed_at": now,
                         "approved_at": now if status == 1 else 0, "start_timeout": 900, "outcome": 0})
    w.chain.mine()
    w.order_id, w.placed_at, w.sr = order_id, now, sr
    w.pox_contract = w.runner.contract.pox_contract
    w.key = proof_tags.proof_key(sr["suite2Session"]["challenge"])
    w.order = proof_tags.OrderOf(sr["chainId"], sr["pox"], order_id, sr["session"]["taskWallet"])
    w.keys = RequestKeys(sr["suite2Session"]["challenge"], seed)
    w.build = Build(TRUSTEDZONE_TREE, key_pem, key_set)

    def act(method, *arguments, sender=None):
        w.chain.actions.append((w.pox_address, sender or NODE, method, (order_id,) + arguments))

    def start(attestation=None):
        """The node's start with `attestation` (hex), the vectors' by default."""
        given = attestation or sr["suite2Session"]["start"]["attestation"]
        act("start_session", sr["session"]["taskWallet"], bytes.fromhex(given[2:]), admitted)

    w.start = start
    w.output = lambda row, signature=b"": act("output_row", bytes(row), bytes(signature))
    w.input = lambda row: act("addInput", bytes(row), sender=WALLET)
    w.terminate = lambda: act("terminateOrder", sender=WALLET)
    w.result = lambda stored: act("post_result", bytes(stored))

    def row(position, ack, status="ok", code=0, sha256=bytes(32), kind=2, digest=bytes(32)):
        """An output row at `position` tagged under the proof key of the vectors' challenge."""
        fields = (bytes([session_rows.OUTPUT_ROW_VERSION]) + int(ack).to_bytes(8, "big") + bytes([STATUS[status]])
                  + int(code).to_bytes(4, "big") + bytes([kind]) + bytes(digest) + bytes(sha256)
                  + (1200 + position).to_bytes(8, "big"))
        return fields + proof_tags.tag(w.key, proof_tags.output_tag_message(w.order, position, fields))

    w.row = row

    def ended_row(position, code):
        """The notice at `position` of a program that ended before its session opened under `code`: an error row
        that answers no input, its bytes 47 to 78 the output row's digest of the notice's text at `position`."""
        return row(position, NO_INPUT_ACK, "error", code,
                   sha256=task_digest.output_row_digest(w.key, w.order, position, PROGRAM_ENDED_TEXT.encode("utf-8")))

    w.ended_row = ended_row
    w.handle = lambda position: {"order_id": order_id, "position": position}

    def mine(seconds=0):
        """A block made now, the clock moved on by `seconds` first."""
        w.clock.now += seconds
        w.chain.mine()

    w.mine = mine
    def make():
        """A handle of the session, held among the runner's handles as run_session() holds one."""
        session = EthernityCloudSession(w.runner, order_id, keys=w.keys, request={"challenge_cid": CHALLENGE_CID},
                                        securelock_hash=SECURELOCK_TREE, trustedzone=TRUSTEDZONE, build=w.build)
        w.runner._sessions.append(session)
        w.runner.running = True
        return session

    w.make = make
    w.session = make() if create else None
    return w


def gate(w, ks, trees):
    """The gate of the key sets over key-set.json `ks`: the registry holds the securelock image's key set and
    session under SECURELOCK_TREE and the trustedzone image's under each of `trees`, and the validators' key
    store, reached through the approvals contract the PoX names, records each key set's digest."""
    images = ks["vectors"]["images"]
    securelock, trustedzone = images["securelock"], images["trustedzone"]
    w.registry.key_sets[SECURELOCK_TREE] = bytes.fromhex(securelock["value"][2:])
    w.registry.sessions[SECURELOCK_TREE] = securelock["session"]
    for tree in trees:
        w.registry.key_sets[tree] = bytes.fromhex(trustedzone["value"][2:])
        w.registry.sessions[tree] = trustedzone["session"]
    validators, store = (to_checksum_address("0x" + byte * 20) for byte in ("a2", "a3"))
    approvals = w.chain.deploy(ADDRESSES["approvals"], Approvals())
    approvals.registry_address = validators
    w.chain.deploy(validators, Validators(store))
    w.chain.deploy(store, KeyStore({image["recordName"]: (image["record"]["version"],
                                                           bytes.fromhex(image["record"]["key"][2:]), 0)
                                    for image in (securelock, trustedzone)}))


def input_rows(w):
    """The bytes of the order's input rows on the chain, in their blocks' order."""
    return logged_rows(w, "InputRow")


def logged_rows(w, event):
    """The `row` of each log of `event` of the world's PoX on the chain, in order."""
    pox = w.pox_contract
    found = []
    for block in w.chain.blocks:
        for log in block["logs"]:
            if log["address"].lower() != w.pox_address.lower():
                continue
            try:
                found.append(bytes(getattr(pox.events, event)().process_log(_formatted(log))["args"]["row"]))
            except Exception:
                continue
    return found


def _formatted(log):
    """A stand-in chain's log in the form web3 gives a log."""
    return AttributeDict({"address": log["address"], "topics": [HexBytes(t) for t in log["topics"]],
                          "data": HexBytes(log["data"]), "blockNumber": int(log["blockNumber"], 16),
                          "transactionHash": HexBytes(log["transactionHash"]), "transactionIndex": 0,
                          "blockHash": HexBytes(log["blockHash"]), "logIndex": int(log["logIndex"], 16),
                          "removed": False})


def texts(w):
    """The messages the runner's logger gave, one a line."""
    return w.logged.texts()
