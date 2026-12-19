import base64
import json
import uuid
from datetime import timedelta

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from core.license_entitlements import PLAN_FEATURES, FEATURE_LABELS, feature_for_path
from core.models import (
    Company,
    StaffMembership,
    InstallationIdentity,
    LicenseActivation,
    LicenseWorkstationSession,
)


def _b64(value):
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


@override_settings(LICENSE_ENFORCEMENT_ENABLED=True)
class LocalLicenseEnforcementTests(TestCase):
    def setUp(self):
        self.private_key = Ed25519PrivateKey.generate()
        public_bytes = self.private_key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        self._settings_override = self.settings(AUTOZAPAZ_LICENSE_PUBLIC_KEY=_b64(public_bytes))
        self._settings_override.enable()

        User = get_user_model()
        self.user = User.objects.create_superuser(
            username="license-owner", email="owner@example.test", password="Strong-Password-123"
        )
        self.company = Company.objects.create(
            name="Тестовий магазин", slug="license-test-store", owner=self.user
        )
        StaffMembership.objects.create(company=self.company, user=self.user, role="owner")
        self.installation_id = uuid.uuid4()
        InstallationIdentity.objects.create(pk=1, installation_id=self.installation_id)
        self.activate("start", max_users=2, max_workstations=1)

    def tearDown(self):
        self._settings_override.disable()

    def make_token(self, plan="start", max_users=2, max_workstations=1, features=None, installation_id=None):
        now = timezone.now()
        claims = {
            "version": 1,
            "license_id": "license-enforcement-test",
            "installation_id": str(installation_id or self.installation_id),
            "customer": "Test shop",
            "plan": plan,
            "issued_at": now.isoformat(),
            "expires_at": (now + timedelta(days=30)).isoformat(),
            "max_users": max_users,
            "max_workstations": max_workstations,
            "features": list(features or []),
        }
        payload = json.dumps(claims, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return "AZ1." + _b64(payload) + "." + _b64(self.private_key.sign(payload))

    def activate(self, plan, max_users, max_workstations, features=None):
        token = self.make_token(plan, max_users, max_workstations, features)
        LicenseActivation.objects.update_or_create(
            pk=1,
            defaults={
                "token": token,
                "license_id": "license-enforcement-test",
                "plan": plan,
                "issued_at": timezone.now(),
                "expires_at": timezone.now() + timedelta(days=30),
                "max_users": max_users,
                "max_workstations": max_workstations,
                "features": list(features or []),
            },
        )

    def test_activation_view_accepts_valid_key_and_persists_claims(self):
        client = Client()
        client.force_login(self.user)
        token = self.make_token(plan="pro", max_users=5, max_workstations=3)
        response = client.post("/activate/", {"license_key": token})
        self.assertEqual(response.status_code, 302)
        activation = LicenseActivation.objects.get(pk=1)
        self.assertEqual(activation.token, token)
        self.assertEqual(activation.license_id, "license-enforcement-test")
        self.assertEqual(activation.plan, "pro")
        self.assertEqual(activation.max_users, 5)
        self.assertEqual(activation.max_workstations, 3)

    def test_activation_view_rejects_invalid_key_without_overwriting_existing_license(self):
        client = Client()
        client.force_login(self.user)
        original = LicenseActivation.objects.get(pk=1).token
        response = client.post("/activate/", {"license_key": "not-a-license-key"})
        self.assertEqual(response.status_code, 200)
        activation = LicenseActivation.objects.get(pk=1)
        self.assertEqual(activation.token, original)
        self.assertContains(response, "Непідтримуваний формат ключа", status_code=200)

    def test_activation_view_rejects_license_below_current_active_user_count(self):
        User = get_user_model()
        extra = User.objects.create_user(username="extra-staff", password="Strong-Password-123")
        StaffMembership.objects.create(company=self.company, user=extra, role="cashier")
        client = Client()
        client.force_login(self.user)
        token = self.make_token(plan="start", max_users=1, max_workstations=1)
        response = client.post("/activate/", {"license_key": token})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "активних облікових записів", status_code=200)
        self.assertEqual(LicenseActivation.objects.get(pk=1).plan, "start")

    def test_activation_view_rejects_expired_signed_license(self):
        client = Client()
        client.force_login(self.user)
        now = timezone.now()
        claims = {
            "version": 1,
            "license_id": "expired-test",
            "installation_id": str(self.installation_id),
            "customer": "Test shop",
            "plan": "start",
            "issued_at": (now - timedelta(days=60)).isoformat(),
            "expires_at": (now - timedelta(days=1)).isoformat(),
            "max_users": 2,
            "max_workstations": 1,
            "features": [],
        }
        payload = json.dumps(claims, sort_keys=True, separators=(",", ":")).encode()
        expired = "AZ1." + _b64(payload) + "." + _b64(self.private_key.sign(payload))
        response = client.post("/activate/", {"license_key": expired})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Строк дії ліцензії завершився", status_code=200)
        self.assertEqual(LicenseActivation.objects.get(pk=1).license_id, "license-enforcement-test")

    def test_activation_view_rejects_tampered_signed_payload(self):
        client = Client()
        client.force_login(self.user)
        token = self.make_token()
        parts = token.split(".")
        altered_payload = base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)).replace(b"Test shop", b"Evil shop")
        tampered = _b64(altered_payload)
        response = client.post("/activate/", {"license_key": ".".join([parts[0], tampered, parts[2]])})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Підпис ліцензії недійсний", status_code=200)
        self.assertEqual(LicenseActivation.objects.get(pk=1).license_id, "license-enforcement-test")

    def test_activation_view_rejects_license_for_another_installation(self):
        client = Client()
        client.force_login(self.user)
        token = self.make_token(installation_id=str(uuid.uuid4()))
        response = client.post("/activate/", {"license_key": token})
        self.assertEqual(response.status_code, 200)
        activation = LicenseActivation.objects.get(pk=1)
        self.assertNotEqual(activation.token, token)
        self.assertContains(response, "іншої інсталяції", status_code=200)

    def test_start_plan_blocks_pro_supplier_prices_route(self):
        client = Client()
        client.force_login(self.user)
        response = client.get("/supplier-prices/")
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "Прайси постачальників", status_code=403)

    def test_pro_plan_allows_pro_route_but_blocks_business_service_module(self):
        self.activate("pro", max_users=5, max_workstations=3)
        client = Client()
        client.force_login(self.user)

        supplier_prices = client.get("/supplier-prices/")
        self.assertNotEqual(supplier_prices.status_code, 403)

        service_module = client.get("/service/")
        self.assertEqual(service_module.status_code, 403)
        self.assertContains(service_module, "Модуль СТО", status_code=403)

    def test_workshop_module_stays_disabled_even_with_signed_addon(self):
        self.activate("business", max_users=20, max_workstations=10, features=["service_workshop"])
        client = Client()
        client.force_login(self.user)
        response = client.get("/service/")
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "Модуль СТО", status_code=403)

    def test_signed_addon_can_enable_one_pro_feature_on_start(self):
        self.activate("start", max_users=2, max_workstations=1, features=["supplier_prices"])
        client = Client()
        client.force_login(self.user)
        response = client.get("/supplier-prices/")
        self.assertNotEqual(response.status_code, 403)

    def test_concurrent_workstation_limit_and_logout_release(self):
        first = Client()
        second = Client()
        first.force_login(self.user)
        second.force_login(self.user)

        first_response = first.get("/users/")
        self.assertNotEqual(first_response.status_code, 403)
        self.assertEqual(LicenseWorkstationSession.objects.count(), 1)

        blocked = second.get("/users/")
        self.assertEqual(blocked.status_code, 403)
        self.assertContains(blocked, "дозволено одночасно", status_code=403)

        # A new browser can still open activation to enter an upgraded key.
        activation_page = second.get("/activate/")
        self.assertEqual(activation_page.status_code, 200)
        self.assertEqual(LicenseWorkstationSession.objects.count(), 1)

        first.post("/logout/")
        allowed_after_logout = second.get("/users/")
        self.assertNotEqual(allowed_after_logout.status_code, 403)
        self.assertEqual(LicenseWorkstationSession.objects.count(), 1)

    def test_idle_workstation_is_released_after_timeout(self):
        first = Client()
        second = Client()
        first.force_login(self.user)
        second.force_login(self.user)
        first.get("/users/")
        LicenseWorkstationSession.objects.update(
            last_seen=timezone.now() - timedelta(minutes=16)
        )
        response = second.get("/users/")
        self.assertNotEqual(response.status_code, 403)
        self.assertEqual(LicenseWorkstationSession.objects.count(), 1)


    def test_start_plan_blocks_all_marketplace_and_social_channel_routes(self):
        client = Client()
        client.force_login(self.user)
        paths = (
            ("/integrations/prom/", "Інтеграція Prom.ua"),
            ("/integrations/olx/", "Інтеграція OLX"),
            ("/integrations/meta/", "Продажі через Instagram та Facebook"),
        )
        for path, label in paths:
            with self.subTest(path=path):
                response = client.get(path)
                self.assertEqual(response.status_code, 403)
                self.assertContains(response, label, status_code=403)

    def test_pro_plan_passes_entitlement_guard_for_marketplace_and_social_routes(self):
        self.activate("pro", max_users=5, max_workstations=3)
        client = Client()
        client.force_login(self.user)
        for path in ("/integrations/prom/", "/integrations/olx/", "/integrations/meta/"):
            with self.subTest(path=path):
                # The routes are intentionally not implemented yet; 404 proves
                # the Pro entitlement guard did not reject the request with 403.
                response = client.get(path)
                self.assertEqual(response.status_code, 404)


class MarketplaceEntitlementMatrixTests(TestCase):
    def test_marketplace_channels_are_pro_features_and_have_server_route_guards(self):
        expected = {
            "prom_integration": "/integrations/prom/",
            "olx_integration": "/integrations/olx/",
            "meta_commerce": "/integrations/meta/",
        }
        for feature, path in expected.items():
            with self.subTest(feature=feature):
                self.assertIn(feature, PLAN_FEATURES["pro"])
                self.assertNotIn(feature, PLAN_FEATURES["start"])
                self.assertEqual(feature_for_path(path), feature)
                self.assertTrue(FEATURE_LABELS[feature])
