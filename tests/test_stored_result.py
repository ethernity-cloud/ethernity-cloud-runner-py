"""stored_result against pox-smart-contract-litvm spec/ at SPEC_COMMIT: the
grammar of every vector of result-fields.json `stored`; each vector of
`v6t.vectors` and `v6t.longest` read in the members' order (the grammar, the
order, the PoX, the chain, the signer the file states, the form and the tag
over the pointer of the CID that follows the transaction, the code) with its
closing position and its run's block by position; `v6.writers` by position;
agent-objects.json `vectors.result`, `endedBeforeLoop` and `terminated`. Then
read_result over stored results signed here by the task wallet a client
challenge and field 3 derive, each test of its order failing in turn."""
import hashlib

import pytest
from eth_abi import encode
from eth_account import Account
from web3 import Web3

from ethernity_cloud_runner_py import proof_tags, stored_result
from ethernity_cloud_runner_py.ipfs import unixfs_cid
from ethernity_cloud_runner_py.proof_tags import OrderOf
from ethernity_cloud_runner_py.stored_result import (ADD_RESULT_SELECTOR, FieldRefused, closing_position,
                                                     pointer_of, read_result, read_stored, run_block, stored_cid)

from suite2_reference import hexbytes, spec

TRANSACTION_STATUSES = {"decoded", "otherOrder", "noCode"}


def _expected_read(expected, read):
    assert read.status == expected["status"]
    assert (read.status in TRANSACTION_STATUSES) == expected["transaction"]
    if expected["transaction"]:
        assert read.order_id == expected["orderId"] and read.signer == expected["signer"]
    assert read.code == expected.get("code")


def test_every_stored_vector_reads_as_the_file_states():
    vectors = spec("result-fields.json")["stored"]
    assert len(vectors) == 54
    for vector in vectors:
        _expected_read(vector["expected"], read_stored(vector["stored"].encode("utf-8"), 7))


def test_the_rest_after_the_transaction_is_held_as_bytes_and_named_as_a_cid_only_in_its_spelling():
    vectors = {v["name"]: v for v in spec("result-fields.json")["stored"]}
    assert read_stored(vectors["canonical"]["stored"].encode("utf-8"), 7).rest == b"bafkreiresultcid"
    assert read_stored(vectors["no-rest"]["stored"].encode("utf-8"), 7).rest is None
    assert read_stored(vectors["empty-rest"]["stored"].encode("utf-8"), 7).rest == b""
    assert stored_cid(b"bafkreiresultcid") is None and stored_cid(b"") is None and stored_cid(None) is None
    cid = unixfs_cid(b"result-fields result object")
    assert stored_cid(cid.encode("ascii")) == cid
    assert stored_cid(cid.upper().encode("ascii")) is None
    assert stored_cid((cid[:-1] + "b").encode("ascii")) is None
    assert stored_cid(cid.encode("ascii") + b"\n") is None
    tree = unixfs_cid(b"\x61" * 262145)
    assert tree.startswith("bafybei") and pointer_of(stored_cid(tree.encode("ascii")))[0] == 3
    assert pointer_of(cid)[0] == 2 and pointer_of(cid)[1:] == hashlib.sha256(b"result-fields result object").digest()


def _v6t():
    f = spec("result-fields.json")
    return f, f["v6t"], OrderOf(f["transaction"]["chainId"], f["v6t"]["pox"], 7, f["v6t"]["taskWallet"])


def _members_reading(stored, order, key):
    """The grammar, the binding to `order`, the signer it states, the form and the tag: the first failing
    test or None, with the grammar's reading."""
    read = read_stored(stored, order.order_id)
    assert read.status == "decoded"
    assert read.to == order.pox.lower() and read.chain_id in (0, order.chain_id)
    assert read.signer == order.task_wallet.lower()
    return proof_tags.v6t_check(read.result, key, order, pointer_of(stored_cid(read.rest))), read


def test_each_v6t_vector_reads_as_the_members_read_it_with_its_fields_by_position():
    f, v6t, order = _v6t()
    key = proof_tags.proof_key(v6t["proofKeyChallenge"])
    assert key == hexbytes(spec("proof-tags.json")["vectors"]["proofKey"]["proofKey"])
    for vector in v6t["vectors"]:
        why, read = _members_reading(vector["stored"].encode("utf-8"), order, key)
        assert stored_cid(read.rest) == vector["object"] or vector["name"] in ("another-object", "object-left-out")
        expected = vector["expected"]
        fields = read.result.split(":")
        if vector["suite"] == 1:
            assert why is None and read.code == int(expected["code"]), vector["name"]
            continue
        assert why == (None if expected["tag"] else expected["why"]), vector["name"]
        if why is not None:
            continue
        assert read.code == int(expected["code"]), vector["name"]
        position = closing_position(fields, fields[11] != "0f")
        stated = expected["closingPosition"]
        assert position == (None if stated is None else (int(stated["closeBlock"]), int(stated["closeRows"]))), \
            vector["name"]
        run = run_block(fields[:-1])
        if isinstance(vector["run"], dict):
            assert run == FieldRefused(20, vector["run"]["invalid"]["why"]), vector["name"]
        else:
            assert run == int(vector["run"]), vector["name"]


def test_field_20_is_read_from_a_suite_2_result_of_twenty_two_fields_alone():
    _, v6t, order = _v6t()
    vectors = {v["name"]: v for v in v6t["vectors"]}
    twenty = vectors["v6t-of-twenty-fields"]["result"].split(":")
    assert len(twenty) == 21 and run_block(twenty[:-1]) == FieldRefused(20, "absent")
    assert run_block(vectors["no-session"]["result"].split(":")[:-1]) == 30001190


def test_the_longest_stored_result_reads_on_its_chain_over_no_pointer():
    _, v6t, order = _v6t()
    longest = v6t["longest"]
    stored = longest["stored"].encode("ascii")
    assert len(stored) == longest["storedBytes"] == 2768
    read = read_stored(stored, 7)
    assert read.status == "decoded" and read.chain_id == int(longest["transaction"]["chainId"])
    assert len(read.rest) == 62 and stored_cid(read.rest) is None
    on_its_chain = order._replace(chain_id=int(longest["transaction"]["chainId"]))
    why, _ = _members_reading(stored, on_its_chain, proof_tags.proof_key(v6t["proofKeyChallenge"]))
    assert why is None and longest["expected"] == {"status": "decoded", "tag": True}


def test_each_writer_vector_reads_by_position():
    writers = spec("result-fields.json")["v6"]["writers"]
    assert len(writers) == 34
    for writer in writers:
        fields = writer["result"].split(":")
        assert len(fields) == writer["fieldCount"], writer["name"]
        position = closing_position(fields, writer["sessionRequest"])
        expected = writer["expected"]
        if "invalid" in expected:
            assert position == FieldRefused(expected["invalid"]["field"], expected["invalid"]["why"]), writer["name"]
        else:
            stated = expected["closingPosition"]
            assert position == (None if stated is None else (int(stated["closeBlock"]), int(stated["closeRows"]))), \
                writer["name"]
        run = run_block(fields)
        if isinstance(writer["run"], dict):
            assert run == FieldRefused(20, writer["run"]["invalid"]["why"]), writer["name"]
        else:
            assert run == int(writer["run"]), writer["name"]


def _agent():
    objects = spec("agent-objects.json")["vectors"]
    rows = spec("session-rows.json")
    order = OrderOf(objects["chainId"], objects["pox"], objects["orderId"], objects["taskWallet"])
    return objects, order, hexbytes(rows["suite2Session"]["proofKey"]), rows


@pytest.mark.parametrize("path", ["result.session", "result.plain", "endedBeforeLoop", "terminated"])
def test_the_agents_stored_results_read_with_their_code_and_cid(path):
    objects, order, key, _ = _agent()
    vector = objects
    for part in path.split("."):
        vector = vector[part]
    stored = vector["stored"].encode("ascii")
    assert len(stored) == vector["storedBytes"]
    why, read = _members_reading(stored, order, key)
    assert why is None and str(read.code) == vector["read"]["code"]
    assert stored_cid(read.rest) == vector["read"]["cid"]


def test_the_stored_result_above_the_bound_is_the_agents_of_2769_bytes():
    """The session result made from the plain example with field 13 padded with the digit 7, its gas limit of
    2^(8 x gasLimitBytes) - 1 and hello's CID, signed by the task wallet: 2,769 bytes, one above the PoX's
    bound, which the PoX does not take; its reading is that of any stored result."""
    objects, order, key, rows = _agent()
    above = objects["result"]["aboveBound"]
    v5 = spec("result-v5.json")["examples"]["plain"]["result"].split(":")
    body = ["v6t"] + v5[1:13] + ["etny-cu-delivered-gflops=" + "7" * above["digits"]] + v5[14:] + [
        "0", "0", "0", "0", "0", "30001190"]
    cid = objects["result"]["session"]["resultTxtCid"]
    body_text = ":".join(body)
    result = body_text + ":" + proof_tags.tag(key, proof_tags.result_tag_message(
        order, body_text.encode("utf-8"), pointer_of(cid))).hex()
    stored = _stored(result, rows["session"]["taskWalletPrivateKey"], order.chain_id, order.pox, order.order_id,
                     cid.encode("ascii"), gas=(1 << (8 * above["gasLimitBytes"])) - 1)
    assert len(stored) == above["storedBytes"] == 2769
    assert "0x" + hashlib.sha256(stored).hexdigest() == above["storedSha256"]
    why, read = _members_reading(stored, order, key)
    assert why is None and read.code == 0 and stored_cid(read.rest) == cid


# ---- read_result over results the derived task wallet signs ----

CHALLENGE = "c2f32ba661f2e628556f528ed4c593f58eaaf65c7dcde6e5abdbcf82798e64ba"
POX = Web3.to_checksum_address("0x" + "5a" * 20)
CHAIN = 8995
ORDER = 7


def _stored(result, key, chain_id, to, order_id, rest, gas=1_000_000):
    data = ADD_RESULT_SELECTOR + encode(["uint256", "string"], [order_id, result])
    transaction = {"nonce": 0, "gasPrice": 1_000_000, "gas": gas, "to": Web3.to_checksum_address(to), "value": 0,
                   "data": data}
    if chain_id:
        transaction["chainId"] = chain_id
    signed = Account.sign_transaction(transaction, key)
    text = b"v3:0x" + bytes(signed.raw_transaction).hex().encode("ascii")
    return text if rest is None else text + b":" + rest


def _task_key(challenge, field3):
    return "0x" + hashlib.sha256(hashlib.sha256((challenge + field3).encode()).hexdigest().encode()).hexdigest()


OBJECT = unixfs_cid(b"the result's object")


def _signed(code="0", field0="v6t", field3="k7p2x9qv4m1zr8t3hw6n", challenge=CHALLENGE, chain_id=CHAIN, to=POX,
            order_id=ORDER, tagged=OBJECT, rest=OBJECT.encode("ascii"), body_fields=21):
    """(stored result, the CID its tag covers) of a result string of `code`, `body_fields` fields and its
    tag, tagged under `challenge`'s proof key over the pointer of the CID `tagged` (None: no object), signed
    by the task wallet `challenge` and `field3` derive, with `rest` after the transaction and a colon (None:
    no colon)."""
    key = _task_key(challenge, field3)
    body = ":".join([field0, code, "a" * 64, field3, "0" * 64, "00", "", "0" * 64, "0", "1" * 64, "0", "0f",
                     "etny-esr-commits=0", "etny-cu-delivered-gflops=", "etny-esr-gas=0", "0", "1795464060", "0",
                     "0", "0", "30001190"][:body_fields])
    order = OrderOf(CHAIN, POX, ORDER, Account.from_key(key).address)
    tag = proof_tags.tag(proof_tags.proof_key(challenge),
                         proof_tags.result_tag_message(order, body.encode(), pointer_of(tagged)))
    return _stored(f"{body}:{tag.hex()}", key, chain_id, to, order_id, rest), tagged


def test_a_stored_result_of_the_derived_wallet_reads_with_its_code_and_its_cid():
    stored, cid = _signed()
    reading = read_result(stored, ORDER, CHAIN, POX.lower(), CHALLENGE)
    assert reading == (None, reading.read, 0, cid)
    assert reading.read.signer == Account.from_key(_task_key(CHALLENGE, "k7p2x9qv4m1zr8t3hw6n")).address.lower()
    pre_eip155, _ = _signed(chain_id=0)
    assert read_result(pre_eip155, ORDER, CHAIN, POX, CHALLENGE).why is None


def test_a_result_with_no_object_reads_over_no_pointer_and_names_no_cid():
    stored, _ = _signed(tagged=None, rest=None)
    assert b":bafk" not in stored
    reading = read_result(stored, ORDER, CHAIN, POX, CHALLENGE)
    assert reading.why is None and reading.cid is None
    assert read_result(_signed(tagged=None, rest=b"bafkreiresultcid")[0], ORDER, CHAIN, POX, CHALLENGE).why is None
    assert read_result(_signed(tagged=None)[0], ORDER, CHAIN, POX, CHALLENGE).why == "tag"


@pytest.mark.parametrize("why, signed, read_for", [
    ("notV3", lambda: (b"Order 7: Task execution failed", None), {}),
    ("noTransaction", lambda: (b"v3:Order 7: Task execution failed, no transaction.call was read", None), {}),
    ("otherOrder", lambda: _signed(order_id=8), {}),
    ("pox", lambda: _signed(to="0x" + "5b" * 20), {}),
    ("chain", lambda: _signed(chain_id=CHAIN + 1), {}),
    ("signer", lambda: _signed(), {"challenge": "d" * 64}),
    ("form", lambda: _signed(field0="v6"), {}),
    ("tag", lambda: _signed(rest=unixfs_cid(b"another object").encode()), {}),
    ("fields", lambda: _signed(body_fields=20), {}),
    ("noCode", lambda: _signed(code="+0"), {}),
])
def test_each_test_of_the_reading_fails_in_its_place(why, signed, read_for):
    """Each stored result fails one test and stands every test before it."""
    stored, _ = signed()
    reading = read_result(stored, ORDER, CHAIN, POX, read_for.get("challenge", CHALLENGE))
    assert reading.why == why and reading.code is None


def test_the_tests_are_the_members_order_with_the_count_of_fields_before_the_code():
    assert stored_result.READ_TESTS == ("notV3", "noTransaction", "otherOrder", "pox", "chain", "signer", "form",
                                        "tag", "fields", "noCode")


def test_a_signer_failure_comes_before_the_form_and_the_tag():
    """A result another wallet signed, of field 0 v6 and no tag: the signer is the first test that fails."""
    stored, _ = _signed(field0="v6", challenge="e" * 64)
    assert read_result(stored, ORDER, CHAIN, POX, CHALLENGE).why == "signer"
