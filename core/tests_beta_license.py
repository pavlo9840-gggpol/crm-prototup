import base64
import json
from datetime import timedelta

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from core.licensing import LicenseError, verify_license_token


def _b64(value):
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


class BetaLicenseVerificationTests(SimpleTestCase):
    def setUp(self):
        self.private_key = Ed25519PrivateKey.generate()
        public = self.private_key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        self.public_key = _b64(public)
        self.issued_at = timezone.now()
        self.claims = {
            "version": 1,
            "license_id": "KRAMO-BETA-20D",
            "installation_id": "*",
            "customer": "Kramo beta",
            "plan": "start",
            "issued_at": self.issued_at.isoformat(),
            "license_type": "beta_trial",
            "trial_days": 20,
            "max_users": 2,
            "max_workstations": 1,
            "features": [],
        }

    def _token(self, **overrides):
        claims = dict(self.claims, **overrides)
        payload = json.dumps(
            claims, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return "AZ1." + _b64(payload) + "." + _b64(self.private_key.sign(payload))

    @override_settings(AUTOZAPAZ_LICENSE_PUBLIC_KEY="")
    def test_beta_trial_token_is_rejected_without_publisher_public_key(self):
        with self.assertRaises(LicenseError):
            verify_license_token(self._token())

    def test_shared_beta_token_is_valid_for_any_installation_before_expiry(self):
        started = self.issued_at + timedelta(minutes=1)
        with override_settings(AUTOZAPAZ_LICENSE_PUBLIC_KEY=self.public_key):
            claims = verify_license_token(
                self._token(),
                expected_installation_id="any-local-installation",
                now=started + timedelta(days=19),
                activation_started_at=started,
            )
        self.assertEqual(claims["license_type"], "beta_trial")
        self.assertEqual(claims["trial_days"], 20)
        self.assertEqual(claims["expires_at"], started + timedelta(days=20))

    def test_beta_trial_expires_exactly_twenty_days_after_first_activation(self):
        started = self.issued_at + timedelta(minutes=1)
        with override_settings(AUTOZAPAZ_LICENSE_PUBLIC_KEY=self.public_key):
            with self.assertRaisesMessage(LicenseError, "Строк бета-тестування"):
                verify_license_token(
                    self._token(),
                    now=started + timedelta(days=20),
                    activation_started_at=started,
                )

    def test_beta_trial_rejects_changed_duration_even_with_valid_signature(self):
        with override_settings(AUTOZAPAZ_LICENSE_PUBLIC_KEY=self.public_key):
            with self.assertRaisesMessage(LicenseError, "Некоректна тривалість"):
                verify_license_token(self._token(trial_days=21))
