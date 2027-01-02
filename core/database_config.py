"""Database configuration for single-PC and shared LAN installations.

SQLite remains the default for existing single-computer customers. A shared
multi-workstation installation must use PostgreSQL on the central server.
"""
import ipaddress
import os
from pathlib import Path


class DatabaseConfigurationError(ValueError):
    pass


def database_config_from_env(data_dir, environ=None):
    env = environ if environ is not None else os.environ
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

    host = env["KRAMO_DB_HOST"].strip()
    try:
        port = int(env.get("KRAMO_DB_PORT", "5432"))
    except ValueError as exc:
        raise DatabaseConfigurationError("KRAMO_DB_PORT має бути числом.") from exc
    if not 1 <= port <= 65535:
        raise DatabaseConfigurationError("KRAMO_DB_PORT має бути в діапазоні 1–65535.")

    sslmode = env.get("KRAMO_DB_SSLMODE", "").strip()
    if sslmode and sslmode not in {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}:
        raise DatabaseConfigurationError("Некоректне значення KRAMO_DB_SSLMODE.")

    local_host = host.lower() in {"localhost", "localhost.localdomain"}
    if not local_host:
        try:
            local_host = ipaddress.ip_address(host).is_loopback
        except ValueError:
            local_host = False
    if not local_host and sslmode not in {"require", "verify-ca", "verify-full"}:
        raise DatabaseConfigurationError(
            "Для PostgreSQL на іншому сервері KRAMO_DB_SSLMODE має бути require, verify-ca або verify-full."
        )

    try:
        conn_max_age = int(env.get("KRAMO_DB_CONN_MAX_AGE", "60"))
    except ValueError as exc:
        raise DatabaseConfigurationError("KRAMO_DB_CONN_MAX_AGE має бути числом.") from exc
    if not 0 <= conn_max_age <= 3600:
        raise DatabaseConfigurationError("KRAMO_DB_CONN_MAX_AGE має бути в діапазоні 0–3600.")

    options = {"sslmode": sslmode} if sslmode else {}
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env["KRAMO_DB_NAME"].strip(),
        "USER": env["KRAMO_DB_USER"].strip(),
        "PASSWORD": env["KRAMO_DB_PASSWORD"],
        "HOST": host,
        "PORT": str(port),
        "CONN_MAX_AGE": conn_max_age,
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": options,
    }


def effective_workstation_limit(licensed_limit, database_vendor):
    """SQLite is deliberately capped at one concurrent workstation.

    SQLite's select_for_update is a no-op, so it cannot safely serialize
    simultaneous seat admissions across independent client PCs. PostgreSQL
    provides the row-level lock used by WorkstationLimitMiddleware.
    """
    try:
        limit = int(licensed_limit)
    except (TypeError, ValueError) as exc:
        raise DatabaseConfigurationError("Ліміт робочих місць у ліцензії некоректний.") from exc
    if limit < 1:
        raise DatabaseConfigurationError("Ліміт робочих місць має бути не менше одного.")
    if database_vendor == "postgresql":
        return limit
    return 1
