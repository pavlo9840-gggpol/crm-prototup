from pathlib import Path
from unittest import TestCase

from core.database_config import (
    DatabaseConfigurationError,
    database_config_from_env,
    effective_workstation_limit,
)


ROOT = Path(__file__).resolve().parent.parent


class DatabaseConfigurationTests(TestCase):
    def test_existing_installations_keep_sqlite_by_default(self):
        config = database_config_from_env("/srv/kramo-data", {})
        self.assertEqual(config["ENGINE"], "django.db.backends.sqlite3")
        self.assertEqual(config["NAME"], Path("/srv/kramo-data") / "db.sqlite3")
        self.assertEqual(config["OPTIONS"]["timeout"], 20)

    def test_postgresql_requires_all_connection_credentials(self):
        with self.assertRaisesRegex(DatabaseConfigurationError, "KRAMO_DB_PASSWORD"):
            database_config_from_env("/srv/kramo-data", {
                "KRAMO_DB_ENGINE": "postgresql",
                "KRAMO_DB_NAME": "kramo",
                "KRAMO_DB_USER": "kramo",
                "KRAMO_DB_HOST": "127.0.0.1",
            })

    def test_postgresql_configuration_is_shared_server_ready(self):
        config = database_config_from_env("/srv/kramo-data", {
            "KRAMO_DB_ENGINE": "postgresql",
            "KRAMO_DB_NAME": "kramo",
            "KRAMO_DB_USER": "kramo_app",
            "KRAMO_DB_PASSWORD": "not-a-real-secret",
            "KRAMO_DB_HOST": "127.0.0.1",
            "KRAMO_DB_PORT": "5433",
            "KRAMO_DB_SSLMODE": "require",
        })
        self.assertEqual(config["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(config["PORT"], "5433")
        self.assertEqual(config["OPTIONS"], {"sslmode": "require"})
        self.assertTrue(config["CONN_HEALTH_CHECKS"])

    def test_remote_postgresql_requires_tls(self):
        base = {
            "KRAMO_DB_ENGINE": "postgresql",
            "KRAMO_DB_NAME": "kramo",
            "KRAMO_DB_USER": "kramo_app",
            "KRAMO_DB_PASSWORD": "secret",
            "KRAMO_DB_HOST": "db.internal",
        }
        with self.assertRaisesRegex(DatabaseConfigurationError, "SSL"):
            database_config_from_env("/tmp", base)
        secure = database_config_from_env("/tmp", {**base, "KRAMO_DB_SSLMODE": "verify-full"})
        self.assertEqual(secure["OPTIONS"], {"sslmode": "verify-full"})

    def test_postgresql_rejects_invalid_port_ssl_mode_and_connection_age(self):
        base = {
            "KRAMO_DB_ENGINE": "postgresql",
            "KRAMO_DB_NAME": "kramo",
            "KRAMO_DB_USER": "kramo_app",
            "KRAMO_DB_PASSWORD": "secret",
            "KRAMO_DB_HOST": "127.0.0.1",
        }
        with self.assertRaisesRegex(DatabaseConfigurationError, "KRAMO_DB_PORT"):
            database_config_from_env("/tmp", {**base, "KRAMO_DB_PORT": "70000"})
        with self.assertRaisesRegex(DatabaseConfigurationError, "KRAMO_DB_SSLMODE"):
            database_config_from_env("/tmp", {**base, "KRAMO_DB_SSLMODE": "unsafe"})
        with self.assertRaisesRegex(DatabaseConfigurationError, "KRAMO_DB_CONN_MAX_AGE"):
            database_config_from_env("/tmp", {**base, "KRAMO_DB_CONN_MAX_AGE": "99999"})

    def test_unknown_database_engine_fails_closed(self):
        with self.assertRaisesRegex(DatabaseConfigurationError, "KRAMO_DB_ENGINE"):
            database_config_from_env("/tmp", {"KRAMO_DB_ENGINE": "mysql"})

    def test_windows_service_receives_protected_database_settings(self):
        service = (ROOT / "deploy/windows/service.xml").read_text(encoding="utf-8")
        installer = (ROOT / "deploy/windows/install.ps1").read_text(encoding="utf-8")
        for name in (
            "KRAMO_DB_ENGINE", "KRAMO_DB_NAME", "KRAMO_DB_USER",
            "KRAMO_DB_PASSWORD", "KRAMO_DB_HOST", "KRAMO_DB_PORT",
            "KRAMO_DB_SSLMODE", "KRAMO_DB_CONN_MAX_AGE",
        ):
            self.assertIn(f'name="{name}"', service)
            self.assertIn(f"'__{name}__'", installer)
        self.assertIn("ConvertTo-KramoXmlAttribute", installer)
        self.assertIn("Invoke-KramoIcacls 'protect environment file and grant SYSTEM/Administrators'", installer)
        self.assertIn("/inheritance:r", installer)
        self.assertIn("manage.py serve --host=127.0.0.1", service)
        self.assertNotIn("0.0.0.0", service)

    def test_sqlite_never_admits_more_than_one_workstation(self):
        self.assertEqual(effective_workstation_limit(10, "sqlite"), 1)
        self.assertEqual(effective_workstation_limit(3, "sqlite"), 1)

    def test_postgresql_respects_the_signed_workstation_limit(self):
        self.assertEqual(effective_workstation_limit(3, "postgresql"), 3)
        self.assertEqual(effective_workstation_limit(10, "postgresql"), 10)

    def test_invalid_workstation_limits_are_rejected(self):
        for value in (0, -1, "invalid", None):
            with self.subTest(value=value):
                with self.assertRaises(DatabaseConfigurationError):
                    effective_workstation_limit(value, "postgresql")

    def test_workstation_limit_page_explains_sqlite_single_pc_limit(self):
        template = (ROOT / "core/templates/core/license_workstation_limit.html").read_text(encoding="utf-8")
        self.assertIn("SQLite", template)
        self.assertIn("PostgreSQL", template)
        self.assertIn("{{ licensed_workstations }}", template)
