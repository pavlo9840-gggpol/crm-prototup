"""Read-only business-data reconciliation for SQLite -> PostgreSQL cutovers.

Decimal values are summed in Python: SQLite's NUMERIC affinity may otherwise
return binary floating-point aggregates, which can hide or invent money drift.
"""
from collections import defaultdict
from decimal import Decimal

from django.apps import apps
from django.db.models import Count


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
