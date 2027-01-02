"""Create an ephemeral CI-only signing key and 20-day beta token for installer smoke tests."""
import base64
import json
import os
from datetime import datetime, timezone

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def b64(data):
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


private_key = Ed25519PrivateKey.generate()
public_key = private_key.public_key().public_bytes(
    encoding=serialization.Encoding.Raw,
    format=serialization.PublicFormat.Raw,
)
claims = {
    "version": 1,
    "license_id": "KRAMO-CI-BETA-20D",
    "installation_id": "*",
    "customer": "Kramo CI beta package",
    "plan": "start",
    "issued_at": datetime.now(timezone.utc).isoformat(),
    "license_type": "beta_trial",
    "trial_days": 20,
    "max_users": 2,
    "max_workstations": 1,
    "features": [],
}
payload = json.dumps(claims, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
token = "AZ1." + b64(payload) + "." + b64(private_key.sign(payload))
env_file = os.environ.get("GITHUB_ENV")
if not env_file:
    raise SystemExit("GITHUB_ENV is required; this helper is for GitHub Actions only.")
with open(env_file, "a", encoding="utf-8") as stream:
    stream.write("KRAMO_LICENSE_PUBLIC_KEY=" + b64(public_key) + "\n")
    stream.write("KRAMO_BETA_LICENSE_TOKEN=" + token + "\n")
