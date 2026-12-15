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
from core.models import CashOperation, Product, Sale, Shift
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
