"""An image's suite-2 key set and the runner's gate before it seals (spec
key-set.json; MATCHING-DESIGN.md D303, D306, D308).

The key set of an image stands whole in the Image Registry (ECImageRegistryV4),
by the image's hash and the suite: imageKeySet(hash, 2) for a securelock
image, trustedZoneImageKeySet(hash, 2) for a trustedzone image. The value of
suite 2 is VALUE_BYTES bytes:

    magic "ECKS" (4) | form 0x01 | suite 0x02 | keyVersion (4, at least 1)
    | kem_id 0x0051 (2) | publicKey (1,665: the ML-KEM-1024 encapsulation key,
    then the uncompressed P-384 point)

The validators' members record the value's SHA-256 in their key store under
the name of the image's session followed by RECORD_SUFFIX, at the value's key
version. A reader applies the checks of CHECKS in their order, the first that
fails ending them; on the -unsafe road (an -unsafe network and an -unsafe
trustedzone, whose images have no session and no record) K1 to K5 alone.

Before it seals anything for a request the runner reads both images' values,
sessions and records (KeySetReads) and takes the request only where both
pass: the key it seals to is the trustedzone value's, at its keyVersion
(runner_key_set). An image without a key set takes no order on a network that
admits suite 2 alone, and an image whose key set fails a check is refused; in
either case nothing is sealed and no request is sent (KeySetRefused).
"""

import hashlib
import struct
from typing import Callable, NamedTuple, Optional, Protocol, Tuple

from . import suite2_kem
from .contract.abi.keySetAbi import APPROVALS_ABI, KEY_STORE_ABI, VALIDATOR_REGISTRY_ABI

SUITE = 2
VALUE_BYTES = 1677
MAGIC = b"ECKS"
FORM = 0x01
HEADER_BYTES = 12
SESSION_NAME_MAX_BYTES = 247
RECORD_SUFFIX = "/keyset/2"
DIGEST_BYTES = 32
# The checks of a value in their order, each with what its failure says.
CHECKS = {
    "K1": "it holds no suite-2 key set",
    "K2": "its suite-2 key set is not 1,677 bytes of the form ECKS, form 1, suite 2",
    "K3": "its suite-2 key set names another KEM than MLKEM1024-P384 (0x0051)",
    "K4": "the public key of its suite-2 key set fails the test of its P-384 point or of its ML-KEM-1024 key",
    "K5": "its suite-2 key set names key version 0",
    "K6": "its session name is not 1 to 247 bytes without '/', so no record of the validators can name it",
    "K7a": "the validators' key store holds no record of its suite-2 key set",
    "K7b": "the validators' record of its suite-2 key set names another key version or another digest",
}


class KeySet(NamedTuple):
    """A key set that passed the checks: its key version and its 1,665-byte
    MLKEM1024-P384 public key."""
    key_version: int
    public_key: bytes


def value_refusal(value: bytes) -> Optional[str]:
    """The first of K1 to K5 the value `value` fails, or None."""
    if len(value) == 0:
        return "K1"
    if len(value) != VALUE_BYTES or value[:4] != MAGIC or value[4] != FORM or value[5] != SUITE:
        return "K2"
    if struct.unpack(">H", value[10:12])[0] != suite2_kem.KEM_MLKEM1024_P384:
        return "K3"
    public_key = value[HEADER_BYTES:]
    if (not suite2_kem.p384_point_valid(public_key[suite2_kem.MLKEM1024_KEY_BYTES:])
            or not suite2_kem.mlkem_modulus_valid(public_key, 4)):
        return "K4"
    if struct.unpack(">I", value[6:10])[0] < 1:
        return "K5"
    return None


def record_name(session: str) -> Optional[str]:
    """K6: the name of the members' record of the key set of an image whose
    session is `session`, the session name followed by RECORD_SUFFIX, or
    None where the session name is not 1 to SESSION_NAME_MAX_BYTES bytes of
    UTF-8 without '/'."""
    raw = session.encode("utf-8")
    if not 1 <= len(raw) <= SESSION_NAME_MAX_BYTES or "/" in session:
        return None
    return session + RECORD_SUFFIX


def record_refusal(value: bytes, record: Tuple[int, bytes]) -> Optional[str]:
    """K7 of `value` against the key store's answer `record`, (version,
    key): K7a for no record (version 0), K7b for a record whose version is
    not the value's keyVersion or whose key is not the 32 bytes of the
    value's SHA-256; None where the record is the value's."""
    version, key = record
    if int(version) == 0:
        return "K7a"
    if int(version) != struct.unpack(">I", value[6:10])[0] or bytes(key) != hashlib.sha256(value).digest():
        return "K7b"
    return None


def image_refusal(value: bytes, session: Callable[[], str], record: Callable[[str], Tuple[int, bytes]],
                  unsafe: bool) -> Optional[str]:
    """The first check of CHECKS an image's key set fails, or None: K1 to K5
    on `value`, then, off the -unsafe road, K6 on the image's session name
    (`session()`) and K7 on the key store's answer at the record's name
    (`record(name)`). A read is made only when the checks before it pass."""
    refusal = value_refusal(value)
    if refusal is not None or unsafe:
        return refusal
    name = record_name(session())
    if name is None:
        return "K6"
    return record_refusal(value, record(name))


def key_set(value: bytes) -> KeySet:
    """The key version and the public key of a value that passed K1 to K5."""
    return KeySet(struct.unpack(">I", value[6:10])[0], bytes(value[HEADER_BYTES:]))


class KeySetRefused(ValueError):
    """The images of a request that the runner refuses: `securelock` and
    `trustedzone` are the check each image's key set failed, None for one
    that passed."""

    def __init__(self, securelock: Optional[str], trustedzone: Optional[str], names: Tuple[str, str],
                 registry: str) -> None:
        self.securelock = securelock
        self.trustedzone = trustedzone
        failed = [f"the {kind} image {name} ({check}): {CHECKS[check]}"
                  for kind, name, check in (("securelock", names[0], securelock),
                                            ("trustedzone", names[1], trustedzone)) if check is not None]
        super().__init__(
            f"No request is sent: in the Image Registry {registry}, " + "; and ".join(failed) + ". A PoX 2.0 "
            "network takes post-quantum requests alone, sealed to the trustedzone's suite-2 key, and nothing "
            "is sealed to an image whose key set is absent or does not verify. The dApp is published with "
            "the key sets of its securelock and of its trustedzone by an SDK of the PoX 2.0 release.")


class KeySetReads(Protocol):
    """The chain reads of the gate."""

    def securelock_value(self, image_hash: str) -> bytes:
        """imageKeySet(image_hash, 2) of the Image Registry."""

    def trustedzone_value(self, image_hash: str) -> bytes:
        """trustedZoneImageKeySet(image_hash, 2) of the Image Registry."""

    def securelock_session(self, image_hash: str) -> str:
        """getImageSession(image_hash) of the Image Registry."""

    def trustedzone_session(self, image_hash: str) -> str:
        """getTrustedZoneImageSession(image_hash) of the Image Registry."""

    def record(self, name: str) -> Tuple[int, bytes]:
        """(version, key) of identityKey(name) of the validators' key store."""


def runner_key_set(reads: KeySetReads, securelock_hash: str, trustedzone_hash: str, unsafe: bool,
                   names: Tuple[str, str], registry: str) -> KeySet:
    """The trustedzone's key set the runner seals a request's objects to,
    where both images' key sets pass image_refusal; else KeySetRefused
    naming the check each image failed. `names` are the securelock's and the
    trustedzone's names, `registry` the Image Registry's address, for the
    refusal's text."""
    securelock_value = bytes(reads.securelock_value(securelock_hash))
    trustedzone_value = bytes(reads.trustedzone_value(trustedzone_hash))
    securelock = image_refusal(securelock_value, lambda: reads.securelock_session(securelock_hash),
                               reads.record, unsafe)
    trustedzone = image_refusal(trustedzone_value, lambda: reads.trustedzone_session(trustedzone_hash),
                                reads.record, unsafe)
    if securelock is not None or trustedzone is not None:
        raise KeySetRefused(securelock, trustedzone, names, registry)
    return key_set(trustedzone_value)


class ChainKeySetReads:
    """KeySetReads through web3 contracts: the Image Registry `registry` (a
    contract with the views of ECImageRegistryV4), and the validators' key
    store, reached on first use through the PoX's approvalsAddress(), that
    contract's registry() and the validator registry's keyStore()
    (`pox_contract`, a contract at the PoX's address with keySetAbi's
    POX_APPROVALS_ABI); `contract_at(address, abi)` builds a contract on the
    same provider. `read(call)` makes each read (the runner's read_again)."""

    def __init__(self, registry, pox_contract, contract_at, read) -> None:
        self.registry = registry
        self.pox_contract = pox_contract
        self.contract_at = contract_at
        self.read = read
        self._key_store = None

    def securelock_value(self, image_hash: str) -> bytes:
        return self.read(lambda: self.registry.functions.imageKeySet(image_hash, SUITE).call())

    def trustedzone_value(self, image_hash: str) -> bytes:
        return self.read(lambda: self.registry.functions.trustedZoneImageKeySet(image_hash, SUITE).call())

    def securelock_session(self, image_hash: str) -> str:
        return self.read(lambda: self.registry.functions.getImageSession(image_hash).call())

    def trustedzone_session(self, image_hash: str) -> str:
        return self.read(lambda: self.registry.functions.getTrustedZoneImageSession(image_hash).call())

    def key_store(self):
        if self._key_store is None:
            approvals = self.read(lambda: self.pox_contract.functions.approvalsAddress().call())
            validators = self.read(lambda: self.contract_at(approvals, APPROVALS_ABI).functions.registry().call())
            store = self.read(lambda: self.contract_at(validators, VALIDATOR_REGISTRY_ABI).functions.keyStore().call())
            self._key_store = self.contract_at(store, KEY_STORE_ABI)
        return self._key_store

    def record(self, name: str) -> Tuple[int, bytes]:
        version, key, _recorded_at = self.read(lambda: self.key_store().functions.identityKey(name).call())
        return int(version), bytes(key)
