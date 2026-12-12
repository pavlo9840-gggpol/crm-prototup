import sqlite3
import tempfile
from pathlib import Path
from unittest import TestCase

from core.database_migration import (
    DatabaseMigrationError,
    create_sqlite_snapshot,
    inspect_sqlite_database,
)


class SQLiteMigrationSnapshotTests(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "live.sqlite3"
        with sqlite3.connect(self.source) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute(
                "CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL)"
            )
            connection.execute(
                "CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER "
                "NOT NULL REFERENCES customers(id))"
            )
            connection.execute("INSERT INTO customers VALUES (1, 'Test customer')")
            connection.execute("INSERT INTO orders VALUES (1, 1)")

    def test_snapshot_preserves_data_and_reports_hash_and_inventory(self):
        destination = self.root / "backups" / "pre-migration.sqlite3"
        result = create_sqlite_snapshot(self.source, destination)
        self.assertTrue(destination.is_file())
        self.assertEqual(result["integrity"], "ok")
        self.assertEqual(result["tables"]["customers"], 1)
        self.assertEqual(result["tables"]["orders"], 1)
        self.assertEqual(result["total_rows"], 2)
        self.assertEqual(len(result["sha256"]), 64)
        self.assertEqual(
            inspect_sqlite_database(destination)["tables"],
            inspect_sqlite_database(self.source)["tables"],
        )

    def test_live_source_is_not_modified(self):
        before = self.source.read_bytes()
        create_sqlite_snapshot(self.source, self.root / "snapshot.sqlite3")
        self.assertEqual(self.source.read_bytes(), before)

    def test_existing_snapshot_is_never_overwritten(self):
        destination = self.root / "existing.sqlite3"
        destination.write_bytes(b"keep-this-file")
        with self.assertRaisesRegex(DatabaseMigrationError, "refusing to overwrite"):
            create_sqlite_snapshot(self.source, destination)
        self.assertEqual(destination.read_bytes(), b"keep-this-file")

    def test_source_must_exist(self):
        with self.assertRaises(DatabaseMigrationError):
            create_sqlite_snapshot(self.root / "missing.sqlite3", self.root / "out.sqlite3")

    def test_snapshot_destination_must_differ_from_source(self):
        with self.assertRaisesRegex(DatabaseMigrationError, "differ from source"):
            create_sqlite_snapshot(self.source, self.source)

    def test_foreign_key_violations_block_snapshot(self):
        with sqlite3.connect(self.source) as connection:
            connection.execute("PRAGMA foreign_keys = OFF")
            connection.execute("INSERT INTO orders VALUES (2, 999)")
        with self.assertRaisesRegex(DatabaseMigrationError, "foreign_key_check"):
            create_sqlite_snapshot(self.source, self.root / "unsafe.sqlite3")
        self.assertFalse((self.root / "unsafe.sqlite3").exists())

    def test_partial_snapshot_is_not_silently_overwritten(self):
        partial = self.root / "snapshot.sqlite3.partial"
        partial.write_bytes(b"unknown previous attempt")
        with self.assertRaisesRegex(DatabaseMigrationError, "Temporary snapshot already exists"):
            create_sqlite_snapshot(self.source, self.root / "snapshot.sqlite3")
        self.assertEqual(partial.read_bytes(), b"unknown previous attempt")
