"""suite2_kem and suite2_hpke against the vectors of pox-smart-contract-litvm
spec/ at SPEC_COMMIT (challenge-blob.json, result-seal.json, key-set.json,
suite2-envelope.json): the runner's result key pair of a seed, its
decapsulation of a sealed result, the combiner of its encapsulation to an
enclave's key, the key schedule, and its encapsulations, which the test
side's key of the image's seed opens (suite2_reference)."""
import pytest

from ethernity_cloud_runner_py import suite2_hpke, suite2_kem
from ethernity_cloud_runner_py.suite2_kem import KEM

from suite2_reference import hexbytes, hybrid_decapsulate, hybrid_key_pair, hybrid_parts, spec

RESULT_HEADER = 26
ENVELOPE_HEADER = 31


def result_key():
    return spec("challenge-blob.json")["vectors"]["resultKey"]


def test_the_result_key_pair_of_a_seed_is_the_vectors_public_key():
    vector = result_key()
    _, public_key = KEM.result_key_pair(hexbytes(vector["seed"]))
    assert public_key == hexbytes(vector["publicKey"])
    assert len(public_key) == vector["publicKeyBytes"] == suite2_kem.XWING_PUBLIC_KEY_BYTES


def test_the_decapsulation_of_a_sealed_result_gives_its_shared_secret():
    hello = spec("result-seal.json")["vectors"]["hello"]
    private_key, _ = KEM.result_key_pair(hexbytes(result_key()["seed"]))
    envelope = bytes.fromhex(hello["resultTxt"])
    enc = envelope[RESULT_HEADER:RESULT_HEADER + suite2_kem.XWING_ENC_BYTES]
    assert KEM.decapsulate_xwing(private_key, enc) == hexbytes(hello["sharedSecret"])


def test_the_hybrid_combiner_gives_the_envelope_vectors_shared_secret():
    envelope_spec = spec("suite2-envelope.json")["vectors"]
    trustedzone = spec("key-set.json")["vectors"]["images"]["trustedzone"]
    private_key, _ = hybrid_key_pair(hexbytes(trustedzone["seed"]))
    envelope = hexbytes(envelope_spec["challenge"]["envelope"])
    pq_secret, ecdh_x, sender_point = hybrid_parts(
        private_key, envelope[ENVELOPE_HEADER:ENVELOPE_HEADER + suite2_kem.HYBRID_ENC_BYTES])
    assert (suite2_kem.hybrid_shared_secret(pq_secret, ecdh_x, sender_point, private_key.point)
            == hexbytes(envelope_spec["challenge"]["sharedSecret"]))


@pytest.mark.parametrize("image", ["trustedzone", "securelock", "anotherTrustedzone", "unsafeTrustedzone",
                                   "unsafeSecurelock"])
def test_an_encapsulation_to_an_images_key_opens_under_the_key_of_its_seed(image):
    vector = spec("key-set.json")["vectors"]["images"][image]
    private_key, public_key = hybrid_key_pair(hexbytes(vector["seed"]))
    assert public_key == hexbytes(vector["publicKey"])
    enc, shared_secret = KEM.encapsulate_hybrid(public_key)
    assert len(enc) == suite2_kem.HYBRID_ENC_BYTES and len(shared_secret) == 32
    assert hybrid_decapsulate(private_key, enc) == shared_secret
    again, other_secret = KEM.encapsulate_hybrid(public_key)
    assert again != enc and other_secret != shared_secret


def test_the_key_schedule_gives_the_vectors_keys_and_base_nonces():
    hello = spec("result-seal.json")["vectors"]["hello"]
    assert suite2_hpke.key_schedule(suite2_kem.KEM_MLKEM768_X25519, hexbytes(hello["sharedSecret"]),
                                    hexbytes(hello["info"])) == (hexbytes(hello["key"]),
                                                                 hexbytes(hello["baseNonce"]))
    challenge = spec("suite2-envelope.json")["vectors"]["challenge"]
    assert suite2_hpke.key_schedule(suite2_kem.KEM_MLKEM1024_P384, hexbytes(challenge["sharedSecret"]),
                                    hexbytes(challenge["info"])) == (hexbytes(challenge["key"]),
                                                                     hexbytes(challenge["baseNonce"]))


def test_a_message_nonce_is_the_base_nonce_xor_the_sequence():
    base = bytes(range(12))
    assert suite2_hpke.message_nonce(base, 0) == base
    assert suite2_hpke.message_nonce(base, 1) == bytes(range(11)) + bytes([11 ^ 1])
    assert suite2_hpke.message_nonce(base, 0x0102) == bytes(range(10)) + bytes([10 ^ 1, 11 ^ 2])


def test_the_keyless_checks_take_the_image_keys_and_the_result_key():
    images = [image for image in spec("key-set.json")["vectors"]["images"].values() if isinstance(image, dict)]
    assert len(images) == 5
    for image in images:
        public_key = hexbytes(image["publicKey"])
        assert suite2_kem.p384_point_valid(public_key[suite2_kem.MLKEM1024_KEY_BYTES:])
        assert suite2_kem.mlkem_modulus_valid(public_key, 4)
    assert suite2_kem.mlkem_modulus_valid(hexbytes(result_key()["publicKey"]), 3)


def test_the_keyless_checks_refuse_a_point_off_the_curve_and_a_coefficient_of_q():
    public_key = hexbytes(spec("key-set.json")["vectors"]["images"]["trustedzone"]["publicKey"])
    point = bytearray(public_key[suite2_kem.MLKEM1024_KEY_BYTES:])
    point[-1] ^= 0x01
    assert not suite2_kem.p384_point_valid(bytes(point))
    assert not suite2_kem.p384_point_valid(b"\x04" + b"\xff" * 96)
    assert not suite2_kem.p384_point_valid(public_key[suite2_kem.MLKEM1024_KEY_BYTES:][1:])
    key = bytearray(public_key)
    key[0], key[1] = 0x01, (key[1] & 0xF0) | 0x0D
    assert not suite2_kem.mlkem_modulus_valid(bytes(key), 4)
    assert not suite2_kem.mlkem_modulus_valid(public_key[:1535], 4)


def test_keys_seeds_and_ciphertexts_of_another_length_are_refused():
    with pytest.raises(ValueError):
        KEM.encapsulate_hybrid(b"\x00" * (suite2_kem.HYBRID_PUBLIC_KEY_BYTES - 1))
    with pytest.raises(ValueError):
        KEM.result_key_pair(b"\x00" * 31)
    private_key, _ = KEM.result_key_pair(hexbytes(result_key()["seed"]))
    with pytest.raises(ValueError):
        KEM.decapsulate_xwing(private_key, b"\x00" * (suite2_kem.XWING_ENC_BYTES + 1))
