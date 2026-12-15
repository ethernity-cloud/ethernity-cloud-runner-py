"""The specification files of pox-smart-contract-litvm the tests read, each at
its commit (tests/litvm_spec.py): spec/MANIFEST.sha256 at that commit is
LF-terminated sha256sum text naming each of them, and each file hashes to its
line there. Without a checkout holding the commit the tests skip."""
import pytest

from litvm_spec import MANIFEST, RESULT_V5_COMMIT, litvm_checkout, manifest_at, not_held, spec_bytes

# Each commit the tests read and the files read at it.
PINNED = [(RESULT_V5_COMMIT, ["result-v5.json"])]


@pytest.mark.parametrize("commit,names", PINNED)
def test_the_manifest_at_the_commit_names_every_file_read_there(commit, names):
    checkout = litvm_checkout()
    entries = manifest_at(checkout, commit) if checkout else None
    if entries is None:
        pytest.skip(not_held(commit))
    assert list(entries) == sorted(entries), "manifest names are not in bytewise order"
    for name in names:
        assert name in entries, f"{name} is not in spec/{MANIFEST} at {commit}"


@pytest.mark.parametrize("commit,names", PINNED)
def test_every_file_read_at_the_commit_hashes_to_its_manifest_line(commit, names):
    if spec_bytes(names[0], commit) is None:
        pytest.skip(not_held(commit))
    for name in names:
        assert spec_bytes(name, commit) is not None, f"spec/{name} is not readable at {commit}"
