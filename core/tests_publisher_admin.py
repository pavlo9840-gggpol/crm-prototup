"""Regression tests for the publisher license administration surface."""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
import uuid

from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from django.urls import resolve

from core.models import PublicPlan, PublisherLicense
from core.publisher_admin import PublisherLicenseAdmin, PublisherLicenseForm, publisher_admin_site


class PublisherAdminAccessTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.model_admin = PublisherLicenseAdmin(PublisherLicense, publisher_admin_site)
        self.superuser = SimpleNamespace(is_active=True, is_superuser=True, is_verified=lambda: True, has_perm=lambda *args: True)
        self.staff_user = SimpleNamespace(is_active=True, is_superuser=False, is_verified=lambda: True, has_perm=lambda *args: True)

    def request(self, user):
        request = self.factory.get("/publisher/")
        request.user = user
        return request

    @override_settings(KRAMO_LICENSE_PUBLISHER_ENABLED=False)
    def test_publisher_site_is_closed_when_issuer_flag_is_disabled(self):
        request = self.request(self.superuser)
        self.assertFalse(publisher_admin_site.has_permission(request))
        self.assertFalse(self.model_admin.has_module_permission(request))

    @override_settings(KRAMO_LICENSE_PUBLISHER_ENABLED=True)
    def test_only_active_superuser_can_open_publisher_site(self):
        self.assertTrue(publisher_admin_site.has_permission(self.request(self.superuser)))
        self.assertFalse(publisher_admin_site.has_permission(self.request(self.staff_user)))
        inactive = SimpleNamespace(is_active=False, is_superuser=True)
        self.assertFalse(publisher_admin_site.has_permission(self.request(inactive)))

    def test_publisher_totp_route_is_not_shadowed_by_publisher_admin(self):
        match = resolve("/publisher/totp/")
        self.assertEqual(match.url_name, "publisher_totp_setup")

    @override_settings(KRAMO_LICENSE_PUBLISHER_ENABLED=True)
    def test_license_add_requires_ready_signing_configuration(self):
        request = self.request(self.superuser)
        with patch("core.publisher_admin.signing_configuration_ready", return_value=False):
            self.assertFalse(self.model_admin.has_add_permission(request))
        with patch("core.publisher_admin.signing_configuration_ready", return_value=True):
            self.assertTrue(self.model_admin.has_add_permission(request))

    @override_settings(KRAMO_LICENSE_PUBLISHER_ENABLED=True)
    def test_issued_license_cannot_be_deleted_and_claim_fields_are_readonly(self):
        request = self.request(self.superuser)
        license_record = PublisherLicense(
            customer_name="Бета-магазин",
            installation_id=uuid.uuid4(),
            plan="start",
            expires_at=timezone.now() + timedelta(days=30),
        )
        self.assertFalse(self.model_admin.has_delete_permission(request, license_record))
        readonly = self.model_admin.get_readonly_fields(request, license_record)
        self.assertIn("token", readonly)
        self.assertIn("plan", readonly)
        self.assertIn("expires_at", readonly)
        self.assertNotIn("notes", readonly)


class PublisherLicenseFormValidationTests(SimpleTestCase):
    def form_data(self, **overrides):
        data = {
            "customer_name": "Бета-магазин",
            "installation_id": str(uuid.uuid4()),
            "plan": "start",
            "license_type": "standard",
            "trial_days": "0",
            "expires_at": (timezone.now() + timedelta(days=30)).isoformat(),
            "max_users": "2",
            "max_workstations": "1",
            "features": [],
            "notes": "Бета-тест",
        }
        data.update(overrides)
        return data

    def test_form_rejects_user_or_workstation_limits_above_plan(self):
        with patch("core.publisher_admin.issue_license_token", return_value="signed-test-token"):
            form = PublisherLicenseForm(data=self.form_data(max_users="5"))
            self.assertFalse(form.is_valid())
        self.assertIn("max_users", form.errors)

    def test_form_rejects_expired_license(self):
        form = PublisherLicenseForm(data=self.form_data(
            expires_at=(timezone.now() - timedelta(days=1)).isoformat()
        ))
        with patch("core.publisher_admin.issue_license_token", return_value="signed-test-token"):
            self.assertFalse(form.is_valid())
        self.assertIn("expires_at", form.errors)

    def test_form_signs_valid_license_only_after_field_validation(self):
        form = PublisherLicenseForm(data=self.form_data())
        with patch("core.publisher_admin.issue_license_token", return_value="signed-test-token") as issuer:
            self.assertTrue(form.is_valid(), form.errors)
        issuer.assert_called_once()
        self.assertEqual(form._issued_token, "signed-test-token")

    def test_beta_form_requires_exactly_twenty_days(self):
        form = PublisherLicenseForm(data=self.form_data(
            license_type="beta_trial",
            trial_days="21",
        ))
        with patch("core.publisher_admin.issue_license_token", return_value="signed-beta-token"):
            self.assertFalse(form.is_valid())
        self.assertIn("trial_days", form.errors)


class PublisherProReadinessTests(TestCase):
    def test_pro_license_cannot_be_issued_while_plan_is_not_approved_for_sale(self):
        PublicPlan.objects.update_or_create(
            code="pro",
            defaults={
                "name": "Pro",
                "billing_type": "monthly",
                "price_monthly": None,
                "is_available": False,
                "release_approved": False,
            },
        )
        form = PublisherLicenseForm(data={
            "customer_name": "Магазин",
            "installation_id": str(uuid.uuid4()),
            "plan": "pro",
            "license_type": "standard",
            "trial_days": "0",
            "expires_at": (timezone.now() + timedelta(days=30)).isoformat(),
            "max_users": "4",
            "max_workstations": "4",
            "features": [],
            "notes": "",
        })
        self.assertFalse(form.is_valid())
        self.assertIn("plan", form.errors)

    def test_new_base_license_uses_configured_plan_duration(self):
        plan = PublicPlan.objects.get(code="start")
        model_admin = PublisherLicenseAdmin(PublisherLicense, publisher_admin_site)
        request = RequestFactory().get("/publisher/core/publisherlicense/add/")
        now = timezone.now()
        initial = model_admin.get_changeform_initial_data(request)
        duration_days = (initial["expires_at"] - now).total_seconds() / 86400
        self.assertAlmostEqual(duration_days, plan.license_duration_days, delta=0.01)
