#!/usr/bin/env python3
"""Generate an encrypted Ed25519 key pair for Kramo license signing.

The private key is written only to the explicitly supplied secure path.
Never commit or distribute the private key.
"""
import argparse
import base64
import getpass
import os
import stat
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def b64(data):
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-output", required=True, type=Path)
    parser.add_argument("--public-output", required=True, type=Path)
    args = parser.parse_args()

    private_path = args.private_output.expanduser()
    public_path = args.public_output.expanduser()
    if private_path.exists() or public_path.exists():
        parser.error("refusing to overwrite an existing key file")
    if private_path.resolve() == public_path.resolve():
        parser.error("private and public key paths must be different")

    password = getpass.getpass("New private-key password (minimum 16 characters): ")
    confirmation = getpass.getpass("Confirm private-key password: ")
    if len(password) < 16 or password != confirmation:
        parser.error("passwords must match and contain at least 16 characters")

    private_path.parent.mkdir(parents=True, exist_ok=True)
    public_path.parent.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    private_bytes = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.BestAvailableEncryption(password.encode("utf-8")),
    )
    public_bytes = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    try:
        descriptor = os.open(str(private_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(private_bytes)
        os.chmod(private_path, stat.S_IRUSR | stat.S_IWUSR)
        with public_path.open("x", encoding="ascii", newline="\n") as stream:
            stream.write(b64(public_bytes) + "\n")
    except Exception:
        try:
            private_path.unlink(missing_ok=True)
        except OSError:
            pass
        try:
            public_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    print("Public Ed25519 key (safe to place in the client build configuration):")
    print(b64(public_bytes))
    print("Encrypted private key saved to:", private_path)
    print("Public key saved to:", public_path)
    print("Keep the private key and its password on publisher-controlled infrastructure only.")


if __name__ == "__main__":
    main()
