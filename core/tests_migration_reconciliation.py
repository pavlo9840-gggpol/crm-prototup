from decimal import Decimal
from unittest import TestCase

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import models

from core.migration_reconciliation import (
    compare_reconciliation_snapshots,
    model_reconciliation,
)


class ReconciliationHelpersTests(TestCase):
    def test_decimal_sums_are_serialized_without_float_conversion(self):
        class SampleModel(models.Model):
            amount = models.DecimalField(max_digits=12, decimal_places=4)

            class Meta:
                app_label = "core"

        from django.db import connection
        with connection.schema_editor() as editor:
            editor.create_model(SampleModel)
        try:
            SampleModel.objects.create(amount=Decimal("0.1001"))
            SampleModel.objects.create(amount=Decimal("0.2002"))
            result = model_reconciliation(SampleModel, "default")
            self.assertEqual(result["row_count"], 2)
            self.assertEqual(result["decimal_sums"]["amount"], "0.3003")
        finally:
            with connection.schema_editor() as editor:
                editor.delete_model(SampleModel)

    def test_company_aggregates_keep_tenant_boundaries(self):
        from core.models import Product
        result = model_reconciliation(Product, "default")
        self.assertIn("by_company", result)
        self.assertEqual(
            [row["company_id"] for row in result["by_company"]],
            sorted(row["company_id"] for row in result["by_company"]),
        )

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
