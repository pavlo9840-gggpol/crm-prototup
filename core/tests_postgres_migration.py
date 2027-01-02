import tempfile
from pathlib import Path
from unittest import TestCase

from django.core.management import call_command
from django.core.management.base import CommandError

from core.management.commands.migrate_sqlite_to_postgres import (
    migration_state_difference,
)


class PostgreSQLImportPreflightTests(TestCase):
    def test_migration_state_difference_reports_both_directions(self):
        source = {("core", "0001_initial"), ("core", "0002_add_field")}
        target = {("core", "0001_initial"), ("auth", "0001_initial")}
        result = migration_state_difference(source, target)
        self.assertEqual(result["missing_on_target"], [("core", "0002_add_field")])
        self.assertEqual(result["extra_on_target"], [("auth", "0001_initial")])

    def test_identical_migration_states_have_no_differences(self):
        state = {("core", "0001_initial"), ("auth", "0001_initial")}
        self.assertEqual(
            migration_state_difference(state, state),
            {"missing_on_target": [], "extra_on_target": []},
        )

    def test_command_refuses_sqlite_as_import_target_before_any_write(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "snapshot.sqlite3"
            source.write_bytes(b"not inspected because target is SQLite")
            with self.assertRaisesRegex(CommandError, "має бути PostgreSQL"):
                call_command("migrate_sqlite_to_postgres", source=str(source))
            self.assertEqual(source.read_bytes(), b"not inspected because target is SQLite")
