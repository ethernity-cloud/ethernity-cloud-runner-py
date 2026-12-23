"""The specification of pox-smart-contract-litvm the tests read: spec/<file>
at a named commit. A file is read from its local copy in the directory of its
commit (COPY_DIRS), else with `git show <commit>:spec/<file>` from a checkout
of that repository (POX_SMART_CONTRACT_LITVM, else the first
pox-smart-contract-litvm beside this repository or beside a directory above
it), never from a checkout's working tree, and then written to its local
copy. A file is held to its line of spec/MANIFEST.sha256 at the same commit,
read the same way; a file that does not hash to its line raises ValueError.
An ABI file of the same commit, abi/<file>, is read the same way and held to
the SHA-256 its test names (abi_or_skip). The local copies are ignored by git
(.gitignore) and never committed."""
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

LITVM_ENV = "POX_SMART_CONTRACT_LITVM"
# The commit of pox-smart-contract-litvm whose spec/ and abi/ the tests read:
# the specification of the PoX 2.0 release.
SPEC_COMMIT = "33153c03"
MANIFEST = "MANIFEST.sha256"
REPO = Path(__file__).resolve().parents[1]
# The directory of the local copies of each commit's spec/ files; its abi/
# folder holds the copies of the commit's ABI files.
COPY_DIRS = {
    SPEC_COMMIT: Path(__file__).resolve().parent / "spec" / SPEC_COMMIT,
}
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


def copy_path(name, commit):
    """The path of the local copy of spec/<name> at `commit`."""
    return COPY_DIRS[commit] / name


def _found(name, commit):
    """spec/<name> at `commit` as (bytes, path, local): its local copy, else
    the checkout's; None where neither holds it."""
    path = copy_path(name, commit)
    if path.is_file():
        return path.read_bytes(), path, True
    checkout = litvm_checkout()
    data = shown_at(checkout, f"spec/{name}", commit) if checkout else None
    return None if data is None else (data, path, False)


def _keep(found):
    """Writes the bytes the checkout answered to their local copy."""
    data, path, local = found
    if not local:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


_manifests = {}


def spec_manifest(commit):
    """The entries of spec/MANIFEST.sha256 at `commit`, its local copy else
    the checkout's (then written to the local copy); None where neither holds
    it."""
    if commit not in _manifests:
        found = _found(MANIFEST, commit)
        entries = None if found is None else manifest_entries(found[0])
        if found is not None:
            _keep(found)
        _manifests[commit] = entries
    return _manifests[commit]


_loaded = {}


def spec_bytes(name, commit):
    """The bytes of spec/<name> at `commit`, its local copy else the
    checkout's (then written to the local copy), held to its line of
    spec/MANIFEST.sha256 at that commit; None where neither holds it. Bytes
    that do not hash to their line raise ValueError."""
    key = (commit, name)
    if key not in _loaded:
        found = _found(name, commit)
        if found is not None:
            entries = spec_manifest(commit)
            if entries is None or hashlib.sha256(found[0]).hexdigest() != entries.get(name):
                where = found[1] if found[2] else f"spec/{name}"
                raise ValueError(f"{where} does not hash to its line of spec/{MANIFEST} at {commit}")
            _keep(found)
        _loaded[key] = None if found is None else found[0]
    return _loaded[key]


def not_held(commit):
    """The reason a test that reads spec/ at `commit` skips."""
    return f"no local copy and no pox-smart-contract-litvm checkout holding {commit} (set {LITVM_ENV})"


def spec_or_skip(name, commit):
    """The parsed JSON of spec/<name> at `commit`; the test skips naming what
    is missing where neither a local copy nor a checkout holds the commit."""
    data = spec_bytes(name, commit)
    if data is None:
        pytest.skip(not_held(commit))
    return json.loads(data.decode("utf-8"))


def abi_or_skip(name, commit, sha256):
    """The parsed JSON of abi/<name> at `commit`: its local copy under the
    commit's directory, else the checkout's (then written to the local copy),
    held to `sha256`; bytes of another SHA-256 raise ValueError. The test
    skips where neither holds the commit."""
    path = COPY_DIRS[commit] / "abi" / name
    if path.is_file():
        data = path.read_bytes()
    else:
        checkout = litvm_checkout()
        data = shown_at(checkout, f"abi/{name}", commit) if checkout else None
        if data is None:
            pytest.skip(not_held(commit))
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError(f"abi/{name} at {commit} does not hash to {sha256}")
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return json.loads(data.decode("utf-8"))
