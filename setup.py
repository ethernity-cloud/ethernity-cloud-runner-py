from pathlib import Path

from setuptools import setup, find_packages

# The PyPI page is the repository README.
long_description = (Path(__file__).parent / "README.md").read_text(encoding="utf-8")


setup(
    name="ethernity-cloud-runner-py",
    version="2.0.0b2",
    url="https://github.com/ethernity-cloud/ethernity-cloud-runner-py",
    author="Ethernity Cloud Team",
    author_email="contact@ethernity.cloud",
    description="Ethernity Cloud Runner Python",
    long_description=long_description,
    long_description_content_type="text/markdown",
    packages=find_packages("."),
    install_requires=[
        "web3==7.6.0",
        "eth-typing",
        "python-dotenv",
        "tinyec",
        # ML-KEM-768 and ML-KEM-1024 of suite 2 (suite2_kem), the version
        # the Python trustedzone's image pins.
        "cryptography==50.0.2",
        "requests",
        "pyasn1",
        "pynacl",
        "ckzg==2.0.1"
    ],
)
