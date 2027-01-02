from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.models import Purchase, SettlementPayment, Supplier, SupplierCreditApplication
from core.tests_tenant_helpers import create_test_company


class SupplierCreditApplicationTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_superuser(
            username="supplier-credit-owner", email="", password="secret"
        )
        self.company = create_test_company(self.owner, "Supplier credit shop", [])
        self.supplier = Supplier.objects.create(company=self.company, name="Кредитний постачальник")
        self.source = Purchase.objects.create(
            company=self.company, supplier=self.supplier, user=self.owner,
            total=Decimal("100.00"),
        )
        self.target = Purchase.objects.create(
            company=self.company, supplier=self.supplier, user=self.owner,
            total=Decimal("200.00"),
        )
        # Historical/imported overpayment: excess is a supplier credit, not a new cash movement.
        SettlementPayment.objects.create(
            company=self.company, purchase=self.source, amount=Decimal("150.00"),
            payment_method="bank", created_by=self.owner,
        )
        self.client.force_login(self.owner)

    def test_supplier_credit_transfer_reduces_source_credit_and_target_debt(self):
        response = self.client.post(reverse("supplier_credit_apply", args=[self.target.pk]), {
            "source_purchase": self.source.pk, "amount": "50.00", "note": "Залік переплати",
        })
        self.assertEqual(response.status_code, 302)
        application = SupplierCreditApplication.objects.get(company=self.company, is_void=False)
        self.assertEqual(application.source_purchase_id, self.source.pk)
        self.assertEqual(application.target_purchase_id, self.target.pk)
        self.assertEqual(application.amount, Decimal("50.00"))

        from core.settlement_views import _supplier_net_balance_for
        self.source.refresh_from_db()
        self.target.refresh_from_db()
        self.assertEqual(_supplier_net_balance_for(self.source), Decimal("0.00"))
        self.assertEqual(_supplier_net_balance_for(self.target), Decimal("150.00"))

    def test_supplier_credit_transfer_rejects_amount_above_available_credit(self):
        response = self.client.post(reverse("supplier_credit_apply", args=[self.target.pk]), {
            "source_purchase": self.source.pk, "amount": "50.01", "note": "",
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(SupplierCreditApplication.objects.filter(company=self.company).exists())

    def test_supplier_credit_transfer_rejects_other_supplier_or_same_document(self):
        other_supplier = Supplier.objects.create(company=self.company, name="Інший постачальник")
        foreign_purchase = Purchase.objects.create(
            company=self.company, supplier=other_supplier, user=self.owner,
            total=Decimal("200.00"),
        )
        for source_pk in (foreign_purchase.pk, self.target.pk):
            response = self.client.post(reverse("supplier_credit_apply", args=[self.target.pk]), {
                "source_purchase": source_pk, "amount": "10.00", "note": "",
            })
            self.assertEqual(response.status_code, 302)
        self.assertFalse(SupplierCreditApplication.objects.filter(company=self.company).exists())

    def test_void_supplier_credit_transfer_restores_credit_and_keeps_audit(self):
        self.client.post(reverse("supplier_credit_apply", args=[self.target.pk]), {
            "source_purchase": self.source.pk, "amount": "50.00", "note": "Перенесення",
        })
        application = SupplierCreditApplication.objects.get(company=self.company, is_void=False)
        response = self.client.post(reverse("supplier_credit_application_void", args=[application.pk]), {
            "reason": "Залік внесено помилково",
        })
        self.assertEqual(response.status_code, 302)
        application.refresh_from_db()
        self.assertTrue(application.is_void)
        self.assertEqual(application.void_reason, "Залік внесено помилково")
        self.assertEqual(application.voided_by, self.owner)
        from core.settlement_views import _supplier_net_balance_for
        self.source.refresh_from_db()
        self.target.refresh_from_db()
        self.assertEqual(_supplier_net_balance_for(self.source), Decimal("-50.00"))
        self.assertEqual(_supplier_net_balance_for(self.target), Decimal("200.00"))
