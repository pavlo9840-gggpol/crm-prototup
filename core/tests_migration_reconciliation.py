from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from core.migration_reconciliation import (
    build_business_integrity_checks,
    compare_reconciliation_snapshots,
    model_reconciliation,
)
from core.models import (
    AccountAdvance, BankAccount, BankReconciliation, BankTransaction, CashOperation,
    Customer, Product, Purchase, Sale, SaleItem, SaleReturn, SaleReturnItem,
    SettlementPayment, Shift, Supplier,
)
from core.tests_tenant_helpers import create_test_company


class ReconciliationHelpersTests(TestCase):
    def test_decimal_sums_are_serialized_without_float_conversion(self):
        Product.objects.create(
            name="Reconciliation A",
            sku="RECON-A",
            cost_price=Decimal("0.10"),
            price=Decimal("0.1001"),
        )
        Product.objects.create(
            name="Reconciliation B",
            sku="RECON-B",
            cost_price=Decimal("0.20"),
            price=Decimal("0.2002"),
        )
        result = model_reconciliation(Product, "default")
        self.assertEqual(result["row_count"], 2)
        self.assertEqual(result["decimal_sums"]["price"], "0.30")
        self.assertEqual(result["decimal_sums"]["cost_price"], "0.30")

    def test_company_aggregates_keep_tenant_boundaries(self):
        result = model_reconciliation(Product, "default")
        self.assertIn("by_company", result)
        company_ids = [row["company_id"] for row in result["by_company"]]
        self.assertEqual(company_ids, sorted(company_ids, key=lambda value: (value is not None, value)))

    def test_financial_integrity_checks_are_reported_for_empty_database(self):
        checks = build_business_integrity_checks("default")
        self.assertIn("settlement_payment_document_cardinality", checks)
        self.assertIn("bank_reconciliation_amount_mismatch", checks)
        self.assertIn("return_item_references_different_sale", checks)
        self.assertTrue(all(item["count"] == 0 for item in checks.values()))

    def test_cash_and_sale_records_cannot_cross_company_shift_boundaries(self):
        User = get_user_model()
        owner_a = User.objects.create_superuser("reconcile-owner-a", "", "secret")
        owner_b = User.objects.create_superuser("reconcile-owner-b", "", "secret")
        company_a = create_test_company(owner_a, "Reconciliation A")
        company_b = create_test_company(owner_b, "Reconciliation B")
        foreign_shift = Shift.objects.create(company=company_b, cashier=owner_b)

        sale = Sale.objects.create(
            company=company_a,
            cashier=owner_a,
            shift=foreign_shift,
            total=Decimal("25.00"),
        )
        operation = CashOperation.objects.create(
            company=company_a,
            shift=foreign_shift,
            user=owner_a,
            kind="in",
            amount=Decimal("10.00"),
        )

        checks = build_business_integrity_checks("default")
        self.assertEqual(checks["sale_shift_company_mismatch"]["count"], 1)
        self.assertEqual(checks["sale_shift_company_mismatch"]["sample_ids"], [sale.pk])
        self.assertEqual(checks["cash_operation_shift_company_mismatch"]["count"], 1)
        self.assertEqual(checks["cash_operation_shift_company_mismatch"]["sample_ids"], [operation.pk])

    def test_bank_cutover_checks_detect_account_and_direction_mismatches(self):
        User = get_user_model()
        owner_a = User.objects.create_superuser("bank-reconcile-a", "", "secret")
        owner_b = User.objects.create_superuser("bank-reconcile-b", "", "secret")
        company_a = create_test_company(owner_a, "Bank reconciliation A")
        company_b = create_test_company(owner_b, "Bank reconciliation B")
        account_b = BankAccount.objects.create(
            company=company_b, bank_name="Foreign bank", iban="UA123456789012345678901234567"
        )
        customer = Customer.objects.create(company=company_a, name="Customer", phone="0501234567")
        sale = Sale.objects.create(
            company=company_a, cashier=owner_a, customer=customer, total=Decimal("75.00")
        )
        payment = SettlementPayment.objects.create(
            company=company_a, sale=sale, amount=Decimal("75.00"),
            payment_method="bank", created_by=owner_a,
        )
        # bulk_create deliberately simulates legacy/corrupted rows that bypass save() guards.
        transaction = BankTransaction(
            company=company_a, account=account_b, transaction_date="2026-12-15",
            direction=BankTransaction.EXPENSE, category="Legacy mismatch",
            amount=Decimal("75.00"), created_by=owner_a,
        )
        BankTransaction.objects.bulk_create([transaction])
        BankReconciliation.objects.bulk_create([BankReconciliation(
            company=company_a, bank_transaction=transaction,
            settlement_payment=payment, matched_by=owner_a,
        )])

        checks = build_business_integrity_checks("default")
        self.assertEqual(checks["bank_transaction_account_company_mismatch"]["count"], 1)
        self.assertEqual(checks["bank_reconciliation_direction_mismatch"]["count"], 1)

    def test_financial_totals_detect_overpayments_advance_drift_and_return_mismatch(self):
        User = get_user_model()
        owner = User.objects.create_superuser("financial-reconcile-owner", "", "secret")
        company = create_test_company(owner, "Financial reconciliation")
        customer = Customer.objects.create(company=company, name="Customer", phone="0507654321")
        supplier = Supplier.objects.create(company=company, name="Supplier")
        sale = Sale.objects.create(
            company=company, cashier=owner, customer=customer,
            total=Decimal("1000.00"), cash_amount=Decimal("100.00"),
        )
        SettlementPayment.objects.create(
            company=company, sale=sale, amount=Decimal("950.00"),
            payment_method="bank", created_by=owner,
        )
        advance = AccountAdvance.objects.create(
            company=company, party_type=AccountAdvance.CUSTOMER, customer=customer,
            amount=Decimal("100.00"), remaining=Decimal("70.00"),
            payment_method="bank", created_by=owner,
        )
        SettlementPayment.objects.create(
            company=company, sale=sale, advance=advance, amount=Decimal("50.00"),
            payment_method="advance", created_by=owner,
        )
        purchase = Purchase.objects.create(
            company=company, supplier=supplier, user=owner, total=Decimal("100.00"),
        )
        SettlementPayment.objects.create(
            company=company, purchase=purchase, amount=Decimal("110.00"),
            payment_method="bank", created_by=owner,
        )
        product = Product.objects.create(name="Return item", sku="RETURN-1")
        sale_item = SaleItem.objects.create(
            company=company, sale=sale, product=product, quantity=Decimal("2.000"),
            original_price=Decimal("10.00"), price=Decimal("10.00"),
        )
        sale_return = SaleReturn.objects.create(
            company=company, sale=sale, user=owner, total=Decimal("25.00"),
        )
        SaleReturnItem.objects.create(
            company=company, sale_return=sale_return, sale_item=sale_item,
            quantity=Decimal("2.000"), price=Decimal("10.00"),
        )

        # A separate sale verifies that returned goods reduce the outstanding balance
        # and that initial cash plus returns cannot exceed the original sale total.
        returned_sale = Sale.objects.create(
            company=company, cashier=owner, customer=customer,
            total=Decimal("100.00"), cash_amount=Decimal("50.00"),
        )
        returned_item = SaleItem.objects.create(
            company=company, sale=returned_sale, product=product,
            quantity=Decimal("1.000"), original_price=Decimal("60.00"),
            price=Decimal("60.00"),
        )
        returned_document = SaleReturn.objects.create(
            company=company, sale=returned_sale, user=owner, total=Decimal("60.00"),
        )
        SaleReturnItem.objects.create(
            company=company, sale_return=returned_document, sale_item=returned_item,
            quantity=Decimal("1.000"), price=Decimal("60.00"),
        )

        checks = build_business_integrity_checks("default")
        self.assertEqual(checks["sale_settlement_exceeds_outstanding"]["count"], 2)
        self.assertEqual(checks["sale_returns_and_initial_payment_exceed_total"]["count"], 1)
        self.assertEqual(checks["purchase_settlement_exceeds_total"]["count"], 1)
        self.assertEqual(checks["advance_remaining_does_not_match_applications"]["count"], 1)
        self.assertEqual(checks["advance_applications_exceed_original_amount"]["count"], 0)
        self.assertEqual(checks["sale_return_items_total_mismatch"]["count"], 1)

    def test_snapshot_comparison_reports_missing_models_and_value_drift(self):
        source = {
            "core.product": {"row_count": 3, "decimal_sums": {"price": "100.00"}},
            "core.sale": {"row_count": 2, "decimal_sums": {"total": "200.00"}},
        }
        target = {
            "core.product": {"row_count": 3, "decimal_sums": {"price": "99.00"}},
            "core.customer": {"row_count": 1, "decimal_sums": {}},
        }
        differences = compare_reconciliation_snapshots(source, target)
        self.assertEqual(set(differences), {"core.product", "core.sale", "core.customer"})

    def test_identical_snapshots_have_no_differences(self):
        snapshot = {"core.product": {"row_count": 0, "decimal_sums": {"price": None}}}
        self.assertEqual(compare_reconciliation_snapshots(snapshot, snapshot), {})

    def test_command_refuses_non_postgresql_target_before_opening_source(self):
        with self.assertRaisesRegex(CommandError, "має бути PostgreSQL"):
            call_command("reconcile_sqlite_postgres", source="missing.sqlite3")
