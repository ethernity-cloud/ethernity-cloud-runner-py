"""The specification files of pox-smart-contract-litvm the tests read, each at
its commit (tests/litvm_spec.py): spec/MANIFEST.sha256 at that commit is
LF-terminated sha256sum text naming each of them, and each file hashes to its
line there; where neither a local copy nor a checkout holds the commit those
tests skip. The local copies are ignored by git and none is tracked."""
import subprocess

import pytest

from litvm_spec import COPY_DIRS, MANIFEST, REPO, SPEC_COMMIT, copy_path, not_held, spec_bytes, spec_manifest

# The files the specification's README at SPEC_COMMIT gives the runners in its
# table of what each consumer copies, in the table's order.
RUNNERS_FILES = ["matching.md", "matching-rank.json", "ranking.json", "claim-stands.json", "result-fields.json",
                 "abi-selectors.json", "reserved-prefixes.json", "session-rows.json", "runner-terms.json",
                 "ledger.json", "output-seal.json", "agent-objects.json", "contract-blocks.json",
                 "challenge-line.json", "challenge-binding.json", "challenge-blob.json", "key-set.json",
                 "suite2-envelope.json", "proof-tags.json", "result-seal.json", "execution-spec.json",
                 "verdict-word.json", "gas-table.json", "handover.json", "result-v5.json", "session-commits.json"]
# Each commit the tests read and the files read at it.
PINNED = [(SPEC_COMMIT, RUNNERS_FILES)]


def git(*args):
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, check=False)


@pytest.mark.parametrize("commit,names", PINNED)
def test_the_manifest_at_the_commit_names_every_file_read_there(commit, names):
    entries = spec_manifest(commit)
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


@pytest.mark.parametrize("commit,names", PINNED)
def test_git_ignores_the_local_copy_of_every_file_read_and_of_its_manifest(commit, names):
    for name in [MANIFEST] + names:
        path = copy_path(name, commit).relative_to(REPO).as_posix()
        assert git("check-ignore", "-q", "--no-index", path).returncode == 0, f"{path} is not ignored"


def test_git_tracks_no_file_in_the_directories_of_the_local_copies():
    listed = git("ls-files", "--", *(d.relative_to(REPO).as_posix() for d in COPY_DIRS.values()))
    assert listed.returncode == 0
    assert listed.stdout == ""
