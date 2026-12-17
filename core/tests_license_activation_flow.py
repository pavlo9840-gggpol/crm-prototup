from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Company, LicenseActivation, StaffMembership


@override_settings(LICENSE_ENFORCEMENT_ENABLED=True)
class LicenseActivationFlowTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_superuser(
            username="beta-owner", email="owner@example.test", password="Strong-Pass-123!"
        )
        self.company = Company.objects.create(
            name="Beta магазин", business_type="general_retail",
            slug="beta-magazin", owner=self.owner,
        )
        StaffMembership.objects.create(company=self.company, user=self.owner, role="owner")
        self.client.force_login(self.owner)
        self.claims = {
            "license_id": "beta-license-001",
            "plan": "start",
            "issued_at": timezone.now(),
            "expires_at": timezone.now() + timedelta(days=30),
            "max_users": 2,
            "max_workstations": 1,
            "features": ["supplier_api"],
        }

    @patch("core.license_views.get_installation_id", return_value="installation-uuid")
    @patch("core.license_views.verify_license_token")
    def test_valid_key_is_saved_as_the_single_local_activation(self, verify, installation_id):
        verify.return_value = dict(self.claims)
        response = self.client.post("/activate/", {"license_key": "signed-beta-key"})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/")
        activation = LicenseActivation.objects.get(pk=1)
        self.assertEqual(activation.token, "signed-beta-key")
        self.assertEqual(activation.license_id, "beta-license-001")
        self.assertEqual(activation.plan, "start")
        self.assertEqual(activation.max_users, 2)
        self.assertIsNotNone(activation.activated_at)
        verify.assert_called_once_with("signed-beta-key", expected_installation_id="installation-uuid")

    @patch("core.license_views.get_installation_id", return_value="installation-uuid")
    @patch("core.license_views.verify_license_token")
    def test_activation_is_rejected_when_active_staff_exceeds_license_cap(self, verify, installation_id):
        second_user = get_user_model().objects.create_user(
            username="beta-cashier", password="Strong-Pass-123!"
        )
        StaffMembership.objects.create(company=self.company, user=second_user, role="cashier")
        verify.return_value = dict(self.claims, max_users=1)

        response = self.client.post("/activate/", {"license_key": "signed-beta-key"})

        self.assertEqual(response.status_code, 200)
        self.assertFalse(LicenseActivation.objects.exists())
        self.assertContains(response, "активних облікових записів")


    @override_settings(KRAMO_BETA_LICENSE_TOKEN="signed-beta-token")
    @patch("core.license_views.verify_license_token")
    def test_embedded_beta_token_auto_activates_for_twenty_days_on_first_visit(self, verify):
        verify.return_value = dict(
            self.claims,
            trial_days=20,
            license_type="beta_trial",
            expires_at=None,
        )

        before = timezone.now()
        response = self.client.get("/activate/")
        after = timezone.now()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/")
        activation = LicenseActivation.objects.get(pk=1)
        self.assertGreaterEqual(activation.activated_at, before)
        self.assertLessEqual(activation.activated_at, after)
        self.assertEqual(activation.expires_at - activation.activated_at, timedelta(days=20))
        self.assertEqual(activation.token, "signed-beta-token")

    @override_settings(KRAMO_BETA_LICENSE_TOKEN="signed-beta-token")
    @patch("core.license_views.verify_license_token")
    def test_reentering_embedded_beta_key_does_not_restart_trial_clock(self, verify):
        verify.return_value = dict(
            self.claims,
            trial_days=20,
            license_type="beta_trial",
            expires_at=None,
        )
        first = self.client.get("/activate/")
        self.assertEqual(first.status_code, 302)
        activation = LicenseActivation.objects.get(pk=1)
        original_started_at = activation.activated_at
        original_expiry = activation.expires_at

        response = self.client.post("/activate/", {"license_key": "signed-beta-token"})

        self.assertEqual(response.status_code, 302)
        activation.refresh_from_db()
        self.assertEqual(activation.activated_at, original_started_at)
        self.assertEqual(activation.expires_at, original_expiry)
