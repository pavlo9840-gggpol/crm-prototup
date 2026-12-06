import json
import unittest
from pathlib import Path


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
        self.assertIn("Windows updater ще не реалізований", self.architecture)

    def test_windows_package_does_not_claim_updater_is_ready(self):
        self.assertIn("ще не містить клієнтського updater-а", self.windows_readme)
        self.assertIn("beta-канал вимкнений", self.windows_readme)


if __name__ == "__main__":
    unittest.main()
