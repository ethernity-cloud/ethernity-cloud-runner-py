"""The client challenge of a task and the blob it is sealed in.

The challenge is CLIENT_CHALLENGE_BYTES bytes from the operating system's
CSPRNG (secrets), written as lowercase hex; the trustedzone derives the task
wallet's key from it and its enclave challenge. create_task seals it with a
result key of the request's own in the blob of two fields
(challenge_blob.make_blob), as the envelope ECE2 of kind 0x01 to the
trustedzone's key set; the envelope and its line are test_suite2_envelope.py's
and test_challenge_form.py's.

No chain: the runner, its API and its add are request_standin.py's, the
trustedzone's key is test_set_network's and the test's side opens the
envelope (suite2_reference.open_envelope)."""
import base64
import hashlib
import random
import re
import secrets

import pytest
from eth_account import Account

from ethernity_cloud_runner_py import runner as runner_module
from ethernity_cloud_runner_py import utils as utils_module
from ethernity_cloud_runner_py.challenge_blob import read_blob
from ethernity_cloud_runner_py.errors import FeeCeilingError
from ethernity_cloud_runner_py.suite2_kem import KEM
from ethernity_cloud_runner_py.utils import CLIENT_CHALLENGE_BYTES, generate_client_challenge, generate_wallet

from ethernity_cloud_runner_py import ipfs
from request_standin import Kubo, task_runner
from suite2_reference import open_envelope
from test_set_network import TRUSTEDZONE_PRIVATE_KEY

CHALLENGE = re.compile(r"[0-9a-f]{64}")


def _refused(*arguments):
    raise FeeCeilingError("the fee is above the ceiling")


# ---- the challenge ----

def test_the_challenge_is_32_bytes_written_as_64_lowercase_hex_characters():
    assert CLIENT_CHALLENGE_BYTES == 32
    challenge = generate_client_challenge()
    assert CHALLENGE.fullmatch(challenge), challenge


def test_two_challenges_differ():
    assert generate_client_challenge() != generate_client_challenge()


def test_the_challenge_is_drawn_from_secrets(monkeypatch):
    monkeypatch.setattr(secrets, "token_hex", lambda nbytes: "ab" * nbytes)
    assert generate_client_challenge() == "ab" * 32


def test_the_challenge_does_not_follow_the_random_module(monkeypatch):
    """Every draw of the random module is a constant: the challenges still differ, and neither the
    utils nor the runner module holds the random module."""
    for name, constant in [("random", lambda: 0.0), ("getrandbits", lambda k: 0),
                           ("randrange", lambda *a, **kw: 0), ("randint", lambda a, b: a),
                           ("choice", lambda seq: seq[0]), ("choices", lambda population, *a, k=1, **kw: [population[0]] * k),
                           ("sample", lambda population, k, **kw: list(population)[:k]),
                           ("randbytes", lambda n: bytes(n))]:
        monkeypatch.setattr(random, name, constant)
    first, second = generate_client_challenge(), generate_client_challenge()
    assert CHALLENGE.fullmatch(first) and CHALLENGE.fullmatch(second)
    assert first != second
    assert not hasattr(utils_module, "random")
    assert not hasattr(runner_module, "random")


def test_each_task_seals_a_challenge_of_its_own_of_64_lowercase_hex_characters(monkeypatch, tmp_path):
    """create_task seals first the blob of the challenge it holds and of a result key of its own (the
    challenge's line, which opens under the trustedzone's key) and adds it to the caller's API; the add
    of the request is refused."""
    monkeypatch.setenv("ETHERNITY_CLOUD_HELD_DIR", str(tmp_path / "held"))
    monkeypatch.setenv("ETHERNITY_CLOUD_KEY_DIR", str(tmp_path / "keys"))
    kubo = Kubo()
    monkeypatch.setattr(ipfs.requests, "post", kubo.post)
    runner = task_runner(_refused)
    entry = runner.network_config
    challenges, result_keys = [], []
    for _ in range(2):
        with pytest.raises(FeeCeilingError):
            runner.create_task("code")
        envelope = base64.b64decode(runner.challenge_line, validate=True)
        challenge, result_key = read_blob(open_envelope(envelope, TRUSTEDZONE_PRIVATE_KEY, entry.CHAIN_ID,
                                                        entry.PROTOCOL_ADDRESS).decode("utf-8"))
        assert challenge == runner.request_keys.client_challenge
        assert result_key == KEM.result_key_pair(runner.request_keys.result_key_seed)[1]
        challenges.append(runner.request_keys.client_challenge.encode("utf-8"))
        result_keys.append(result_key)
    assert all(re.fullmatch(rb"[0-9a-f]{64}", challenge) for challenge in challenges), challenges
    assert challenges[0] != challenges[1] and result_keys[0] != result_keys[1]
    assert len(kubo.added) == 4


def test_the_task_wallet_of_a_64_character_challenge_is_the_trustedzones():
    """generate_wallet derives the address etny-pynithy's get_wallet_address derives: the key is the
    SHA-256 of the lowercase hex SHA-256 of the challenge followed by the enclave challenge."""
    challenge, enclave_challenge = generate_client_challenge(), "abcdefghijklmnopqrst"
    inner = hashlib.sha256((challenge + enclave_challenge).encode()).hexdigest()
    key = hashlib.sha256(inner.encode()).hexdigest()
    assert generate_wallet(challenge, enclave_challenge) == Account.from_key(key).address
