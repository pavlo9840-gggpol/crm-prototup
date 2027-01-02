import json
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.management import BaseCommand, CommandError
from django.db import connections
from django.db.models import FileField

from core.media_migration import MediaMigrationError, build_media_manifest, copy_media_manifest


class Command(BaseCommand):
    help = (
        "Перевірити або скопіювати локальні MEDIA-файли для SQLite → PostgreSQL. "
        "За замовчуванням лише dry-run."
    )

    def add_arguments(self, parser):
        parser.add_argument("--source-db", required=True, help="Шлях до перевіреного SQLite snapshot.")
        parser.add_argument("--source-media", required=True, help="Старий локальний MEDIA_ROOT.")
        parser.add_argument(
            "--target-media",
            default=str(settings.MEDIA_ROOT),
            help="Новий MEDIA_ROOT (за замовчуванням поточний Kramo MEDIA_ROOT).",
        )
        parser.add_argument("--apply", action="store_true", help="Скопіювати файли після preflight.")

    def handle(self, *args, **options):
        source_alias = "kramo_media_source"
        source_db = Path(options["source_db"]).expanduser().resolve()
        if not source_db.is_file():
            raise CommandError(f"SQLite snapshot не знайдено: {source_db}")
        if source_alias in settings.DATABASES:
            raise CommandError(f"Alias {source_alias} вже використовується.")
        settings.DATABASES[source_alias] = {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": str(source_db),
            "OPTIONS": {"timeout": 30},
        }
        try:
            references = set()
            for model in apps.get_models(include_auto_created=False):
                if not model._meta.managed or model._meta.proxy:
                    continue
                file_fields = [
                    field for field in model._meta.get_fields()
                    if isinstance(field, FileField) and not field.many_to_many and not field.one_to_many
                ]
                if not file_fields:
                    continue
                queryset = model._base_manager.using(source_alias)
                for field in file_fields:
                    references.update(
                        value for value in queryset.values_list(field.attname, flat=True).iterator()
                        if value
                    )
            manifest = build_media_manifest(references, options["source_media"])
            report = copy_media_manifest(
                options["source_media"],
                options["target_media"],
                manifest,
                apply=options["apply"],
            )
        except MediaMigrationError as exc:
            raise CommandError(str(exc)) from exc
        finally:
            if source_alias in settings.DATABASES:
                connections[source_alias].close()
                settings.DATABASES.pop(source_alias, None)
                try:
                    delattr(connections._connections, source_alias)
                except AttributeError:
                    pass
        self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))
        if not options["apply"]:
            self.stdout.write(
                self.style.WARNING("DRY-RUN: файли не копіювалися. Для копіювання потрібен --apply.")
            )
        else:
            self.stdout.write(self.style.SUCCESS("Копіювання media завершено з перевіркою SHA-256."))
