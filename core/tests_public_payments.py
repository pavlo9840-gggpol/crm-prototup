import hashlib
import hmac
import json
from decimal import Decimal

from django.test import TestCase, override_settings
from django.urls import reverse

from core.models import PaymentRecord, PublicPage, PublicPlan


class PaymentWebhookTests(TestCase):
    secret = "test-payment-webhook-secret"

    def post_payload(self, payload, signature=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if signature is None:
            signature = hmac.new(self.secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        return self.client.post(
            "/payments/webhook/",
            data=body,
            content_type="application/json",
            HTTP_X_KRAMO_SIGNATURE=signature,
        )

    @override_settings(KRAMO_PAYMENT_WEBHOOK_SECRET="test-payment-webhook-secret")
    def test_webhook_is_signature_checked_and_idempotent(self):
        payload = {
            "provider": "test-provider",
            "transaction_id": "txn-001",
            "status": "paid",
            "amount": "799.00",
            "currency": "UAH",
        }
        first = self.post_payload(payload)
        second = self.post_payload(payload)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(PaymentRecord.objects.count(), 1)
        record = PaymentRecord.objects.get()
        self.assertEqual(record.status, "paid")
        self.assertEqual(record.external_id, "txn-001")
        self.assertEqual(record.amount, Decimal("799.00"))

    @override_settings(KRAMO_PAYMENT_WEBHOOK_SECRET="test-payment-webhook-secret")
    def test_webhook_rejects_invalid_signature(self):
        response = self.post_payload({
            "provider": "test-provider",
            "transaction_id": "txn-bad",
            "status": "paid",
            "amount": "399",
        }, signature="0" * 64)
        self.assertEqual(response.status_code, 401)
        self.assertFalse(PaymentRecord.objects.exists())


class DonationRequestTests(TestCase):
    def setUp(self):
        self.plan, _ = PublicPlan.objects.update_or_create(
            code="start",
            defaults={
                "name": "Базовий",
                "billing_type": "donation",
                "donation_minimum": Decimal("1.00"),
                "license_duration_days": 90,
                "max_users": 4,
                "max_workstations": 4,
                "is_available": True,
                "release_approved": True,
                "payment_instructions": "Переказ за реквізитами видавця.",
                "download_url": "https://downloads.example.com/Kramo-Setup.exe",
            },
        )
        self.privacy_page, _ = PublicPage.objects.update_or_create(
            slug="privacy",
            defaults={
                "title": "Privacy",
                "summary": "",
                "content": "Заявки зберігаються для відповіді.",
                "is_published": True,
            },
        )

    @override_settings(KRAMO_LICENSE_PUBLISHER_ENABLED=True)
    def test_any_positive_donation_is_accepted_and_stored_as_manual_order(self):
        invalid = self.client.post("/purchase/", {
            "customer_name": "Магазин",
            "customer_email": "owner@example.com",
            "amount": "0.99",
            "consent": "on",
        })
        self.assertEqual(invalid.status_code, 200)
        self.assertFalse(PaymentRecord.objects.exists())

        response = self.client.post("/purchase/", {
            "customer_name": " Магазин ",
            "customer_email": "OWNER@example.com",
            "amount": "1.00",
            "consent": "on",
        })
        self.assertEqual(response.status_code, 302)
        payment = PaymentRecord.objects.get()
        self.assertEqual(payment.provider, "manual")
        self.assertEqual(payment.status, "pending")
        self.assertEqual(payment.amount, Decimal("1.00"))
        self.assertEqual(payment.customer_email, "owner@example.com")
        self.assertEqual(payment.plan_code, "start")
        self.assertEqual(payment.payment_instructions, self.plan.payment_instructions)
        self.assertEqual(payment.consent_version, "purchase-v1")
        self.assertIsNotNone(payment.consent_at)
        self.assertEqual(response.url, reverse("donation_status", args=[payment.request_token]))

    @override_settings(KRAMO_LICENSE_PUBLISHER_ENABLED=True)
    def test_download_is_hidden_until_admin_confirms_payment(self):
        payment = PaymentRecord.objects.create(
            provider="manual",
            external_id="manual-test",
            customer_name="Магазин",
            customer_email="owner@example.com",
            plan_code="start",
            amount=Decimal("700.00"),
            currency="UAH",
            status="pending",
            payload_hash="a" * 64,
        )
        self.plan.download_url = "https://downloads.example.com/Kramo-Setup.exe"
        self.plan.save(update_fields=["download_url"])

        pending = self.client.get(reverse("donation_status", args=[payment.request_token]))
        self.assertEqual(pending.status_code, 200)
        self.assertNotContains(pending, "https://downloads.example.com/Kramo-Setup.exe")
        self.assertEqual(pending["Cache-Control"], "private, no-store")

        payment.status = "paid"
        payment.save(update_fields=["status"])
        paid = self.client.get(reverse("donation_status", args=[payment.request_token]))
        self.assertContains(paid, "https://downloads.example.com/Kramo-Setup.exe")

    @override_settings(KRAMO_LICENSE_PUBLISHER_ENABLED=False)
    def test_purchase_endpoint_is_not_open_on_customer_installations(self):
        response = self.client.get("/purchase/")
        self.assertEqual(response.status_code, 404)

    @override_settings(KRAMO_LICENSE_PUBLISHER_ENABLED=True)
    def test_paid_customer_can_submit_installation_id_for_manual_license_issue(self):
        payment = PaymentRecord.objects.create(
            provider="manual",
            external_id="manual-installation-test",
            plan_code="start",
            amount=Decimal("700.00"),
            currency="UAH",
            status="paid",
            payload_hash="b" * 64,
        )
        installation_id = "cc018433-4f69-469a-9b96-fc3df043236a"
        response = self.client.post(
            reverse("donation_status", args=[payment.request_token]),
            {"installation_id": installation_id},
        )
        self.assertEqual(response.status_code, 302)
        payment.refresh_from_db()
        self.assertEqual(str(payment.installation_id), installation_id)
        self.assertContains(
            self.client.get(reverse("donation_status", args=[payment.request_token])),
            "Адміністратор підготує ліцензійний ключ",
        )


class PublisherPublicContentTests(TestCase):
    @override_settings(KRAMO_LICENSE_PUBLISHER_ENABLED=True)
    def test_contact_requests_require_published_privacy_policy_and_are_admin_visible(self):
        privacy = PublicPage.objects.get(slug="privacy")
        privacy.is_published = True
        privacy.content = "Контактні дані використовуються для відповіді."
        privacy.save(update_fields=["is_published", "content"])
        response = self.client.post("/contact/", {
            "customer_name": "Клієнт",
            "customer_email": "client@example.com",
            "category": "support",
            "subject": "Потрібна допомога",
            "message": "Не працює інсталяція.",
            "consent": "on",
            "website": "",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Звернення прийнято")
        from core.models import PublisherInquiry
        inquiry = PublisherInquiry.objects.get()
        self.assertEqual(inquiry.customer_email, "client@example.com")
        self.assertEqual(inquiry.status, "new")
        self.assertEqual(inquiry.consent_version, "contact-v1")

    @override_settings(KRAMO_LICENSE_PUBLISHER_ENABLED=True)
    def test_public_page_content_is_escaped(self):
        page = PublicPage.objects.get(slug="privacy")
        page.is_published = True
        page.content = "<script>alert(1)</script>"
        page.save(update_fields=["is_published", "content"])
        response = self.client.get("/public/privacy/")
        self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;", html=False)
        self.assertNotContains(response, "<script>alert(1)</script>", html=False)
