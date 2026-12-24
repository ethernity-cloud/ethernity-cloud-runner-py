import hashlib
from typing import Union


def sha256(value: str, as_hex: bool = False) -> Union[str, bytes]:
    sha = hashlib.sha256(value.encode()).hexdigest()
    return sha if as_hex else sha.encode()
