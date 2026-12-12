#!/usr/bin/env python
"""Prepare a verified, non-destructive SQLite snapshot for a later migration.

Run from the Kramo project directory:
  python scripts/prepare_sqlite_migration.py --output C:\\KramoBackups\\pre-migration.sqlite3

This does not connect to or modify PostgreSQL and does not change the live DB.
"""
import argparse
import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, help="New snapshot path; existing files are never overwritten.")
    args = parser.parse_args()

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    django.setup()

    from django.conf import settings
    from core.database_migration import DatabaseMigrationError, create_sqlite_snapshot

    database = settings.DATABASES["default"]
    if not database["ENGINE"].endswith("sqlite3"):
        parser.error("The active Kramo database is not SQLite; refusing to snapshot an unexpected source.")
    source = Path(database["NAME"])
    try:
        result = create_sqlite_snapshot(source, args.output)
    except (DatabaseMigrationError, OSError) as exc:
        parser.exit(2, f"ERROR: {exc}\n")

    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("\nSnapshot verified. The live SQLite database was not changed.")
    print("Do not switch Kramo to PostgreSQL until a separate import and reconciliation step succeeds.")


if __name__ == "__main__":
    main()
