"""Read-only business-data reconciliation for SQLite -> PostgreSQL cutovers.

Decimal values are summed in Python: SQLite's NUMERIC affinity may otherwise
return binary floating-point aggregates, which can hide or invent money drift.
"""
from collections import defaultdict
from decimal import Decimal

from django.apps import apps
from django.db.models import Count, DecimalField, F, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce


EXCLUDED_MODELS = {
    "contenttypes.contenttype",
    "auth.permission",
    "sessions.session",
}


def _decimal_fields(model):
    return [
        field.name
        for field in model._meta.local_fields
        if field.get_internal_type() == "DecimalField"
    ]


def _decimal_sum(queryset, field_name):
    total = Decimal("0")
    for value in queryset.values_list(field_name, flat=True).iterator(chunk_size=2000):
        if value is not None:
            total += value if isinstance(value, Decimal) else Decimal(str(value))
    return str(total)


def model_reconciliation(model, alias):
    """Return stable row counts and exact Decimal sums for one model."""
    manager = model._base_manager.using(alias)
    decimal_fields = _decimal_fields(model)
    row_count = manager.count()
    result = {
        "row_count": row_count,
        "decimal_sums": {
            name: _decimal_sum(manager, name)
            for name in decimal_fields
        },
    }

    if any(field.name == "company" for field in model._meta.local_fields):
        company_counts = {
            row["company_id"]: row["row_count"]
            for row in manager.values("company_id")
            .annotate(row_count=Count("pk"))
            .order_by("company_id")
        }
        company_sums = defaultdict(dict)
        for name in decimal_fields:
            sums = defaultdict(lambda: Decimal("0"))
            rows = manager.values_list("company_id", name).iterator(chunk_size=2000)
            for company_id, value in rows:
                if value is not None:
                    sums[company_id] += (
                        value if isinstance(value, Decimal) else Decimal(str(value))
                    )
            for company_id, total in sums.items():
                company_sums[company_id][name] = str(total)

        result["by_company"] = [
            {
                "company_id": company_id,
                "row_count": count,
                "decimal_sums": {
                    name: company_sums[company_id].get(name, "0")
                    for name in decimal_fields
                },
            }
            for company_id, count in sorted(
                company_counts.items(),
                key=lambda item: (item[0] is not None, item[0] or 0),
            )
        ]
    return result


def build_reconciliation_snapshot(alias):
    """Build deterministic aggregates for every managed application model."""
    snapshot = {}
    models = sorted(
        (
            model
            for model in apps.get_models(include_auto_created=False)
            if model._meta.managed
            and not model._meta.proxy
            and model._meta.label_lower not in EXCLUDED_MODELS
        ),
        key=lambda item: item._meta.label_lower,
    )
    for model in models:
        snapshot[model._meta.label_lower] = model_reconciliation(model, alias)
    return snapshot


def compare_reconciliation_snapshots(source, target):
    """Return exact per-model differences; empty dict means aggregates match."""
    differences = {}
    for label in sorted(set(source) | set(target)):
        if label not in source:
            differences[label] = {"source": None, "target": target[label]}
        elif label not in target:
            differences[label] = {"source": source[label], "target": None}
        elif source[label] != target[label]:
            differences[label] = {"source": source[label], "target": target[label]}
    return differences


def build_business_integrity_checks(alias):
    """Count cross-document and cross-company violations of model save invariants."""
    def model(name):
        return apps.get_model("core", name)._base_manager.using(alias)

    money_zero = Value(Decimal("0.00"), output_field=DecimalField(max_digits=14, decimal_places=2))
    active_payment_sum = Sum(
        "settlement_payments__amount",
        filter=Q(settlement_payments__is_void=False),
        output_field=DecimalField(max_digits=14, decimal_places=2),
    )
    sale_return_total = (
        model("SaleReturn")
        .filter(sale_id=OuterRef("pk"))
        .order_by()
        .values("sale_id")
        .annotate(total=Sum("total"))
        .values("total")[:1]
    )
    sale_totals = model("Sale").annotate(
        settled=Coalesce(active_payment_sum, money_zero),
        returned=Coalesce(
            Subquery(sale_return_total, output_field=DecimalField(max_digits=14, decimal_places=2)),
            money_zero,
        ),
    )
    purchase_totals = model("Purchase").annotate(
        settled=Coalesce(
            Sum("settlement_payments__amount", filter=Q(settlement_payments__is_void=False),
                output_field=DecimalField(max_digits=14, decimal_places=2)),
            money_zero,
        )
    )
    advance_totals = model("AccountAdvance").filter(is_void=False).annotate(
        applied=Coalesce(
            Sum("applications__amount", filter=Q(applications__is_void=False),
                output_field=DecimalField(max_digits=14, decimal_places=2)),
            money_zero,
        )
    )
    return_totals = model("SaleReturn").annotate(
        items_total=Coalesce(
            Sum(F("items__quantity") * F("items__price"),
                output_field=DecimalField(max_digits=14, decimal_places=2)),
            money_zero,
        )
    )
    checks = {
        "sale_initial_payment_exceeds_total": sale_totals.filter(
            cash_amount__gt=F("total") - F("card_amount")
        ),
        "sale_settlement_exceeds_outstanding": sale_totals.filter(
            settled__gt=F("total") - F("cash_amount") - F("card_amount") - F("returned")
        ),
        "sale_returns_and_initial_payment_exceed_total": sale_totals.filter(
            cash_amount__gt=F("total") - F("card_amount") - F("returned")
        ),
        "purchase_settlement_exceeds_total": purchase_totals.filter(
            settled__gt=F("total")
        ),
        "advance_remaining_does_not_match_applications": advance_totals.exclude(
            remaining=F("amount") - F("applied")
        ),
        "advance_applications_exceed_original_amount": advance_totals.filter(
            applied__gt=F("amount")
        ),
        "sale_return_items_total_mismatch": return_totals.exclude(
            total=F("items_total")
        ),
        "sale_item_company_mismatch": model("SaleItem").filter(
            company__isnull=False, sale__company__isnull=False
        ).exclude(company_id=F("sale__company_id")),
        "sale_item_product_company_mismatch": model("SaleItem").filter(
            company__isnull=False, product__company__isnull=False
        ).exclude(company_id=F("product__company_id")),
        "purchase_item_company_mismatch": model("PurchaseItem").filter(
            company__isnull=False, purchase__company__isnull=False
        ).exclude(company_id=F("purchase__company_id")),
        "purchase_item_product_company_mismatch": model("PurchaseItem").filter(
            company__isnull=False, product__company__isnull=False
        ).exclude(company_id=F("product__company_id")),
        "return_item_references_different_sale": model("SaleReturnItem").exclude(
            sale_item__sale_id=F("sale_return__sale_id")
        ),
        "sale_shift_company_mismatch": model("Sale").filter(
            company__isnull=False, shift__isnull=False, shift__company__isnull=False
        ).exclude(company_id=F("shift__company_id")),
        "sale_customer_company_mismatch": model("Sale").filter(
            company__isnull=False, customer__isnull=False, customer__company__isnull=False
        ).exclude(company_id=F("customer__company_id")),
        "cash_operation_shift_company_mismatch": model("CashOperation").filter(
            company__isnull=False, shift__company__isnull=False
        ).exclude(company_id=F("shift__company_id")),
        "stock_movement_product_company_mismatch": model("StockMovement").filter(
            company__isnull=False, product__company__isnull=False
        ).exclude(company_id=F("product__company_id")),
        "stock_batch_product_company_mismatch": model("StockBatch").filter(
            company_id__isnull=False, product__company__isnull=False
        ).exclude(company_id=F("product__company_id")),
        "stock_batch_purchase_item_mismatch": model("StockBatch").filter(
            purchase_item__isnull=False
        ).filter(
            ~Q(company_id=F("purchase_item__company_id"))
            | ~Q(product_id=F("purchase_item__product_id"))
        ),
        "stock_batch_remaining_out_of_range": model("StockBatch").filter(
            Q(remaining_quantity__lt=0)
            | Q(remaining_quantity__gt=F("received_quantity"))
        ),
        "batch_allocation_sale_item_company_mismatch": model("BatchAllocation").filter(
            ~Q(company_id=F("sale_item__company_id"))
        ),
        "batch_allocation_batch_company_mismatch": model("BatchAllocation").filter(
            ~Q(company_id=F("batch__company_id"))
        ),
        "batch_allocation_product_mismatch": model("BatchAllocation").exclude(
            sale_item__product_id=F("batch__product_id")
        ),
        "batch_allocation_returned_exceeds_allocated": model("BatchAllocation").filter(
            Q(quantity__lte=0)
            | Q(returned_quantity__lt=0)
            | Q(returned_quantity__gt=F("quantity"))
        ),
        "stock_serial_product_company_mismatch": model("StockSerialUnit").filter(
            ~Q(company_id=F("product__company_id"))
        ),
        "stock_serial_sale_item_mismatch": model("StockSerialUnit").filter(
            sale_item__isnull=False
        ).filter(
            ~Q(company_id=F("sale_item__company_id"))
            | ~Q(product_id=F("sale_item__product_id"))
        ),
        "inventory_count_item_company_mismatch": model("InventoryCountItem").filter(
            ~Q(company_id=F("inventory_count__company_id"))
            | ~Q(company_id=F("product__company_id"))
        ),
        "stock_adjustment_product_company_mismatch": model("StockAdjustment").filter(
            company__isnull=False, product__company__isnull=False
        ).exclude(company_id=F("product__company_id")),
        "bank_transaction_account_company_mismatch": model("BankTransaction").exclude(
            company_id=F("account__company_id")
        ),
        "settlement_payment_cash_operation_company_mismatch": model("SettlementPayment").filter(
            cash_operation__isnull=False
        ).filter(
            ~Q(company_id=F("cash_operation__company_id"))
            | ~Q(company_id=F("cash_operation__shift__company_id"))
        ),
        "settlement_payment_cash_operation_amount_mismatch": model("SettlementPayment").filter(
            cash_operation__isnull=False
        ).filter(
            Q(sale__isnull=False) & ~Q(cash_operation__amount=F("amount"))
            | Q(purchase__isnull=False) & ~Q(cash_operation__amount=-F("amount"))
        ),
        "settlement_payment_reversal_company_mismatch": model("SettlementPayment").filter(
            reversal_operation__isnull=False
        ).filter(
            ~Q(company_id=F("reversal_operation__company_id"))
            | ~Q(company_id=F("reversal_operation__shift__company_id"))
        ),
        "settlement_payment_reversal_amount_mismatch": model("SettlementPayment").filter(
            reversal_operation__isnull=False
        ).filter(
            Q(sale__isnull=False) & ~Q(reversal_operation__amount=-F("amount"))
            | Q(purchase__isnull=False) & ~Q(reversal_operation__amount=F("amount"))
        ),
        "advance_cash_operation_company_mismatch": model("AccountAdvance").filter(
            cash_operation__isnull=False
        ).filter(
            ~Q(company_id=F("cash_operation__company_id"))
            | ~Q(company_id=F("cash_operation__shift__company_id"))
        ),
        "bank_reconciliation_direction_mismatch": model("BankReconciliation").filter(
            Q(settlement_payment__sale__isnull=False)
            & ~Q(bank_transaction__direction="income")
            | Q(settlement_payment__purchase__isnull=False)
            & ~Q(bank_transaction__direction="expense")
            | Q(account_advance__party_type="customer")
            & ~Q(bank_transaction__direction="income")
            | Q(account_advance__party_type="supplier")
            & ~Q(bank_transaction__direction="expense")
        ),
        "settlement_payment_document_cardinality": model("SettlementPayment").filter(
            Q(sale__isnull=True, purchase__isnull=True)
            | Q(sale__isnull=False, purchase__isnull=False)
        ),
        "settlement_payment_company_mismatch": model("SettlementPayment").filter(
            Q(sale__isnull=False) & ~Q(company_id=F("sale__company_id"))
            | Q(purchase__isnull=False) & ~Q(company_id=F("purchase__company_id"))
        ),
        "settlement_payment_advance_method_mismatch": model("SettlementPayment").filter(
            Q(payment_method="advance", advance__isnull=True)
            | Q(payment_method__in=["cash", "card", "bank"], advance__isnull=False)
        ),
        "advance_party_cardinality": model("AccountAdvance").filter(
            Q(party_type="customer", customer__isnull=True)
            | Q(party_type="customer", supplier__isnull=False)
            | Q(party_type="supplier", supplier__isnull=True)
            | Q(party_type="supplier", customer__isnull=False)
            | ~Q(party_type__in=["customer", "supplier"])
        ),
        "advance_party_company_mismatch": model("AccountAdvance").filter(
            Q(customer__isnull=False) & ~Q(company_id=F("customer__company_id"))
            | Q(supplier__isnull=False) & ~Q(company_id=F("supplier__company_id"))
        ),
        "advance_remaining_exceeds_original": model("AccountAdvance").filter(
            remaining__gt=F("amount")
        ),
        "bank_reconciliation_source_cardinality": model("BankReconciliation").filter(
            Q(settlement_payment__isnull=True, account_advance__isnull=True)
            | Q(settlement_payment__isnull=False, account_advance__isnull=False)
        ),
        "bank_reconciliation_company_mismatch": model("BankReconciliation").filter(
            Q(bank_transaction__isnull=False) & ~Q(company_id=F("bank_transaction__company_id"))
            | Q(settlement_payment__isnull=False) & ~Q(company_id=F("settlement_payment__company_id"))
            | Q(account_advance__isnull=False) & ~Q(company_id=F("account_advance__company_id"))
        ),
        "bank_reconciliation_amount_mismatch": model("BankReconciliation").filter(
            Q(settlement_payment__isnull=False)
            & ~Q(bank_transaction__amount=F("settlement_payment__amount"))
            | Q(account_advance__isnull=False)
            & ~Q(bank_transaction__amount=F("account_advance__amount"))
        ),
        "bank_reconciliation_non_bank_source": model("BankReconciliation").filter(
            Q(settlement_payment__isnull=False)
            & ~Q(settlement_payment__payment_method="bank")
            | Q(account_advance__isnull=False)
            & ~Q(account_advance__payment_method="bank")
        ),
    }
    return {
        name: {
            "count": queryset.count(),
            "sample_ids": list(queryset.order_by("pk").values_list("pk", flat=True)[:10]),
        }
        for name, queryset in checks.items()
    }
