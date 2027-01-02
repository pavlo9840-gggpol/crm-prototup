from django.contrib.auth import get_user_model
from django.test import TestCase
from unittest.mock import patch

from core.models import Company, StaffMembership


class LicenseActivationPageTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_superuser(
            username="activation-page-owner",
            email="activation-page@example.test",
            password="Strong-Pass-123!",
        )
        self.company = Company.objects.create(
            name="Activation page shop",
            business_type="general_retail",
            slug="activation-page-shop",
            owner=self.owner,
        )
        StaffMembership.objects.create(company=self.company, user=self.owner, role="owner")
        self.client.force_login(self.owner)

    @patch("core.license_views.get_installation_id", return_value="11111111-2222-4333-8444-555555555555")
    def test_activation_page_exposes_installation_id_and_copy_control(self, get_installation_id):
        response = self.client.get("/activate/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "11111111-2222-4333-8444-555555555555")
        self.assertContains(response, 'id="copy-installation-id"')
        self.assertContains(response, "copyKramoInstallationId()")
        self.assertContains(response, "navigator.clipboard.writeText(value)")
        self.assertContains(response, "Автоматичне копіювання недоступне")
        get_installation_id.assert_called()
