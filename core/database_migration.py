"""Safe, non-destructive SQLite snapshot preparation before PostgreSQL migration.

This module deliberately does not migrate or modify the live database. It creates
an online SQLite backup, verifies integrity/foreign keys, and inventories rows.
"""
import hashlib
from contextlib import closing
import os
import sqlite3
from pathlib import Path


class DatabaseMigrationError(RuntimeError):
    """Raised when a source database cannot be safely snapshotted."""


def inspect_sqlite_database(database_path):
    path = Path(database_path)
    if not path.is_file():
        raise DatabaseMigrationError(f"SQLite database does not exist: {path}")

    uri = path.resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=30)) as connection:
            connection.execute("PRAGMA query_only = ON")
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise DatabaseMigrationError(f"SQLite integrity_check failed: {integrity}")
            violations = connection.execute("PRAGMA foreign_key_check").fetchmany(20)
            if violations:
                raise DatabaseMigrationError(
                    f"SQLite foreign_key_check found violations (first rows): {violations!r}"
                )
            tables = [
                row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
                )
            ]
            counts = {}
            for table in tables:
                quoted = '"' + table.replace('"', '""') + '"'
                counts[table] = connection.execute(
                    f"SELECT COUNT(*) FROM {quoted}"
                ).fetchone()[0]
    except sqlite3.Error as exc:
        raise DatabaseMigrationError(f"Cannot inspect SQLite database: {exc}") from exc

    return {"integrity": integrity, "tables": counts, "total_rows": sum(counts.values())}


def create_sqlite_snapshot(source_path, destination_path):
    """Create a consistent backup without changing source; refuse to overwrite."""
    source = Path(source_path).resolve()
    destination = Path(destination_path).resolve()
    if source == destination:
        raise DatabaseMigrationError("Snapshot destination must differ from source.")
    if not source.is_file():
        raise DatabaseMigrationError(f"SQLite source does not exist: {source}")
    if destination.exists():
        raise DatabaseMigrationError(f"Snapshot already exists; refusing to overwrite: {destination}")

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".partial")
    if temporary.exists():
        raise DatabaseMigrationError(
            f"Temporary snapshot already exists; inspect it before retrying: {temporary}"
        )

    try:
        source_uri = source.as_uri() + "?mode=ro"
        with closing(sqlite3.connect(source_uri, uri=True, timeout=30)) as source_db:
            with closing(sqlite3.connect(str(temporary), timeout=30)) as backup_db:
                source_db.backup(backup_db, pages=256, sleep=0.1)
        inventory = inspect_sqlite_database(temporary)
        digest = hashlib.sha256()
        with temporary.open("rb") as snapshot_file:
            for chunk in iter(lambda: snapshot_file.read(1024 * 1024), b""):
                digest.update(chunk)
        os.replace(temporary, destination)
    except Exception:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    return {
        "source": str(source),
        "snapshot": str(destination),
        "sha256": digest.hexdigest(),
        **inventory,
    }
