import base64
import json
import tempfile
import unittest
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scripts.sign_release import build_manifest
from scripts.verify_release import load_signed_manifest


ROOT = Path(__file__).resolve().parent.parent


class UpdatePolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy = json.loads(
            (ROOT / "deploy" / "update-policy.json").read_text(encoding="utf-8")
        )["updates"]
        cls.architecture = (ROOT / "docs" / "update-policy.md").read_text(encoding="utf-8")
        cls.windows_readme = (
            ROOT / "deploy" / "windows" / "README.md"
        ).read_text(encoding="utf-8")

    def test_only_stable_channel_is_enabled(self):
        self.assertEqual(self.policy["channel"], "stable")
        self.assertFalse(self.policy["beta_channel_enabled"])

    def test_installation_requires_customer_confirmation(self):
        self.assertEqual(
            self.policy["mode"], "notify_and_require_customer_confirmation"
        )
        self.assertTrue(self.policy["allow_customer_deferral"])

    def test_update_safety_requirements_are_enabled(self):
        for setting in (
            "require_backup_before_install",
            "require_ed25519_signature",
            "require_sha256_file_verification",
            "require_monotonic_release_sequence",
            "require_health_check_after_install",
            "rollback_on_failed_health_check",
        ):
            with self.subTest(setting=setting):
                self.assertTrue(self.policy[setting])

    def test_architecture_defines_stable_only_and_customer_confirmation(self):
        self.assertIn("тільки `stable`", self.architecture)
        self.assertIn("явного підтвердження клієнта", self.architecture)
        self.assertIn("Windows і Linux updater: контроль незавершених операцій реалізований", self.architecture)


    def test_release_signing_defaults_to_stable_channel(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "payload.bin").write_bytes(b"kramo stable release")
            manifest = build_manifest(root)
            self.assertEqual(manifest["channel"], "stable")

    def test_verifier_rejects_beta_channel_even_with_valid_signature(self):
        private_key = Ed25519PrivateKey.generate()
        public_key = private_key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        encoded_key = base64.urlsafe_b64encode(public_key).decode("ascii").rstrip("=")
        payload = json.dumps(
            {
                "format_version": 2,
                "version": "1.2.3",
                "release_sequence": 7,
                "channel": "beta",
                "files": {},
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        signature = base64.urlsafe_b64encode(private_key.sign(payload)).decode("ascii").rstrip("=")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "release-manifest.json").write_bytes(payload + b"\n")
            (root / "release-manifest.sig").write_text(signature + "\n", encoding="ascii")
            with self.assertRaisesRegex(ValueError, "only stable is accepted"):
                load_signed_manifest(root, encoded_key)

    def test_windows_readme_matches_implemented_updater_and_remaining_acceptance_gaps(self):
        self.assertIn("клієнтський stable-feed updater", self.windows_readme)
        self.assertIn("автоматично блокує оновлення", self.windows_readme)
        self.assertNotIn("ще не містить клієнтського updater-а", self.windows_readme)
        self.assertIn("beta-канал вимкнений", self.windows_readme)


if __name__ == "__main__":
    unittest.main()
