import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from platformdirs import user_data_path

from core.database_config import DatabaseConfigurationError, database_config_from_env

BASE_DIR = Path(__file__).resolve().parent.parent
AUTOZAPAZ_DATA_DIR = Path(
    os.environ.get(
        "AUTOZAPAZ_DATA_DIR",
        user_data_path("AutoZapaz", appauthor=False),
    )
).expanduser().resolve()
AUTOZAPAZ_DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
if os.name != "nt":
    try:
        AUTOZAPAZ_DATA_DIR.chmod(0o700)
    except OSError as exc:
        raise ImproperlyConfigured(
            f"Cannot secure the AutoZapaz data directory permissions: {AUTOZAPAZ_DATA_DIR}"
        ) from exc
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY must be set when DEBUG=0.")
    SECRET_KEY = "dev-only-insecure-key-do-not-use-in-production"

_allowed_hosts = os.environ.get("DJANGO_ALLOWED_HOSTS", "")
if DEBUG:
    ALLOWED_HOSTS = [host.strip() for host in _allowed_hosts.split(",") if host.strip()] or ["localhost", "127.0.0.1", "[::1]"]
else:
    ALLOWED_HOSTS = [host.strip() for host in _allowed_hosts.split(",") if host.strip()]
    if not ALLOWED_HOSTS:
        raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS must contain the production hostnames.")
INSTALLED_APPS = [
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles",
    "django_otp",
    "django_otp.plugins.otp_totp",
    "core",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "core.tenant_context.InstallationSetupMiddleware",
    "core.tenant_context.CompanyContextMiddleware",
    "core.tenant_context.BusinessProfileMiddleware",
    "core.tenant_context.LicenseRequiredMiddleware",
    "core.tenant_context.LicenseFeatureMiddleware",
    "core.tenant_context.WorkstationLimitMiddleware",
]
ROOT_URLCONF = "config.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [], "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "core.context.layout",
    ]},
}]
WSGI_APPLICATION = "config.wsgi.application"
try:
    DATABASES = {"default": database_config_from_env(AUTOZAPAZ_DATA_DIR, os.environ)}
except DatabaseConfigurationError as exc:
    raise ImproperlyConfigured(str(exc)) from exc
LANGUAGE_CODE = "uk"
TIME_ZONE = "Europe/Kyiv"
USE_I18N = True
USE_TZ = True
DATE_FORMAT = "d.m.Y"
DATETIME_FORMAT = "d.m.Y H:i"
SHORT_DATE_FORMAT = "d.m.Y"
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}
MEDIA_URL = "/media/"
MEDIA_ROOT = AUTOZAPAZ_DATA_DIR / "media"
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"

# First-run setup and all subsequent password changes must enforce Django's
# standard password-strength checks; calling validate_password() without this
# setting silently accepts weak passwords.
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Windows packages keep the publisher configuration beside the app folder
# so install.ps1 can validate it before registering the service. Development
# deployments may also place it directly inside BASE_DIR.
_license_config_path = BASE_DIR / "license-config.json"
if not _license_config_path.is_file():
    _license_config_path = BASE_DIR.parent / "license-config.json"
try:
    import json as _json
    _license_config = _json.loads(_license_config_path.read_text(encoding="utf-8")) if _license_config_path.is_file() else {}
except (OSError, ValueError):
    _license_config = {}
AUTOZAPAZ_LICENSE_PUBLIC_KEY = os.environ.get(
    "AUTOZAPAZ_LICENSE_PUBLIC_KEY", _license_config.get("public_key", "")
)
KRAMO_BETA_LICENSE_TOKEN = _license_config.get("beta_token", "")
LICENSE_ENFORCEMENT_ENABLED = os.environ.get(
    "AUTOZAPAZ_REQUIRE_LICENSE", "0" if DEBUG else "1"
) == "1"
KRAMO_LICENSE_PUBLISHER_ENABLED = os.environ.get("KRAMO_LICENSE_PUBLISHER_ENABLED", "0") == "1"
KRAMO_LICENSE_PRIVATE_KEY_FILE = os.environ.get("KRAMO_LICENSE_PRIVATE_KEY_FILE", "")
KRAMO_PAYMENT_WEBHOOK_SECRET = os.environ.get("KRAMO_PAYMENT_WEBHOOK_SECRET", "")

CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]
if not DEBUG:
    SECURE_CONTENT_TYPE_NOSNIFF = True

# Waitress remains bound to loopback; LAN clients must enter through a local
# HTTPS reverse proxy rather than exposing plain HTTP or PostgreSQL.
SECURE_LOCAL_COOKIES = os.environ.get("AUTOZAPAZ_SECURE_COOKIES", "0") == "1"
SESSION_COOKIE_SECURE = SECURE_LOCAL_COOKIES
CSRF_COOKIE_SECURE = SECURE_LOCAL_COOKIES

# LAN deployments terminate TLS at a local reverse proxy (Caddy). Trust proxy
# headers only when the operator explicitly enables this setting; Waitress
# itself remains loopback-only and must never be exposed directly.
KRAMO_TRUST_PROXY_HEADERS = os.environ.get("KRAMO_TRUST_PROXY_HEADERS", "0") == "1"
if KRAMO_TRUST_PROXY_HEADERS:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    USE_X_FORWARDED_HOST = False
    SECURE_SSL_REDIRECT = True
    if not SECURE_LOCAL_COOKIES:
        raise ImproperlyConfigured(
            "AUTOZAPAZ_SECURE_COOKIES=1 is required when KRAMO_TRUST_PROXY_HEADERS=1."
        )
else:
    SECURE_SSL_REDIRECT = False

try:
    SECURE_HSTS_SECONDS = int(os.environ.get("KRAMO_HSTS_SECONDS", "0"))
except ValueError as exc:
    raise ImproperlyConfigured("KRAMO_HSTS_SECONDS must be an integer.") from exc
if SECURE_HSTS_SECONDS < 0:
    raise ImproperlyConfigured("KRAMO_HSTS_SECONDS cannot be negative.")
if SECURE_HSTS_SECONDS and not KRAMO_TRUST_PROXY_HEADERS:
    raise ImproperlyConfigured("HSTS requires KRAMO_TRUST_PROXY_HEADERS=1.")
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False
SECURE_REFERRER_POLICY = "same-origin"
