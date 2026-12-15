"""The specification of pox-smart-contract-litvm the tests read: spec/<file>
at a named commit, read with `git show <commit>:spec/<file>` from a checkout
of that repository (POX_SMART_CONTRACT_LITVM, else the first
pox-smart-contract-litvm beside this repository or beside a directory above
it), never from a checkout's working tree. A file read at a commit is held to
its line of spec/MANIFEST.sha256 at the same commit."""
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

LITVM_ENV = "POX_SMART_CONTRACT_LITVM"
# The commit of pox-smart-contract-litvm whose spec/result-v5.json the result
# tests read.
RESULT_V5_COMMIT = "4ec996e6"
MANIFEST = "MANIFEST.sha256"
REPO = Path(__file__).resolve().parents[1]
LINE = re.compile(r"^([0-9a-f]{64})  (\S+)$")


def litvm_checkout():
    """POX_SMART_CONTRACT_LITVM, else the first pox-smart-contract-litvm
    beside this repository or beside a directory above it; None when none
    holds a .git."""
    candidates = []
    if os.environ.get(LITVM_ENV):
        candidates.append(Path(os.environ[LITVM_ENV]).resolve())
    candidates += [base.parent / "pox-smart-contract-litvm" for base in [REPO] + list(REPO.parents)]
    return next((c for c in candidates if (c / ".git").exists()), None)


def shown_at(checkout, file, commit):
    """The bytes of `git show <commit>:<file>` in `checkout`, or None when the
    checkout holds no such object."""
    run = subprocess.run(["git", "-C", str(checkout), "show", f"{commit}:{file}"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False)
    return run.stdout if run.returncode == 0 else None


def manifest_entries(data):
    """The entries {name: sha256} of a manifest in the sha256sum text format,
    with the checks of its form: LF lines, the last one ended, each line
    '<sha256>  <name>'."""
    if b"\r" in data:
        raise ValueError("the manifest holds a CR")
    if not data.endswith(b"\n"):
        raise ValueError("the manifest does not end with LF")
    entries = {}
    for line in data.decode("ascii").rstrip("\n").split("\n"):
        m = LINE.match(line)
        if not m:
            raise ValueError(f"a manifest line is not '<sha256>  <name>': {line!r}")
        entries[m.group(2)] = m.group(1)
    return entries


def manifest_at(checkout, commit):
    """The entries of spec/MANIFEST.sha256 at `commit` in `checkout`, or None
    when the checkout holds no such object."""
    data = shown_at(checkout, f"spec/{MANIFEST}", commit)
    return None if data is None else manifest_entries(data)


_loaded = {}


def spec_bytes(name, commit):
    """The bytes of spec/<name> at `commit`, held to its line of
    spec/MANIFEST.sha256 at that commit; None when no checkout is found or the
    checkout does not hold the commit. A file whose bytes do not hash to its
    line raises ValueError."""
    key = (commit, name)
    if key not in _loaded:
        checkout = litvm_checkout()
        data = shown_at(checkout, f"spec/{name}", commit) if checkout else None
        if data is not None:
            entries = manifest_at(checkout, commit)
            if entries is None or hashlib.sha256(data).hexdigest() != entries.get(name):
                raise ValueError(f"spec/{name} at {commit} does not hash to its line of spec/{MANIFEST} at {commit}")
        _loaded[key] = data
    return _loaded[key]


def not_held(commit):
    """The reason a test that reads spec/ at `commit` skips."""
    return f"no pox-smart-contract-litvm checkout holding {commit} (set {LITVM_ENV})"


def spec_or_skip(name, commit):
    """The parsed JSON of spec/<name> at `commit`; the test skips naming what
    is missing where no checkout holds the commit."""
    data = spec_bytes(name, commit)
    if data is None:
        pytest.skip(not_held(commit))
    return json.loads(data.decode("utf-8"))
