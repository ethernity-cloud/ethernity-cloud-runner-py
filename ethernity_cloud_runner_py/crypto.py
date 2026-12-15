import hashlib
from typing import Union
from base64 import a85decode

from Crypto.Hash import SHA256
from Crypto.PublicKey import ECC
from Crypto.Signature import DSS

from nacl.public import Box, PrivateKey, PublicKey


def decrypt_nacl(private_key: str, encrypted_data_hex: str):
    """Opens a NaCl box sealed to the X25519 key of `private_key`'s seed: the
    sender's ephemeral public key (32 bytes), then the box of the Ascii85
    text of the data.

    Args:
        private_key: hex-encoded private key of the recipient (32 bytes).
        encrypted_data_hex: hex string of the encrypted data.

    Returns:
        {"success": True, "data": the text} or {"success": False, "data": the error}.
    """
    try:
        recipient_private_key = PrivateKey.from_seed(hex_to_bytes(private_key))
        encrypted_data = hex_to_bytes(encrypted_data_hex)
        emph_public_key = PublicKey(encrypted_data[:32])
        decrypted_data = Box(recipient_private_key, emph_public_key).decrypt(encrypted_data[32:])
        return {"success": True, "data": a85decode(decrypted_data).decode()}
    except Exception as e:
        print("Decryption error:", str(e))
        return {"success": False, "data": str(e)}


def verify_certificate_signature(certificate_pem: str, message: bytes, signature_der: bytes) -> bool:
    """Whether `signature_der` (ECDSA, SHA-256, DER) over `message` was made
    with the key of the certificate `certificate_pem` carries: the signatures
    a trustedzone makes with its certificate key (etny_crypto.sign_data),
    its session's task wallet attestation among them."""
    try:
        key = ECC.import_key(certificate_pem)
        DSS.new(key, "fips-186-3", encoding="der").verify(SHA256.new(message), signature_der)
        return True
    except (ValueError, TypeError):
        return False


def hex_to_bytes(hex_str: str) -> bytes:
    return bytes.fromhex(hex_str[2:] if hex_str[:2] == "0x" else hex_str)


def sha256(value: str, as_hex: bool = False) -> Union[str, bytes]:
    sha = hashlib.sha256(value.encode()).hexdigest()
    return sha if as_hex else sha.encode()
