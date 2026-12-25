#!/usr/bin/env python3
"""Create throwaway, per-run beta credentials for Windows CI only."""
import base64
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def _b64(value):
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def create_ci_license_credentials():
    private_key = Ed25519PrivateKey.generate()
    public_bytes = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    claims = {
        "version": 1,
        "license_id": "KRAMO-CI-BETA-20D",
        "installation_id": "*",
        "customer": "Kramo CI",
        "plan": "start",
        "issued_at": datetime.now(timezone.utc).isoformat(),
        "license_type": "beta_trial",
        "trial_days": 20,
        "max_users": 2,
        "max_workstations": 1,
        "features": [],
    }
    payload = json.dumps(
        claims, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    token = "AZ1." + _b64(payload) + "." + _b64(private_key.sign(payload))
    return {
        "KRAMO_LICENSE_PUBLIC_KEY": _b64(public_bytes),
        "KRAMO_BETA_LICENSE_TOKEN": token,
        "KRAMO_LICENSE_PUBLIC_KEY_SHA256": hashlib.sha256(public_bytes).hexdigest(),
    }


def main():
    github_env = os.environ.get("GITHUB_ENV")
    if not github_env:
        raise SystemExit("GITHUB_ENV is required; this helper is for GitHub Actions only.")
    credentials = create_ci_license_credentials()
    with Path(github_env).open("a", encoding="utf-8", newline="\n") as stream:
        for name, value in credentials.items():
            stream.write(f"{name}={value}\n")
    print("Created temporary per-run beta credentials; the private key was not written to disk.")


if __name__ == "__main__":
    main()
