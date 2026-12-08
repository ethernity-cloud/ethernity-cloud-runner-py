"""The -unsafe networks of the testnet PoX 1.0 networks: BLOXBERG
TESTNET_POX10_UNSAFE (bloxberg_testnet_pox10_unsafe) and POLYGON
AMOY_POX10_UNSAFE (polygon_amoy_pox10_unsafe). Each has its PoX 1.0 network's
chain, PoX, token, faucet rule, heartbeat and V1 image registry, and runs its
own two trustedzones, which run without a CAS and register a certificate they
sign themselves from their measurement (the MRENCLAVE in the extension
1.3.6.1.4.1.99999.1), and no other; those run on no other network. The
runner reads such a certificate from the registry and seals a task for its
key as for any other. No chain: the contracts and the registry are
stand-ins."""
import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
import rlp
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from Crypto.PublicKey import ECC
from web3 import Web3

from ethernity_cloud_runner_py.contract.operation.esrContract import ESRContract
from ethernity_cloud_runner_py.contract.operation.imageRegistryContract import ImageRegistryContract
from ethernity_cloud_runner_py.crypto import encrypt
from ethernity_cloud_runner_py.enums import ECNetwork, trustedzone_network
from ethernity_cloud_runner_py.ipfs import INTAKE_NETWORKS
from ethernity_cloud_runner_py.runner import EthernityCloudRunner

from test_client_challenge import _open
from test_fee_ceiling import GWEI, TX, _Chain, _connect

BLOXBERG_POX10 = ("BLOXBERG", "TESTNET_POX10")
AMOY_POX10 = ("POLYGON", "AMOY_POX10")
BLOXBERG_UNSAFE = ("BLOXBERG", "TESTNET_POX10_UNSAFE")
AMOY_UNSAFE = ("POLYGON", "AMOY_POX10_UNSAFE")
BLOXBERG_UNSAFE_ZONES = ("etny-pynithy-testnet-pox10-unsafe", "etny-nodenithy-testnet-pox10-unsafe")
AMOY_UNSAFE_ZONES = ("ecld-pynithy-amoy-pox10-unsafe", "ecld-nodenithy-amoy-pox10-unsafe")
# Each -unsafe network with its PoX 1.0 network and its trustedzones.
NETWORKS = [(BLOXBERG_UNSAFE, BLOXBERG_POX10, BLOXBERG_UNSAFE_ZONES), (AMOY_UNSAFE, AMOY_POX10, AMOY_UNSAFE_ZONES)]
UNSAFE_NETWORKS = pytest.mark.parametrize("network, pox10, zones", NETWORKS, ids=["bloxberg", "amoy"])

BLOXBERG_POX10_POX = "0x69A7bEB5Da2d3dA711d52E491D71e51296b08745"
BLOXBERG_POX10_REGISTRY = "0x7dBC1b591cc3b7136D863bc7430C6Db50E929665"
AMOY_POX10_POX = "0x9Aad82557c84c11C4031382d8Bf2cacF8f256a02"
AMOY_POX10_REGISTRY = "0xa2EE2a9118d0011AF05a6196c862D37d8c29F8eC"
BLOXBERG_TESTNET_ESR = "0x0Ea1728EAE108FD3B9340ae91451348E2Cc6b4E4"
RESOURCES = {"taskPrice": 1, "cpu": 1, "memory": 1, "storage": 1,
             "bandwidth": 1, "duration": 1, "validators": 1}
# The fields that differ between a PoX 1.0 network and its -unsafe network.
IMAGE_FIELDS = {"INTEGRATION_TEST_IMAGE", "TRUSTEDZONE_IMAGE", "TRUSTEDZONES"}

MRENCLAVE_EXTENSION = x509.ObjectIdentifier("1.3.6.1.4.1.99999.1")
# The certificate the V1 image registry 0x7dBC1b59... of the bloxberg testnet
# answers for etny-nodenithy-testnet-pox10-unsafe (image
# QmTMVCJLqPd9CXpr5fpjAfDV8YdSXwuTcSCNeJ4dhd7icv, registered 2026-12-08).
REGISTERED_UNSAFE_CERTIFICATE = """-----BEGIN CERTIFICATE-----
MIIB3zCCAWagAwIBAgICemkwCgYIKoZIzj0EAwIwMTEvMC0GA1UEAwwmVHJ1c3Rl
ZFpvbmUgRW5jbGF2ZSBbVEVTVE5FVC1JTlNFQ1VSRV0wHhcNMjUwMTAxMDAwMDAw
WhcNMzUwMTAxMDAwMDAwWjAxMS8wLQYDVQQDDCZUcnVzdGVkWm9uZSBFbmNsYXZl
IFtURVNUTkVULUlOU0VDVVJFXTB2MBAGByqGSM49AgEGBSuBBAAiA2IABIFiBFq/
kAy/WR6rmG91Ed7PmUR2SbfqJUNEM1I1cMXsfuv7ILVa80UKVppFHPg2HAv3lBjK
zKDO+3wDxc06//EcSyDpDwReWLGL3YwZ13qJcR9kqYHIwAwuiRqnkHQNRKNRME8w
TQYJKwYBBAGGjR8BBEAxODU1MjgzODhiM2YwNDAyYTU2NjI3ZDcxOGQ1YzQ5N2Y2
OGMxZDI4MjNhNmQ3ZDRiNDJkM2ZlZmFlMjhlYTMzMAoGCCqGSM49BAMCA2cAMGQC
MFagkDqvxJes1zvdQ7mNjgrEOblG8PPAtir5GFP35vGbcEHu+EQD57TU5eZQ3+Qf
RgIwRF9gty2tjyREsTnv8/b8lExL919VuLN+UfPuO5q3PZJE/QEel6Am+wrMP8jA
EKB5
-----END CERTIFICATE-----
"""
REGISTERED_MRENCLAVE = b"185528388b3f0402a56627d718d5c497f68c1d2823a6d7d4b42d3fefae28ea33"


def _entry_of(network):
    return getattr(getattr(ECNetwork, network[0]), network[1])


def _fields(entry):
    return {name: getattr(entry, name) for name in dir(entry) if name.isupper()}


def _self_signed_zone(mrenclave):
    """The scalar of a P-384 key and a certificate over it of the form an -unsafe trustedzone registers:
    self-signed with ECDSA over SHA-256, the measurement in the extension 1.3.6.1.4.1.99999.1."""
    key = ec.generate_private_key(ec.SECP384R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "TrustedZone Enclave [TESTNET-INSECURE]")])
    start = datetime.datetime(2025, 1, 1, tzinfo=datetime.timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                   .public_key(key.public_key()).serial_number(31337)
                   .not_valid_before(start).not_valid_after(start + datetime.timedelta(days=3652))
                   .add_extension(x509.UnrecognizedExtension(MRENCLAVE_EXTENSION, mrenclave), critical=False)
                   .sign(key, hashes.SHA256()))
    return key.private_numbers().private_value, certificate.public_bytes(serialization.Encoding.PEM).decode()


class _Registry:
    """The functions of an image registry contract that answer the enclave details: `certificates` by
    trustedzone name, and an image and compose for any securelock name."""

    def __init__(self, certificates):
        self.certificates = certificates
        self.asked = []

    def getLatestTrustedZoneImageCertPublicKey(self, name, version):
        self.asked.append(("trustedzone", name, version))
        return SimpleNamespace(call=lambda: ["QmTrustedzoneTree", self.certificates[name], "QmTrustedzoneCompose"])

    def getLatestImageVersionPublicKey(self, name, version):
        self.asked.append(("securelock", name, version))
        return SimpleNamespace(call=lambda: [f"Qm{name}", "", f"Qm{name}Compose"])


# ---- the entries ----

@UNSAFE_NETWORKS
def test_the_unsafe_network_has_its_pox_1_0_networks_values_and_its_own_trustedzones(network, pox10, zones):
    unsafe, copy = _fields(_entry_of(network)), _fields(_entry_of(pox10))
    assert set(unsafe) == set(copy)
    assert {name for name in unsafe if unsafe[name] != copy[name]} == IMAGE_FIELDS
    assert unsafe["TRUSTEDZONES"] == zones
    assert unsafe["TRUSTEDZONE_IMAGE"] == unsafe["INTEGRATION_TEST_IMAGE"] == zones[0]
    assert [zone[:-len("-unsafe")] for zone in zones] == list(copy["TRUSTEDZONES"])
    for zone in zones:
        assert trustedzone_network(zone) == network


def test_the_contracts_and_registries():
    bloxberg, amoy = _entry_of(BLOXBERG_UNSAFE), _entry_of(AMOY_UNSAFE)
    assert bloxberg.CHAIN_ID == 8995 and amoy.CHAIN_ID == 80002
    assert bloxberg.PROTOCOL_ADDRESS == bloxberg.TOKEN_ADDRESS == BLOXBERG_POX10_POX
    assert bloxberg.IMAGE_REGISTRY_CONTRACT_ADDRESS == BLOXBERG_POX10_REGISTRY
    assert amoy.PROTOCOL_ADDRESS == AMOY_POX10_POX
    assert amoy.TOKEN_ADDRESS == "0x9927809B61122B2af3f3b3A3303875e0687b8eE3"
    assert amoy.IMAGE_REGISTRY_CONTRACT_ADDRESS == AMOY_POX10_REGISTRY
    assert ImageRegistryContract(*BLOXBERG_UNSAFE).get_contract().address == BLOXBERG_POX10_REGISTRY
    assert ImageRegistryContract(*AMOY_UNSAFE).get_contract().address == AMOY_POX10_REGISTRY


# ---- the runner ----

@UNSAFE_NETWORKS
def test_the_runner_on_an_unsafe_network(network, pox10, zones):
    runner, copy = EthernityCloudRunner(*network), EthernityCloudRunner(*pox10)
    assert runner.is_unsafe() is True
    assert runner.is_mainnet() is False
    assert runner.trustedZoneImage == zones[0]
    assert runner._intake_network() == f"{network[0].lower()}_{network[1].lower()}"
    assert runner.escrow_needs_allowance() is copy.escrow_needs_allowance()
    assert runner.token_has_faucet() is copy.token_has_faucet()
    assert runner.block_time == copy.block_time


def test_set_network_moves_a_runner_to_the_unsafe_pox_1_0_network_and_back(monkeypatch):
    chain = _Chain(8995, GWEI)
    runner = _connect(monkeypatch, EthernityCloudRunner("BLOXBERG", "TESTNET"), chain)
    runner.set_network("bloxberg", "testnet_pox10_unsafe")
    assert (runner.network_name, runner.network_type) == BLOXBERG_UNSAFE
    assert runner.network_config is ECNetwork.BLOXBERG.TESTNET_POX10_UNSAFE
    assert runner.trustedZoneImage == "etny-pynithy-testnet-pox10-unsafe"
    assert runner.is_unsafe() is True
    assert runner.protocol_contract.address == runner.token_contract.address == BLOXBERG_POX10_POX
    assert runner.escrow_needs_allowance() is False
    assert runner.contract.cancel_do_request(3) == TX
    [raw] = chain.sent
    assert Web3.to_checksum_address(rlp.decode(raw)[3]) == BLOXBERG_POX10_POX
    runner.set_network("BLOXBERG", "TESTNET_POX10")
    assert runner.trustedZoneImage == "etny-pynithy-testnet-pox10"
    assert runner.is_unsafe() is False


def test_set_network_moves_an_amoy_runner_to_the_unsafe_pox_1_0_network(monkeypatch):
    chain = _Chain(80002, GWEI)
    runner = _connect(monkeypatch, EthernityCloudRunner("POLYGON", "AMOY"), chain)
    runner.set_network("POLYGON", "AMOY_POX10_UNSAFE")
    assert runner.network_config is ECNetwork.POLYGON.AMOY_POX10_UNSAFE
    assert runner.trustedZoneImage == "ecld-pynithy-amoy-pox10-unsafe"
    assert runner.protocol_contract.address == AMOY_POX10_POX
    assert runner.escrow_needs_allowance() is True


@pytest.mark.parametrize("network_name, network_type, message", [
    ("BLOXBERG", "AMOY_POX10_UNSAFE", "Invalid network type: AMOY_POX10_UNSAFE for network BLOXBERG"),
    ("POLYGON", "TESTNET_POX10_UNSAFE", "Invalid network type: TESTNET_POX10_UNSAFE for network POLYGON"),
])
def test_each_unsafe_type_is_taken_under_its_own_network_only(network_name, network_type, message):
    with pytest.raises(ValueError, match=f"^{message}$"):
        EthernityCloudRunner(network_name, network_type)


@UNSAFE_NETWORKS
def test_an_unsafe_pox_1_0_network_runs_its_two_trustedzones(network, pox10, zones):
    runner = EthernityCloudRunner(*network)
    assert runner._resolve_trustedzone(None) == zones[0]
    for zone in zones:
        assert runner._resolve_trustedzone(zone) == zone


@UNSAFE_NETWORKS
def test_the_pox_1_0_networks_trustedzones_are_refused_there(network, pox10, zones):
    runner = EthernityCloudRunner(*network)
    for zone in _entry_of(pox10).TRUSTEDZONES:
        with pytest.raises(ValueError) as refusal:
            runner._resolve_trustedzone(zone)
        assert str(refusal.value) == (
            f"{zone} is a trustedzone of the {pox10[0]} {pox10[1]} network and runs on no other: run it there, "
            f"not on {network[0]} {network[1]}")


def test_the_readme_gives_the_text_of_that_refusal():
    readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
    with pytest.raises(ValueError) as refusal:
        EthernityCloudRunner(*BLOXBERG_UNSAFE)._resolve_trustedzone("etny-pynithy-testnet-pox10")
    assert str(refusal.value) in readme


@UNSAFE_NETWORKS
@pytest.mark.parametrize("zone", ["etny-pynithy-testnet-unsafe", "ecld-pynithy-amoy-unsafe", "etny-pynithy-testnet",
                                  "ecld-pynithy", "my-own-trustedzone-unsafe"])
def test_an_unsafe_pox_1_0_network_runs_no_other_trustedzone(network, pox10, zones, zone):
    runner = EthernityCloudRunner(*network)
    with pytest.raises(ValueError) as refusal:
        runner._resolve_trustedzone(zone)
    assert str(refusal.value) == (
        f"{network[0]} {network[1]} runs only its trustedzones ({zones[0]}, {zones[1]}), and {zone} is not one "
        "of them")


@pytest.mark.parametrize("zone, home", [(zone, BLOXBERG_UNSAFE) for zone in BLOXBERG_UNSAFE_ZONES]
                         + [(zone, AMOY_UNSAFE) for zone in AMOY_UNSAFE_ZONES])
def test_an_unsafe_pox_1_0_trustedzone_is_refused_on_every_other_network(zone, home):
    others = [(network_name, type_name)
              for network_name, network in vars(ECNetwork).items() if not network_name.startswith("_")
              for type_name in vars(network) if not type_name.startswith("_") and (network_name, type_name) != home]
    assert len(others) == 14
    for network in others:
        with pytest.raises(ValueError) as refusal:
            EthernityCloudRunner(*network)._resolve_trustedzone(zone)
        assert str(refusal.value) == (
            f"{zone} is a trustedzone of the {home[0]} {home[1]} network and runs on no other: run it there, "
            f"not on {network[0]} {network[1]}"), network


@pytest.mark.parametrize("submit", ["run", "run_session"])
@UNSAFE_NETWORKS
def test_a_trustedzone_the_network_does_not_run_is_refused_before_any_read_or_transaction(monkeypatch, submit,
                                                                                         network, pox10, zones):
    chain = _Chain(_entry_of(network).CHAIN_ID, GWEI)
    runner = _connect(monkeypatch, EthernityCloudRunner(*network), chain)
    with pytest.raises(ValueError, match="is a trustedzone of the .* network and runs on no other"):
        getattr(runner, submit)(RESOURCES, "my-dapp-unsafe", "v3", "code",
                                trustedzone_enclave=_entry_of(pox10).TRUSTEDZONES[1])
    assert chain.requests == [] and chain.sent == []
    assert not runner.is_running()


# ---- the storage and the Enclave State Registry ----

@UNSAFE_NETWORKS
def test_no_intake_route_a_run_without_storage_is_refused_before_any_transaction(network, pox10, zones):
    assert f"{network[0].lower()}_{network[1].lower()}" not in INTAKE_NETWORKS
    runner = EthernityCloudRunner(*network)
    with pytest.raises(RuntimeError) as failure:
        runner.run(RESOURCES, "my-dapp-unsafe", "v3", '___etny_result___("x")')
    assert f"not {network[0]} {network[1]}" in str(failure.value)
    assert not runner.is_running()


def test_the_bloxberg_unsafe_network_reads_the_bloxberg_testnets_registry_and_the_amoy_one_none():
    assert ESRContract.registry_address_for(*BLOXBERG_UNSAFE) == BLOXBERG_TESTNET_ESR
    with pytest.raises(ValueError, match="POLYGON/AMOY_POX10_UNSAFE"):
        ESRContract.registry_address_for(*AMOY_UNSAFE)


# ---- the certificate ----

def test_the_registered_certificate_is_self_signed_over_p_384_with_its_mrenclave():
    certificate = x509.load_pem_x509_certificate(REGISTERED_UNSAFE_CERTIFICATE.encode())
    assert certificate.issuer == certificate.subject
    assert isinstance(certificate.public_key(), ec.EllipticCurvePublicKey)
    assert certificate.public_key().curve.name == "secp384r1"
    certificate.public_key().verify(certificate.signature, certificate.tbs_certificate_bytes,
                                    ec.ECDSA(certificate.signature_hash_algorithm))
    assert certificate.extensions.get_extension_for_oid(MRENCLAVE_EXTENSION).value.value == REGISTERED_MRENCLAVE
    # The runner's envelope takes its key.
    key = ECC.import_key(REGISTERED_UNSAFE_CERTIFICATE)
    assert key.curve == "NIST P-384"
    assert encrypt(b"challenge", REGISTERED_UNSAFE_CERTIFICATE)


@UNSAFE_NETWORKS
def test_the_runner_reads_an_unsafe_trustedzones_certificate_from_the_v1_registry_and_seals_for_its_key(
        network, pox10, zones):
    for zone in zones:
        scalar, certificate = _self_signed_zone(REGISTERED_MRENCLAVE)
        registry = ImageRegistryContract(*network)
        assert registry.get_contract().address == _entry_of(network).IMAGE_REGISTRY_CONTRACT_ADDRESS
        functions = _Registry({zone: certificate})
        registry.contract = SimpleNamespace(functions=functions)
        details = registry.get_enclave_details_v3("my-dapp-unsafe", "v3", zone, "v3")
        assert details == ["Qmmy-dapp-unsafe", certificate, "Qmmy-dapp-unsafeCompose"]
        assert functions.asked == [("trustedzone", zone, "v3"), ("securelock", "my-dapp-unsafe", "v3")]
        envelope = encrypt(b"the task", details[1])
        assert _open(envelope, scalar) == b"the task"
        other, _ = _self_signed_zone(REGISTERED_MRENCLAVE)
        with pytest.raises(ValueError):
            _open(envelope, other)
