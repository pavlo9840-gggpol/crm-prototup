"""Controlled, transactional import from a verified SQLite snapshot to PostgreSQL.

This command never changes the source snapshot. It is dry-run by default and
refuses non-PostgreSQL targets, schema drift, unknown source tables, or a target
that already contains business rows. Run Django migrations on the target first.
"""
import json
import tempfile
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.management import BaseCommand, CommandError, call_command
from django.db import connections, transaction
from django.db.migrations.recorder import MigrationRecorder
from django.db.utils import DatabaseError

from core.database_migration import DatabaseMigrationError, inspect_sqlite_database


EXCLUDED_MODELS = {
    "contenttypes.contenttype",
    "auth.permission",
    "sessions.session",
}
ALLOWED_UNMAPPED_TABLES = {
    "django_migrations",
    "django_content_type",
    "auth_permission",
    "django_session",
}


def migration_state_difference(source_state, target_state):
    source = set(source_state)
    target = set(target_state)
    return {
        "missing_on_target": sorted(source - target),
        "extra_on_target": sorted(target - source),
    }


def model_table_inventory(alias):
    inventory = {}
    for model in apps.get_models(include_auto_created=True):
        if not model._meta.managed or model._meta.proxy:
            continue
        label = model._meta.label_lower
        if label in EXCLUDED_MODELS:
            continue
        table = model._meta.db_table
        if table in inventory and inventory[table]["model"] != label:
            raise CommandError(
                f"Кілька моделей використовують одну таблицю {table}; потрібна ручна перевірка."
            )
        try:
            count = model._base_manager.using(alias).count()
        except DatabaseError as exc:
            raise CommandError(
                f"Не вдалося прочитати таблицю {table} у джерелі/цілі: {exc}"
            ) from exc
        inventory[table] = {"model": label, "rows": count}
    return inventory


def _table_names(connection):
    return set(connection.introspection.table_names())


def _raw_table_counts(connection, tables):
    result = {}
    with connection.cursor() as cursor:
        for table in sorted(tables):
            quoted = connection.ops.quote_name(table)
            cursor.execute(f"SELECT COUNT(*) FROM {quoted}")
            result[table] = cursor.fetchone()[0]
    return result


class Command(BaseCommand):
    help = "Перевірити або транзакційно перенести перевірений SQLite snapshot у порожню PostgreSQL БД."

    def add_arguments(self, parser):
        parser.add_argument("--source", required=True, help="Шлях до перевіреного SQLite snapshot.")
        parser.add_argument("--apply", action="store_true", help="Виконати імпорт; без цього режим лише dry-run.")

    def handle(self, *args, **options):
        source_path = Path(options["source"]).expanduser().resolve()
        if not source_path.is_file():
            raise CommandError(f"Файл snapshot не знайдено: {source_path}")
        if connections["default"].vendor != "postgresql":
            raise CommandError("Цільова БД має бути PostgreSQL. Поточну БД не змінено.")

        source_alias = "kramo_migration_source"
        if source_alias in settings.DATABASES:
            raise CommandError(f"Alias {source_alias} вже використовується.")
        settings.DATABASES[source_alias] = {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": str(source_path),
            "OPTIONS": {"timeout": 30},
        }
        source_connection = connections[source_alias]
        target_connection = connections["default"]
        try:
            source_connection.ensure_connection()
            self._run(source_alias, source_connection, target_connection, options["apply"])
        except DatabaseMigrationError as exc:
            raise CommandError(str(exc)) from exc
        finally:
            source_connection.close()
            connections.databases.pop(source_alias, None)
            try:
                delattr(connections._connections, source_alias)
            except AttributeError:
                pass

    def _run(self, source_alias, source_connection, target_connection, apply):
        source_integrity = inspect_sqlite_database(source_connection.settings_dict["NAME"])
        source_tables = _table_names(source_connection)
        target_tables = _table_names(target_connection)
        source_models = model_table_inventory(source_alias)
        target_models = model_table_inventory("default")

        unknown = sorted(source_tables - set(source_models) - ALLOWED_UNMAPPED_TABLES)
        if unknown:
            raise CommandError(
                "У SQLite є таблиці без відповідної Django-моделі: "
                + ", ".join(unknown)
                + ". Імпорт заблоковано, щоб не втратити дані."
            )
        missing_target_tables = sorted(set(source_models) - target_tables)
        if missing_target_tables:
            raise CommandError(
                "У PostgreSQL відсутні таблиці. Спочатку застосуйте всі міграції: "
                + ", ".join(missing_target_tables[:30])
            )

        source_migrations = MigrationRecorder(source_connection).applied_migrations()
        target_migrations = MigrationRecorder(target_connection).applied_migrations()
        state_diff = migration_state_difference(source_migrations, target_migrations)
        if state_diff["missing_on_target"] or state_diff["extra_on_target"]:
            raise CommandError(
                "Схеми SQLite та PostgreSQL мають різний стан міграцій. "
                "Вирівняйте міграції на тестовій копії й повторіть preflight: "
                + json.dumps(state_diff, ensure_ascii=False)
            )

        populated_target = {
            table: data["rows"]
            for table, data in target_models.items()
            if data["rows"]
        }
        if populated_target:
            raise CommandError(
                "Цільова PostgreSQL БД не порожня; імпорт зупинено: "
                + json.dumps(populated_target, ensure_ascii=False)
            )

        source_counts = _raw_table_counts(
            source_connection,
            set(source_models) | (source_tables & ALLOWED_UNMAPPED_TABLES),
        )
        report = {
            "source": str(source_connection.settings_dict["NAME"]),
            "target_engine": target_connection.vendor,
            "source_integrity": source_integrity["integrity"],
            "source_sha256": self._sha256(source_connection.settings_dict["NAME"]),
            "source_tables": len(source_tables),
            "model_tables": len(source_models),
            "total_model_rows": sum(item["rows"] for item in source_models.values()),
            "table_rows": source_counts,
            "migration_state": "identical",
            "target_business_tables_empty": True,
            "mode": "apply" if apply else "dry-run",
        }
        if not apply:
            self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))
            self.stdout.write(
                self.style.WARNING(
                    "DRY-RUN: дані не переносилися. Для імпорту потрібен окремий --apply."
                )
            )
            return

        fixture_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", suffix=".json", delete=False
            ) as fixture:
                fixture_path = Path(fixture.name)
            call_command(
                "dumpdata",
                database=source_alias,
                output=str(fixture_path),
                format="json",
                natural_foreign=True,
                natural_primary=True,
                use_base_manager=True,
                exclude=["contenttypes", "auth.permission", "sessions"],
                verbosity=0,
            )
            with transaction.atomic(using="default"):
                call_command(
                    "loaddata",
                    str(fixture_path),
                    database="default",
                    verbosity=0,
                )
                with target_connection.cursor() as cursor:
                    cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
                target_connection.check_constraints()
                self._reset_sequences(target_connection)
                imported = model_table_inventory("default")
                mismatches = {
                    table: {
                        "source": source_models[table]["rows"],
                        "target": imported.get(table, {}).get("rows"),
                    }
                    for table in source_models
                    if source_models[table]["rows"] != imported.get(table, {}).get("rows")
                }
                if mismatches:
                    raise CommandError(
                        "Звірка кількості рядків не пройшла; транзакцію буде скасовано: "
                        + json.dumps(mismatches, ensure_ascii=False)
                    )
                target_connection.check_constraints()
        except Exception:
            raise
        finally:
            if fixture_path:
                fixture_path.unlink(missing_ok=True)

        report["mode"] = "applied"
        report["verified_model_rows"] = report["total_model_rows"]
        self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))
        self.stdout.write(
            self.style.SUCCESS(
                "Імпорт і перевірка кількості рядків завершені. SQLite snapshot не змінювався."
            )
        )

    @staticmethod
    def _sha256(path):
        import hashlib

        digest = hashlib.sha256()
        with Path(path).open("rb") as source_file:
            for chunk in iter(lambda: source_file.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _reset_sequences(connection):
        from django.core.management.color import no_style

        models = [
            model
            for model in apps.get_models(include_auto_created=True)
            if model._meta.managed and not model._meta.proxy
        ]
        statements = connection.ops.sequence_reset_sql(no_style(), models)
        if statements:
            with connection.cursor() as cursor:
                for statement in statements:
                    cursor.execute(statement)
