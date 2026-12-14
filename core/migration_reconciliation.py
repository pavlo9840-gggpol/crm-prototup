"""Read-only business-data reconciliation for SQLite -> PostgreSQL cutovers.

Counts and exact Decimal aggregates are compared per model and, where present,
per company. This is a verification layer, not a replacement for operational
acceptance tests or source-document review.
"""
from django.apps import apps
from django.db.models import Count, Sum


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


def _json_value(value):
    if value is None:
        return None
    # Decimal values are serialized as strings to avoid binary-float rounding.
    return str(value)


def model_reconciliation(model, alias):
    """Return stable row counts and exact Decimal sums for one model."""
    manager = model._base_manager.using(alias)
    decimal_fields = _decimal_fields(model)
    aggregates = {"row_count": Count("pk")}
    aggregates.update({f"sum__{name}": Sum(name) for name in decimal_fields})
    overall = manager.aggregate(**aggregates)
    result = {
        "row_count": overall["row_count"],
        "decimal_sums": {
            name: _json_value(overall[f"sum__{name}"])
            for name in decimal_fields
        },
    }

    if any(field.name == "company" for field in model._meta.local_fields):
        by_company = (
            manager.values("company_id")
            .annotate(**aggregates)
            .order_by("company_id")
        )
        result["by_company"] = [
            {
                "company_id": row["company_id"],
                "row_count": row["row_count"],
                "decimal_sums": {
                    name: _json_value(row[f"sum__{name}"])
                    for name in decimal_fields
                },
            }
            for row in by_company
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
