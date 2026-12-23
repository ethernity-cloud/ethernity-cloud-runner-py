"""EthernityCloudRunner reads the chain every CHAIN_POLL_SECONDS while it waits
for a session row's receipt (_poll_receipt), and gives the receipt up after
`max_attempts` blocks. No chain: the provider and the clock are stand-ins.
The wait for the order a node places is test_runner_order_wait.py's."""
from types import SimpleNamespace

from web3.exceptions import TransactionNotFound

from ethernity_cloud_runner_py import runner as runner_module
from ethernity_cloud_runner_py.runner import EthernityCloudRunner, CHAIN_POLL_SECONDS

TX = "0x" + "ab" * 32
BLOCK_TIME = 30


def _clock(monkeypatch):
    t = {"now": 0.0, "sleeps": []}
    monkeypatch.setattr(runner_module.time, "monotonic", lambda: t["now"])

    def sleep(s):
        t["sleeps"].append(s)
        t["now"] += s
    monkeypatch.setattr(runner_module.time, "sleep", sleep)
    return t


def _runner(receipt_after_reads):
    """A runner, and a provider that raises TransactionNotFound for the first `receipt_after_reads` receipt
    reads and then answers a mined receipt."""
    r = EthernityCloudRunner("BLOXBERG", "TESTNET")
    r.block_time = BLOCK_TIME
    reads = {"n": 0}

    def get_transaction_receipt(tx_hash):
        assert tx_hash == TX
        reads["n"] += 1
        if reads["n"] <= receipt_after_reads:
            raise TransactionNotFound(tx_hash)
        return {"status": 1, "blockNumber": 7}
    return r, SimpleNamespace(get_transaction_receipt=get_transaction_receipt), reads


def test_the_receipt_is_read_every_poll_interval_not_every_block(monkeypatch):
    t = _clock(monkeypatch)
    r, eth, reads = _runner(receipt_after_reads=3)
    assert r._poll_receipt(eth, TX, 10, lambda: True) == {"status": 1, "blockNumber": 7}
    assert reads["n"] == 4
    assert t["sleeps"] == [CHAIN_POLL_SECONDS] * 3
    assert t["now"] == 3 * CHAIN_POLL_SECONDS < BLOCK_TIME


def test_a_receipt_is_given_up_after_max_attempts_blocks(monkeypatch):
    t = _clock(monkeypatch)
    r, eth, reads = _runner(receipt_after_reads=10 ** 6)
    assert r._poll_receipt(eth, TX, 4, lambda: True) is None
    assert t["now"] == 4 * BLOCK_TIME
    assert reads["n"] == 4 * BLOCK_TIME // CHAIN_POLL_SECONDS + 1


def test_a_handle_that_is_no_longer_in_progress_ends_the_wait_without_a_read(monkeypatch):
    t = _clock(monkeypatch)
    r, eth, reads = _runner(receipt_after_reads=0)
    assert r._poll_receipt(eth, TX, 4, lambda: False) is None
    assert reads["n"] == 0 and t["sleeps"] == []
