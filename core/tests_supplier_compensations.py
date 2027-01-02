from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db.models import Sum
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import (
    BankAccount, BankTransaction, CashOperation, Product, Purchase, PurchaseItem,
    Shift, SettlementPayment, Supplier, SupplierCompensation, SupplierCreditApplication, SupplierReturn,
)
from core.tests_tenant_helpers import create_test_company


class SupplierCompensationTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_superuser(username="supplier-comp-owner", email="", password="secret")
        self.company = create_test_company(self.owner, "Supplier compensation shop", [])
        self.client.force_login(self.owner)
        self.supplier = Supplier.objects.create(company=self.company, name="Supplier Compensation Ltd")
        self.product = Product.objects.create(
            company=self.company, name="Brake pad", sku="BP-01",
            current_stock=Decimal("0"), cost_price=Decimal("100.00"),
        )
        self.purchase = Purchase.objects.create(
            company=self.company, supplier=self.supplier, user=self.owner,
            total=Decimal("200.00"),
        )
        self.item = PurchaseItem.objects.create(
            company=self.company, purchase=self.purchase, product=self.product,
            quantity=Decimal("2.000"), cost_price=Decimal("100.00"),
        )
        self.returned = SupplierReturn.objects.create(
            company=self.company, purchase_item=self.item, supplier=self.supplier,
            quantity=Decimal("2.000"), unit_cost=Decimal("100.00"),
            compensation_type="credit", reason="Повернення браку",
            completed_at=timezone.now(), created_by=self.owner,
        )

    def post_compensation(self, payload):
        return self.client.post(
            reverse("supplier_return_compensate", args=[self.returned.pk]), payload
        )

    def test_credit_note_reduces_supplier_debt_and_is_shown_in_purchase(self):
        response = self.post_compensation({"kind": "credit", "amount": "150.00", "note": "Кредит-нота №1"})
        self.assertRedirects(response, reverse("purchase_detail", args=[self.purchase.pk]))
        entry = SupplierCompensation.objects.get(supplier_return=self.returned)
        self.assertEqual(entry.kind, SupplierCompensation.CREDIT)
        self.assertEqual(entry.number, f"SC-{entry.pk:06d}")
        self.assertIsNone(entry.cash_operation_id)
        self.assertIsNone(entry.bank_transaction_id)

        detail = self.client.get(reverse("purchase_detail", args=[self.purchase.pk]))
        self.assertEqual(detail.context["settlement_compensated"], Decimal("150.00"))
        self.assertEqual(detail.context["settlement_balance"], Decimal("50.00"))
        self.assertContains(detail, "Кредит-нота №1")

    def test_partial_compensation_cannot_exceed_return_total(self):
        self.post_compensation({"kind": "credit", "amount": "125.00"})
        self.post_compensation({"kind": "credit", "amount": "75.01"})
        total = sum(
            SupplierCompensation.objects.filter(supplier_return=self.returned).values_list("amount", flat=True),
            Decimal("0.00"),
        )
        self.assertEqual(total, Decimal("125.00"))

    def test_mixed_compensation_cap_and_bank_void_restore_purchase_balance(self):
        account = BankAccount.objects.create(
            company=self.company, bank_name="Mixed compensation bank",
            iban="UA123456789012345678901234567",
        )
        self.post_compensation({
            "kind": "bank", "amount": "125.00",
            "bank_account": str(account.pk), "note": "Перша частина повернення",
        })
        self.post_compensation({
            "kind": "credit", "amount": "75.01",
            "note": "Спроба перевищити загальну суму",
        })
        self.assertEqual(
            SupplierCompensation.objects.filter(
                supplier_return=self.returned, is_void=False
            ).aggregate(total=Sum("amount"))["total"],
            Decimal("125.00"),
        )

        self.post_compensation({
            "kind": "credit", "amount": "75.00",
            "note": "Завершальна кредит-нота",
        })
        detail = self.client.get(reverse("purchase_detail", args=[self.purchase.pk]))
        self.assertEqual(detail.context["settlement_compensated"], Decimal("200.00"))
        self.assertEqual(detail.context["settlement_balance"], Decimal("0.00"))

        bank_entry = SupplierCompensation.objects.get(
            supplier_return=self.returned, kind=SupplierCompensation.BANK
        )
        response = self.client.post(
            reverse("supplier_compensation_void", args=[bank_entry.pk]),
            {"reason": "Банківське повернення відкликано"},
        )
        self.assertRedirects(response, reverse("purchase_detail", args=[self.purchase.pk]))
        bank_entry.refresh_from_db()
        self.assertTrue(bank_entry.is_void)
        self.assertEqual(
            bank_entry.reversal_bank_transaction.direction,
            BankTransaction.EXPENSE,
        )
        self.assertEqual(bank_entry.reversal_bank_transaction.amount, Decimal("125.00"))

        detail = self.client.get(reverse("purchase_detail", args=[self.purchase.pk]))
        self.assertEqual(detail.context["settlement_compensated"], Decimal("75.00"))
        self.assertEqual(detail.context["settlement_balance"], Decimal("125.00"))
        account_page = self.client.get(reverse("supplier_account", args=[self.supplier.pk]))
        self.assertEqual(account_page.status_code, 200)
        self.assertEqual(account_page.context["account_totals"]["debt"], Decimal("125.00"))

    def test_cash_refund_increases_open_cash_drawer_and_records_operation(self):
        shift = Shift.objects.create(
            company=self.company, cashier=self.owner, opening_cash=Decimal("0.00"), drawer={},
        )
        response = self.post_compensation({"kind": "cash", "amount": "50.00"})
        self.assertRedirects(response, reverse("purchase_detail", args=[self.purchase.pk]))
        shift.refresh_from_db()
        operation = CashOperation.objects.get(shift=shift)
        self.assertEqual(operation.kind, "in")
        self.assertEqual(operation.amount, Decimal("50.00"))
        self.assertEqual(operation.detail["source"], "supplier_return_compensation")
        self.assertEqual(shift.drawer, operation.detail["counts"])
        entry = SupplierCompensation.objects.get(supplier_return=self.returned)
        self.assertEqual(entry.cash_operation, operation)
        self.assertEqual(entry.kind, SupplierCompensation.CASH)

    def test_bank_refund_creates_income_transaction_on_company_account(self):
        account = BankAccount.objects.create(
            company=self.company, bank_name="Test bank", iban="UA123456789012345678901234567",
        )
        response = self.post_compensation({
            "kind": "bank", "amount": "80.00", "bank_account": str(account.pk),
            "note": "Повернення за актом",
        })
        self.assertRedirects(response, reverse("purchase_detail", args=[self.purchase.pk]))
        transaction = BankTransaction.objects.get(company=self.company, document_ref=self.returned.number)
        self.assertEqual(transaction.direction, BankTransaction.INCOME)
        self.assertEqual(transaction.amount, Decimal("80.00"))
        self.assertEqual(transaction.account, account)
        entry = SupplierCompensation.objects.get(supplier_return=self.returned)
        self.assertEqual(entry.bank_transaction, transaction)
        self.assertEqual(entry.bank_account, account)

    def test_bank_refund_rejects_account_from_another_company(self):
        other_owner = get_user_model().objects.create_superuser(
            username="supplier-comp-other", email="", password="secret"
        )
        other_company = create_test_company(other_owner, "Other supplier compensation shop", [])
        foreign_account = BankAccount.objects.create(
            company=other_company, bank_name="Foreign bank", iban="UA999999999999999999999999999",
        )
        self.post_compensation({
            "kind": "bank", "amount": "20.00", "bank_account": str(foreign_account.pk),
        })
        self.assertFalse(SupplierCompensation.objects.exists())
        self.assertFalse(BankTransaction.objects.filter(company=self.company).exists())

    def test_cash_refund_requires_open_shift_and_does_not_create_partial_ledger_entry(self):
        self.post_compensation({"kind": "cash", "amount": "20.00"})
        self.assertFalse(SupplierCompensation.objects.exists())
        self.assertFalse(CashOperation.objects.exists())

    def test_credit_note_can_be_voided_with_audit_and_debt_is_restored(self):
        self.post_compensation({"kind": "credit", "amount": "60.00"})
        entry = SupplierCompensation.objects.get(supplier_return=self.returned)
        response = self.client.post(
            reverse("supplier_compensation_void", args=[entry.pk]),
            {"reason": "Постачальник відкликав кредит-ноту"},
        )
        self.assertRedirects(response, reverse("purchase_detail", args=[self.purchase.pk]))
        entry.refresh_from_db()
        self.assertTrue(entry.is_void)
        self.assertEqual(entry.void_reason, "Постачальник відкликав кредит-ноту")
        self.assertEqual(entry.voided_by, self.owner)
        self.assertIsNotNone(entry.voided_at)
        detail = self.client.get(reverse("purchase_detail", args=[self.purchase.pk]))
        self.assertEqual(detail.context["settlement_compensated"], Decimal("0.00"))
        self.assertEqual(detail.context["settlement_balance"], Decimal("200.00"))

    def test_cash_compensation_void_creates_outgoing_reversal_and_restores_drawer(self):
        shift = Shift.objects.create(
            company=self.company, cashier=self.owner, opening_cash=Decimal("0.00"), drawer={},
        )
        self.post_compensation({"kind": "cash", "amount": "50.00"})
        entry = SupplierCompensation.objects.get(supplier_return=self.returned)
        self.assertEqual(shift.cash_ops.count(), 1)
        response = self.client.post(
            reverse("supplier_compensation_void", args=[entry.pk]),
            {"reason": "Помилкова сума"},
        )
        self.assertRedirects(response, reverse("purchase_detail", args=[self.purchase.pk]))
        shift.refresh_from_db()
        entry.refresh_from_db()
        self.assertTrue(entry.is_void)
        self.assertIsNotNone(entry.reversal_cash_operation_id)
        self.assertEqual(shift.drawer, {})
        self.assertEqual(shift.cash_ops.count(), 2)
        self.assertEqual(entry.reversal_cash_operation.kind, "out")
        self.assertEqual(entry.reversal_cash_operation.amount, Decimal("-50.00"))

    def test_cash_compensation_void_is_blocked_when_drawer_cannot_cover_reversal(self):
        shift = Shift.objects.create(
            company=self.company, cashier=self.owner,
            opening_cash=Decimal("0.00"), drawer={},
        )
        self.post_compensation({"kind": "cash", "amount": "50.00"})
        entry = SupplierCompensation.objects.get(supplier_return=self.returned)
        shift.refresh_from_db()
        self.assertTrue(shift.drawer)

        shift.drawer = {}
        shift.save(update_fields=["drawer"])
        response = self.client.post(
            reverse("supplier_compensation_void", args=[entry.pk]),
            {"reason": "Перевірка нестачі готівки"},
        )
        self.assertRedirects(response, reverse("purchase_detail", args=[self.purchase.pk]))

        entry.refresh_from_db()
        shift.refresh_from_db()
        self.assertFalse(entry.is_void)
        self.assertIsNone(entry.reversal_cash_operation_id)
        self.assertEqual(shift.cash_ops.count(), 1)
        detail = self.client.get(reverse("purchase_detail", args=[self.purchase.pk]))
        self.assertEqual(detail.context["settlement_compensated"], Decimal("50.00"))
        self.assertEqual(detail.context["settlement_balance"], Decimal("150.00"))

    def test_bank_compensation_transaction_cannot_be_voided_outside_compensation_workflow(self):
        account = BankAccount.objects.create(
            company=self.company, bank_name="Test bank", iban="UA123456789012345678901234567",
        )
        self.post_compensation({"kind": "bank", "amount": "40.00", "bank_account": str(account.pk)})
        entry = SupplierCompensation.objects.get(supplier_return=self.returned)
        response = self.client.post(
            reverse("bank_transaction_void", args=[entry.bank_transaction_id]),
            {"reason": "Не можна обійти документ компенсації"},
        )
        self.assertEqual(response.status_code, 302)
        entry.bank_transaction.refresh_from_db()
        self.assertFalse(entry.bank_transaction.is_void)
        self.assertFalse(entry.is_void)

    def test_bank_compensation_void_creates_expense_reversal(self):
        account = BankAccount.objects.create(
            company=self.company, bank_name="Test bank", iban="UA123456789012345678901234567",
        )
        self.post_compensation({"kind": "bank", "amount": "80.00", "bank_account": str(account.pk)})
        entry = SupplierCompensation.objects.get(supplier_return=self.returned)
        response = self.client.post(
            reverse("supplier_compensation_void", args=[entry.pk]),
            {"reason": "Повернення помилково зараховано"},
        )
        self.assertRedirects(response, reverse("purchase_detail", args=[self.purchase.pk]))
        entry.refresh_from_db()
        self.assertTrue(entry.is_void)
        self.assertIsNotNone(entry.reversal_bank_transaction_id)
        self.assertEqual(entry.reversal_bank_transaction.direction, BankTransaction.EXPENSE)
        self.assertEqual(entry.reversal_bank_transaction.amount, Decimal("80.00"))
        self.assertEqual(BankTransaction.objects.filter(company=self.company).count(), 2)

    def test_voided_compensation_releases_return_limit_for_a_new_confirmed_entry(self):
        self.post_compensation({"kind": "credit", "amount": "100.00"})
        entry = SupplierCompensation.objects.get(supplier_return=self.returned)
        self.client.post(
            reverse("supplier_compensation_void", args=[entry.pk]),
            {"reason": "Скасовано за погодженням"},
        )
        self.post_compensation({"kind": "credit", "amount": "200.00"})
        self.assertEqual(
            sum(
                SupplierCompensation.objects.filter(
                    supplier_return=self.returned, is_void=False
                ).values_list("amount", flat=True),
                Decimal("0.00"),
            ),
            Decimal("200.00"),
        )

    def test_cash_compensation_rejects_amounts_not_supported_by_cash_denominations(self):
        Shift.objects.create(company=self.company, cashier=self.owner, drawer={})
        self.post_compensation({"kind": "cash", "amount": "10.05"})
        self.assertFalse(SupplierCompensation.objects.exists())
        self.assertFalse(CashOperation.objects.exists())

    def test_foreign_company_supplier_return_cannot_be_compensated(self):
        other_owner = get_user_model().objects.create_superuser(
            username="supplier-comp-foreign-owner", email="", password="secret"
        )
        other_company = create_test_company(other_owner, "Foreign return company", [])
        other_supplier = Supplier.objects.create(company=other_company, name="Foreign supplier")
        other_product = Product.objects.create(
            company=other_company, name="Foreign part", sku="FOREIGN-01",
            current_stock=Decimal("0"), cost_price=Decimal("10.00"),
        )
        other_purchase = Purchase.objects.create(
            company=other_company, supplier=other_supplier, user=other_owner,
            total=Decimal("10.00"),
        )
        other_item = PurchaseItem.objects.create(
            company=other_company, purchase=other_purchase, product=other_product,
            quantity=Decimal("1.000"), cost_price=Decimal("10.00"),
        )
        foreign_return = SupplierReturn.objects.create(
            company=other_company, purchase_item=other_item, supplier=other_supplier,
            quantity=Decimal("1.000"), unit_cost=Decimal("10.00"),
            compensation_type="credit", reason="Foreign claim",
            completed_at=timezone.now(), created_by=other_owner,
        )
        response = self.client.post(
            reverse("supplier_return_compensate", args=[foreign_return.pk]),
            {"kind": "credit", "amount": "10.00"},
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(SupplierCompensation.objects.filter(supplier_return=foreign_return).exists())

    def test_supplier_account_renders_unified_ledger_and_running_balance(self):
        from core.models import SettlementPayment
        SettlementPayment.objects.create(
            company=self.company, purchase=self.purchase, amount=Decimal("75.00"),
            payment_method="bank", created_by=self.owner, document_ref="PAY-75",
        )
        self.post_compensation({"kind": "credit", "amount": "25.00"})
        response = self.client.get(reverse("supplier_account", args=[self.supplier.pk]))
        self.assertEqual(response.status_code, 200)
        events = response.context["account_events"]
        self.assertEqual({event["kind"] for event in events}, {"Закупівля", "Оплата", "Компенсація"})
        self.assertEqual(events[0]["running_balance"], Decimal("100.00"))
        self.assertContains(response, "Єдиний журнал взаєморозрахунків")
        self.assertContains(response, "PAY-75")

    def test_supplier_account_exports_utf8_bom_csv_with_ledger_rows(self):
        self.post_compensation({"kind": "credit", "amount": "40.00"})
        response = self.client.get(reverse("supplier_account", args=[self.supplier.pk]), {"export": "csv"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response["Content-Type"])
        self.assertIn(f"supplier-account-{self.supplier.pk}.csv", response["Content-Disposition"])
        self.assertTrue(response.content.startswith(bytes((239, 187, 191))))
        self.assertIn("Закупівля".encode("utf-8"), response.content)
        self.assertIn("Компенсація".encode("utf-8"), response.content)

    def test_supplier_account_and_balances_report_include_credit_transfers(self):
        from core.models import SettlementPayment, SupplierCreditApplication
        SettlementPayment.objects.create(
            company=self.company, purchase=self.purchase, amount=Decimal("200.00"),
            payment_method="bank", created_by=self.owner,
        )
        self.post_compensation({"kind": "credit", "amount": "200.00"})
        target = Purchase.objects.create(
            company=self.company, supplier=self.supplier, user=self.owner,
            total=Decimal("100.00"),
        )
        application = SupplierCreditApplication.objects.create(
            company=self.company, source_purchase=self.purchase, target_purchase=target,
            amount=Decimal("100.00"), created_by=self.owner,
        )
        self.assertFalse(application.is_void)
        account = self.client.get(reverse("supplier_account", args=[self.supplier.pk]))
        self.assertEqual(account.context["account_totals"]["debt"], Decimal("0.00"))
        self.assertEqual(account.context["account_totals"]["supplier_credit"], Decimal("100.00"))
        report = self.client.get(reverse("supplier_balances_report"))
        self.assertEqual(report.status_code, 200)
        row = next(item for item in report.context["rows"] if item["supplier"].pk == self.supplier.pk)
        self.assertEqual(row["debt"], Decimal("0.00"))
        self.assertEqual(row["credit"], Decimal("100.00"))

    def test_supplier_balances_csv_neutralizes_formula_like_supplier_names(self):
        self.supplier.name = "=HYPERLINK(\"https://example.invalid\",\"click\")"
        self.supplier.save(update_fields=["name"])
        response = self.client.get(reverse("supplier_balances_report"), {"export": "csv"})
        self.assertIn("'=HYPERLINK".encode("utf-8"), response.content)
        self.assertNotIn(b"\n=HYPERLINK", response.content)

    def test_supplier_balances_report_exports_csv(self):
        response = self.client.get(reverse("supplier_balances_report"), {"export": "csv"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(bytes((239, 187, 191))))
        self.assertIn("Постачальник".encode("utf-8"), response.content)
        self.assertIn(self.supplier.name.encode("utf-8"), response.content)

    def test_supplier_account_shows_credit_after_compensation_exceeds_remaining_debt(self):
        # An earlier payment means a full supplier refund can create a credit balance.
        from core.models import SettlementPayment
        SettlementPayment.objects.create(
            company=self.company, purchase=self.purchase, amount=Decimal("200.00"),
            payment_method="bank", created_by=self.owner,
        )
        self.post_compensation({"kind": "credit", "amount": "200.00"})
        response = self.client.get(reverse("supplier_account", args=[self.supplier.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["account_totals"]["debt"], Decimal("0.00"))
        self.assertEqual(response.context["account_totals"]["supplier_credit"], Decimal("200.00"))

    def test_supplier_credit_transfer_uses_cash_bank_compensations_and_existing_transfers(self):
        account = BankAccount.objects.create(
            company=self.company, bank_name="Credit transfer bank",
            iban="UA123456789012345678901234567",
        )
        # The source document has a 200 UAH bank refund in addition to its
        # 200 UAH payment, so it has 200 UAH of transferable supplier credit.
        SettlementPayment.objects.create(
            company=self.company, purchase=self.purchase, amount=Decimal("200.00"),
            payment_method="bank", created_by=self.owner,
        )
        self.post_compensation({
            "kind": "bank", "amount": "200.00", "bank_account": str(account.pk),
            "note": "Банківське повернення для заліку",
        })

        target = Purchase.objects.create(
            company=self.company, supplier=self.supplier, user=self.owner,
            total=Decimal("100.00"),
        )
        target_item = PurchaseItem.objects.create(
            company=self.company, purchase=target, product=self.product,
            quantity=Decimal("1.000"), cost_price=Decimal("100.00"),
        )
        target_return = SupplierReturn.objects.create(
            company=self.company, purchase_item=target_item, supplier=self.supplier,
            quantity=Decimal("1.000"), unit_cost=Decimal("100.00"),
            compensation_type="refund", reason="Часткове повернення цільової закупівлі",
            completed_at=timezone.now(), created_by=self.owner,
        )
        self.client.post(
            reverse("supplier_return_compensate", args=[target_return.pk]),
            {"kind": "bank", "amount": "20.00", "bank_account": str(account.pk)},
        )

        rejected = self.client.post(
            reverse("supplier_credit_apply", args=[target.pk]),
            {"source_purchase": str(self.purchase.pk), "amount": "80.01"},
        )
        self.assertRedirects(rejected, reverse("purchase_detail", args=[target.pk]))
        self.assertFalse(SupplierCreditApplication.objects.filter(
            source_purchase=self.purchase, target_purchase=target
        ).exists())

        accepted = self.client.post(
            reverse("supplier_credit_apply", args=[target.pk]),
            {"source_purchase": str(self.purchase.pk), "amount": "80.00"},
        )
        self.assertRedirects(accepted, reverse("purchase_detail", args=[target.pk]))
        application = SupplierCreditApplication.objects.get(
            source_purchase=self.purchase, target_purchase=target
        )
        self.assertEqual(application.amount, Decimal("80.00"))

        # Incoming credit must reduce the target's remaining debt to zero;
        # a second transfer of even one kopeck must be rejected.
        over_target = self.client.post(
            reverse("supplier_credit_apply", args=[target.pk]),
            {"source_purchase": str(self.purchase.pk), "amount": "0.01"},
        )
        self.assertRedirects(over_target, reverse("purchase_detail", args=[target.pk]))
        self.assertEqual(SupplierCreditApplication.objects.filter(
            source_purchase=self.purchase, target_purchase=target, is_void=False
        ).count(), 1)

        # The first transfer consumes 80 UAH from the source credit. A second
        # document can consume only the remaining 120 UAH, not the original 200.
        target_two = Purchase.objects.create(
            company=self.company, supplier=self.supplier, user=self.owner,
            total=Decimal("100.00"),
        )
        transfer_two = self.client.post(
            reverse("supplier_credit_apply", args=[target_two.pk]),
            {"source_purchase": str(self.purchase.pk), "amount": "100.00"},
        )
        self.assertRedirects(transfer_two, reverse("purchase_detail", args=[target_two.pk]))
        self.assertEqual(SupplierCreditApplication.objects.filter(
            source_purchase=self.purchase, is_void=False
        ).aggregate(total=Sum("amount"))["total"], Decimal("180.00"))

        from core.settlement_views import _balance_for
        self.assertEqual(_balance_for(self.purchase), Decimal("0.00"))
        self.assertEqual(_balance_for(target), Decimal("0.00"))
        self.assertEqual(_balance_for(target_two), Decimal("0.00"))
        account_page = self.client.get(reverse("supplier_account", args=[self.supplier.pk]))
        self.assertEqual(account_page.context["account_totals"]["supplier_credit"], Decimal("20.00"))

        balances_report = self.client.get(reverse("supplier_balances_report"))
        self.assertEqual(balances_report.status_code, 200)
        self.assertEqual(balances_report.context["totals"]["debt"], Decimal("0.00"))
        self.assertEqual(balances_report.context["totals"]["credit"], Decimal("20.00"))

        settlements = self.client.get(reverse("settlements_home"))
        self.assertEqual(settlements.status_code, 200)
        self.assertEqual(settlements.context["supplier_total"], Decimal("0.00"))

        # Voiding a transfer must restore the source credit and reopen only
        # the debt on the corresponding target document.
        voided = self.client.post(
            reverse("supplier_credit_application_void", args=[application.pk]),
            {"reason": "Перевірка відновлення кредиту"},
        )
        self.assertRedirects(voided, reverse("purchase_detail", args=[target.pk]))
        application.refresh_from_db()
        self.assertTrue(application.is_void)
        self.assertEqual(_balance_for(self.purchase), Decimal("0.00"))
        self.assertEqual(_balance_for(target), Decimal("80.00"))
        self.assertEqual(_balance_for(target_two), Decimal("0.00"))

        account_after_void = self.client.get(reverse("supplier_account", args=[self.supplier.pk]))
        self.assertEqual(account_after_void.context["account_totals"]["supplier_credit"], Decimal("100.00"))
        report_after_void = self.client.get(reverse("supplier_balances_report"))
        self.assertEqual(report_after_void.context["totals"]["debt"], Decimal("80.00"))
        self.assertEqual(report_after_void.context["totals"]["credit"], Decimal("100.00"))
        settlements_after_void = self.client.get(reverse("settlements_home"))
        self.assertEqual(settlements_after_void.context["supplier_total"], Decimal("80.00"))

    def test_supplier_credit_transfer_reduces_target_debt_and_consumes_source_credit(self):
        from core.settlement_views import _balance_for

        source = Purchase.objects.create(
            company=self.company, supplier=self.supplier, user=self.owner,
            total=Decimal("100.00"),
        )
        target = Purchase.objects.create(
            company=self.company, supplier=self.supplier, user=self.owner,
            total=Decimal("100.00"),
        )
        SettlementPayment.objects.create(
            company=self.company, purchase=source, amount=Decimal("150.00"),
            payment_method="bank", created_by=self.owner,
        )
        transfer = SupplierCreditApplication.objects.create(
            company=self.company, source_purchase=source, target_purchase=target,
            amount=Decimal("30.00"), created_by=self.owner,
        )

        self.assertEqual(_balance_for(source), Decimal("0.00"))
        self.assertEqual(_balance_for(target), Decimal("70.00"))

        transfer.is_void = True
        transfer.save(update_fields=["is_void"])
        self.assertEqual(_balance_for(source), Decimal("0.00"))
        self.assertEqual(_balance_for(target), Decimal("100.00"))

    def test_supplier_credit_transfer_is_reflected_in_settlement_totals(self):
        source = Purchase.objects.create(
            company=self.company, supplier=self.supplier, user=self.owner,
            total=Decimal("100.00"),
        )
        target = Purchase.objects.create(
            company=self.company, supplier=self.supplier, user=self.owner,
            total=Decimal("100.00"),
        )
        SettlementPayment.objects.create(
            company=self.company, purchase=source, amount=Decimal("150.00"),
            payment_method="bank", created_by=self.owner,
        )
        SupplierCreditApplication.objects.create(
            company=self.company, source_purchase=source, target_purchase=target,
            amount=Decimal("30.00"), created_by=self.owner,
        )

        response = self.client.get(reverse("settlements_home"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["supplier_total"], Decimal("270.00"))
        self.assertEqual(
            sum((row["balance"] for row in response.context["supplier_rows"]), Decimal("0.00")),
            Decimal("270.00"),
        )
