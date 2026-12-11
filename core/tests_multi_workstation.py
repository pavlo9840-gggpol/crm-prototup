from pathlib import Path
from unittest import TestCase

from core.database_config import DatabaseConfigurationError, database_config_from_env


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

    def test_postgresql_rejects_invalid_port_and_ssl_mode(self):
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

    def test_unknown_database_engine_fails_closed(self):
        with self.assertRaisesRegex(DatabaseConfigurationError, "KRAMO_DB_ENGINE"):
            database_config_from_env("/tmp", {"KRAMO_DB_ENGINE": "mysql"})
