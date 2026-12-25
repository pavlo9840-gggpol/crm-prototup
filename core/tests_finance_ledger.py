from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import BankAccount, BankTransaction, BankReconciliation, CashOperation, FinanceEntry, SettlementPayment, Shift, Sale, Customer, Supplier, Purchase
from core.tests_tenant_helpers import create_test_company


class FinanceLedgerTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_superuser(username="finance-owner", email="", password="secret")
        self.cashier = User.objects.create_user(username="finance-cashier", password="secret")
        self.company = create_test_company(self.owner, "Finance ledger shop", [(self.cashier, "cashier")])

    def test_owner_can_record_income_and_expense_and_view_net_total(self):
        self.client.force_login(self.owner)
        url = reverse("finance_ledger")
        for payload in (
            {"entry_type": "income", "category": "Інші доходи", "amount": "1500.00", "payment_method": "bank",
             "description": "Повернення переплати", "document_ref": "BANK-01"},
            {"entry_type": "expense", "category": "Оренда", "amount": "500.00", "payment_method": "bank",
             "description": "Оренда приміщення", "document_ref": "INV-02"},
        ):
            response = self.client.post(url, payload)
            self.assertEqual(response.status_code, 302)

        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["income"], Decimal("1500.00"))
        self.assertEqual(response.context["expense"], Decimal("500.00"))
        self.assertEqual(response.context["balance"], Decimal("1000.00"))
        self.assertEqual(FinanceEntry.objects.filter(company=self.company).count(), 2)
        self.assertEqual(FinanceEntry.objects.filter(company=self.company, created_by=self.owner).count(), 2)

    def test_invalid_or_non_positive_amount_is_not_saved(self):
        self.client.force_login(self.owner)
        response = self.client.post(reverse("finance_ledger"), {
            "entry_type": "expense", "category": "Оренда", "amount": "0",
            "payment_method": "cash", "description": "", "document_ref": "",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(FinanceEntry.objects.filter(company=self.company).count(), 0)

    def test_cashier_cannot_manage_finance_ledger(self):
        self.client.force_login(self.cashier)
        response = self.client.get(reverse("finance_ledger"))
        self.assertEqual(response.status_code, 403)

    def test_finance_entries_are_isolated_by_company(self):
        other_owner = get_user_model().objects.create_superuser(username="other-finance-owner", email="", password="secret")
        other_company = create_test_company(other_owner, "Other finance shop", [])
        FinanceEntry.objects.create(company=other_company, entry_type="income", category="Other",
                                    amount=Decimal("999.00"), payment_method="bank", created_by=other_owner)
        self.client.force_login(self.owner)
        response = self.client.get(reverse("finance_ledger"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "999.00")
        self.assertEqual(response.context["income"], Decimal("0.00"))


    def test_voided_entry_remains_auditable_but_is_excluded_from_totals(self):
        entry = FinanceEntry.objects.create(
            company=self.company, entry_type="expense", category="Оренда",
            amount=Decimal("700.00"), payment_method="cash", created_by=self.owner,
        )
        self.client.force_login(self.owner)
        response = self.client.post(reverse("finance_entry_void", args=[entry.pk]), {
            "reason": "Помилково внесено",
        })
        self.assertEqual(response.status_code, 302)
        entry.refresh_from_db()
        self.assertTrue(entry.is_void)
        self.assertEqual(entry.void_reason, "Помилково внесено")
        self.assertEqual(entry.voided_by, self.owner)
        self.assertIsNotNone(entry.voided_at)

        ledger = self.client.get(reverse("finance_ledger"))
        self.assertEqual(ledger.context["expense"], Decimal("0.00"))
        self.assertContains(ledger, "Помилково внесено")
        self.assertEqual(FinanceEntry.objects.filter(company=self.company).count(), 1)

    def test_cannot_void_entry_from_another_company_or_void_twice(self):
        other_owner = get_user_model().objects.create_superuser(
            username="foreign-finance-owner", email="", password="secret"
        )
        other_company = create_test_company(other_owner, "Foreign finance", [])
        foreign = FinanceEntry.objects.create(
            company=other_company, entry_type="income", category="Other",
            amount=Decimal("50.00"), payment_method="bank", created_by=other_owner,
        )
        self.client.force_login(self.owner)
        response = self.client.post(reverse("finance_entry_void", args=[foreign.pk]), {
            "reason": "Not mine",
        })
        self.assertEqual(response.status_code, 302)
        foreign.refresh_from_db()
        self.assertFalse(foreign.is_void)

        own = FinanceEntry.objects.create(
            company=self.company, entry_type="income", category="Other",
            amount=Decimal("50.00"), payment_method="bank", created_by=self.owner,
        )
        url = reverse("finance_entry_void", args=[own.pk])
        self.client.post(url, {"reason": "Correction"})
        self.client.post(url, {"reason": "Second attempt"})
        own.refresh_from_db()
        self.assertEqual(own.void_reason, "Correction")


    def test_payment_method_totals_exclude_voided_entries(self):
        FinanceEntry.objects.create(
            company=self.company, entry_type="income", category="Продаж",
            amount=Decimal("300.00"), payment_method="cash", created_by=self.owner,
        )
        FinanceEntry.objects.create(
            company=self.company, entry_type="expense", category="Дрібні витрати",
            amount=Decimal("80.00"), payment_method="cash", created_by=self.owner,
        )
        FinanceEntry.objects.create(
            company=self.company, entry_type="income", category="Повернення",
            amount=Decimal("900.00"), payment_method="cash", created_by=self.owner, is_void=True,
        )
        self.client.force_login(self.owner)
        response = self.client.get(reverse("finance_ledger"))
        self.assertEqual(response.context["payment_totals"]["cash"]["income"], Decimal("300.00"))
        self.assertEqual(response.context["payment_totals"]["cash"]["expense"], Decimal("80.00"))
        self.assertEqual(response.context["payment_totals"]["cash"]["balance"], Decimal("220.00"))


class SettlementLedgerTests(TestCase):
    def setUp(self):
        from core.models import Customer, Supplier, Sale, Purchase, SettlementPayment, Shift, CashOperation
        User = get_user_model()
        self.owner = User.objects.create_superuser(username="settlement-owner", email="", password="secret")
        self.cashier = User.objects.create_user(username="settlement-cashier", password="secret")
        self.company = create_test_company(self.owner, "Settlement shop", [(self.cashier, "cashier")])
        self.customer = Customer.objects.create(company=self.company, name="Клієнт", phone="0500000011")
        self.supplier = Supplier.objects.create(company=self.company, name="Постачальник")
        self.sale = Sale.objects.create(company=self.company, cashier=self.owner, customer=self.customer,
                                        total=Decimal("1000.00"), cash_amount=Decimal("300.00"),
                                        card_amount=Decimal("0.00"))
        self.purchase = Purchase.objects.create(company=self.company, supplier=self.supplier, user=self.owner,
                                                total=Decimal("2000.00"))
        self.Payment = SettlementPayment

    def test_supplier_purchase_accepts_multiple_partial_payments_and_updates_balance(self):
        self.client.force_login(self.owner)
        url = reverse("settlement_payment_new", args=["purchase", self.purchase.pk])
        for amount in ("500.00", "700.00"):
            response = self.client.post(url, {"amount": amount, "payment_method": "bank", "document_ref": "PAY-1"})
            self.assertEqual(response.status_code, 302)
        self.purchase.refresh_from_db()
        response = self.client.get(reverse("purchase_detail", args=[self.purchase.pk]))
        self.assertEqual(response.context["settlement_paid"], Decimal("1200.00"))
        self.assertEqual(response.context["settlement_balance"], Decimal("800.00"))
        self.assertEqual(self.Payment.objects.filter(purchase=self.purchase, is_void=False).count(), 2)
        self.assertFalse(self.Payment.objects.filter(purchase=self.purchase, cash_operation__isnull=False).exists())

    def test_customer_sale_receipt_cannot_exceed_outstanding_balance(self):
        Shift.objects.create(company=self.company, cashier=self.owner, drawer={})
        self.client.force_login(self.owner)
        url = reverse("settlement_payment_new", args=["sale", self.sale.pk])
        response = self.client.post(url, {"amount": "700.00", "payment_method": "cash"})
        self.assertEqual(response.status_code, 302)
        response = self.client.post(url, {"amount": "1.00", "payment_method": "cash"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.Payment.objects.filter(sale=self.sale, is_void=False).count(), 1)
        detail = self.client.get(reverse("sale_detail", args=[self.sale.pk]))
        self.assertEqual(detail.context["settlement_balance"], Decimal("0.00"))

    def test_payment_void_restores_debt_and_keeps_audit_trail(self):
        shift = Shift.objects.create(company=self.company, cashier=self.owner, drawer={"20000": 2})
        self.client.force_login(self.owner)
        response = self.client.post(reverse("settlement_payment_new", args=["purchase", self.purchase.pk]), {
            "amount": "400.00", "payment_method": "cash",
        })
        self.assertEqual(response.status_code, 302)
        payment = self.Payment.objects.get(purchase=self.purchase, is_void=False)
        self.assertEqual(payment.cash_operation.kind, "out")
        shift.refresh_from_db()
        self.assertEqual(shift.drawer, {})
        response = self.client.post(reverse("settlement_payment_void", args=[payment.pk]), {"reason": "Помилкова оплата"})
        self.assertEqual(response.status_code, 302)
        payment.refresh_from_db()
        shift.refresh_from_db()
        self.assertTrue(payment.is_void)
        self.assertEqual(payment.void_reason, "Помилкова оплата")
        self.assertEqual(payment.voided_by, self.owner)
        self.assertIsNotNone(payment.reversal_operation_id)
        self.assertEqual(payment.reversal_operation.kind, "in")
        self.assertEqual(shift.drawer, {"20000": 2})
        detail = self.client.get(reverse("purchase_detail", args=[self.purchase.pk]))
        self.assertEqual(detail.context["settlement_paid"], Decimal("0.00"))
        self.assertEqual(detail.context["settlement_balance"], Decimal("2000.00"))

    def test_foreign_document_and_cashier_cannot_register_payment(self):
        other_owner = get_user_model().objects.create_superuser(username="other-settlement-owner", email="", password="secret")
        other_company = create_test_company(other_owner, "Other settlement shop", [])
        other_supplier = Supplier.objects.create(company=other_company, name="Інший")
        other_purchase = Purchase.objects.create(company=other_company, supplier=other_supplier,
            user=other_owner, total=Decimal("100.00"))
        self.client.force_login(self.cashier)
        response = self.client.post(reverse("settlement_payment_new", args=["purchase", other_purchase.pk]),
                                    {"amount": "10.00", "payment_method": "cash"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.Payment.objects.filter(purchase=other_purchase).count(), 0)

    def test_customer_cash_settlement_updates_drawer_and_void_posts_compensating_movement(self):
        shift = Shift.objects.create(company=self.company, cashier=self.owner, drawer={})
        self.client.force_login(self.owner)
        response = self.client.post(reverse("settlement_payment_new", args=["sale", self.sale.pk]), {
            "amount": "250.00", "payment_method": "cash",
        })
        self.assertEqual(response.status_code, 302)
        payment = self.Payment.objects.get(sale=self.sale, is_void=False)
        self.assertEqual(payment.cash_operation.kind, "in")
        shift.refresh_from_db()
        self.assertEqual(sum(int(k) * v for k, v in shift.drawer.items()), 25000)
        from core.views import shift_summary
        self.assertEqual(shift_summary(shift)["settlement_net"], Decimal("250.00"))
        self.client.post(reverse("settlement_payment_void", args=[payment.pk]), {"reason": "Тест сторнування"})
        payment.refresh_from_db()
        shift.refresh_from_db()
        self.assertTrue(payment.is_void)
        self.assertEqual(payment.reversal_operation.kind, "out")
        self.assertEqual(shift.drawer, {})

    def test_supplier_cash_payment_rejects_insufficient_drawer_and_records_outflow(self):
        shift = Shift.objects.create(company=self.company, cashier=self.owner, drawer={"20000": 1})
        self.client.force_login(self.owner)
        url = reverse("settlement_payment_new", args=["purchase", self.purchase.pk])
        response = self.client.post(url, {"amount": "400.00", "payment_method": "cash"})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(self.Payment.objects.filter(purchase=self.purchase).exists())
        shift.refresh_from_db()
        self.assertEqual(shift.drawer, {"20000": 1})
        shift.drawer = {"20000": 2}
        shift.save(update_fields=["drawer"])
        response = self.client.post(url, {"amount": "400.00", "payment_method": "cash"})
        self.assertEqual(response.status_code, 302)
        payment = self.Payment.objects.get(purchase=self.purchase)
        self.assertEqual(payment.cash_operation.kind, "out")
        shift.refresh_from_db()
        self.assertEqual(shift.drawer, {})

    def test_cash_settlement_requires_an_open_shift(self):
        self.client.force_login(self.owner)
        response = self.client.post(reverse("settlement_payment_new", args=["sale", self.sale.pk]), {
            "amount": "100.00", "payment_method": "cash",
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(self.Payment.objects.filter(sale=self.sale).exists())

    def test_cash_settlement_cannot_be_voided_after_its_shift_is_closed(self):
        shift = Shift.objects.create(company=self.company, cashier=self.owner, drawer={})
        self.client.force_login(self.owner)
        self.client.post(reverse("settlement_payment_new", args=["sale", self.sale.pk]), {
            "amount": "100.00", "payment_method": "cash",
        })
        payment = self.Payment.objects.get(sale=self.sale)
        shift.refresh_from_db()
        shift.closed_at = timezone.now()
        shift.save(update_fields=["closed_at"])
        self.client.post(reverse("settlement_payment_void", args=[payment.pk]), {"reason": "Помилка"})
        payment.refresh_from_db()
        self.assertFalse(payment.is_void)
        self.assertIsNone(payment.reversal_operation_id)

    def test_customer_account_shows_customer_debt_and_payment_history(self):
        self.Payment.objects.create(company=self.company, sale=self.sale,
            amount=Decimal("200.00"), payment_method="bank", created_by=self.owner)
        self.client.force_login(self.owner)
        response = self.client.get(reverse("customer_account", args=[self.customer.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["account_totals"]["sales"], Decimal("1000.00"))
        self.assertEqual(response.context["account_totals"]["checkout_paid"], Decimal("300.00"))
        self.assertEqual(response.context["account_totals"]["later_paid"], Decimal("200.00"))
        self.assertEqual(response.context["account_totals"]["debt"], Decimal("500.00"))
        self.assertContains(response, "Поточний борг")
        self.assertContains(response, "Історія додаткових оплат")

    def test_supplier_account_shows_purchase_payments_and_outstanding_balance(self):
        self.Payment.objects.create(company=self.company, purchase=self.purchase,
            amount=Decimal("650.00"), payment_method="bank", created_by=self.owner)
        self.client.force_login(self.owner)
        response = self.client.get(reverse("supplier_account", args=[self.supplier.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["account_totals"]["purchases"], Decimal("2000.00"))
        self.assertEqual(response.context["account_totals"]["paid"], Decimal("650.00"))
        self.assertEqual(response.context["account_totals"]["debt"], Decimal("1350.00"))
        self.assertContains(response, "Постачальник")

    def test_customer_and_supplier_accounts_are_company_isolated(self):
        other_owner = get_user_model().objects.create_superuser(username="foreign-account-owner", email="", password="secret")
        other_company = create_test_company(other_owner, "Foreign account", [])
        from core.models import Customer, Supplier
        foreign_customer = Customer.objects.create(company=other_company, name="Чужий клієнт", phone="0509999991")
        foreign_supplier = Supplier.objects.create(company=other_company, name="Чужий постачальник")
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(reverse("customer_account", args=[foreign_customer.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("supplier_account", args=[foreign_supplier.pk])).status_code, 404)

    def test_model_rejects_payment_linked_to_foreign_company_document(self):
        other_owner = get_user_model().objects.create_superuser(
            username="foreign-settlement-owner", email="", password="secret"
        )
        other_company = create_test_company(other_owner, "Foreign settlement ledger", [])
        other_supplier = Supplier.objects.create(company=other_company, name="Чужий постачальник")
        other_purchase = Purchase.objects.create(company=other_company, supplier=other_supplier,
            user=other_owner, total=Decimal("100.00"))
        with self.assertRaises(ValueError):
            self.Payment.objects.create(company=self.company, purchase=other_purchase,
                amount=Decimal("10.00"), payment_method="cash", created_by=self.owner)


class BankLedgerTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_superuser(username="bank-owner", email="", password="secret")
        self.cashier = User.objects.create_user(username="bank-cashier", password="secret")
        self.company = create_test_company(self.owner, "Bank ledger shop", [(self.cashier, "cashier")])
        self.today = timezone.localdate()
        self.account = BankAccount.objects.create(
            company=self.company, bank_name="Тест Банк", iban="UA123456789012345678901234567",
            currency="UAH", is_default=True,
        )

    def test_reconciliation_suggestions_rank_matching_references_without_auto_matching(self):
        matching_customer = Customer.objects.create(
            company=self.company, name="Клієнт Alpha", phone="0501111001",
        )
        other_customer = Customer.objects.create(
            company=self.company, name="Клієнт Beta", phone="0501111002",
        )
        matching_sale = Sale.objects.create(
            company=self.company, cashier=self.owner, customer=matching_customer,
            number="SALE-ALPHA", total=Decimal("450.00"),
        )
        other_sale = Sale.objects.create(
            company=self.company, cashier=self.owner, customer=other_customer,
            number="SALE-BETA", total=Decimal("450.00"),
        )
        matching_payment = SettlementPayment.objects.create(
            company=self.company, sale=matching_sale, amount=Decimal("450.00"),
            payment_method="bank", document_ref="ORDER-784", created_by=self.owner,
        )
        other_payment = SettlementPayment.objects.create(
            company=self.company, sale=other_sale, amount=Decimal("450.00"),
            payment_method="bank", document_ref="ORDER-123", created_by=self.owner,
        )
        BankTransaction.objects.create(
            company=self.company, account=self.account, transaction_date=self.today,
            direction=BankTransaction.INCOME, category="Оплата продажу", amount=Decimal("450.00"),
            counterparty="Клієнт Alpha", document_ref="ORDER-784", created_by=self.owner,
        )
        self.client.force_login(self.owner)

        response = self.client.get(reverse("bank_ledger"))

        self.assertEqual(response.status_code, 200)
        suggestions = response.context["entries"][0].reconciliation_candidates
        self.assertEqual(suggestions[0]["ref"], f"payment:{matching_payment.pk}")
        self.assertEqual(suggestions[1]["ref"], f"payment:{other_payment.pk}")
        self.assertContains(response, "Збіг реквізиту")
        self.assertFalse(BankReconciliation.objects.filter(is_void=False).exists())

    def test_registers_bank_income_and_expense_and_calculates_balance(self):
        self.client.force_login(self.owner)
        url = reverse("bank_ledger")
        for payload in (
            {"form_kind": "transaction", "account": self.account.pk, "transaction_date": self.today.isoformat(),
             "direction": "income", "category": "Оплата клієнта", "amount": "1200.00",
             "counterparty": "Клієнт", "document_ref": "Виписка 1", "note": ""},
            {"form_kind": "transaction", "account": self.account.pk, "transaction_date": self.today.isoformat(),
             "direction": "expense", "category": "Оренда", "amount": "300.00",
             "counterparty": "Орендодавець", "document_ref": "INV-2", "note": ""},
        ):
            response = self.client.post(url, payload)
            self.assertEqual(response.status_code, 302)
        response = self.client.get(url)
        self.assertEqual(response.context["income"], Decimal("1200.00"))
        self.assertEqual(response.context["expense"], Decimal("300.00"))
        self.assertEqual(response.context["balance"], Decimal("900.00"))
        self.assertEqual(response.context["balances"][0]["balance"], Decimal("900.00"))
        self.assertEqual(BankTransaction.objects.filter(company=self.company).count(), 2)

    def test_account_creation_normalizes_iban_and_prevents_duplicates(self):
        self.client.force_login(self.owner)
        response = self.client.post(reverse("bank_ledger"), {
            "form_kind": "account", "bank_name": "Інший банк",
            "iban": "UA 123456789012345678901234567", "currency": "UAH",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Такий рахунок уже додано")
        self.assertEqual(BankAccount.objects.filter(company=self.company).count(), 1)

    def test_void_keeps_audit_record_and_removes_it_from_account_balance(self):
        entry = BankTransaction.objects.create(
            company=self.company, account=self.account, transaction_date=self.today.isoformat(),
            direction="income", category="Повернення", amount=Decimal("500.00"),
            created_by=self.owner,
        )
        self.client.force_login(self.owner)
        response = self.client.post(reverse("bank_transaction_void", args=[entry.pk]), {
            "reason": "Помилкова сума",
        })
        self.assertEqual(response.status_code, 302)
        entry.refresh_from_db()
        self.assertTrue(entry.is_void)
        self.assertEqual(entry.void_reason, "Помилкова сума")
        self.assertEqual(entry.voided_by, self.owner)
        page = self.client.get(reverse("bank_ledger"))
        self.assertEqual(page.context["balances"][0]["balance"], Decimal("0.00"))
        self.assertContains(page, "Помилкова сума")

    def test_matches_bank_income_to_sale_payment_and_keeps_unmatch_audit(self):
        customer = Customer.objects.create(company=self.company, name="Test customer", phone="0501110001")
        sale = Sale.objects.create(company=self.company, cashier=self.owner, customer=customer,
            total=Decimal("450.00"), cash_amount=Decimal("0.00"), card_amount=Decimal("0.00"))
        payment = SettlementPayment.objects.create(company=self.company, sale=sale, amount=Decimal("450.00"),
            payment_method="bank", created_by=self.owner)
        entry = BankTransaction.objects.create(company=self.company, account=self.account,
            transaction_date=self.today.isoformat(), direction="income", category="Оплата продажу",
            amount=Decimal("450.00"), created_by=self.owner)
        self.client.force_login(self.owner)
        self.client.post(reverse("bank_reconcile", args=[entry.pk]), {"match_ref": f"payment:{payment.pk}"})
        reconciliation = BankReconciliation.objects.get(bank_transaction=entry, is_void=False)
        self.assertEqual(reconciliation.settlement_payment_id, payment.pk)
        self.client.post(reverse("settlement_payment_void", args=[payment.pk]), {"reason": "Try void while reconciled"})
        payment.refresh_from_db()
        self.assertFalse(payment.is_void)
        self.client.post(reverse("bank_reconciliation_void", args=[reconciliation.pk]), {
            "reason": "Виправлення",
        })
        reconciliation.refresh_from_db()
        self.assertTrue(reconciliation.is_void)
        self.assertEqual(reconciliation.void_reason, "Виправлення")
        self.assertIsNotNone(reconciliation.voided_at)
        self.assertEqual(reconciliation.voided_by, self.owner)

        self.client.post(reverse("settlement_payment_void", args=[payment.pk]), {
            "reason": "Скасування після зняття звірки",
        })
        payment.refresh_from_db()
        self.assertTrue(payment.is_void)
        self.client.post(reverse("bank_reconcile", args=[entry.pk]), {
            "match_ref": f"payment:{payment.pk}",
        })
        self.assertEqual(
            BankReconciliation.objects.filter(bank_transaction=entry, is_void=False).count(), 0
        )
        self.assertEqual(
            BankReconciliation.objects.filter(bank_transaction=entry, is_void=True).count(), 1
        )

    def test_bank_csv_export_escapes_formula_cells_and_keeps_void_audit(self):
        entry = BankTransaction.objects.create(
            company=self.company, account=self.account, transaction_date=self.today,
            direction=BankTransaction.INCOME, category="-danger",
            amount=Decimal("125.00"), counterparty="=HYPERLINK(\"https://example.invalid\")",
            document_ref="+SUM(1,1)", note="@malicious", created_by=self.owner,
            is_void=True, void_reason="Скасовано після перевірки",
        )
        self.client.force_login(self.owner)
        response = self.client.get(reverse("bank_export_csv"))
        self.assertEqual(response.status_code, 200)
        csv_text = response.content.decode("utf-8-sig")
        self.assertIn("Скасовано", csv_text)
        self.assertIn("Скасовано після перевірки", csv_text)
        self.assertIn("'=HYPERLINK", csv_text)
        self.assertIn("'+SUM(1,1)", csv_text)
        self.assertIn("'-danger", csv_text)
        self.assertIn("'@malicious", csv_text)
        entry.refresh_from_db()
        self.assertTrue(entry.is_void)

    def test_cashier_cannot_view_or_write_bank_ledger(self):
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get(reverse("bank_ledger")).status_code, 403)
        response = self.client.post(reverse("bank_ledger"), {
            "form_kind": "transaction", "account": self.account.pk, "transaction_date": self.today.isoformat(),
            "direction": "income", "category": "Test", "amount": "10.00",
        })
        self.assertEqual(response.status_code, 403)
        self.assertEqual(BankTransaction.objects.filter(company=self.company).count(), 0)

    def test_foreign_company_account_cannot_be_used(self):
        other_owner = get_user_model().objects.create_superuser(username="bank-other-owner", email="", password="secret")
        other_company = create_test_company(other_owner, "Other bank shop", [])
        other_account = BankAccount.objects.create(
            company=other_company, bank_name="Інший", iban="UA999999999999999999999999999",
        )
        self.client.force_login(self.owner)
        response = self.client.post(reverse("bank_ledger"), {
            "form_kind": "transaction", "account": other_account.pk, "transaction_date": self.today.isoformat(),
            "direction": "income", "category": "Test", "amount": "10.00",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(BankTransaction.objects.filter(company=self.company).count(), 0)


class AdvanceLedgerTests(TestCase):
    def setUp(self):
        from core.models import Customer, Purchase, Sale, Supplier
        User = get_user_model()
        self.owner = User.objects.create_superuser(username="advance-owner", email="", password="secret")
        self.company = create_test_company(self.owner, "Advance shop", [])
        self.customer = Customer.objects.create(company=self.company, name="Аванс клієнт", phone="0501112233")
        self.supplier = Supplier.objects.create(company=self.company, name="Аванс постачальник")
        self.sale = Sale.objects.create(
            company=self.company, cashier=self.owner, customer=self.customer,
            total=Decimal("1000.00"), cash_amount=Decimal("0.00"), card_amount=Decimal("0.00"),
        )
        self.purchase = Purchase.objects.create(
            company=self.company, supplier=self.supplier, user=self.owner, total=Decimal("900.00"),
        )
        self.client.force_login(self.owner)

    def test_customer_advance_can_be_partially_applied_and_restored_when_application_voided(self):
        from core.models import AccountAdvance, SettlementPayment
        response = self.client.post(reverse("advance_new", args=["customer", self.customer.pk]), {
            "amount": "600.00", "payment_method": "bank", "document_ref": "Передоплата-1", "note": "",
        })
        self.assertEqual(response.status_code, 302)
        advance = AccountAdvance.objects.get(customer=self.customer)
        self.assertEqual(advance.remaining, Decimal("600.00"))
        response = self.client.post(reverse("settlement_payment_new", args=["sale", self.sale.pk]), {
            "amount": "500.00", "payment_method": "advance", "advance": advance.pk,
        })
        self.assertEqual(response.status_code, 302)
        advance.refresh_from_db()
        self.assertEqual(advance.remaining, Decimal("100.00"))
        payment = SettlementPayment.objects.get(sale=self.sale)
        self.assertEqual(payment.advance_id, advance.pk)
        detail = self.client.get(reverse("sale_detail", args=[self.sale.pk]))
        self.assertEqual(detail.context["settlement_balance"], Decimal("500.00"))

        self.client.post(reverse("settlement_payment_void", args=[payment.pk]), {"reason": "Помилкове застосування"})
        advance.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual(advance.remaining, Decimal("600.00"))
        self.assertTrue(payment.is_void)
        self.assertEqual(payment.void_reason, "Помилкове застосування")

    def test_supplier_advance_is_applied_only_to_its_supplier_purchase(self):
        from core.models import AccountAdvance, SettlementPayment
        self.client.post(reverse("advance_new", args=["supplier", self.supplier.pk]), {
            "amount": "700.00", "payment_method": "bank",
        })
        advance = AccountAdvance.objects.get(supplier=self.supplier)
        self.client.post(reverse("settlement_payment_new", args=["purchase", self.purchase.pk]), {
            "amount": "400.00", "payment_method": "advance", "advance": advance.pk,
        })
        advance.refresh_from_db()
        self.assertEqual(advance.remaining, Decimal("300.00"))
        payment = SettlementPayment.objects.get(purchase=self.purchase)
        self.assertEqual(payment.advance_id, advance.pk)
        detail = self.client.get(reverse("purchase_detail", args=[self.purchase.pk]))
        self.assertEqual(detail.context["settlement_balance"], Decimal("500.00"))

    def test_cash_customer_advance_updates_drawer_and_void_posts_reversal(self):
        from core.models import AccountAdvance
        shift = Shift.objects.create(company=self.company, cashier=self.owner, drawer={})
        response = self.client.post(reverse("advance_new", args=["customer", self.customer.pk]), {
            "amount": "250.00", "payment_method": "cash",
        })
        self.assertEqual(response.status_code, 302)
        advance = AccountAdvance.objects.get(customer=self.customer)
        shift.refresh_from_db()
        self.assertEqual(sum(int(k) * v for k, v in shift.drawer.items()), 25000)
        self.client.post(reverse("advance_void", args=[advance.pk]), {"reason": "Повернення авансу"})
        advance.refresh_from_db()
        shift.refresh_from_db()
        self.assertTrue(advance.is_void)
        self.assertEqual(shift.drawer, {})

    def test_cash_customer_advance_void_is_blocked_when_drawer_cannot_cover_refund(self):
        from core.models import AccountAdvance

        shift = Shift.objects.create(company=self.company, cashier=self.owner, drawer={})
        response = self.client.post(reverse("advance_new", args=["customer", self.customer.pk]), {
            "amount": "250.00", "payment_method": "cash", "document_ref": "CASH-ADV-2",
        })
        self.assertEqual(response.status_code, 302)
        advance = AccountAdvance.objects.get(customer=self.customer)
        self.assertEqual(advance.remaining, Decimal("250.00"))

        shift.refresh_from_db()
        shift.drawer = {}
        shift.save(update_fields=["drawer"])
        response = self.client.post(reverse("advance_void", args=[advance.pk]), {
            "reason": "Спроба повернення без готівки",
        })
        self.assertEqual(response.status_code, 302)
        advance.refresh_from_db()
        self.assertFalse(advance.is_void)
        self.assertEqual(advance.remaining, Decimal("250.00"))
        self.assertEqual(
            CashOperation.objects.filter(detail__source="advance_reversal", detail__advance_id=advance.pk).count(),
            0,
        )
        self.assertEqual(
            CashOperation.objects.filter(detail__source="advance", detail__advance_id=advance.pk).count(),
            1,
        )

    def test_cash_supplier_advance_debits_drawer_and_void_posts_reversal(self):
        from core.models import AccountAdvance

        shift = Shift.objects.create(company=self.company, cashier=self.owner, drawer={"20000": 1})
        response = self.client.post(reverse("advance_new", args=["supplier", self.supplier.pk]), {
            "amount": "200.00", "payment_method": "cash", "document_ref": "CASH-ADV-1",
        })
        self.assertEqual(response.status_code, 302)
        advance = AccountAdvance.objects.get(supplier=self.supplier)
        original = advance.cash_operation
        self.assertEqual(original.kind, "out")
        self.assertEqual(original.amount, Decimal("-200.00"))
        self.assertEqual(original.detail["source"], "advance")
        shift.refresh_from_db()
        self.assertEqual(sum(int(k) * v for k, v in shift.drawer.items()), 0)

        response = self.client.post(reverse("advance_void", args=[advance.pk]), {
            "reason": "Скасування авансу постачальнику",
        })
        self.assertEqual(response.status_code, 302)
        advance.refresh_from_db()
        shift.refresh_from_db()
        self.assertTrue(advance.is_void)
        self.assertEqual(advance.remaining, Decimal("0.00"))
        self.assertEqual(sum(int(k) * v for k, v in shift.drawer.items()), 20000)
        reversal = CashOperation.objects.get(detail__source="advance_reversal", detail__advance_id=advance.pk)
        self.assertEqual(reversal.kind, "in")
        self.assertEqual(reversal.amount, Decimal("200.00"))

    def test_advance_cannot_be_applied_to_another_customer_or_supplier(self):
        from core.models import AccountAdvance, Customer
        foreign_customer = Customer.objects.create(company=self.company, name="Інший", phone="0501112244")
        self.client.post(reverse("advance_new", args=["customer", foreign_customer.pk]), {
            "amount": "100.00", "payment_method": "bank",
        })
        advance = AccountAdvance.objects.get(customer=foreign_customer)
        response = self.client.post(reverse("settlement_payment_new", args=["sale", self.sale.pk]), {
            "amount": "50.00", "payment_method": "advance", "advance": advance.pk,
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(self.sale.settlement_payments.exists())
        advance.refresh_from_db()
        self.assertEqual(advance.remaining, Decimal("100.00"))

    def test_advance_with_active_applications_cannot_be_cancelled(self):
        from core.models import AccountAdvance
        self.client.post(reverse("advance_new", args=["customer", self.customer.pk]), {
            "amount": "300.00", "payment_method": "bank",
        })
        advance = AccountAdvance.objects.get(customer=self.customer)
        self.client.post(reverse("settlement_payment_new", args=["sale", self.sale.pk]), {
            "amount": "100.00", "payment_method": "advance", "advance": advance.pk,
        })
        self.client.post(reverse("advance_void", args=[advance.pk]), {"reason": "Не можна"})
        advance.refresh_from_db()
        self.assertFalse(advance.is_void)
        self.assertEqual(advance.remaining, Decimal("200.00"))


class BankImportTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        from django.core.files.uploadedfile import SimpleUploadedFile
        User = get_user_model()
        self.owner = User.objects.create_superuser(username="bank-import-owner", email="", password="secret")
        self.company = create_test_company(self.owner, "Bank import shop", [])
        self.account = BankAccount.objects.create(
            company=self.company, bank_name="Імпорт банк", iban="UA123456789012345678901234567", currency="UAH",
        )
        self.client.force_login(self.owner)
        self.SimpleUploadedFile = SimpleUploadedFile

    def upload(self, content):
        return self.client.post(reverse("bank_import"), {
            "account": self.account.pk,
            "file": self.SimpleUploadedFile("statement.csv", content.encode("utf-8"), content_type="text/csv"),
        })

    def test_imports_csv_rows_and_skips_duplicates_on_repeat_import(self):
        csv_text = "date,direction,amount,counterparty,purpose,category,iban\n2026-11-18,income,1200.50,Клієнт,Оплата №1,Оплата,UA123456789012345678901234567\n18.11.2026,expense,300,Оренда,Оренда,Оренда,UA123456789012345678901234567\n"
        response = self.upload(csv_text)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "додано 2")
        self.assertEqual(BankTransaction.objects.filter(company=self.company).count(), 2)
        response = self.upload(csv_text)
        self.assertContains(response, "додано 0")
        self.assertContains(response, "дублікати 2")
        self.assertEqual(BankTransaction.objects.filter(company=self.company).count(), 2)

    def test_import_reports_invalid_rows_and_rejects_wrong_account_iban(self):
        csv_text = "Дата,Напрямок,Сума,Контрагент,Призначення,IBAN\n2026-11-18,надходження,500,Клієнт,Платіж,UA999999999999999999999999999\nnot-a-date,expense,10,Test,Test,\n"
        response = self.upload(csv_text)
        self.assertContains(response, "Рядок 2")
        self.assertContains(response, "Рядок 3")
        self.assertEqual(BankTransaction.objects.filter(company=self.company).count(), 0)

    def test_cashflow_report_sums_bank_transactions_and_cash_operations_by_period(self):
        shift = Shift.objects.create(company=self.company, cashier=self.owner, opening_cash=Decimal("100.00"))
        CashOperation.objects.create(company=self.company, shift=shift, user=self.owner, kind="in", amount=Decimal("50.00"), note="Внесення")
        CashOperation.objects.create(company=self.company, shift=shift, user=self.owner, kind="out", amount=Decimal("-20.00"), note="Інкасація")
        CashOperation.objects.create(company=self.company, shift=shift, user=self.owner, kind="adjust", amount=Decimal("10.00"), note="Додаткова готівка")
        CashOperation.objects.create(company=self.company, shift=shift, user=self.owner, kind="adjust", amount=Decimal("-5.00"), note="Корекція нестачі")
        BankTransaction.objects.create(company=self.company, account=self.account, transaction_date=self.today.isoformat(),
            direction="income", category="Оплата", amount=Decimal("300.00"), created_by=self.owner)
        BankTransaction.objects.create(company=self.company, account=self.account, transaction_date=self.today.isoformat(),
            direction="expense", category="Оренда", amount=Decimal("80.00"), created_by=self.owner)
        BankTransaction.objects.create(company=self.company, account=self.account, transaction_date=self.today.isoformat(),
            direction="income", category="Canceled", amount=Decimal("999.00"), created_by=self.owner, is_void=True)
        self.client.force_login(self.owner)
        response = self.client.get(reverse("cashflow_report"), {"from": timezone.localdate().isoformat(), "to": timezone.localdate().isoformat()})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["cash_in"], Decimal("50.00"))
        self.assertEqual(response.context["cash_out"], Decimal("20.00"))
        self.assertEqual(response.context["cash_adjust"], Decimal("5.00"))
        self.assertEqual(response.context["cash_net"], Decimal("35.00"))
        self.assertEqual(response.context["bank_in"], Decimal("300.00"))
        self.assertEqual(response.context["bank_out"], Decimal("80.00"))
        self.assertEqual(response.context["total_net"], Decimal("255.00"))
        self.assertEqual(response.context["daily_rows"][0]["cash_adjust"], Decimal("5.00"))
        self.assertEqual(response.context["daily_rows"][0]["net"], Decimal("255.00"))
        self.assertEqual(len(response.context["daily_rows"]), 1)
        self.assertContains(response, "Внесення")
        self.assertNotContains(response, "999.00")

    def test_cashflow_daily_rows_use_local_timezone_near_midnight(self):
        from datetime import datetime, time as datetime_time

        report_date = timezone.localdate()
        shift = Shift.objects.create(company=self.company, cashier=self.owner, opening_cash=Decimal("0.00"))
        operation = CashOperation.objects.create(
            company=self.company, shift=shift, user=self.owner,
            kind="in", amount=Decimal("17.00"), note="Після місцевої півночі",
        )
        local_timestamp = timezone.make_aware(datetime.combine(report_date, datetime_time(0, 30)))
        CashOperation.objects.filter(pk=operation.pk).update(created_at=local_timestamp)

        response = self.client.get(reverse("cashflow_report"), {
            "from": report_date.isoformat(), "to": report_date.isoformat(),
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["cash_in"], Decimal("17.00"))
        self.assertEqual(len(response.context["daily_rows"]), 1)
        self.assertEqual(response.context["daily_rows"][0]["date"], report_date)
        self.assertEqual(response.context["daily_rows"][0]["cash_net"], Decimal("17.00"))

    def test_finance_overview_includes_signed_cash_drawer_adjustments(self):
        shift = Shift.objects.create(company=self.company, cashier=self.owner, opening_cash=Decimal("100.00"))
        CashOperation.objects.create(company=self.company, shift=shift, user=self.owner, kind="adjust",
                                     amount=Decimal("12.50"), note="Плюсова корекція")
        CashOperation.objects.create(company=self.company, shift=shift, user=self.owner, kind="adjust",
                                     amount=Decimal("-2.50"), note="Мінусова корекція")
        self.client.force_login(self.owner)
        response = self.client.get(reverse("finance_overview"), {
            "from": timezone.localdate().isoformat(), "to": timezone.localdate().isoformat(),
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["cash_adjust"], Decimal("10.00"))
        self.assertContains(response, "Корекції каси")

    def test_cashier_cannot_import_statement(self):
        cashier = get_user_model().objects.create_user(username="bank-import-cashier", password="secret")
        from core.models import StaffMembership
        StaffMembership.objects.create(company=self.company, user=cashier, role="cashier")
        self.client.force_login(cashier)
        response = self.client.get(reverse("bank_import"))
        self.assertEqual(response.status_code, 403)
