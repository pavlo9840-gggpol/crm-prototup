"""Compare business aggregates between a SQLite snapshot and PostgreSQL.

Read-only by design: the command never imports, modifies, or switches databases.
"""
import json
from pathlib import Path

from django.conf import settings
from django.core.management import BaseCommand, CommandError
from django.db import connections
from django.db.migrations.recorder import MigrationRecorder
from django.db.utils import DatabaseError

from core.database_migration import DatabaseMigrationError, inspect_sqlite_database
from core.migration_reconciliation import (
    build_business_integrity_checks,
    build_reconciliation_snapshot,
    compare_reconciliation_snapshots,
)


class Command(BaseCommand):
    help = "Звірити кількість записів і точні Decimal-сумарні показники SQLite та PostgreSQL."

    def add_arguments(self, parser):
        parser.add_argument("--source", required=True, help="Шлях до перевіреного SQLite snapshot.")
        parser.add_argument(
            "--report",
            default="",
            help="Необов'язковий шлях для JSON-звіту (не перезаписує існуючий файл).",
        )

    def handle(self, *args, **options):
        if connections["default"].vendor != "postgresql":
            raise CommandError("Цільова БД має бути PostgreSQL. Жодних змін не виконано.")
        source_path = Path(options["source"]).expanduser().resolve()
        if not source_path.is_file():
            raise CommandError(f"SQLite snapshot не знайдено: {source_path}")

        alias = "kramo_reconciliation_source"
        if alias in settings.DATABASES:
            raise CommandError(f"Alias {alias} вже використовується.")
        settings.DATABASES[alias] = {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": source_path.as_uri() + "?mode=ro",
            "OPTIONS": {"timeout": 30, "uri": True},
        }
        source_connection = connections[alias]
        try:
            source_connection.ensure_connection()
            integrity = inspect_sqlite_database(source_path)
            source_migrations = MigrationRecorder(source_connection).applied_migrations()
            target_migrations = MigrationRecorder(connections["default"]).applied_migrations()
            if source_migrations != target_migrations:
                missing = sorted(source_migrations - target_migrations)
                extra = sorted(target_migrations - source_migrations)
                raise CommandError(
                    "Стан міграцій SQLite та PostgreSQL відрізняється; "
                    "бізнес-звірку зупинено. "
                    + json.dumps(
                        {"missing_on_target": missing, "extra_on_target": extra},
                        ensure_ascii=False,
                    )
                )
            source = build_reconciliation_snapshot(alias)
            target = build_reconciliation_snapshot("default")
            differences = compare_reconciliation_snapshots(source, target)
            source_integrity_checks = build_business_integrity_checks(alias)
            target_integrity_checks = build_business_integrity_checks("default")
            integrity_differences = {
                name: {
                    "source": source_integrity_checks[name],
                    "target": target_integrity_checks[name],
                }
                for name in sorted(set(source_integrity_checks) | set(target_integrity_checks))
                if source_integrity_checks.get(name) != target_integrity_checks.get(name)
            }
            source_has_integrity_issues = any(
                item["count"] for item in source_integrity_checks.values()
            )
            target_has_integrity_issues = any(
                item["count"] for item in target_integrity_checks.values()
            )
            report = {
                "source": str(source_path),
                "source_integrity": integrity["integrity"],
                "source_sha256": self._sha256(source_path),
                "source_model_count": len(source),
                "target_model_count": len(target),
                "source_rows": sum(item["row_count"] for item in source.values()),
                "target_rows": sum(item["row_count"] for item in target.values()),
                "matched": not differences and not source_has_integrity_issues and not target_has_integrity_issues,
                "differences": differences,
                "integrity_checks": {
                    "source": source_integrity_checks,
                    "target": target_integrity_checks,
                    "differences": integrity_differences,
                },
                "models": {
                    label: {
                        "source_rows": source.get(label, {}).get("row_count"),
                        "target_rows": target.get(label, {}).get("row_count"),
                    }
                    for label in sorted(set(source) | set(target))
                },
            }
            rendered = json.dumps(report, ensure_ascii=False, indent=2)
            report_path = options["report"]
            if report_path:
                destination = Path(report_path).expanduser().resolve()
                if destination.exists():
                    raise CommandError(
                        f"Файл звіту вже існує; відмовляюся перезаписувати: {destination}"
                    )
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_text(rendered + "\\n", encoding="utf-8")
            self.stdout.write(rendered)
            if differences or source_has_integrity_issues or target_has_integrity_issues:
                raise CommandError(
                    "Бізнес-звірка виявила розбіжності або порушення зв'язків між документами. "
                    "Не перемикайте Kramo на PostgreSQL; перевірте JSON-блоки differences "
                    "та integrity_checks."
                )
            self.stdout.write(
                self.style.SUCCESS(
                    "Бізнес-звірка пройдена: кількість записів і Decimal-агрегати збігаються. "
                    "Це не замінює перевірку документів та тест продажу/повернення."
                )
            )
        except DatabaseMigrationError as exc:
            raise CommandError(str(exc)) from exc
        except DatabaseError as exc:
            raise CommandError(
                f"Помилка читання під час бізнес-звірки; жодних змін не виконано: {exc}"
            ) from exc
        finally:
            source_connection.close()
            connections.databases.pop(alias, None)
            try:
                delattr(connections._connections, alias)
            except AttributeError:
                pass

    @staticmethod
    def _sha256(path):
        import hashlib

        digest = hashlib.sha256()
        with Path(path).open("rb") as source_file:
            for chunk in iter(lambda: source_file.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
