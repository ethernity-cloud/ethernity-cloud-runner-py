"""request_strings.raw_cid_digest against pox-smart-contract-litvm
spec/challenge-binding.json at SPEC_COMMIT: field 4 of each vector's image
string gives a digest exactly where the vector is not refused under cidForm,
and the digest of a value the vector binds is that value's SHA-256; a CID in
another spelling of the same bytes gives none."""
import base64
import hashlib

import pytest

from ethernity_cloud_runner_py.ipfs import cidv1_raw
from ethernity_cloud_runner_py.request_strings import raw_cid_digest
from litvm_spec import SPEC_COMMIT, spec_or_skip


@pytest.fixture(scope="module")
def binding():
    return spec_or_skip("challenge-binding.json", SPEC_COMMIT)


def test_the_form_is_the_specifications(binding):
    from ethernity_cloud_runner_py.request_strings import RAW_CID_FORM
    assert "^" + RAW_CID_FORM.pattern + "$" == binding["rule"]["cidForm"]


def test_each_vectors_field_4_gives_a_digest_where_it_is_not_refused_under_cid_form(binding):
    read = 0
    for vector in binding["vectors"]:
        fields = vector["metadata1"].split(":")
        if len(fields) < 5:
            continue
        digest = raw_cid_digest(fields[4])
        assert (digest is None) == (vector["refusal"] == "cidForm"), vector["name"]
        if vector["refusal"] is None and "value" in vector:
            assert digest == hashlib.sha256(vector["value"].encode("utf-8")).digest(), vector["name"]
        read += 1
    assert read == 13


def test_every_other_spelling_of_the_same_bytes_gives_no_digest():
    cid = cidv1_raw(b"challenge line")
    digest = raw_cid_digest(cid)
    assert digest == hashlib.sha256(b"challenge line").digest()
    alphabet = "abcdefghijklmnopqrstuvwxyz234567"
    spellings = [cid[:-1] + c for c in alphabet if c != cid[-1]
                 and base64.b32decode((cid[1:-1] + c).upper() + "=" * (-len(cid[1:]) % 8))[:36]
                 == base64.b32decode(cid[1:].upper() + "=" * (-len(cid[1:]) % 8))[:36]]
    assert len(spellings) == 3
    assert [raw_cid_digest(s) for s in spellings] == [None, None, None]
