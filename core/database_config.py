"""Database configuration for single-PC and shared LAN installations.

SQLite remains the default for existing single-computer customers. A shared
multi-workstation installation must use PostgreSQL on the central server.
"""
from pathlib import Path


class DatabaseConfigurationError(ValueError):
    pass


def database_config_from_env(data_dir, environ=None):
    env = environ if environ is not None else __import__("os").environ
    engine = env.get("KRAMO_DB_ENGINE", "sqlite").strip().lower()

    if engine == "sqlite":
        return {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": Path(data_dir) / "db.sqlite3",
            "OPTIONS": {"timeout": 20},
        }

    if engine not in {"postgres", "postgresql"}:
        raise DatabaseConfigurationError(
            "KRAMO_DB_ENGINE має бути sqlite або postgresql."
        )

    required = ("KRAMO_DB_NAME", "KRAMO_DB_USER", "KRAMO_DB_PASSWORD", "KRAMO_DB_HOST")
    missing = [name for name in required if not env.get(name, "").strip()]
    if missing:
        raise DatabaseConfigurationError(
            "Для PostgreSQL не задано обов'язкові параметри: " + ", ".join(missing)
        )

    try:
        port = int(env.get("KRAMO_DB_PORT", "5432"))
    except ValueError as exc:
        raise DatabaseConfigurationError("KRAMO_DB_PORT має бути числом.") from exc
    if not 1 <= port <= 65535:
        raise DatabaseConfigurationError("KRAMO_DB_PORT має бути в діапазоні 1–65535.")

    options = {}
    sslmode = env.get("KRAMO_DB_SSLMODE", "").strip()
    if sslmode:
        if sslmode not in {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}:
            raise DatabaseConfigurationError("Некоректне значення KRAMO_DB_SSLMODE.")
        options["sslmode"] = sslmode

    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env["KRAMO_DB_NAME"].strip(),
        "USER": env["KRAMO_DB_USER"].strip(),
        "PASSWORD": env["KRAMO_DB_PASSWORD"],
        "HOST": env["KRAMO_DB_HOST"].strip(),
        "PORT": str(port),
        "CONN_MAX_AGE": int(env.get("KRAMO_DB_CONN_MAX_AGE", "60")),
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": options,
    }
