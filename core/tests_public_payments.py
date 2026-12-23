import hashlib
import hmac
import json
from decimal import Decimal

from django.test import TestCase, override_settings

from core.models import PaymentRecord, PublicPage, PublicPlan


class PublicSiteFoundationTests(TestCase):
    def test_public_page_and_plans_are_rendered_without_local_setup(self):
        PublicPage.objects.create(slug="pricing", title="Тарифи", summary="Ціни", content="Текст", is_published=True)
        plan = PublicPlan.objects.get(code="start")
        plan.features = ["Склад", "Каса"]
        plan.save(update_fields=["features"])
        response = self.client.get("/public/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Kramo")
        self.assertContains(response, "START")
        page = self.client.get("/public/pricing/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Тарифи")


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
