"""Issue the shared signed 20-day Kramo beta token on the protected publisher host."""
import os
import sys

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django
django.setup()

from core.license_issuer import issue_beta_trial_token

try:
    print(issue_beta_trial_token())
except Exception as exc:
    print(f"Не вдалося створити бета-ключ: {exc}", file=sys.stderr)
    raise SystemExit(1)
