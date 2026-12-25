import base64
import hashlib
import json
import os
import tempfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import uuid

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from core.licensing import LicenseError, verify_license_token
from core.license_issuer import LicenseIssuanceError, issue_license_token
from core.models import default_publisher_license_expiry
from scripts.create_ci_license_credentials import create_ci_license_credentials


def _b64(value):
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


class OfflineLicenseValidationTests(SimpleTestCase):
    def setUp(self):
        self.private_key = Ed25519PrivateKey.generate()
        public_bytes = self.private_key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        self.public_key = _b64(public_bytes)

    def make_token(self, **updates):
        now = timezone.now()
        claims = {
            "version": 1,
            "license_id": "test-license-001",
            "installation_id": "12345678-1234-5678-1234-567812345678",
            "plan": "pro",
            "issued_at": now.isoformat(),
            "expires_at": (now + timedelta(days=30)).isoformat(),
            "max_users": 5,
            "max_workstations": 3,
            "features": ["supplier_api", "vehicle_catalogue"],
        }
        claims.update(updates)
        payload = json.dumps(claims, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return "AZ1." + _b64(payload) + "." + _b64(self.private_key.sign(payload))

    @override_settings()
    def test_valid_offline_key_returns_verified_claims(self):
        with self.settings(AUTOZAPAZ_LICENSE_PUBLIC_KEY=self.public_key):
            claims = verify_license_token(self.make_token())
        self.assertEqual(claims["license_id"], "test-license-001")
        self.assertEqual(claims["installation_id"], "12345678-1234-5678-1234-567812345678")
        self.assertEqual(claims["plan"], "pro")
        self.assertEqual(claims["max_users"], 5)
        self.assertEqual(claims["features"], ["supplier_api", "vehicle_catalogue"])

    def test_modified_payload_is_rejected(self):
        token = self.make_token().split(".")
        token[1] = _b64(b'{"version":1,"license_id":"forged","plan":"business"}')
        with self.settings(AUTOZAPAZ_LICENSE_PUBLIC_KEY=self.public_key):
            with self.assertRaises(LicenseError):
                verify_license_token(".".join(token))

    def test_expired_key_is_rejected(self):
        expired = (timezone.now() - timedelta(days=1)).isoformat()
        with self.settings(AUTOZAPAZ_LICENSE_PUBLIC_KEY=self.public_key):
            with self.assertRaises(LicenseError):
                verify_license_token(self.make_token(expires_at=expired))

    def test_perpetual_license_without_expiry_is_rejected(self):
        with self.settings(AUTOZAPAZ_LICENSE_PUBLIC_KEY=self.public_key):
            with self.assertRaisesRegex(LicenseError, "expires_at"):
                verify_license_token(self.make_token(expires_at=None))

    def test_unknown_plan_and_invalid_limits_are_rejected(self):
        with self.settings(AUTOZAPAZ_LICENSE_PUBLIC_KEY=self.public_key):
            with self.assertRaises(LicenseError):
                verify_license_token(self.make_token(plan="enterprise"))
            with self.assertRaises(LicenseError):
                verify_license_token(self.make_token(max_users=0))

    def test_plan_user_and_workstation_ceilings_are_enforced(self):
        with self.settings(AUTOZAPAZ_LICENSE_PUBLIC_KEY=self.public_key):
            with self.assertRaisesRegex(LicenseError, "не більше 15 користувачів"):
                verify_license_token(self.make_token(max_users=16))
            with self.assertRaisesRegex(LicenseError, "не більше 10 робочих місць"):
                verify_license_token(self.make_token(max_workstations=11))

    def test_unknown_feature_identifier_is_rejected(self):
        with self.settings(AUTOZAPAZ_LICENSE_PUBLIC_KEY=self.public_key):
            with self.assertRaisesRegex(LicenseError, "невідомий"):
                verify_license_token(self.make_token(features=["secret_unregistered_module"]))

    def test_key_for_another_installation_is_rejected(self):
        with self.settings(AUTOZAPAZ_LICENSE_PUBLIC_KEY=self.public_key):
            with self.assertRaisesRegex(LicenseError, "іншої інсталяції"):
                verify_license_token(
                    self.make_token(),
                    expected_installation_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                )

    def test_license_without_installation_binding_is_rejected(self):
        with self.settings(AUTOZAPAZ_LICENSE_PUBLIC_KEY=self.public_key):
            with self.assertRaisesRegex(LicenseError, "не прив'язана"):
                verify_license_token(self.make_token(installation_id=None))

    def test_missing_publisher_public_key_fails_closed(self):
        with self.settings(AUTOZAPAZ_LICENSE_PUBLIC_KEY=""):
            with self.assertRaises(LicenseError):
                verify_license_token(self.make_token())


class CiLicenseCredentialTests(SimpleTestCase):
    def test_generated_ci_token_is_signed_by_its_ephemeral_public_key(self):
        credentials = create_ci_license_credentials()
        self.assertEqual(
            credentials["KRAMO_LICENSE_PUBLIC_KEY_SHA256"],
            hashlib.sha256(base64.urlsafe_b64decode(
                credentials["KRAMO_LICENSE_PUBLIC_KEY"] + "="
            )).hexdigest(),
        )

        with self.settings(AUTOZAPAZ_LICENSE_PUBLIC_KEY=credentials["KRAMO_LICENSE_PUBLIC_KEY"]):
            claims = verify_license_token(credentials["KRAMO_BETA_LICENSE_TOKEN"])
        self.assertEqual(claims["license_type"], "beta_trial")
        self.assertEqual(claims["trial_days"], 20)
        self.assertNotIn("private_key", credentials)

        wrong_key = Ed25519PrivateKey.generate().public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        with self.settings(AUTOZAPAZ_LICENSE_PUBLIC_KEY=_b64(wrong_key)):
            with self.assertRaises(LicenseError):
                verify_license_token(credentials["KRAMO_BETA_LICENSE_TOKEN"])



class PublisherLicenseIssuanceTests(SimpleTestCase):
    def setUp(self):
        self.private_key = Ed25519PrivateKey.generate()
        self.public_bytes = self.private_key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        self.public_key = _b64(self.public_bytes)
        self.password = "test-publisher-password-123"
        self.temp = tempfile.TemporaryDirectory()
        self.private_path = Path(self.temp.name) / "license-private.pem"
        self.private_path.write_bytes(self.private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.BestAvailableEncryption(self.password.encode("utf-8")),
        ))
        self.private_path.chmod(0o600)
        self.installation_id = uuid.uuid4()

    def tearDown(self):
        self.temp.cleanup()

    def record(self, **updates):
        values = {
            "license_id": uuid.uuid4(),
            "customer_name": "Тестовий магазин",
            "installation_id": self.installation_id,
            "plan": "start",
            "expires_at": timezone.now() + timedelta(days=30),
            "max_users": 2,
            "max_workstations": 1,
            "features": [],
        }
        values.update(updates)
        return SimpleNamespace(**values)

    def test_publisher_issues_installation_bound_finite_signed_license(self):
        with self.settings(
            KRAMO_LICENSE_PUBLISHER_ENABLED=True,
            KRAMO_LICENSE_PRIVATE_KEY_FILE=str(self.private_path),
            AUTOZAPAZ_LICENSE_PUBLIC_KEY=self.public_key,
        ), patch.dict(os.environ, {"KRAMO_LICENSE_KEY_PASSWORD": self.password}):
            token = issue_license_token(self.record())
            claims = verify_license_token(token, expected_installation_id=str(self.installation_id))
        self.assertEqual(claims["plan"], "start")
        self.assertEqual(claims["customer"], "Тестовий магазин")
        self.assertIsNotNone(claims["expires_at"])

    def test_publisher_refuses_perpetual_or_expired_licenses(self):
        with self.settings(
            KRAMO_LICENSE_PUBLISHER_ENABLED=True,
            KRAMO_LICENSE_PRIVATE_KEY_FILE=str(self.private_path),
            AUTOZAPAZ_LICENSE_PUBLIC_KEY=self.public_key,
        ), patch.dict(os.environ, {"KRAMO_LICENSE_KEY_PASSWORD": self.password}):
            with self.assertRaisesRegex(LicenseIssuanceError, "майбутньому"):
                issue_license_token(self.record(expires_at=timezone.now() - timedelta(seconds=1)))

    def test_publisher_requires_matching_private_and_public_keys(self):
        wrong_key = _b64(Ed25519PrivateKey.generate().public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        ))
        with self.settings(
            KRAMO_LICENSE_PUBLISHER_ENABLED=True,
            KRAMO_LICENSE_PRIVATE_KEY_FILE=str(self.private_path),
            AUTOZAPAZ_LICENSE_PUBLIC_KEY=wrong_key,
        ), patch.dict(os.environ, {"KRAMO_LICENSE_KEY_PASSWORD": self.password}):
            with self.assertRaisesRegex(LicenseIssuanceError, "не відповідають"):
                issue_license_token(self.record())

    def test_publisher_cannot_issue_temporarily_disabled_modules(self):
        with self.settings(
            KRAMO_LICENSE_PUBLISHER_ENABLED=True,
            KRAMO_LICENSE_PRIVATE_KEY_FILE=str(self.private_path),
            AUTOZAPAZ_LICENSE_PUBLIC_KEY=self.public_key,
        ), patch.dict(os.environ, {"KRAMO_LICENSE_KEY_PASSWORD": self.password}):
            with self.assertRaisesRegex(LicenseIssuanceError, "невідомі"):
                issue_license_token(self.record(features=["service_workshop"]))

    def test_publisher_signing_is_disabled_on_customer_installations(self):
        with self.settings(
            KRAMO_LICENSE_PUBLISHER_ENABLED=False,
            KRAMO_LICENSE_PRIVATE_KEY_FILE=str(self.private_path),
            AUTOZAPAZ_LICENSE_PUBLIC_KEY=self.public_key,
        ), patch.dict(os.environ, {"KRAMO_LICENSE_KEY_PASSWORD": self.password}):
            with self.assertRaisesRegex(LicenseIssuanceError, "вимкнено"):
                issue_license_token(self.record())

    def test_beta_license_expiry_defaults_to_thirty_days(self):
        expiry = default_publisher_license_expiry()
        self.assertGreater(expiry, timezone.now() + timedelta(days=29))
        self.assertLess(expiry, timezone.now() + timedelta(days=31))
