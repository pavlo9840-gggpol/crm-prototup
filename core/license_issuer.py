"""Publisher-only Ed25519 signing for time-limited Kramo customer licenses.

The private key is read only from a protected file outside the application tree.
Customer installations receive only the matching public key.
"""
import base64
import json
import os
import stat
from datetime import timedelta
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.conf import settings

from .license_entitlements import FEATURE_LABELS, PLAN_LIMITS, TEMPORARILY_DISABLED_FEATURES


class LicenseIssuanceError(ValueError):
    pass


def _b64(data):
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _decode_public_key(value):
    if not isinstance(value, str) or not value:
        raise LicenseIssuanceError("Відкритий ключ видавця не налаштований.")
    try:
        raw = value.encode("ascii")
        return base64.urlsafe_b64decode(raw + b"=" * (-len(raw) % 4))
    except Exception as exc:
        raise LicenseIssuanceError("Некоректний формат відкритого ключа видавця.") from exc


def signing_configuration_ready():
    try:
        _load_signing_key()
    except (LicenseIssuanceError, OSError, ValueError):
        return False
    return True


def _load_signing_key():
    if not getattr(settings, "KRAMO_LICENSE_PUBLISHER_ENABLED", False):
        raise LicenseIssuanceError("Видачу ліцензій вимкнено в конфігурації цього сервера.")
    private_path = getattr(settings, "KRAMO_LICENSE_PRIVATE_KEY_FILE", "")
    if not private_path:
        raise LicenseIssuanceError("Не задано KRAMO_LICENSE_PRIVATE_KEY_FILE.")
    supplied_path = Path(private_path).expanduser()
    if supplied_path.is_symlink():
        raise LicenseIssuanceError("Файл закритого ключа не може бути символічним посиланням.")
    path = supplied_path.resolve()
    try:
        path.relative_to(Path(settings.BASE_DIR).resolve())
    except ValueError:
        pass
    else:
        raise LicenseIssuanceError("Закритий ключ має зберігатися поза каталогом програми.")
    if not path.is_file() or path.is_symlink():
        raise LicenseIssuanceError("Файл закритого ключа видавця відсутній або небезпечний.")
    if os.name != "nt" and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise LicenseIssuanceError("Права файлу закритого ключа мають бути 0600.")
    password = os.environ.get("KRAMO_LICENSE_KEY_PASSWORD", "")
    if not password:
        raise LicenseIssuanceError("Не задано пароль KRAMO_LICENSE_KEY_PASSWORD для закритого ключа.")
    try:
        key = serialization.load_pem_private_key(path.read_bytes(), password=password.encode("utf-8"))
    except Exception as exc:
        raise LicenseIssuanceError("Не вдалося відкрити зашифрований закритий ключ видавця.") from exc
    if not isinstance(key, Ed25519PrivateKey):
        raise LicenseIssuanceError("Для ліцензій потрібен ключ Ed25519.")
    public_bytes = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    configured_public = _decode_public_key(getattr(settings, "AUTOZAPAZ_LICENSE_PUBLIC_KEY", ""))
    if public_bytes != configured_public:
        raise LicenseIssuanceError("Закритий і відкритий ключі видавця не відповідають один одному.")
    return key


def issue_license_token(record):
    """Sign one finite license record. No perpetual-license path exists."""
    from django.utils import timezone

    now = timezone.now()
    if not record.customer_name or not record.customer_name.strip():
        raise LicenseIssuanceError("Вкажіть назву клієнта.")
    if record.plan not in PLAN_LIMITS:
        raise LicenseIssuanceError("Невідомий тариф.")
    limits = PLAN_LIMITS[record.plan]
    if type(record.max_users) is not int or not 1 <= record.max_users <= limits["max_users"]:
        raise LicenseIssuanceError("Кількість користувачів перевищує ліміт тарифу.")
    if type(record.max_workstations) is not int or not 1 <= record.max_workstations <= limits["max_workstations"]:
        raise LicenseIssuanceError("Кількість робочих місць перевищує ліміт тарифу.")
    if not record.expires_at or record.expires_at <= now:
        raise LicenseIssuanceError("Дата завершення має бути в майбутньому.")
    if record.expires_at > now + timedelta(days=3650):
        raise LicenseIssuanceError("Строк ліцензії не може перевищувати 10 років.")
    features = record.features or []
    if not isinstance(features, list) or any(not isinstance(item, str) or item not in FEATURE_LABELS or item in TEMPORARILY_DISABLED_FEATURES for item in features):
        raise LicenseIssuanceError("Список додаткових модулів містить невідомі значення.")
    try:
        installation_id = str(record.installation_id)
    except (ValueError, TypeError, AttributeError) as exc:
        raise LicenseIssuanceError("Некоректний код інсталяції.") from exc
    if not record.license_id:
        raise LicenseIssuanceError("Не створено ID ліцензії.")

    claims = {
        "version": 1,
        "license_id": str(record.license_id),
        "installation_id": installation_id,
        "customer": record.customer_name.strip()[:200],
        "plan": record.plan,
        "issued_at": now.isoformat(),
        "max_users": record.max_users,
        "max_workstations": record.max_workstations,
        "features": sorted(set(features)),
    }
    license_type = getattr(record, "license_type", "standard")
    trial_days = getattr(record, "trial_days", None)
    if license_type == "beta_trial":
        if type(trial_days) is not int or trial_days != 20:
            raise LicenseIssuanceError("Бета-ліцензія Kramo повинна діяти рівно 20 днів.")
        claims["license_type"] = "beta_trial"
        claims["trial_days"] = 20
    else:
        claims["expires_at"] = record.expires_at.isoformat()
    payload = json.dumps(claims, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    signature = _load_signing_key().sign(payload)
    return "AZ1." + _b64(payload) + "." + _b64(signature)


def issue_beta_trial_token():
    """Create the shared, signed 20-day Kramo beta token for a test build."""
    from django.utils import timezone

    claims = {
        "version": 1,
        "license_id": "KRAMO-BETA-20D",
        "installation_id": "*",
        "customer": "Kramo beta testing",
        "plan": "start",
        "issued_at": timezone.now().isoformat(),
        "license_type": "beta_trial",
        "trial_days": 20,
        "max_users": 2,
        "max_workstations": 1,
        "features": [],
    }
    payload = json.dumps(claims, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    signature = _load_signing_key().sign(payload)
    return "AZ1." + _b64(payload) + "." + _b64(signature)
