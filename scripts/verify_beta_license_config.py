#!/usr/bin/env python3
"""Verify the staged beta token against the publisher key before packaging."""
import os
import sys

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django

django.setup()

from django.conf import settings

from core.licensing import LicenseError, verify_license_token


try:
    claims = verify_license_token(settings.KRAMO_BETA_LICENSE_TOKEN)
except LicenseError as exc:
    print(f"Beta license preflight failed: {exc}", file=sys.stderr)
    raise SystemExit(1) from exc

if claims["license_type"] != "beta_trial":
    raise SystemExit("Beta license preflight failed: token is not a beta trial.")

print("Publisher public key and beta token signature verified.")
