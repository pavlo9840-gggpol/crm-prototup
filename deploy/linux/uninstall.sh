#!/usr/bin/env bash
set -Eeuo pipefail

INSTALL_ROOT="/opt/autozapaz"
DATA_DIR="/var/lib/autozapaz"
CONFIG_DIR="/etc/autozapaz"
SERVICE_FILE="/etc/systemd/system/autozapaz.service"
TRUSTED_VERIFIER_DIR="/usr/local/lib/autozapaz"
SERVICE="autozapaz.service"
SERVICE_USER="autozapaz"
PURGE_DATA=0

fail() { printf 'Помилка видалення АвтоЗапас: %s\n' "$*" >&2; exit 1; }

if [[ $# -gt 1 ]]; then fail "Використання: uninstall.sh [--purge-data]"; fi
if [[ $# -eq 1 ]]; then
    [[ "$1" == "--purge-data" ]] || fail "Невідомий параметр: $1"
    PURGE_DATA=1
fi
[[ "$(id -u)" -eq 0 ]] || fail "Запустіть від root: sudo bash deploy/linux/uninstall.sh"

# Refuse redirected paths before any service or filesystem mutation.
for directory in "$INSTALL_ROOT" "$TRUSTED_VERIFIER_DIR" "$DATA_DIR" "$CONFIG_DIR"; do
    if [[ -L "$directory" ]]; then fail "Каталог $directory є символічним посиланням; автоматичне видалення скасовано."; fi
    if [[ -e "$directory" && ! -d "$directory" ]]; then fail "Шлях $directory не є каталогом."; fi
done
if [[ -L "$SERVICE_FILE" ]]; then fail "Файл systemd unit є символічним посиланням; автоматичне видалення скасовано."; fi

command -v systemctl >/dev/null 2>&1 || fail "systemctl недоступний; неможливо перевірити/зупинити службу, файли не видалялися."
if systemctl cat "$SERVICE" >/dev/null 2>&1; then
    [[ -e "$SERVICE_FILE" ]] || fail "Служба існує поза керованим unit-файлом $SERVICE_FILE; автоматичне видалення програми скасовано."
fi
if [[ -e "$SERVICE_FILE" ]]; then
    systemctl stop "$SERVICE" || fail "Не вдалося зупинити службу; файли не видалялися."
    stopped=0
    for attempt in $(seq 1 30); do
        active_state="$(systemctl show --property=ActiveState --value "$SERVICE" 2>/dev/null || true)"
        if [[ "$active_state" == "inactive" || "$active_state" == "failed" || -z "$active_state" ]]; then
            stopped=1
            break
        fi
        sleep 1
    done
    [[ "$stopped" -eq 1 ]] || fail "Служба не перейшла у стан inactive; файли не видалялися."
    systemctl disable "$SERVICE" || fail "Не вдалося вимкнути автозапуск служби; файли не видалялися."
    rm -f -- "$SERVICE_FILE"
    systemctl daemon-reload || fail "Не вдалося оновити конфігурацію systemd; файли програми та дані збережено."
    load_state="$(systemctl show --property=LoadState --value "$SERVICE" 2>/dev/null || true)"
    [[ "$load_state" == "not-found" || -z "$load_state" ]] || fail "systemd усе ще бачить службу ($load_state); файли програми не видалялися."
fi
if [[ -d "$INSTALL_ROOT" ]]; then rm -rf --one-file-system -- "$INSTALL_ROOT"; fi
if [[ -d "$TRUSTED_VERIFIER_DIR" ]]; then rm -rf --one-file-system -- "$TRUSTED_VERIFIER_DIR"; fi

if [[ "$PURGE_DATA" -eq 1 ]]; then
    if [[ -d "$DATA_DIR" ]]; then rm -rf --one-file-system -- "$DATA_DIR"; fi
    if [[ -d "$CONFIG_DIR" ]]; then rm -rf --one-file-system -- "$CONFIG_DIR"; fi
    if id "$SERVICE_USER" >/dev/null 2>&1; then userdel "$SERVICE_USER" || fail "Програму видалено, але системного користувача $SERVICE_USER не вдалося видалити."; fi
    printf '\nАвтоЗапас видалено разом із конфігурацією, базою, медіафайлами та резервними копіями.\n'
else
    printf '\nПрограму АвтоЗапас та systemd-службу видалено.\n'
    printf 'Дані, конфігурація та системний користувач збережені:\n  %s\n  %s\n' "$DATA_DIR" "$CONFIG_DIR"
    printf 'Для повного видалення даних повторіть команду з --purge-data.\n'
fi
