import base64
import hashlib
import json
import os
import tempfile
import shlex
import subprocess
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.test import SimpleTestCase

from scripts.sign_release import publish_signed_files
from scripts.verify_release import read_release_sequence, verify_release


ROOT = Path(__file__).resolve().parent.parent


class LinuxDeploymentAssetsTests(SimpleTestCase):
    def test_systemd_service_uses_loopback_and_dedicated_account(self):
        unit = (ROOT / "deploy/linux/autozapaz.service").read_text(encoding="utf-8")
        self.assertIn("User=autozapaz", unit)
        self.assertIn("Group=autozapaz", unit)
        self.assertIn("waitress-serve", unit)
        self.assertIn("--listen=127.0.0.1:8000", unit)
        self.assertIn("--threads=8", unit)
        self.assertIn("config.wsgi:application", unit)
        self.assertNotIn("manage.py runserver", unit)
        self.assertIn("EnvironmentFile=/etc/autozapaz/autozapaz.env", unit)
        self.assertIn("ReadWritePaths=/var/lib/autozapaz", unit)
        self.assertIn("ProtectSystem=strict", unit)
        self.assertNotIn("--listen=0.0.0.0", unit)

    def test_installer_preserves_existing_environment_and_requires_public_key(self):
        script = (ROOT / "deploy/linux/install.sh").read_text(encoding="utf-8")
        self.assertIn('if [[ ! -f "$ENV_FILE" ]]', script)
        self.assertIn('AUTOZAPAZ_LICENSE_PUBLIC_KEY', script)
        self.assertIn('AUTOZAPAZ_RELEASE_PUBLIC_KEY', script)
        self.assertIn('TRUSTED_VERIFIER_DIR="/usr/local/lib/autozapaz"', script)
        self.assertIn('TRUSTED_VERIFIER="$TRUSTED_VERIFIER_DIR/verify_release.py"', script)
        self.assertIn('TRUSTED_VERIFIER_DIR', script)
        self.assertIn('Каталог bootstrap verifier має належати root', script)
        self.assertIn('Каталог початкового релізу має належати root', script)
        self.assertIn('Кореневий каталог інсталяції відсутній або є символічним посиланням', script)
        self.assertIn('Кореневий каталог інсталяції має належати root', script)
        self.assertIn('Кореневий каталог інсталяції доступний для запису групі/іншим', script)
        self.assertIn('Шлях $directory є символічним посиланням', script)
        self.assertLess(script.index('for directory in "$DATA_DIR" "$CONFIG_DIR" "$VENV_DIR"'), script.index('install -d -o root -g "$SERVICE_USER" -m 0750 "$INSTALL_ROOT"'))
        self.assertIn('Початковий реліз містить символічні посилання', script)
        self.assertIn('не бути доступними для запису групі/іншим', script)
        self.assertIn('validate_env_file', script)
        self.assertIn('python3 "$TRUSTED_VERIFIER" --release "$APP_DIR"', script)
        self.assertIn('chmod 0640 "$ENV_FILE"', script)
        self.assertIn('systemctl enable --now autozapaz.service', script)
        self.assertIn('migrate --noinput', script)
        self.assertIn('collectstatic --noinput', script)
        self.assertIn('health_check() {', script)
        self.assertIn('http://127.0.0.1:8000/login/', script)
        self.assertIn('if ! health_check; then', script)
        self.assertIn('journalctl -u autozapaz.service -n 100', script)
        self.assertNotIn("rm -rf", script)
        self.assertIn('command -v systemctl >/dev/null 2>&1 || fail', script)
        self.assertIn('command -v useradd >/dev/null 2>&1 || fail', script)
        self.assertIn('command -v install >/dev/null 2>&1 || fail', script)
        self.assertIn('command -v find >/dev/null 2>&1 || fail', script)
        self.assertIn('command -v stat >/dev/null 2>&1 || fail', script)
        self.assertLess(script.index('command -v systemctl'), script.index('info "Створення системного користувача та каталогів"'))
        self.assertLess(script.index('command -v useradd'), script.index('info "Створення системного користувача та каталогів"'))
        self.assertIn('Resolve and validate production settings before creating users, directories or a venv.', script)
        self.assertIn('DJANGO_SECRET_KEY="$(python3 -c', script)
        self.assertLess(script.index('[[ -n "${DJANGO_SECRET_KEY:-}" ]]'), script.index('info "Створення системного користувача та каталогів"'))
        self.assertLess(script.index('[[ "${DJANGO_DEBUG:-}" == "0" ]]'), script.index('info "Створення системного користувача та каталогів"'))
        self.assertLess(script.index('AUTOZAPAZ_DATA_DIR має бути'), script.index('info "Створення системного користувача та каталогів"'))
        self.assertLess(script.index('[[ "${DJANGO_DEBUG:-}" == "0" ]]'), script.index('python3 -m venv "$VENV_DIR"'))
        self.assertIn('UNIT_INSTALLED=0', script)
        self.assertIn('SERVICE_STARTED=0', script)
        self.assertIn('INSTALL_COMPLETE=0', script)
        self.assertIn('on_exit() {', script)
        self.assertIn('trap on_exit EXIT', script)
        self.assertIn('systemctl disable autozapaz.service', script)
        self.assertIn('rm -f -- "$SERVICE_FILE"', script)
        self.assertIn('Каталог програми, конфігурація та дані збережені', script)
        self.assertIn('INSTALL_COMPLETE=1', script)
        self.assertIn('DJANGO_CSRF_TRUSTED_ORIGINS="${DJANGO_CSRF_TRUSTED_ORIGINS:-}"', script)
        self.assertIn('AUTOZAPAZ_SECURE_COOKIES="${AUTOZAPAZ_SECURE_COOKIES:-0}"', script)
        self.assertIn('AUTOZAPAZ_SECURE_COOKIES" == "0" || "$AUTOZAPAZ_SECURE_COOKIES" == "1"', script)
        self.assertLess(
            script.index('AUTOZAPAZ_SECURE_COOKIES="${AUTOZAPAZ_SECURE_COOKIES:-0}"'),
            script.index('info "Створення системного користувача та каталогів"'),
        )


    def test_installer_failure_cleanup_preserves_customer_state_and_only_removes_installed_unit(self):
        script = (ROOT / "deploy/linux/install.sh").read_text(encoding="utf-8")
        start = script.index("on_exit() {")
        end = script.index("\ntrap on_exit EXIT", start)
        cleanup_function = script[start:end]

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            service_file = root / "autozapaz.service"
            env_file = root / "autozapaz.env"
            database = root / "db.sqlite3"
            app_marker = root / "app-marker"
            for path in (service_file, env_file, database, app_marker):
                path.write_text("preserve", encoding="utf-8")

            command = (
                cleanup_function
                + "\n systemctl() { return 0; }"
                + "\n false"
                + "\n on_exit"
            )
            environment = {
                **os.environ,
                "SERVICE_FILE": str(service_file),
                "SERVICE_STARTED": "0",
                "INSTALL_COMPLETE": "0",
                "UNIT_INSTALLED": "1",
            }
            completed = subprocess.run(
                ["/bin/bash", "-c", command],
                capture_output=True,
                text=True,
                check=False,
                env=environment,
            )
            self.assertEqual(completed.returncode, 1, completed.stderr)
            self.assertFalse(service_file.exists())
            for path in (env_file, database, app_marker):
                self.assertEqual(path.read_text(encoding="utf-8"), "preserve")

            service_file.write_text("preserve", encoding="utf-8")
            environment["UNIT_INSTALLED"] = "0"
            completed = subprocess.run(
                ["/bin/bash", "-c", command],
                capture_output=True,
                text=True,
                check=False,
                env=environment,
            )
            self.assertEqual(completed.returncode, 1, completed.stderr)
            self.assertEqual(service_file.read_text(encoding="utf-8"), "preserve")

    def test_installer_cleanup_preserves_unit_if_started_service_cannot_be_stopped(self):
        script = (ROOT / "deploy/linux/install.sh").read_text(encoding="utf-8")
        start = script.index("on_exit() {")
        end = script.index("\ntrap on_exit EXIT", start)
        cleanup_function = script[start:end]

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            service_file = root / "autozapaz.service"
            call_log = root / "calls.log"
            service_file.write_text("unit", encoding="utf-8")
            command = (
                cleanup_function
                + "\nsystemctl() { echo \"$*\" >> \"$CALL_LOG\"; [[ \"$1\" != stop || \"$STOP_FAIL\" != 1 ]]; }"
                + "\nfalse"
                + "\non_exit"
            )
            environment = {
                **os.environ,
                "SERVICE_FILE": str(service_file),
                "SERVICE_STARTED": "1",
                "INSTALL_COMPLETE": "0",
                "UNIT_INSTALLED": "1",
                "STOP_FAIL": "1",
                "CALL_LOG": str(call_log),
            }
            failed_stop = subprocess.run(
                ["/bin/bash", "-c", command],
                capture_output=True,
                text=True,
                check=False,
                env=environment,
            )
            self.assertEqual(failed_stop.returncode, 1, failed_stop.stderr)
            self.assertTrue(service_file.exists(), "unit must remain when service stop fails")
            self.assertIn("КРИТИЧНО", failed_stop.stderr)
            self.assertIn("stop autozapaz.service", call_log.read_text(encoding="utf-8"))

            service_file.write_text("unit", encoding="utf-8")
            call_log.write_text("", encoding="utf-8")
            environment["STOP_FAIL"] = "0"
            successful_stop = subprocess.run(
                ["/bin/bash", "-c", command],
                capture_output=True,
                text=True,
                check=False,
                env=environment,
            )
            self.assertEqual(successful_stop.returncode, 1, successful_stop.stderr)
            self.assertFalse(service_file.exists(), "unit may be removed after service stop succeeds")
            calls = call_log.read_text(encoding="utf-8")
            self.assertIn("stop autozapaz.service", calls)
            self.assertIn("disable autozapaz.service", calls)
            self.assertIn("daemon-reload", calls)

    def test_installer_rejects_dangling_environment_symlink_before_writing_config(self):
        script = (ROOT / "deploy/linux/install.sh").read_text(encoding="utf-8")
        reject = script.index('[[ ! -L "$ENV_FILE" ]] || fail')
        existence_check = script.index('if [[ -e "$ENV_FILE" ]]; then')
        config_write = script.index('} > "$ENV_FILE"')
        self.assertLess(reject, existence_check)
        self.assertLess(reject, config_write)
        self.assertIn("Файл конфігурації є символічним посиланням", script)

    def test_installer_normalizes_missing_legacy_settings_under_bash_nounset(self):
        script = (ROOT / "deploy/linux/install.sh").read_text(encoding="utf-8")
        start = script.index("# Older customer configurations may predate these optional settings.")
        end = script.index('[[ "${AUTOZAPAZ_LICENSE_PUBLIC_KEY:-}"', start)
        normalization = script[start:end]

        completed = subprocess.run(
            ["/bin/bash", "-uc", normalization + 'printf "%s|%s\\n" "$DJANGO_CSRF_TRUSTED_ORIGINS" "$AUTOZAPAZ_SECURE_COOKIES"'],
            capture_output=True,
            text=True,
            check=False,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), "|0")

    def test_installer_rejects_invalid_secure_cookie_setting(self):
        script = (ROOT / "deploy/linux/install.sh").read_text(encoding="utf-8")
        start = script.index("# Older customer configurations may predate these optional settings.")
        end = script.index('[[ "${AUTOZAPAZ_LICENSE_PUBLIC_KEY:-}"', start)
        normalization = script[start:end]

        completed = subprocess.run(
            ["/bin/bash", "-uc", 'fail() { printf "Помилка: %s\\n" "$*" >&2; exit 1; }\n' + normalization],
            capture_output=True,
            text=True,
            check=False,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "AUTOZAPAZ_SECURE_COOKIES": "yes"},
        )
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("AUTOZAPAZ_SECURE_COOKIES", completed.stderr)

    def test_updater_validates_trusted_installation_paths_before_verifier(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        install_root = script.index('[[ -d "$INSTALL_ROOT" && ! -L "$INSTALL_ROOT" ]]')
        app_tree = script.index('find "$CURRENT_APP_REAL" -path "$CURRENT_APP_REAL/staticfiles"')
        venv_tree = script.index('find "$CURRENT_VENV_REAL"')
        verifier = script.index('TRUSTED_VERIFIER="$APP_LINK/scripts/verify_release.py"')
        self.assertLess(install_root, app_tree)
        self.assertLess(app_tree, venv_tree)
        self.assertLess(venv_tree, verifier)
        self.assertIn('Кореневий каталог інсталяції має належати root', script)
        self.assertIn('Чинний каталог програми знаходиться поза коренем інсталяції', script)
        self.assertIn('Чинне Python-середовище знаходиться поза коренем інсталяції', script)
        self.assertIn('staticfiles" -prune', script)
        self.assertIn('Файли чинного Python-середовища мають належати root', script)
        self.assertIn('[[ -d "$DATA_DIR" && ! -L "$DATA_DIR" ]] || fail', script)
        self.assertIn('[[ -d "$DATA_DIR/media" && ! -L "$DATA_DIR/media" ]] || fail', script)
        self.assertIn('[[ "$BACKUP_DIR" == /* ]] || fail', script)
        self.assertIn('[[ -d "$BACKUP_DIR" && ! -L "$BACKUP_DIR" ]] || fail', script)
        self.assertLess(script.index('Постійний каталог даних відсутній'), script.index('mkdir -p "$RELEASES_DIR" "$VENVS_DIR"'))
        self.assertLess(script.index('Каталог резервних копій відсутній'), script.index('mkdir -p "$RELEASES_DIR" "$VENVS_DIR"'))

    def test_updater_rejects_unsafe_sqlite_and_backup_storage(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        service_user = script.index('SERVICE_UID="$(id -u "$SERVICE_USER")"')
        sqlite_checks = script.index('for database_file in "$DATA_DIR/db.sqlite3"')
        backup_checks = script.index('[[ -f "$BACKUP_PATH" && ! -L "$BACKUP_PATH" ]]')
        backup_verify = script.index('verify_backup "$BACKUP_PATH"')
        stop_section = script.index('info "Зупинка служби та резервне копіювання"')
        stop_service = script.index('systemctl stop "$SERVICE"', stop_section)
        self.assertLess(service_user, sqlite_checks)
        self.assertLess(sqlite_checks, stop_service)
        self.assertLess(backup_checks, backup_verify)
        self.assertLess(backup_verify, script.index('restore_backup "$BACKUP_PATH"'))
        self.assertIn('Файл SQLite не може бути символічним посиланням', script)
        self.assertIn('Файл SQLite не повинен мати додаткових hard links', script)
        self.assertIn('Каталог даних не повинен бути доступним групі або іншим', script)
        self.assertIn('Архів резервної копії має бути звичайним файлом без symlink', script)
        self.assertIn('Архів резервної копії має належати $SERVICE_USER і не мати hard links', script)
        self.assertIn('chmod 0600 -- "$BACKUP_PATH"', script)
        self.assertIn('[[ "$BACKUP_DIR" == "$DATA_DIR/backups" ]] || fail', script)

    def test_uninstaller_preserves_data_by_default_and_requires_explicit_purge(self):
        script = (ROOT / "deploy/linux/uninstall.sh").read_text(encoding="utf-8")
        self.assertIn('PURGE_DATA=0', script)
        self.assertIn('[[ "$1" == "--purge-data" ]]', script)
        self.assertIn('if [[ "$PURGE_DATA" -eq 1 ]]; then', script)
        self.assertIn('rm -rf --one-file-system -- "$INSTALL_ROOT"', script)
        self.assertIn('rm -rf --one-file-system -- "$TRUSTED_VERIFIER_DIR"', script)
        self.assertIn('rm -rf --one-file-system -- "$DATA_DIR"', script)
        self.assertIn('rm -rf --one-file-system -- "$CONFIG_DIR"', script)
        self.assertLess(script.index('systemctl stop "$SERVICE"'), script.index('rm -rf --one-file-system -- "$INSTALL_ROOT"'))
        self.assertIn('Не вдалося зупинити службу; файли не видалялися', script)
        self.assertIn('Каталог $directory є символічним посиланням', script)
        self.assertIn('Дані, конфігурація та системний користувач збережені', script)
    def _run_uninstaller(self, purge=False, fail_stop=False, symlink_data=False, systemctl_missing=False, service_file_missing=False):
        script = (ROOT / "deploy/linux/uninstall.sh").read_text(encoding="utf-8")
        temporary = tempfile.TemporaryDirectory()
        root = Path(temporary.name)
        paths = {
            "/opt/autozapaz": root / "app",
            "/var/lib/autozapaz": root / "data",
            "/etc/autozapaz": root / "config",
            "/etc/systemd/system/autozapaz.service": root / "autozapaz.service",
            "/usr/local/lib/autozapaz": root / "verifier",
        }
        for original, replacement in paths.items():
            script = script.replace(original, str(replacement))
        for key in ("app", "data", "config", "verifier"):
            (root / key).mkdir()
            (root / key / "sentinel").write_text(key, encoding="utf-8")
        if not service_file_missing:
            paths["/etc/systemd/system/autozapaz.service"].write_text("unit", encoding="utf-8")
        if symlink_data:
            import shutil
            shutil.rmtree(paths["/var/lib/autozapaz"])
            paths["/var/lib/autozapaz"].symlink_to(root / "outside", target_is_directory=True)
            (root / "outside").mkdir()
            (root / "outside" / "sentinel").write_text("outside", encoding="utf-8")
        log = root / "calls.log"
        harness = f"""
id() {{
    if [[ "$1" == "-u" ]]; then printf '0\\n'; return 0; fi
    return 0
}}
{" " if systemctl_missing else f'''systemctl() {{
    printf 'systemctl %s\\n' "$*" >> {shlex.quote(str(log))}
    case "$1" in
        cat) return 0 ;;
        stop) [[ {1 if fail_stop else 0} != 1 ]] ;;
        show)
            case "$2" in
                --property=ActiveState) printf 'inactive\\n' ;;
                --property=LoadState) printf 'not-found\\n' ;;
                *) return 1 ;;
            esac
            ;;
        *) return 0 ;;
    esac
}}'''}
userdel() {{ printf 'userdel %s\\n' "$*" >> {shlex.quote(str(log))}; }}
{script}
"""
        args = ["/bin/bash", "-c", harness, "uninstall"]
        if purge:
            args.append("--purge-data")
        env = None
        if systemctl_missing:
            stub_bin = root / "bin"
            stub_bin.mkdir()
            id_stub = stub_bin / "id"
            id_stub.write_text('#!/bin/sh\n[ "$1" = "-u" ] && { echo 0; exit 0; }\nexit 0\n', encoding="utf-8")
            id_stub.chmod(0o755)
            env = {"PATH": str(stub_bin)}
        completed = subprocess.run(args, capture_output=True, text=True, check=False, env=env)
        calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        return temporary, completed, paths, root, calls

    def test_uninstaller_execution_preserves_customer_data_by_default(self):
        temporary, completed, paths, root, calls = self._run_uninstaller()
        self.addCleanup(temporary.cleanup)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertFalse(paths["/opt/autozapaz"].exists())
        self.assertFalse(paths["/usr/local/lib/autozapaz"].exists())
        self.assertFalse(paths["/etc/systemd/system/autozapaz.service"].exists())
        self.assertTrue((paths["/var/lib/autozapaz"] / "sentinel").exists())
        self.assertTrue((paths["/etc/autozapaz"] / "sentinel").exists())
        self.assertFalse(any(call.startswith("userdel ") for call in calls))
        self.assertLess(calls.index("systemctl stop autozapaz.service"), calls.index("systemctl disable autozapaz.service"))

    def test_uninstaller_purge_removes_data_config_and_service_account(self):
        temporary, completed, paths, root, calls = self._run_uninstaller(purge=True)
        self.addCleanup(temporary.cleanup)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        for path in paths.values():
            self.assertFalse(path.exists())
        self.assertIn("userdel autozapaz", calls)

    def test_uninstaller_stop_failure_prevents_all_destructive_changes(self):
        temporary, completed, paths, root, calls = self._run_uninstaller(fail_stop=True)
        self.addCleanup(temporary.cleanup)
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("Не вдалося зупинити службу", completed.stderr)
        for path in paths.values():
            self.assertTrue(path.exists())
        self.assertEqual(calls, ["systemctl cat autozapaz.service", "systemctl stop autozapaz.service"])

    def test_uninstaller_rejects_symlinked_data_directory_before_stopping_service(self):
        temporary, completed, paths, root, calls = self._run_uninstaller(symlink_data=True)
        self.addCleanup(temporary.cleanup)
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("символічним посиланням", completed.stderr)
        self.assertEqual(calls, [])
        self.assertTrue((root / "outside" / "sentinel").exists())

    def test_uninstaller_runtime_guard_keeps_files_when_systemctl_is_missing(self):
        temporary, completed, paths, root, calls = self._run_uninstaller(systemctl_missing=True, service_file_missing=True)
        self.addCleanup(temporary.cleanup)
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("systemctl недоступний", completed.stderr)
        for key, path in paths.items():
            if key == "/etc/systemd/system/autozapaz.service":
                self.assertFalse(path.exists(), "fixture intentionally starts without a service unit")
            else:
                self.assertTrue(path.exists())

    def test_uninstaller_refuses_to_remove_files_when_systemctl_is_unavailable(self):
        script = (ROOT / "deploy/linux/uninstall.sh").read_text(encoding="utf-8")
        self.assertIn('if systemctl cat "$SERVICE" >/dev/null 2>&1; then', script)
        self.assertIn('[[ -e "$SERVICE_FILE" ]] || fail', script)
        self.assertIn('command -v systemctl >/dev/null 2>&1 || fail', script)
        self.assertLess(script.index('command -v systemctl'), script.index('if [[ -e "$SERVICE_FILE" ]]'))
        self.assertLess(script.index('command -v systemctl'), script.index('rm -rf --one-file-system -- "$INSTALL_ROOT"'))

    def test_updater_creates_and_verifies_backup_before_switching_release(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        backup = script.index('backup --keep 30')
        verify = script.index('verify_backup "$BACKUP_PATH"')
        restore = script.index('restore_backup "$BACKUP_PATH" "$RESTORE_DIR" --apply')
        switch = script.index('atomic_link "$APP_LINK" "$NEW_APP"')
        migrate = script.index('manage.py" migrate --noinput')
        self.assertLess(backup, verify)
        self.assertLess(verify, restore)
        self.assertLess(restore, switch)
        self.assertLess(switch, migrate)
        self.assertIn('migrate --plan', script)
        self.assertIn('health_check', script)

    def test_updater_runs_operational_preflight_after_stop_and_before_backup(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        stop = script.index('systemctl stop "$SERVICE"', script.index('info "Зупинка служби та резервне копіювання"'))
        stopped_flag = script.index('SERVICE_STOPPED=1', stop)
        preflight = script.index('manage.py" kramo_update_preflight', stopped_flag)
        backup = script.index('backup --keep 30', preflight)
        self.assertLess(stop, stopped_flag)
        self.assertLess(stopped_flag, preflight)
        self.assertLess(preflight, backup)
        self.assertIn('if ! as_service', script[stopped_flag:backup])
        self.assertIn('резервну копію не створювали', script[preflight:backup])

    def test_updater_rejects_signed_release_downgrade_before_stopping_service(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        sequence_read = script.index('--print-sequence')
        incoming_verify = script.index('--minimum-sequence "$MINIMUM_RELEASE_SEQUENCE"', sequence_read)
        stop_section = script.index('info "Зупинка служби та резервне копіювання"')
        stop_service = script.index('systemctl stop "$SERVICE"', stop_section)
        staging_verify = script.index('--minimum-sequence "$MINIMUM_RELEASE_SEQUENCE"', incoming_verify + 1)
        self.assertLess(sequence_read, incoming_verify)
        self.assertLess(incoming_verify, stop_service)
        self.assertLess(staging_verify, stop_service)
        self.assertIn('MINIMUM_RELEASE_SEQUENCE="$((CURRENT_RELEASE_SEQUENCE + 1))"', script)
        self.assertIn('Некоректна послідовність чинного релізу', script)

    def test_updater_has_code_venv_database_and_media_rollback(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        self.assertIn('APP_SWITCHED=1', script)
        self.assertIn('VENV_SWITCHED=1', script)
        self.assertIn('SERVICE_STOPPED=1', script)
        self.assertIn('UPDATE_COMPLETE=1', script)
        self.assertIn('ROLLBACK_ATTEMPTED=1', script)
        self.assertIn('on_exit() {', script)
        self.assertIn('trap on_exit EXIT', script)
        self.assertIn('Неочікувана помилка', script)
        self.assertIn('rollback_update "Неочікувана помилка', script)
        self.assertIn('"$DATA_DIR/db.sqlite3$suffix.failed-$STAMP"', script)
        self.assertIn('media.failed-', script)
        self.assertIn('OLD_APP_REAL', script)
        self.assertIn('OLD_VENV_REAL', script)
        self.assertIn('systemctl start "$SERVICE"', script)
        self.assertIn('Старі релізи не видаляються автоматично', script)

    def test_updater_rollback_fails_closed_when_restore_steps_fail(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        rollback = script[script.index("rollback_update() {"):script.index("\non_exit() {")]
        self.assertIn('if ! systemctl stop "$SERVICE"; then', rollback)
        self.assertIn('if ! cp "$RESTORE_DIR/db.sqlite3" "$temporary_db"', rollback)
        self.assertIn('if ! mv "$RESTORE_DIR/media" "$DATA_DIR/media"; then', rollback)
        self.assertIn('Служба залишена зупиненою', rollback)
        self.assertIn('if ! chown -R "$SERVICE_USER:$SERVICE_USER" "$DATA_DIR/media"', rollback)
        self.assertIn('if ! systemctl start "$SERVICE"; then', rollback)
        self.assertIn('if ! health_check; then', rollback)
        self.assertIn(r'Backup: %s\n', rollback)
        self.assertNotIn(r'Backup: %s\\n', rollback)
        self.assertNotIn('systemctl start "$SERVICE" || true', rollback)

        # A failed rollback must retain the durable journal so the next updater
        # invocation stays blocked until an operator completes recovery.
        exit_start = script.index("on_exit() {")
        exit_end = script.index("\ntrap on_exit EXIT", exit_start)
        exit_handler = script[exit_start:exit_end]
        self.assertIn('if rollback_update "Неочікувана помилка', exit_handler)
        self.assertIn("then\n            clear_update_state\n        fi", exit_handler)
        for reason in (
            "Міграції завершилися помилкою.",
            "Django system check не пройшов.",
            "collectstatic завершився помилкою.",
            "Нова версія не запустилася або не відповідає на HTTP.",
        ):
            rollback_call = f'if rollback_update "{reason}"; then clear_update_state; fi'
            self.assertIn(rollback_call, script)

    def test_updater_exit_trap_uses_health_checked_service_recovery(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        start = script.index("on_exit() {")
        end = script.index("\ntrap on_exit EXIT", start)
        exit_handler = script[start:end]
        self.assertIn("if resume_service; then", exit_handler)
        self.assertIn("clear_update_state", exit_handler)
        self.assertIn("журнал стану збережено", exit_handler)
        self.assertNotIn("SERVICE_STOPPED=0", exit_handler)
        helper_start = script.index("resume_service() {")
        helper_end = script.index("rollback_update() {", helper_start)
        self.assertIn("health_check", script[helper_start:helper_end])

    def test_updater_exit_trap_keeps_journal_when_rollback_fails(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        start = script.index("on_exit() {")
        end = script.index("\ntrap on_exit EXIT", start)
        exit_handler = script[start:end]
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary) / "update-state.json"
            state.write_text('{"phase":"app_switched"}', encoding="utf-8")
            harness = f"""
UPDATE_STATE={shlex.quote(str(state))}
APP_SWITCHED=1
VENV_SWITCHED=0
ROLLBACK_ATTEMPTED=0
SERVICE_STOPPED=0
UPDATE_COMPLETE=0
rollback_update() {{ return 1; }}
clear_update_state() {{ rm -f -- "$UPDATE_STATE"; }}
{exit_handler}
false
on_exit
"""
            completed = subprocess.run(
                ["bash", "-c", harness], capture_output=True, text=True, check=False
            )
            self.assertNotEqual(completed.returncode, 0)
            self.assertTrue(state.exists(), "failed rollback must retain the recovery journal")

    def test_updater_uses_durable_journal_and_fails_closed_after_interruption(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        self.assertIn('exec 9>/run/lock/autozapaz-update.lock', script)
        self.assertIn('flock -n 9', script)
        self.assertIn('UPDATE_STATE="/var/lib/autozapaz-update-state.json"', script)
        self.assertIn('mktemp /var/lib/.autozapaz-update-state.XXXXXX', script)
        self.assertIn('[[ ! -e "$UPDATE_STATE" && ! -L "$UPDATE_STATE" ]] || fail', script)
        phases = (
            'preparing_release', 'service_stopped', 'backup_created',
            'rollback_ready', 'app_switched', 'venv_switched',
            'migrations_started', 'health_check_passed',
        )
        for phase in phases:
            self.assertIn(f'write_update_state "{phase}"', script)
        self.assertIn('os.fsync(stream.fileno())', script)
        self.assertIn('os.fsync(fd)', script)
        self.assertIn('chmod 0600 "$temporary_state"', script)
        self.assertIn('mv -f -- "$temporary_state" "$UPDATE_STATE"', script)
        self.assertIn('Повторний запуск заблоковано', script)
        for reason in (
            "Міграції завершилися помилкою.",
            "Django system check не пройшов.",
            "collectstatic завершився помилкою.",
            "Нова версія не запустилася або не відповідає на HTTP.",
        ):
            self.assertIn(f'if rollback_update "{reason}"; then clear_update_state; fi', script)

    def test_updater_journal_functions_write_private_atomic_json_and_clear_owned_state(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        start = script.index("write_update_state() {")
        end = script.index("\natomic_link() {", start)
        functions = script[start:end]
        with tempfile.TemporaryDirectory() as temporary:
            state_dir = Path(temporary)
            functions = functions.replace("/var/lib", str(state_dir))
            harness = f"""
UPDATE_STATE={shlex.quote(str(state_dir / "autozapaz-update-state.json"))}
STAMP=20261126T120000Z
OLD_APP_REAL=/opt/autozapaz/releases/old
OLD_VENV_REAL=/opt/autozapaz/venvs/old
NEW_APP=/opt/autozapaz/releases/new
NEW_VENV=/opt/autozapaz/venvs/new
RESTORE_DIR=/var/lib/autozapaz/.rollback-restore-test
BACKUP_PATH=/var/lib/autozapaz/backups/test.zip
STATE_WRITTEN=0
chown() {{ :; }}
stat() {{
    if [[ "$1" == "-c" && "$2" == "%u" ]]; then printf '0\\n'; else command stat "$@"; fi
}}
{functions}
write_update_state migrations_started
stat -c '%a' "$UPDATE_STATE"
cat "$UPDATE_STATE"
clear_update_state
if [[ -e "$UPDATE_STATE" ]]; then echo STILL_EXISTS; else echo CLEARED; fi
"""
            completed = subprocess.run(["bash", "-c", harness], capture_output=True, text=True, check=False)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("600", completed.stdout)
            self.assertIn('"phase": "migrations_started"', completed.stdout)
            self.assertIn('"format_version": 1', completed.stdout)
            self.assertIn("CLEARED", completed.stdout)
            self.assertFalse((state_dir / "autozapaz-update-state.json").exists())

    def test_updater_journal_survives_crash_after_app_and_venv_switch_before_phase_update(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        write_start = script.index("write_update_state() {")
        write_end = script.index("\nclear_update_state() {", write_start)
        write_function = script[write_start:write_end]
        link_start = script.index("atomic_link() {")
        link_end = script.index("\nhealth_check() {", link_start)
        link_function = script[link_start:link_end]

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state_dir = root / "var-lib"
            state_dir.mkdir()
            old_app = root / "releases" / "old"
            new_app = root / "releases" / "new"
            old_app.mkdir(parents=True)
            new_app.mkdir(parents=True)
            old_venv = root / "venvs" / "old"
            new_venv = root / "venvs" / "new"
            old_venv.mkdir(parents=True)
            new_venv.mkdir(parents=True)
            app_link = root / "app"
            app_link.symlink_to(old_app, target_is_directory=True)
            venv_link = root / "venv"
            venv_link.symlink_to(old_venv, target_is_directory=True)
            state = state_dir / "autozapaz-update-state.json"
            harness = f"""
set -e
UPDATE_STATE={shlex.quote(str(state))}
STAMP=crash-test
OLD_APP_REAL={shlex.quote(str(old_app))}
OLD_VENV_REAL={shlex.quote(str(old_venv))}
NEW_APP={shlex.quote(str(new_app))}
NEW_VENV={shlex.quote(str(new_venv))}
RESTORE_DIR=/var/lib/autozapaz/.rollback-restore-crash-test
BACKUP_PATH=/var/lib/autozapaz/backups/crash-test.zip
STATE_WRITTEN=0
APP_LINK={shlex.quote(str(app_link))}
VENV_LINK={shlex.quote(str(venv_link))}
ROLLBACK_ATTEMPTED=0
chown() {{ :; }}
{write_function.replace("/var/lib", str(state_dir))}
{link_function}
write_update_state rollback_ready
atomic_link "$APP_LINK" "$NEW_APP" "$OLD_APP_REAL.fallback"
atomic_link "$VENV_LINK" "$NEW_VENV" "$OLD_VENV_REAL.fallback"
exit 77
"""
            completed = subprocess.run(["bash", "-c", harness], capture_output=True, text=True, check=False)
            self.assertEqual(completed.returncode, 77, completed.stderr)
            self.assertTrue(state.is_file(), "durable journal must remain after interrupted switch")
            journal = json.loads(state.read_text(encoding="utf-8"))
            self.assertEqual(journal["phase"], "rollback_ready")
            self.assertEqual(app_link.resolve(), new_app, "app link may be ahead of the last journal phase")
            self.assertEqual(venv_link.resolve(), new_venv, "venv link may be ahead of the last journal phase")

            runbook = (ROOT / "deploy/linux/RECOVERY.md").read_text(encoding="utf-8")
            self.assertIn("наступна операція не встигла частково виконатися", runbook)
            self.assertIn("Чинні посилання app/venv", runbook)

    def test_updater_journal_clear_fsyncs_parent_and_rejects_untrusted_state(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        start = script.index("clear_update_state() {")
        end = script.index("\natomic_link() {", start)
        clear_function = script[start:end]
        self.assertIn("Відмова очищати некоректний журнал", clear_function)
        self.assertIn("Відмова очищати журнал оновлення, що не належить root", clear_function)
        self.assertLess(clear_function.index('rm -f -- "$UPDATE_STATE"'), clear_function.index("os.fsync(fd)"))
        self.assertIn('os.open("/var/lib", os.O_RDONLY | os.O_DIRECTORY)', clear_function)

    def test_updater_journal_clear_refuses_non_root_owned_state(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        start = script.index("clear_update_state() {")
        end = script.index("\natomic_link() {", start)
        function = script[start:end]
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary) / "state.json"
            state.write_text('{"phase": "migrations_started"}', encoding="utf-8")
            harness = f"""
UPDATE_STATE={shlex.quote(str(state))}
STATE_WRITTEN=1
stat() {{
    if [[ "$1" == "-c" && "$2" == "%u" ]]; then printf '12345\\n'; else command stat "$@"; fi
}}
{function}
if clear_update_state; then
    echo UNEXPECTED_SUCCESS
else
    echo REFUSED
fi
"""
            completed = subprocess.run(["bash", "-c", harness], capture_output=True, text=True, check=False)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("REFUSED", completed.stdout)
            self.assertNotIn("UNEXPECTED_SUCCESS", completed.stdout)
            self.assertIn("не належить root", completed.stderr)
            self.assertTrue(state.is_file())
            self.assertEqual(state.read_text(encoding="utf-8"), '{"phase": "migrations_started"}')

    def test_updater_journal_clear_refuses_symlink_state(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        start = script.index("clear_update_state() {")
        end = script.index("\natomic_link() {", start)
        function = script[start:end]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "target"
            target.write_text("keep", encoding="utf-8")
            state = root / "state.json"
            state.symlink_to(target)
            harness = f"""
UPDATE_STATE={shlex.quote(str(state))}
STATE_WRITTEN=1
{function}
clear_update_state || true
"""
            completed = subprocess.run(["bash", "-c", harness], capture_output=True, text=True, check=False)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertTrue(state.is_symlink())
            self.assertEqual(target.read_text(encoding="utf-8"), "keep")

    def test_updater_clears_journal_before_removing_rollback_material(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        committed = script.index("UPDATE_COMPLETE=1", script.index('write_update_state "health_check_passed"'))
        clear_state = script.index("clear_update_state", committed)
        cleanup_restore = script.index('rm -rf -- "$RESTORE_DIR"', clear_state)
        self.assertLess(committed, clear_state)
        self.assertLess(clear_state, cleanup_restore)
        self.assertIn("orphaned restore directory", script)

    def test_updater_recovery_runbook_documents_fail_closed_manual_process(self):
        runbook = (ROOT / "deploy/linux/RECOVERY.md").read_text(encoding="utf-8")
        for required in (
            "/var/lib/autozapaz-update-state.json",
            "db.sqlite3-wal",
            "db.sqlite3-shm",
            "Не видаляйте журнал стану",
            "Не запускайте updater повторно",
            "verify_backup",
            "не має автоматичного відновлення",
        ):
            self.assertIn(required, runbook)

    def test_updater_restarts_old_service_only_after_health_check(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        resume = script[script.index("resume_service() {"):script.index("\nrollback_update() {")]
        self.assertIn('if ! systemctl start "$SERVICE"; then', resume)
        self.assertIn("if ! health_check; then", resume)
        self.assertIn("SERVICE_STOPPED=0", resume)
        self.assertEqual(script.count("resume_service || true"), 8)
        self.assertNotIn('systemctl start "$SERVICE" || true', script)

    def test_updater_resume_service_preserves_stopped_flag_on_failures(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        resume = script[script.index("resume_service() {"):script.index("\nrollback_update() {")]
        scenarios = (
            ("start failure", "1", "0", 1, ["start"]),
            ("health failure", "0", "1", 1, ["start", "health", "stop"]),
            ("success", "0", "0", 0, ["start", "health"]),
        )
        for name, fail_start, fail_health, expected_stopped, expected_calls in scenarios:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                log = Path(temporary) / "calls.log"
                harness = f"""
SERVICE=autozapaz.service
SERVICE_STOPPED=1
CALL_LOG={shlex.quote(str(log))}
FAIL_START={fail_start}
FAIL_HEALTH={fail_health}
systemctl() {{
    printf '%s\\n' "$1" >> "$CALL_LOG"
    [[ "$1" != start || "$FAIL_START" != 1 ]]
}}
health_check() {{
    printf 'health\\n' >> "$CALL_LOG"
    [[ "$FAIL_HEALTH" != 1 ]]
}}
{resume}
if resume_service; then printf 'RESULT=success\\n'; else printf 'RESULT=failure\\n'; fi
printf 'SERVICE_STOPPED=%s\\n' "$SERVICE_STOPPED"
"""
                completed = subprocess.run(["bash", "-c", harness], capture_output=True, text=True, check=False)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertIn(f"SERVICE_STOPPED={expected_stopped}", completed.stdout)
                self.assertEqual(log.read_text(encoding="utf-8").splitlines(), expected_calls)

    def test_updater_verifies_signed_release_before_copying_or_stopping_service(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        verify = script.index('"$VENV_LINK/bin/python" "$TRUSTED_VERIFIER" --release')
        copy = script.index('cp -a "$RELEASE_SOURCE" "$NEW_APP"')
        stop_section = script.index('info "Зупинка служби та резервне копіювання"')
        stop = script.index('systemctl stop "$SERVICE"', stop_section)
        self.assertLess(verify, copy)
        self.assertLess(verify, stop)
        self.assertIn('AUTOZAPAZ_RELEASE_PUBLIC_KEY', script)
        self.assertIn('TRUSTED_VERIFIER="$APP_LINK/scripts/verify_release.py"', script)
        self.assertIn('Staging-копія релізу не пройшла повторну перевірку', script)
        self.assertIn('--version "$VERSION"', script)
        self.assertIn('Підпис, контрольні суми або послідовність релізу не пройшли перевірку', script)

    def test_signed_release_tools_exist_and_validate_manifest(self):
        signer = (ROOT / "scripts/sign_release.py").read_text(encoding="utf-8")
        verifier = (ROOT / "scripts/verify_release.py").read_text(encoding="utf-8")
        self.assertIn("Ed25519PrivateKey", signer)
        self.assertIn("release-manifest.json", signer)
        self.assertIn("release-manifest.sig", signer)
        self.assertIn("Ed25519PublicKey", verifier)
        self.assertIn("verify_release", verifier)
        self.assertIn("file list mismatch", verifier)
        self.assertIn("digest mismatch", verifier)

    def test_updater_rejects_symlinks_and_invalid_release_version(self):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        self.assertIn('VERSION" =~ ^[A-Za-z0-9]', script)
        self.assertIn('find "$RELEASE_SOURCE" -type l', script)
        self.assertIn('find "$RELEASE_SOURCE" ! -type d ! -type f', script)
        self.assertIn('не може бути всередині чинної програми', script)


    def _execute_updater_atomic_link(self, fail_switch=False, fail_restore=False):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        start = script.index("atomic_link() {")
        end = script.index("\nhealth_check() {", start)
        atomic_link = script[start:end]

        temporary = tempfile.TemporaryDirectory()
        root = Path(temporary.name)
        app_link = root / "app"
        target = root / "releases" / "new"
        fallback = root / "releases" / "rollback"
        target.mkdir(parents=True)
        app_link.mkdir()
        (app_link / "old.txt").write_text("old release", encoding="utf-8")
        harness = f"""
set -e
trap 'printf "ROLLBACK_ATTEMPTED=%s\\n" "$ROLLBACK_ATTEMPTED"' EXIT
STAMP=test
APP_LINK={shlex.quote(str(app_link))}
TARGET={shlex.quote(str(target))}
FALLBACK={shlex.quote(str(fallback))}
ROLLBACK_ATTEMPTED=0
FAIL_SWITCH={1 if fail_switch else 0}
FAIL_RESTORE={1 if fail_restore else 0}
mv() {{
    if [[ "$1" == -Tf && "$2" == "$APP_LINK.next-$STAMP" && "$FAIL_SWITCH" == 1 ]]; then
        return 1
    fi
    if [[ "$1" == "$FALLBACK" && "$2" == "$APP_LINK" && "$FAIL_RESTORE" == 1 ]]; then
        return 1
    fi
    command mv "$@"
}}
fail() {{ printf '%s\\n' "$*" >&2; exit 9; }}
{atomic_link}
atomic_link "$APP_LINK" "$TARGET" "$FALLBACK"
"""
        completed = subprocess.run(["bash", "-c", harness], capture_output=True, text=True, check=False)
        return temporary, completed, app_link, target, fallback

    def test_updater_atomic_link_preserves_previous_directory_on_switch_failure(self):
        temporary, completed, app_link, target, fallback = self._execute_updater_atomic_link(fail_switch=True)
        self.addCleanup(temporary.cleanup)
        self.assertNotEqual(completed.returncode, 0)
        self.assertTrue(app_link.is_dir())
        self.assertFalse(app_link.is_symlink())
        self.assertEqual((app_link / "old.txt").read_text(encoding="utf-8"), "old release")
        self.assertFalse(fallback.exists())
        self.assertFalse((app_link.parent / "app.next-test").exists())

    def test_updater_atomic_link_uses_symlink_after_successful_directory_migration(self):
        temporary, completed, app_link, target, fallback = self._execute_updater_atomic_link()
        self.addCleanup(temporary.cleanup)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue(app_link.is_symlink())
        self.assertEqual(app_link.resolve(), target)
        self.assertEqual((fallback / "old.txt").read_text(encoding="utf-8"), "old release")

    def test_updater_atomic_link_marks_unrecoverable_directory_restore_as_unsafe(self):
        temporary, completed, app_link, target, fallback = self._execute_updater_atomic_link(
            fail_switch=True, fail_restore=True
        )
        self.addCleanup(temporary.cleanup)
        self.assertNotEqual(completed.returncode, 0)
        self.assertEqual((fallback / "old.txt").read_text(encoding="utf-8"), "old release")
        self.assertIn("ROLLBACK_ATTEMPTED=1", completed.stdout + completed.stderr)
        self.assertIn("КРИТИЧНО", completed.stderr)

    def _execute_updater_rollback(self, fail_media_restore=False, fail_health_check=False, fail_initial_stop=False, fail_migration=False, missing_restore_db=False):
        script = (ROOT / "deploy/linux/update.sh").read_text(encoding="utf-8")
        start = script.index("rollback_update() {")
        end = script.index("\non_exit() {", start)
        rollback = script[start:end]

        temporary = tempfile.TemporaryDirectory()
        root = Path(temporary.name)
        data = root / "data"
        restore = root / "restore"
        old_app = root / "releases" / "old"
        new_app = root / "releases" / "new"
        old_venv = root / "venvs" / "old"
        new_venv = root / "venvs" / "new"
        app_link = root / "current"
        venv_link = root / "venv"
        call_log = root / "calls.log"
        for directory in (data, restore / "media", old_app, new_app, old_venv, new_venv, data / "media"):
            directory.mkdir(parents=True, exist_ok=True)
        (data / "db.sqlite3").write_text("new database", encoding="utf-8")
        if not missing_restore_db:
            (restore / "db.sqlite3").write_text("previous database", encoding="utf-8")
        (data / "db.sqlite3-wal").write_text("new WAL", encoding="utf-8")
        (data / "db.sqlite3-shm").write_text("new SHM", encoding="utf-8")
        (data / "media" / "new.txt").write_text("new media", encoding="utf-8")
        (restore / "media" / "old.txt").write_text("previous media", encoding="utf-8")
        app_link.symlink_to(new_app, target_is_directory=True)
        venv_link.symlink_to(new_venv, target_is_directory=True)

        variables = {
            "DATA_DIR": data,
            "RESTORE_DIR": restore,
            "OLD_APP_REAL": old_app,
            "OLD_VENV_REAL": old_venv,
            "APP_LINK": app_link,
            "VENV_LINK": venv_link,
            "SERVICE": "autozapaz.service",
            "SERVICE_USER": "autozapaz",
            "STAMP": "test",
            "BACKUP_PATH": str(root / "backup.zip"),
            "CALL_LOG": call_log,
            "FAIL_MEDIA_RESTORE": "1" if fail_media_restore else "0",
            "FAIL_HEALTH_CHECK": "1" if fail_health_check else "0",
            "FAIL_INITIAL_STOP": "1" if fail_initial_stop else "0",
            "FAIL_MIGRATION": "1" if fail_migration else "0",
            "APP_SWITCHED": "1",
            "VENV_SWITCHED": "1",
            "ROLLBACK_ATTEMPTED": "0",
        }
        assignments = "\n".join(
            f"{key}={shlex.quote(str(value))}" for key, value in variables.items()
        )
        harness = f"""
{assignments}
systemctl() {{
    printf 'systemctl %s\\n' "$*" >> "$CALL_LOG"
    [[ "$1" != stop || "$FAIL_INITIAL_STOP" != 1 ]]
}}
chown() {{ return 0; }}
chmod() {{ return 0; }}
mv() {{
    if [[ "$FAIL_MEDIA_RESTORE" == 1 && "$1" == "$RESTORE_DIR/media" ]]; then
        return 1
    fi
    command mv "$@"
}}
health_check() {{
    printf 'health_check\\n' >> "$CALL_LOG"
    [[ "$FAIL_HEALTH_CHECK" != 1 ]]
}}
as_service() {{
    [[ "$FAIL_MIGRATION" != 1 ]]
}}
fail() {{
    printf '%s\\n' "$*" >&2
    exit 1
}}
{rollback}
if [[ "$FAIL_MIGRATION" == 1 ]]; then
    if ! as_service "$VENV_LINK/bin/python" "$APP_LINK/manage.py" migrate --noinput; then
        rollback_update "Міграції завершилися помилкою." || true
        fail "Оновлення скасовано."
    fi
else
    rollback_update "integration test"
fi
"""
        completed = subprocess.run(
            ["bash", "-c", harness],
            capture_output=True,
            text=True,
            check=False,
        )
        return temporary, completed, data, restore, old_app, old_venv, call_log

    def test_updater_rollback_executes_against_isolated_filesystem(self):
        temporary, completed, data, restore, old_app, old_venv, call_log = self._execute_updater_rollback()
        self.addCleanup(temporary.cleanup)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual((data / "db.sqlite3").read_text(encoding="utf-8"), "previous database")
        self.assertEqual((data / "media" / "old.txt").read_text(encoding="utf-8"), "previous media")
        self.assertEqual((data / "db.sqlite3-wal.failed-test").read_text(encoding="utf-8"), "new WAL")
        self.assertEqual((data / "db.sqlite3-shm.failed-test").read_text(encoding="utf-8"), "new SHM")
        self.assertEqual((data / "media" / "new.txt").exists(), False)
        self.assertEqual((data.parent / "current").resolve(), old_app)
        self.assertEqual((data.parent / "venv").resolve(), old_venv)
        calls = call_log.read_text(encoding="utf-8")
        self.assertIn("systemctl start autozapaz.service", calls)
        self.assertIn("health_check", calls)

    def test_updater_rollback_refuses_incomplete_restore_before_touching_database(self):
        temporary, completed, data, restore, old_app, old_venv, call_log = self._execute_updater_rollback(
            missing_restore_db=True
        )
        self.addCleanup(temporary.cleanup)
        self.assertNotEqual(completed.returncode, 0)
        self.assertEqual((data / "db.sqlite3").read_text(encoding="utf-8"), "new database")
        self.assertEqual((data / "db.sqlite3-wal").read_text(encoding="utf-8"), "new WAL")
        self.assertEqual((data / "db.sqlite3-shm").read_text(encoding="utf-8"), "new SHM")
        self.assertTrue((data / "media" / "new.txt").exists())
        self.assertTrue((restore / "media" / "old.txt").exists())
        calls = call_log.read_text(encoding="utf-8")
        self.assertIn("systemctl stop autozapaz.service", calls)
        self.assertNotIn("systemctl start autozapaz.service", calls)
        self.assertIn("не містить db.sqlite3", completed.stderr)

    def test_updater_rollback_keeps_service_stopped_if_media_restore_fails(self):
        temporary, completed, data, restore, old_app, old_venv, call_log = self._execute_updater_rollback(
            fail_media_restore=True
        )
        self.addCleanup(temporary.cleanup)
        self.assertNotEqual(completed.returncode, 0)
        self.assertEqual((data / "db.sqlite3").read_text(encoding="utf-8"), "previous database")
        self.assertEqual((data / "db.sqlite3-wal.failed-test").read_text(encoding="utf-8"), "new WAL")
        self.assertEqual((data / "db.sqlite3-shm.failed-test").read_text(encoding="utf-8"), "new SHM")
        self.assertEqual((data / "media.failed-test" / "new.txt").read_text(encoding="utf-8"), "new media")
        self.assertTrue((restore / "media" / "old.txt").exists())
        self.assertEqual((data.parent / "current").resolve(), old_app)
        self.assertEqual((data.parent / "venv").resolve(), old_venv)
        calls = call_log.read_text(encoding="utf-8")
        self.assertIn("systemctl stop autozapaz.service", calls)
        self.assertNotIn("systemctl start autozapaz.service", calls)
        self.assertIn("Служба залишена зупиненою", completed.stderr)


    def test_updater_rollback_stops_service_when_health_check_fails(self):
        temporary, completed, data, restore, old_app, old_venv, call_log = self._execute_updater_rollback(
            fail_health_check=True
        )
        self.addCleanup(temporary.cleanup)
        self.assertNotEqual(completed.returncode, 0)
        calls = call_log.read_text(encoding="utf-8").splitlines()
        start_index = calls.index("systemctl start autozapaz.service")
        self.assertIn("systemctl stop autozapaz.service", calls[start_index + 1:])
        self.assertIn("health-check; службу зупинено", completed.stderr)


    def test_updater_rollback_does_not_touch_data_if_service_cannot_stop(self):
        temporary, completed, data, restore, old_app, old_venv, call_log = self._execute_updater_rollback(
            fail_initial_stop=True
        )
        self.addCleanup(temporary.cleanup)
        self.assertNotEqual(completed.returncode, 0)
        self.assertEqual((data / "db.sqlite3").read_text(encoding="utf-8"), "new database")
        self.assertTrue((data / "media" / "new.txt").exists())
        self.assertEqual((data.parent / "current").resolve(), data.parent / "releases" / "new")
        calls = call_log.read_text(encoding="utf-8")
        self.assertIn("systemctl stop autozapaz.service", calls)
        self.assertNotIn("systemctl start autozapaz.service", calls)

    def test_updater_migration_failure_runs_real_rollback_and_cancels_update(self):
        temporary, completed, data, restore, old_app, old_venv, call_log = self._execute_updater_rollback(
            fail_migration=True
        )
        self.addCleanup(temporary.cleanup)
        self.assertEqual(completed.returncode, 1, completed.stderr)
        self.assertIn("Міграції завершилися помилкою", completed.stderr)
        self.assertIn("Оновлення скасовано", completed.stderr)
        self.assertIn("Попередню версію та дані відновлено", completed.stdout)
        self.assertEqual((data / "db.sqlite3").read_text(encoding="utf-8"), "previous database")
        self.assertEqual((data / "media" / "old.txt").read_text(encoding="utf-8"), "previous media")
        self.assertEqual((data.parent / "current").resolve(), old_app)
        self.assertEqual((data.parent / "venv").resolve(), old_venv)
        calls = call_log.read_text(encoding="utf-8")
        self.assertIn("systemctl start autozapaz.service", calls)
        self.assertIn("health_check", calls)


class SignedReleaseVerificationTests(SimpleTestCase):
    def _make_signed_release(self, root, private_key):
        payload_file = root / "manage.py"
        payload_file.write_text("print('safe')\n", encoding="utf-8")
        data = payload_file.read_bytes()
        manifest = {
            "format_version": 2,
            "version": "1.2.3",
            "release_sequence": 42,
            "files": {
                "manage.py": {
                    "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            },
        }
        payload = json.dumps(
            manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        (root / "release-manifest.json").write_bytes(payload + b"\n")
        signature = base64.urlsafe_b64encode(private_key.sign(payload)).decode("ascii").rstrip("=")
        (root / "release-manifest.sig").write_text(signature + "\n", encoding="ascii")

    def test_signer_publishes_manifest_and_signature_with_real_newlines(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "release"
            root.mkdir()
            publish_signed_files(root, b'{"format_version":1}', "signature")
            self.assertEqual((root / "release-manifest.json").read_bytes(), b'{"format_version":1}\n')
            self.assertEqual((root / "release-manifest.sig").read_bytes(), b"signature\n")

    def test_signer_removes_partial_manifest_if_signature_publish_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "release"
            root.mkdir()
            real_link = os.link
            calls = 0

            def fail_second_link(source, destination):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise OSError("simulated signature publication failure")
                return real_link(source, destination)

            with patch("os.link", side_effect=fail_second_link):
                with self.assertRaisesRegex(OSError, "simulated"):
                    publish_signed_files(root, b"manifest", "signature")

            self.assertFalse((root / "release-manifest.json").exists())
            self.assertFalse((root / "release-manifest.sig").exists())
            self.assertEqual(list(root.parent.iterdir()), [root])

    def test_signer_never_overwrites_existing_signature_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "release"
            root.mkdir()
            existing = root / "release-manifest.json"
            existing.write_bytes(b"trusted existing file")
            with self.assertRaises(FileExistsError):
                publish_signed_files(root, b"new manifest", "new signature")
            self.assertEqual(existing.read_bytes(), b"trusted existing file")
            self.assertFalse((root / "release-manifest.sig").exists())

    def test_release_sequence_rejects_replay_and_reports_installed_sequence(self):
        private_key = Ed25519PrivateKey.generate()
        public_key = private_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        encoded_key = base64.urlsafe_b64encode(public_key).decode("ascii").rstrip("=")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self._make_signed_release(root, private_key)
            self.assertEqual(read_release_sequence(root, encoded_key), 42)
            self.assertEqual(verify_release(root, encoded_key, "1.2.3", minimum_sequence=42), "1.2.3")
            with self.assertRaisesRegex(ValueError, "older than the installed release"):
                verify_release(root, encoded_key, "1.2.3", minimum_sequence=43)

    def test_valid_ed25519_release_and_expected_version(self):
        private_key = Ed25519PrivateKey.generate()
        public_key = private_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        encoded_key = base64.urlsafe_b64encode(public_key).decode("ascii").rstrip("=")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self._make_signed_release(root, private_key)
            self.assertEqual(verify_release(root, encoded_key, "1.2.3"), "1.2.3")

    def test_tampered_file_is_rejected(self):
        private_key = Ed25519PrivateKey.generate()
        public_key = private_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        encoded_key = base64.urlsafe_b64encode(public_key).decode("ascii").rstrip("=")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self._make_signed_release(root, private_key)
            (root / "manage.py").write_text("print('tampered')\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "size mismatch|digest mismatch"):
                verify_release(root, encoded_key, "1.2.3")

    def test_wrong_version_is_rejected(self):
        private_key = Ed25519PrivateKey.generate()
        public_key = private_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        encoded_key = base64.urlsafe_b64encode(public_key).decode("ascii").rstrip("=")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self._make_signed_release(root, private_key)
            with self.assertRaisesRegex(ValueError, "version mismatch"):
                verify_release(root, encoded_key, "9.9.9")


    def test_linux_uninstaller_waits_for_service_shutdown_before_removing_program(self):
        script = (ROOT / "deploy" / "linux" / "uninstall.sh").read_text(encoding="utf-8")
        self.assertIn('systemctl cat "$SERVICE"', script)
        self.assertIn('Служба існує поза керованим unit-файлом', script)
        stop = script.index('systemctl stop "$SERVICE"')
        poll = script.index('systemctl show --property=ActiveState --value "$SERVICE"', stop)
        disable = script.index('systemctl disable "$SERVICE"', poll)
        remove_unit = script.index('rm -f -- "$SERVICE_FILE"', disable)
        reload_systemd = script.index('systemctl daemon-reload', remove_unit)
        verify_load = script.index('systemctl show --property=LoadState --value "$SERVICE"', reload_systemd)
        remove_program = script.index('rm -rf --one-file-system -- "$INSTALL_ROOT"', verify_load)
        self.assertLess(stop, poll)
        self.assertLess(poll, disable)
        self.assertLess(disable, remove_unit)
        self.assertLess(remove_unit, reload_systemd)
        self.assertLess(reload_systemd, verify_load)
        self.assertLess(verify_load, remove_program)
        self.assertIn('[[ "$active_state" == "inactive" || "$active_state" == "failed" ]]', script)
        self.assertIn('[[ "$stopped" -eq 1 ]] || fail', script)
        self.assertIn('[[ "$load_state" == "not-found" ]] || fail', script)
        self.assertIn('if [[ "$PURGE_DATA" -eq 1 ]]; then', script)
        self.assertIn('Дані, конфігурація та системний користувач збережені', script)


class PublisherLicenseDeploymentTests(SimpleTestCase):
    def test_offline_issuer_never_creates_perpetual_keys_by_default(self):
        script = (ROOT / "scripts" / "issue_license.py").read_text(encoding="utf-8")
        self.assertIn('parser.add_argument("--days", type=int, default=30', script)
        self.assertIn('if not 1 <= args.days <= 3650:', script)
        self.assertIn("this issuer never creates perpetual licenses", script)
        self.assertIn('"expires_at": (now + timedelta(days=args.days)).isoformat()', script)

    def test_publisher_admin_is_separate_and_disabled_by_default_on_customer_builds(self):
        settings = (ROOT / "config" / "settings.py").read_text(encoding="utf-8")
        urls = (ROOT / "config" / "urls.py").read_text(encoding="utf-8")
        admin = (ROOT / "core" / "publisher_admin.py").read_text(encoding="utf-8")
        issuer = (ROOT / "core" / "license_issuer.py").read_text(encoding="utf-8")
        self.assertIn('KRAMO_LICENSE_PUBLISHER_ENABLED = os.environ.get("KRAMO_LICENSE_PUBLISHER_ENABLED", "0") == "1"', settings)
        self.assertIn('KRAMO_LICENSE_PRIVATE_KEY_FILE = os.environ.get("KRAMO_LICENSE_PRIVATE_KEY_FILE", "")', settings)
        self.assertIn('path("publisher/", publisher_admin_site.urls)', urls)
        self.assertIn("request.user.is_superuser", admin)
        self.assertIn("signing_configuration_ready()", admin)
        self.assertIn("if change:", admin)
        self.assertIn("Only internal notes can change", admin)
        self.assertIn("Закритий ключ має зберігатися поза каталогом програми.", issuer)


class WindowsDeploymentAssetsTests(SimpleTestCase):
    def test_windows_bundle_contains_embedded_runtime_and_service_assets(self):
        deploy = ROOT / "deploy" / "windows"
        for relative in (
            "build.ps1", "service.xml", "install.ps1", "uninstall.ps1",
            "Kramo.iss", "README.md", "diagnose.ps1", "license-config.json",
        ):
            with self.subTest(asset=relative):
                self.assertTrue((deploy / relative).is_file())
        build = (deploy / "build.ps1").read_text(encoding="utf-8")
        service = (deploy / "service.xml").read_text(encoding="utf-8")
        installer = (deploy / "install.ps1").read_text(encoding="utf-8")
        self.assertIn("python-embed.zip", build)
        self.assertIn("python312._pth", build)
        self.assertIn("'scripts'", build)
        self.assertIn("scripts\\verify_release.py", build)
        self.assertIn("publisher-only key and signing CLIs stay out of customer installs", build)
        self.assertIn("pip install", build)
        self.assertIn("manage.py serve", service)
        self.assertIn("--host=127.0.0.1", service)
        self.assertIn("--port=8000", service)
        self.assertIn("KramoService.exe", installer)
        self.assertIn("[Guid]::NewGuid().ToString('N')", installer)
        self.assertIn("$Secret = [string]::Concat(", installer)
        self.assertNotIn("RandomNumberGenerator]::GetBytes(64)", installer)
        self.assertIn("diagnose.ps1", build)
        diagnostic = (deploy / "diagnose.ps1").read_text(encoding="utf-8")
        self.assertIn("KramoLocalCRM", diagnostic)
        self.assertIn("Kramo-diagnostic.txt", diagnostic)
        self.assertIn("Get-WinEvent", diagnostic)
        self.assertIn("Waitress import", diagnostic)
        self.assertIn("__DJANGO_SECRET_KEY__", service)
        self.assertIn("$env:AUTOZAPAZ_DATA_DIR = Join-Path $Data 'data'", installer)
        self.assertIn("Show-KramoServiceDiagnostics", installer)
        self.assertIn("Start-Transcript", installer)
        self.assertIn("KRAMO CRM | ІНСТАЛЯЦІЯ ТА ПЕРЕВІРКА СЛУЖБИ", installer)
        self.assertIn("Write-Progress -Activity", installer)
        self.assertIn("[6/6] Запуск служби", installer)
        self.assertIn("Push-Location $ServiceHome", installer)
        self.assertIn("WinSW service registration failed", installer)
        self.assertIn("Get-Service -Name $ServiceName", installer)
        self.assertIn("$ExistingService = Get-Service -Name $ServiceName", installer)
        self.assertIn("if ($ExistingService) {", installer)
        upgrade_lookup = installer.index("$ExistingService = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue", 5000)
        upgrade_guard = installer.index("if ($ExistingService) {", upgrade_lookup)
        upgrade_uninstall = installer.index("& $ServiceExe uninstall", upgrade_guard)
        self.assertLess(upgrade_lookup, upgrade_guard)
        self.assertLess(upgrade_guard, upgrade_uninstall)
        self.assertIn("if ($ServiceRegistrationAttempted)", installer[:upgrade_lookup])
        self.assertIn("Start-Transcript", installer)
        license_config = (deploy / "license-config.json").read_text(encoding="utf-8")
        self.assertIn('"public_key"', license_config)
        self.assertIn("$env:KRAMO_LICENSE_PUBLIC_KEY", build)
        self.assertIn("KRAMO_LICENSE_PUBLIC_KEY_SHA256", build)
        self.assertIn("Publisher key pin mismatch", build)
        self.assertIn("verify_beta_license_config.py", build)
        self.assertIn("'website'", build)
        self.assertIn("if (-not $LicensePublicKey", build)
        self.assertIn("license-config.json", build)
        django_settings = (ROOT / "config" / "settings.py").read_text(encoding="utf-8")
        self.assertIn('BASE_DIR.parent / "license-config.json"', django_settings)
        self.assertIn('KRAMO_BETA_LICENSE_TOKEN = _license_config.get("beta_token", "")', django_settings)
        self.assertIn("$StagedLicenseConfig = Join-Path $Stage 'license-config.json'", build)
        self.assertIn("Staged license-config.json does not match", build)
        self.assertIn("root license-config.json and install.ps1 verified", build)
        self.assertIn("__LICENSE_PUBLIC_KEY__", service)
        self.assertIn('AUTOZAPAZ_REQUIRE_LICENSE=1', installer)
        self.assertIn("$env:AUTOZAPAZ_REQUIRE_LICENSE = '1'", installer)
        self.assertIn("AUTOZAPAZ_LICENSE_PUBLIC_KEY=$LicensePublicKey", installer)
        self.assertIn("Publisher Ed25519 public key is not configured", installer)
        self.assertIn("Refusing an unsafe key replacement", installer)
        self.assertIn("Installed SHA-256:", installer)
        self.assertIn("installer SHA-256:", installer)
        workflow = (ROOT / ".github" / "workflows" / "windows-package.yml").read_text(encoding="utf-8")
        self.assertIn("create_ci_license_credentials.py", workflow)
        self.assertIn("vars.KRAMO_LICENSE_PUBLIC_KEY_SHA256", workflow)
        self.assertIn("refs/tags/kramo-v", workflow)
        self.assertIn("Invoke-KramoIcacls 'protect environment file and grant SYSTEM/Administrators'", installer)
        self.assertIn("/inheritance:r", installer)
        self.assertIn("/grant:r", installer)
        self.assertIn("*S-1-5-18:F", installer)
        self.assertIn("*S-1-5-32-544:F", installer)
        self.assertIn("ACL FAILURE | Step=", installer)
        self.assertIn("ScriptLineNumber", installer)
        self.assertIn("ScriptStackTrace", installer)
        self.assertIn("Invoke-KramoWinSW 'install'", installer)
        self.assertIn("service-install.log", installer)
        self.assertIn("Windows SCM confirms service registration", installer)
        self.assertIn("Get-CimInstance -ClassName Win32_Service", installer)
        self.assertIn("install-console.log", installer)
        self.assertIn('<env name="AUTOZAPAZ_REQUIRE_LICENSE" value="1"/>', service)
        self.assertIn('<env name="AUTOZAPAZ_LICENSE_PUBLIC_KEY" value="__LICENSE_PUBLIC_KEY__"/>', service)

        self.assertIn("Kramo service did not pass the local HTTP health check", installer)
        self.assertIn("Saved previous service configuration for rollback", installer)
        self.assertIn("Previous SQLite database snapshot restored", installer)
        self.assertIn("$PreviousDatabaseBackup", installer)
        self.assertIn("if ($HadExistingService -and (Test-Path -LiteralPath $PreviousServiceConfig))", installer)
        self.assertIn("preinstall-", installer)
        self.assertIn("$ServiceRegistrationAttempted", installer)
        self.assertIn("Start-Service -Name $ServiceName -ErrorAction Stop", installer)
        desktop_project = deploy / "desktop" / "Kramo.Desktop.csproj"
        desktop_program = deploy / "desktop" / "Program.cs"
        self.assertTrue(desktop_project.is_file())
        self.assertTrue(desktop_program.is_file())
        self.assertIn("dotnet publish", build)
        self.assertIn("Kramo.Desktop.exe", build)
        installer_ui = (deploy / "Kramo.iss").read_text(encoding="utf-8")
        self.assertIn("CreateOutputMsgPage(wpWelcome", installer_ui)
        self.assertIn("install.log", installer_ui)
        self.assertIn("CurStep = ssPostInstall", installer_ui)
        self.assertIn("ExpandConstant('{sys}\\WindowsPowerShell\\v1.0\\powershell.exe')", installer_ui)
        self.assertIn("install.ps1", installer_ui)
        self.assertIn("install-console.log", installer_ui)
        self.assertIn("RaiseException('Встановлення Kramo завершилося з помилкою", installer_ui)
        self.assertIn("install.log", installer_ui)
        self.assertIn("Flags: postinstall nowait skipifsilent", installer_ui)
        self.assertNotIn('Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\\install.ps1"""', installer_ui)
        self.assertIn('Filename: "{app}\\desktop\\Kramo.Desktop.exe"', installer_ui)

    def test_windows_service_is_not_exposed_to_lan_and_data_is_separate(self):
        service = (ROOT / "deploy" / "windows" / "service.xml").read_text(encoding="utf-8")
        installer = (ROOT / "deploy" / "windows" / "uninstall.ps1").read_text(encoding="utf-8")
        self.assertIn("manage.py serve", service)
        self.assertIn("--host=127.0.0.1", service)
        self.assertIn("--port=8000", service)
        self.assertIn("__DATA_DIR__", service)
        self.assertIn("if($RemoveBusinessData)", installer)
        self.assertIn("Business data is preserved", installer)


    def test_windows_installer_stops_existing_service_before_overwriting_program_files(self):
        installer = (ROOT / "deploy" / "windows" / "Kramo.iss").read_text(encoding="utf-8")
        install_script = (ROOT / "deploy" / "windows" / "install.ps1").read_text(encoding="utf-8")
        prepare = installer.index("function PrepareToInstall")
        stop = installer.index("Stop-Service -Name KramoLocalCRM", prepare)
        wait = installer.index("WaitForStatus(''Stopped''", stop)
        files_started = installer.index("if CurStep = ssInstall then", wait)
        restart = installer.index("procedure DeinitializeSetup", files_started)
        self.assertLess(prepare, stop)
        self.assertLess(stop, wait)
        self.assertLess(wait, files_started)
        self.assertIn("ServiceMayNeedRestart and not InstallFilesStarted and not SetupCompleted", installer)
        self.assertIn("Start-Service -Name KramoLocalCRM", installer[restart:])
        self.assertIn("ExpandConstant('{sys}\\WindowsPowerShell\\v1.0\\powershell.exe')", installer)
        self.assertIn("if ($ExistingService.Status -ne 'Stopped')", install_script)
        self.assertIn("WaitForStatus('Stopped'", install_script)
        self.assertIn("Stop-Service -Name $ServiceName -Force -ErrorAction Stop", install_script)
        self.assertIn("updater.json", install_script)


    def test_windows_uninstall_aborts_before_removing_program_when_service_cleanup_fails(self):
        deploy = ROOT / "deploy" / "windows"
        installer = (deploy / "Kramo.iss").read_text(encoding="utf-8")
        uninstall = (deploy / "uninstall.ps1").read_text(encoding="utf-8")
        initialize = installer.index("function InitializeUninstall")
        prepare = installer.index("function PrepareToInstall")
        hook = installer[initialize:prepare]
        self.assertIn("Exec(PowerShell, Parameters", hook)
        self.assertIn("Result := ResultCode = 0", hook)
        self.assertIn("if not Result then", hook)
        self.assertIn("uninstall.ps1", hook)
        self.assertNotIn("[UninstallRun]", installer)
        stop = uninstall.index("Stop-Service -Name $ServiceName")
        wait = uninstall.index("WaitForStatus('Stopped'", stop)
        unregister = uninstall.index("& $ServiceExe uninstall", wait)
        cleanup = uninstall.index("Remove-Item -LiteralPath $ServiceHome", unregister)
        self.assertLess(stop, wait)
        self.assertLess(wait, unregister)
        self.assertLess(unregister, cleanup)
        self.assertIn("Start-Service -Name $ServiceName -ErrorAction Stop", uninstall)
        self.assertIn("service wrapper is missing; refusing to remove installed files", uninstall)
        self.assertIn("Kramo service is still registered; refusing to remove installed files", uninstall)
        self.assertIn("if($RemoveBusinessData)", uninstall)
        self.assertIn("Business data is preserved", uninstall)


class StandaloneWebsiteBundleTests(SimpleTestCase):
    def test_customer_site_is_static_and_has_no_crm_runtime_dependencies(self):
        website = ROOT / "website"
        page = (website / "index.html").read_text(encoding="utf-8")
        stylesheet = (website / "assets" / "site.css").read_text(encoding="utf-8")

        self.assertNotIn("{%", page)
        self.assertNotIn("{{", page)
        self.assertNotIn("../core", page)
        self.assertIn('href="/public/terms/"', page)
        self.assertIn('href="/public/privacy/"', page)
        self.assertIn('href="/purchase/"', page)
        self.assertIn('href="/contact/"', page)
        self.assertNotIn("<script", page.lower())
        self.assertNotIn("fetch(", page.lower())
        self.assertIn('href="./assets/site.css"', page)
        self.assertIn('href="./assets/favicon.svg"', page)
        self.assertIn('src="./assets/brand.svg"', page)
        self.assertNotIn("http://", stylesheet.lower())
        self.assertNotIn("https://", stylesheet.lower())
        for asset in ("site.css", "brand.svg", "favicon.svg"):
            with self.subTest(asset=asset):
                self.assertTrue((website / "assets" / asset).is_file())


class WindowsUpdaterTests(SimpleTestCase):
    def test_windows_updater_requires_confirmation_and_stable_signed_release(self):
        deploy = ROOT / "deploy" / "windows"
        script = (deploy / "update.ps1").read_text(encoding="utf-8")
        build = (deploy / "build.ps1").read_text(encoding="utf-8")
        self.assertIn("update.ps1", build)
        self.assertIn("AUTOZAPAZ_RELEASE_PUBLIC_KEY", script)
        self.assertIn("verify_release.py", script)
        self.assertIn("--minimum-sequence", script)
        self.assertIn("--print-sequence", script)
        self.assertIn("Введіть ТАК для підтвердження", script)
        self.assertIn("Клієнт відклав оновлення", script)
        self.assertIn("save_backup", script)
        self.assertIn("verify_backup", script)
        self.assertIn("migrate --noinput", script)
        self.assertIn("manage.py') check", script)
        self.assertIn("Test-LocalHealth", script)
        self.assertIn("Restore-ProgramFiles", script)
        self.assertIn("Restore-CustomerData", script)
        self.assertIn("release-manifest.json", script)
        self.assertIn("release-manifest.sig", script)
        self.assertIn("$OldPaths[$name] = $old", script)
        self.assertIn("update-state.json", script)
        self.assertIn("Потрібна діагностика; повторний запуск заблоковано", script)
        self.assertIn("stable-реліз", script)
        self.assertNotIn("beta", script.lower())

    def test_windows_updater_stops_writer_before_backup_and_switching_files(self):
        script = (ROOT / "deploy" / "windows" / "update.ps1").read_text(encoding="utf-8")
        backup = script.index("save_backup")
        verify = script.index("verify_backup")
        stop = script.index("Stop-Service -Name $ServiceName -Force")
        switch = script.index("$Switched = $true")
        migrate = script.index("migrate --noinput")
        health = script.index("if (-not (Test-LocalHealth))")
        self.assertLess(stop, backup)
        self.assertLess(backup, verify)
        self.assertLess(verify, switch)
        self.assertLess(switch, migrate)
        self.assertLess(migrate, health)
        self.assertIn("не пройшла локальний HTTP health-check", script)


    def test_windows_updater_prepares_and_cleans_isolated_rollback_tree(self):
        script = (ROOT / "deploy" / "windows" / "update.ps1").read_text(encoding="utf-8")
        verified = script.index("verify_backup $BackupPath")
        prepared = script.index("Invoke-BackupRestore $BackupPath $RestoreDirectory")
        switched = script.index("$Switched = $true")
        self.assertLess(verified, prepared)
        self.assertLess(prepared, switched)
        restore_function = script[script.index("function Restore-CustomerData"):script.index("function Restore-ProgramFiles")]
        self.assertNotIn("Invoke-BackupRestore", restore_function)
        self.assertIn("rollback_ready", script)
        success_cleanup = script.index("Remove-Item -LiteralPath $RestoreDirectory -Recurse -Force", script.index("$state.phase = 'healthy'"))
        state_cleanup = script.index("Remove-Item -LiteralPath $StateFile -Force", success_cleanup)
        self.assertLess(success_cleanup, state_cleanup)
        catch = script[script.index("catch {", script.index("$state.phase = 'healthy'")):]
        self.assertIn("Стара версія не пройшла health-check після скасування оновлення", catch)
        self.assertIn("Попередня версія не пройшла health-check після відкату", catch)

    def test_windows_updater_never_deletes_a_preexisting_recovery_journal(self):
        script = (ROOT / "deploy" / "windows" / "update.ps1").read_text(encoding="utf-8")
        stale_check = script.index("if (Test-Path -LiteralPath $StateFile)")
        stale_error = script.index("Потрібна діагностика; повторний запуск заблоковано", stale_check)
        state_create = script.index("$StateCreated = $true")
        catch = script.index("catch {", state_create)
        self.assertLess(stale_check, stale_error)
        self.assertLess(stale_error, state_create)
        self.assertIn("$StateCreated = $false", script)
        self.assertEqual(script.count("if ($StateCreated -and (Test-Path -LiteralPath $StateFile))"), 3)
        self.assertNotIn("if (Test-Path -LiteralPath $StateFile) { Remove-Item -LiteralPath $StateFile -Force }", script)
        self.assertIn("if ($StateCreated -and (Test-Path -LiteralPath $StateFile))", script[catch:])

    def test_windows_updater_serializes_processes_and_writes_journal_atomically(self):
        script = (ROOT / "deploy" / "windows" / "update.ps1").read_text(encoding="utf-8")
        self.assertIn("[IO.File]::Open($LockFile, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)", script)
        self.assertIn("Інший процес оновлення вже працює", script)
        self.assertIn("function Write-UpdateState", script)
        self.assertIn("[IO.File]::Replace($temporaryState, $StateFile, $null)", script)
        self.assertIn("[IO.File]::Move($temporaryState, $StateFile)", script)
        self.assertIn("if ($UpdateLock) { $UpdateLock.Dispose() }", script)
        self.assertNotIn("Set-Content -LiteralPath $StateFile", script)
        self.assertGreaterEqual(script.count("Write-UpdateState $state"), 4)

    def test_windows_updater_journals_exact_staged_paths_before_first_live_switch(self):
        script = (ROOT / "deploy" / "windows" / "update.ps1").read_text(encoding="utf-8")
        journal = script.index("$state.old_paths = $OldPaths")
        journal_write = script.index("Write-UpdateState $state", journal)
        switch_flag = script.index("$Switched = $true", journal_write)
        first_live_move = script.index("Move-Item -LiteralPath $live -Destination $failed", switch_flag)
        self.assertLess(journal, journal_write)
        self.assertLess(journal_write, switch_flag)
        self.assertLess(switch_flag, first_live_move)
        staged_journal = script[journal:journal_write]
        self.assertIn("$state.new_paths = $NewPaths", staged_journal)
        self.assertIn("$state.phase = 'files_staged'", staged_journal)
        self.assertIn("function Write-UpdateState", script)
        self.assertIn("ConvertTo-Json -InputObject $UpdateState -Depth 8", script[script.index("function Write-UpdateState"):journal])

    def test_windows_updater_does_not_rollback_healthy_release_when_cleanup_fails(self):
        script = (ROOT / "deploy" / "windows" / "update.ps1").read_text(encoding="utf-8")
        self.assertIn("$UpdateCommitted = $false", script)
        health = script.index("if (-not (Test-LocalHealth)) { Stop-WithError 'Нова версія")
        committed = script.index("$UpdateCommitted = $true", health)
        cleanup = script.index("Remove-Item -LiteralPath $RestoreDirectory -Recurse -Force", committed)
        catch = script.index("catch {", cleanup)
        committed_guard = script.index("if ($UpdateCommitted)", catch)
        stop_service = script.index("Stop-Service -Name $ServiceName -Force", committed_guard)
        self.assertLess(health, committed)
        self.assertLess(committed, cleanup)
        self.assertLess(committed_guard, stop_service)
        recovery_guard = script[committed_guard:stop_service]
        self.assertIn("Журнал залишено", recovery_guard)
        self.assertIn("Служба залишена працювати", recovery_guard)
        self.assertNotIn("Restore-CustomerData", recovery_guard)
        self.assertNotIn("Remove-Item -LiteralPath $StateFile", recovery_guard)

class WindowsDesktopUpdateFeedTests(SimpleTestCase):
    def test_desktop_exposes_only_https_stable_feed_updates(self):
        desktop = ROOT / "deploy" / "windows" / "desktop" / "Program.cs"
        source = desktop.read_text(encoding="utf-8")
        self.assertIn("CheckForUpdatesAsync(false)", source)
        self.assertIn("6 * 60 * 60 * 1000", source)
        self.assertIn("Перевірити оновлення", source)
        self.assertIn("Завантажити та встановити", source)
        self.assertIn("Пізніше", source)
        self.assertIn('feed.channel != "stable"', source)
        self.assertIn("Uri.UriSchemeHttps", source)
        self.assertIn("package_sha256", source)
        self.assertIn("SHA256.HashDataAsync", source)
        self.assertIn("ExtractSafe", source)
        self.assertIn('Verb = "runas"', source)
        self.assertIn("ReadInstalledSequence", source)
        self.assertIn("VerifyDownloadedRelease", source)
        self.assertIn("завершіть активні продажі", source)
        self.assertIn('info.ArgumentList.Add("--version")', source)
        self.assertIn('info.ArgumentList.Add("--minimum-sequence")', source)

    def test_updater_feed_configuration_is_persisted_and_not_overwritten(self):
        config_path = ROOT / "deploy" / "windows" / "update-config.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        self.assertEqual(set(config), {"feed_url", "public_key"})
        install = (ROOT / "deploy" / "windows" / "install.ps1").read_text(encoding="utf-8")
        build = (ROOT / "deploy" / "windows" / "build.ps1").read_text(encoding="utf-8")
        updater = (ROOT / "deploy" / "windows" / "update.ps1").read_text(encoding="utf-8")
        self.assertIn("update-config.json", build)
        self.assertIn("if (-not (Test-Path -LiteralPath $UpdateConfig)) {", install)
        self.assertIn("updater.json", updater)
        self.assertIn("AUTOZAPAZ_RELEASE_PUBLIC_KEY", updater)
        self.assertIn("BuiltinUsersSid", install)


class StableUpdateFeedPublisherTests(SimpleTestCase):
    def test_feed_builder_uses_signed_stable_release_and_https_package_url(self):
        script = (ROOT / "scripts" / "build_update_feed.py").read_text(encoding="utf-8")
        compile(script, "scripts/build_update_feed.py", "exec")
        self.assertIn("verify_release(args.release, args.public_key)", script)
        self.assertIn('"channel": "stable"', script)
        self.assertIn('"release_sequence": sequence', script)
        self.assertIn('"package_sha256": digest', script)
        self.assertIn('"package_size": size', script)
        self.assertIn('parsed_url.scheme != "https"', script)
        self.assertIn("os.replace(temporary, output)", script)
        self.assertIn("stable feed requires a signed release sequence", script)
        self.assertIn("desktop/Kramo.Desktop.exe", script)
        self.assertIn("release-manifest", (ROOT / "scripts" / "verify_release.py").read_text(encoding="utf-8"))


class WindowsUpdaterOperationalPreflightTests(SimpleTestCase):
    def test_operational_preflight_runs_after_service_stop_and_before_backup(self):
        script = (ROOT / "deploy" / "windows" / "update.ps1").read_text(encoding="utf-8")
        stop = script.index("Stop-Service -Name $ServiceName -Force")
        preflight = script.index("kramo_update_preflight")
        backup = script.index("save_backup")
        self.assertLess(stop, preflight)
        self.assertLess(preflight, backup)
        self.assertIn("if ($LASTEXITCODE -ne 0)", script[preflight:backup])
        self.assertIn("завершіть операції та повторіть оновлення", script[preflight:backup])

    def test_preflight_command_checks_all_known_open_operational_workflows(self):
        command = (ROOT / "core" / "management" / "commands" / "kramo_update_preflight.py").read_text(encoding="utf-8")
        for expected in (
            "closed_at__isnull=True",
            "status=Sale.HELD",
            "SaleItem.ORDERED",
            "SaleItem.ARRIVED",
            "PurchaseOrder.SENT",
            "PurchaseOrder.CONFIRMED",
            "PurchaseOrder.PARTIAL",
            'refund_method="pending"',
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, command)
        self.assertIn("companies.count() != 1", command)


class WindowsMigrationPackagingTests(SimpleTestCase):
    def test_windows_build_includes_safe_sqlite_migration_preflight(self):
        build = (ROOT / "deploy/windows/build.ps1").read_text(encoding="utf-8")
        self.assertIn("scripts\\prepare_sqlite_migration.py", build)
        self.assertIn("scripts\\verify_release.py", build)

    def test_windows_build_sets_django_settings_for_bundled_static_collection(self):
        build = (ROOT / "deploy/windows/build.ps1").read_text(encoding="utf-8")
        settings_assignment = "$env:DJANGO_SETTINGS_MODULE = 'config.settings'"
        debug_assignment = "$env:DJANGO_DEBUG = '1'"
        collectstatic = "manage.py') collectstatic --noinput"
        self.assertIn(settings_assignment, build)
        self.assertIn(debug_assignment, build)
        self.assertLess(build.index(settings_assignment), build.index(debug_assignment))
        self.assertLess(build.index(debug_assignment), build.index(collectstatic))

    def test_inno_setup_paths_resolve_from_staged_tools_directory(self):
        setup_script = (ROOT / "deploy/windows/Kramo.iss").read_text(encoding="utf-8")
        self.assertIn('AddBackslash(SourcePath) + "..\\Kramo"', setup_script)
        self.assertIn("OutputDir=..\\installer", setup_script)
        self.assertIn('SetupIconFile="{#PayloadDir}\\assets\\kramo-mark.ico"', setup_script)


class LanHttpsDeploymentTests(SimpleTestCase):
    def test_reverse_proxy_headers_are_trusted_only_when_explicitly_enabled(self):
        settings = (ROOT / "config/settings.py").read_text(encoding="utf-8")
        self.assertIn('KRAMO_TRUST_PROXY_HEADERS = os.environ.get("KRAMO_TRUST_PROXY_HEADERS", "0") == "1"', settings)
        self.assertIn('SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")', settings)
        self.assertIn('AUTOZAPAZ_SECURE_COOKIES=1 is required', settings)
        self.assertIn('SECURE_SSL_REDIRECT = True', settings)
        self.assertIn('HSTS requires KRAMO_TRUST_PROXY_HEADERS=1', settings)

    def test_caddy_example_terminates_tls_and_proxies_only_to_loopback(self):
        caddyfile = (ROOT / "deploy/windows/Caddyfile.lan.example").read_text(encoding="utf-8")
        self.assertIn("tls internal", caddyfile)
        self.assertIn("reverse_proxy 127.0.0.1:8000", caddyfile)
        self.assertNotIn("0.0.0.0:8000", caddyfile)

    def test_firewall_helper_is_private_subnet_scoped_and_https_only(self):
        script = (ROOT / "deploy/windows/configure-lan-firewall.ps1").read_text(encoding="utf-8")
        self.assertIn("RFC1918 private LAN subnets", script)
        self.assertIn("-Profile Private", script)
        self.assertIn("-LocalPort 443", script)
        self.assertIn("-RemoteAddress $LanSubnet", script)
        self.assertIn("-Program $caddy.Source", script)
        self.assertIn("No rules were opened for Waitress (8000) or PostgreSQL (5432)", script)

    def test_windows_build_stages_lan_https_configuration_assets(self):
        build = (ROOT / "deploy/windows/build.ps1").read_text(encoding="utf-8")
        self.assertIn("configure-lan-firewall.ps1", build)
        self.assertIn("Caddyfile.lan.example", build)


class WindowsLanServiceConfigurationTests(SimpleTestCase):
    def test_service_xml_passes_proxy_security_configuration(self):
        service = (ROOT / "deploy/windows/service.xml").read_text(encoding="utf-8")
        for token in (
            "__DJANGO_ALLOWED_HOSTS__",
            "__DJANGO_CSRF_TRUSTED_ORIGINS__",
            "__AUTOZAPAZ_SECURE_COOKIES__",
            "__KRAMO_TRUST_PROXY_HEADERS__",
            "__KRAMO_HSTS_SECONDS__",
        ):
            self.assertIn(token, service)

    def test_installer_requires_secure_cookie_and_https_origin_before_proxy_enablement(self):
        installer = (ROOT / "deploy/windows/install.ps1").read_text(encoding="utf-8")
        self.assertIn("KRAMO_TRUST_PROXY_HEADERS must be 0 or 1", installer)
        self.assertIn("HTTPS reverse proxy requires AUTOZAPAZ_SECURE_COOKIES=1", installer)
        self.assertIn("Set DJANGO_ALLOWED_HOSTS to the LAN hostname", installer)
        self.assertIn("Set DJANGO_CSRF_TRUSTED_ORIGINS to the HTTPS LAN origin", installer)
        self.assertIn("'__KRAMO_TRUST_PROXY_HEADERS__' = $TrustProxy", installer)
        self.assertIn("$env:KRAMO_TRUST_PROXY_HEADERS = $TrustProxy", installer)


class DesktopLanEndpointTests(SimpleTestCase):
    def test_installer_writes_non_secret_desktop_url_with_read_only_user_access(self):
        installer = (ROOT / "deploy/windows/install.ps1").read_text(encoding="utf-8")
        self.assertIn("'KRAMO_DESKTOP_URL' = 'http://127.0.0.1:8000/'", installer)
        self.assertIn("KRAMO_DESKTOP_URL must use HTTPS", installer)
        self.assertIn("$DesktopConfig = Join-Path $Root 'desktop.json'", installer)
        self.assertIn("$BuiltinUsersSid = 'S-1-5-32-545'", installer)
        self.assertIn("Invoke-KramoIcacls 'grant Builtin Users read access to updater config'", installer)
        self.assertIn("'__KRAMO_TRUST_PROXY_HEADERS__' = $TrustProxy", installer)

    def test_desktop_shell_loads_configured_https_origin_and_keeps_external_navigation_outside_webview(self):
        desktop = (ROOT / "deploy/windows/desktop/Program.cs").read_text(encoding="utf-8")
        self.assertIn('Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "..", "desktop.json"))', desktop)
        self.assertIn('uri.Scheme == Uri.UriSchemeHttps && uri.IsDefaultPort', desktop)
        self.assertIn('uri.Host.Equals("127.0.0.1"', desktop)
        self.assertIn('target.Host.Equals(AppUri.Host, StringComparison.OrdinalIgnoreCase)', desktop)


class WindowsInstallerDiagnosticsTests(SimpleTestCase):
    def test_install_script_does_not_require_interactive_raw_ui_and_always_logs_failures(self):
        script = (ROOT / "deploy" / "windows" / "install.ps1").read_text(encoding="utf-8")
        self.assertIn("try { $Host.UI.RawUI.WindowTitle", script)
        self.assertIn("Transcript initialization failed", script)
        self.assertIn("function Write-KramoInstallFailure", script)
        self.assertIn("Write-KramoInstallFailure ($FailureMessage + \" | Location: \" + $FailureLocation + \" | Stack: \" + $FailureStack)", script)

    def test_windows_ci_prints_install_logs_before_failing_first_install(self):
        workflow = (ROOT / ".github" / "workflows" / "windows-package.yml").read_text(encoding="utf-8")
        failure = workflow.index("if ($FirstInstall.ExitCode -ne 0)")
        log_dump = workflow.index("Get-Content -LiteralPath $InstallLog -Tail 200", failure)
        transcript_dump = workflow.index("Get-Content -LiteralPath $TranscriptLog -Tail 250", failure)
        throw = workflow.index("throw \"First Kramo installation failed", failure)
        self.assertLess(failure, log_dump)
        self.assertLess(log_dump, transcript_dump)
        self.assertLess(transcript_dump, throw)


class WindowsInstallerTranscriptPathTests(SimpleTestCase):
    def test_ci_uses_normalized_programdata_transcript_paths(self):
        workflow = (ROOT / ".github" / "workflows" / "windows-package.yml").read_text(encoding="utf-8")
        self.assertIn("Join-Path (Join-Path $env:ProgramData 'Kramo') 'logs\\install.log'", workflow)
        self.assertIn("Join-Path (Join-Path $env:ProgramData 'Kramo') 'logs'", workflow)
        self.assertNotIn("'Kramo\\\\logs\\\\install.log'", workflow)
