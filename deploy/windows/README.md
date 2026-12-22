# Kramo — Windows x64 package

This folder builds a self-contained Windows x64 package. Customers do not install Python or Django manually.

## Інформативний інсталятор і відновлення після помилок

Майстер Inno Setup показує окрему сторінку перед встановленням: пояснює, що буде встановлено, де зберігаються робочі дані, як перевіряється ліцензія та де знайти журнал. Після копіювання файлів запускається PowerShell-сценарій у видимому вікні з шістьма підписаними етапами: перевірка пакета, ліцензії, підготовка служби й прав доступу, реєстрація служби, резервна копія/міграція бази та HTTP-перевірка готовності. Повний transcript записується в `%ProgramData%\Kramo\logs\install.log`.

Інсталяція тепер перевіряє код завершення PowerShell-сценарію: ненульовий код зупиняє майстер і показує шлях до журналу; запуск Desktop shell після невдалої інсталяції не виконується. Під час перевстановлення зберігається попередній XML служби. Для SQLite перед міграцією створюється окрема копія `db.sqlite3` у `%ProgramData%\Kramo\backups\preinstall-*.db.sqlite3`. Якщо оновлення не проходить, сценарій намагається прибрати невдалу реєстрацію, повернути попередній XML і SQLite-файл та запустити попередню службу. Успішна інсталяція зберігає резервну копію БД для ручного відновлення.

**Обмеження відновлення:** автоматичний знімок і відкат бази реалізовані для локальної SQLite. Для PostgreSQL потрібна окрема резервна копія засобами PostgreSQL перед оновленням; цей інсталятор не виконує автоматичний rollback PostgreSQL. Перед production-використанням обов'язково перевірити перше встановлення, перевстановлення, штучно перервану міграцію та відновлення на чистій Windows 10/11.

The build script stages the official CPython 3.12 embeddable runtime, installs the app dependencies into it, runs collectstatic and smoke imports, then adds the pinned WinSW service wrapper. The GitHub Actions workflow compiles the Inno Setup installer and uploads a temporary artifact.

The service listens only on 127.0.0.1:8000 and starts through the project's tested `manage.py serve` command. The installer includes a self-contained .NET 8 WinForms desktop shell with Microsoft Edge WebView2: users launch Kramo from the Start menu or desktop shortcut in a normal application window, without browser tabs or an address bar. During reinstall, Inno Setup first stops the existing KramoLocalCRM service and waits for the stopped state before replacing application/runtime files. If setup is cancelled before file replacement begins, it attempts to restart the previous service. The persistent ProgramData database, media, backups, environment file and existing stable-feed configuration are preserved. WebView2 Evergreen Runtime must be present on Windows; the desktop shell shows a clear installation prompt if it is missing. Application files and the embedded Python runtime are installed below Program Files; the database, media, backups and logs are intended to live below %ProgramData%\\Kramo. The installer writes a transcript to `%ProgramData%\\Kramo\\logs\\install.log`, verifies that Windows actually registered `KramoLocalCRM`, and shows the PowerShell installation output. Before Inno Setup removes installed program files, its uninstall preflight runs `uninstall.ps1` and requires successful service stop and service unregistration; if cleanup fails, uninstall is cancelled and the existing service is restarted when possible. The service wrapper is removed from ProgramData only after successful unregistration. Uninstall preserves the database, media, backups, environment and update configuration; business data is removed only by an explicit `-RemoveBusinessData` invocation of the script.

## Бета-ліцензії та адмін-панель видавця

Windows-інсталятор тепер працює лише з обов'язковою перевіркою ліцензії. Під час збірки передайте відкритий Ed25519-ключ через змінну середовища `KRAMO_LICENSE_PUBLIC_KEY`; він потрапить у клієнтський пакет як відкритий ключ. Якщо ключ не заданий або має неправильний формат, build script зупиняється й не створює клієнтський пакет; інсталятор також перевіряє конфігурацію повторно перед встановленням. Це навмисний fail-closed захист: бета-збірка без налаштованого видавця не повинна ставати безстроковою безплатною версією.

Згенерувати пару ключів можна один раз на захищеному комп'ютері видавця:

```powershell
python scripts/generate_license_keys.py --private-output C:\secure\kramo-license-private.pem --public-output C:\secure\kramo-license-public.txt
$env:KRAMO_LICENSE_PUBLIC_KEY = (Get-Content C:\secure\kramo-license-public.txt -Raw).Trim()
./deploy/windows/build.ps1 -AppVersion '0.1.6'
```

Закритий ключ шифрується паролем і не повинен потрапляти в Git, клієнтський інсталятор або комп'ютер клієнта. Публічний ключ не є секретом. Повторна інсталяція з іншим публічним ключем зупиняється, щоб не змінити довіру до видавця непомітно.

Для видачі ключів додано окрему адмін-панель видавця за адресою `/publisher/`. Вона доступна лише суперкористувачу на сервері, де явно ввімкнено `KRAMO_LICENSE_PUBLISHER_ENABLED=1`, налаштовано `AUTOZAPAZ_LICENSE_PUBLIC_KEY`, `KRAMO_LICENSE_PRIVATE_KEY_FILE` і секрет `KRAMO_LICENSE_KEY_PASSWORD`. Файл закритого ключа має бути поза каталогом програми; на Linux — права `0600`. На клієнтській інсталяції режим видавця за замовчуванням вимкнений, а приватного ключа немає.

У панелі адміністратор вводить назву бізнесу та UUID інсталяції з екрана активації, обирає тариф, кількість користувачів/робочих місць і дату завершення платної ліцензії. Тестовий термін — 20 днів від першої активації. Кожен ключ прив'язаний до конкретної інсталяції та має підпис; платна ліцензія має обов'язкову дату завершення. Для продовження видається новий ключ; історія попередніх видач зберігається. Уже підписаний офлайн-ключ неможливо миттєво відкликати на комп'ютері, який не підключається до сервера; він перестає працювати після своєї дати завершення. Для негайного дистанційного блокування знадобиться окремий онлайн-контроль ліцензій.

Після налаштування видавця створіть суперкористувача на окремому сервері, відкрийте `/publisher/`, створіть ліцензію та передайте отриманий ключ клієнту окремо від інсталятора. Не розміщуйте приватний ключ на сервері клієнтської програми.

This is an initial packaging scaffold, not yet a production release. Before distributing it, the Windows build must pass and a clean Windows 10/11 acceptance test must verify first run, licensing, backup/restore, update/rollback and uninstall. SQLite remains single-PC only; no LAN access is supported.

## Windows updater — first controlled installation engine

update.ps1 is included in the installed program folder. It accepts a previously downloaded and extracted signed release payload (the complete Kramo staging directory produced by build.ps1), not an arbitrary installer:

```powershell
cd "$env:ProgramFiles\Kramo"
.\update.ps1 -ReleaseDirectory "C:\Users\Public\Downloads\Kramo"
```

The updater:
- requires Administrator privileges and explicit client confirmation (ТАК); declining exits without changing files;
- verifies the Ed25519 signature, SHA-256 hashes, stable channel and monotonically increasing release sequence using the verifier from the trusted installed copy;
- refuses unsigned initial installations, downgrade/replay, incomplete payloads and a stale update journal;
- writes the exact previous and staged paths into the durable update journal before the first live directory rename; if power is lost during the switch, recovery can identify the intended old/new paths from the journal instead of relying on timestamp guesses;
- holds an exclusive OS file lock for the entire update and replaces journal JSON atomically through a same-volume temporary file, preventing concurrent updater runs and reducing the risk of a truncated recovery journal after interruption;
- refuses a pre-existing recovery journal without deleting or modifying it; cleanup is allowed only for a journal created by the current updater process after successful recovery;
- enters maintenance mode by stopping the local writer, runs `manage.py kramo_update_preflight`, and only then creates and verifies a consistent SQLite + media backup; open shifts, held sales, supplier-fulfilment items, unfinished supplier orders, pending refunds, or an ambiguous store setup abort the update before backup;
- fully extracts the verified backup into a new isolated rollback directory **before** staging or switching installed program files, so rollback does not depend on first-time ZIP extraction during a failure;
- stages new app, embedded runtime and desktop files, records an update journal, runs migrations, Django checks and a local HTTP health-check; removes the temporary extracted rollback tree only after the new version passes health-check (the ZIP backup is retained);
- on failure, stops the service, restores the previous program directories and restores database/media from the already-prepared isolated tree; it restarts the previous service only after rollback and checks its local HTTP health. If recovery itself fails, it leaves the service stopped and retains diagnostics and recovery material.
- after the new service passes its local HTTP health-check, the release is committed. If deleting temporary rollback files or clearing the update journal then fails, the updater does **not** roll back a healthy installation or stop its service; it leaves the journal for operator diagnosis and keeps the verified ZIP backup.

### Preparing a signed Windows release

1. Run deploy/windows/build.ps1 to produce deploy/windows/build/Kramo.
2. Sign the complete staging directory, not only its app subdirectory, using the publisher's offline Ed25519 private key and a new sequence number:
```powershell
python scripts/sign_release.py --release deploy/windows/build/Kramo --private-key C:\secure\kramo-release-private.pem --version 0.2.0 --sequence 2
```
The signing command prompts for the private-key password. Never place the private key in the release folder, client installer, repository, or customer PC.
3. Compile the Inno Setup installer only after the signed manifest and signature have been created. Distribute the same signed Kramo directory as the updater payload, for example as a ZIP, alongside the installer.
4. Configure the publisher's release public key as AUTOZAPAZ_RELEASE_PUBLIC_KEY in the protected Kramo environment. The matching private key remains with the publisher only.

**Important limitation:** the Desktop stable-feed check, notification, download, package hash verification and launch of the elevated updater are implemented. The publisher's public HTTPS host and Ed25519 key are not configured yet, and the updater has not yet been executed on a real Windows 10/11 machine. CI regression tests do not replace acceptance tests with a copied customer database.

## Політика клієнтських оновлень

Затверджена політика: клієнт отримує сповіщення та сам підтверджує встановлення; доступний лише канал `stable`, beta-канал вимкнений. Звичайне оновлення можна відкласти. Після зупинки служби updater автоматично виконує `kramo_update_preflight` до резервного копіювання. Відкрита касова зміна, відкладений продаж, незавершене замовлення постачальнику, товар під замовлення або повернення, що очікує виплати, блокують оновлення; після закриття операцій клієнт може повторити спробу. Спільний архітектурний контракт: [update-policy.json](../update-policy.json), детальний потік і критерії приймання: [docs/update-policy.md](../../docs/update-policy.md).

Windows-пакет містить клієнтський stable-feed updater: перевірку HTTPS-маніфесту, повідомлення й підтвердження клієнта, завантаження з перевіркою SHA-256, Ed25519-перевірку пакета, резервне копіювання, контрольоване перемикання версії, міграції, health-check і rollback. Для production ще потрібні налаштований сервер/ключ видавця та acceptance test на Windows 10/11. Після зупинки служби Windows updater автоматично блокує оновлення за результатом `kramo_update_preflight` до створення backup.

## Desktop stable update feed

The desktop shell now checks the configured stable feed on startup and every six hours, and exposes a manual **Перевірити оновлення** action. When a newer release sequence is found, it shows the version/release notes with **Завантажити та встановити** and **Пізніше** actions. It never selects beta/dev channels.

Publisher configuration is packaged from `deploy/windows/update-config.json` and copied on first install to `%ProgramData%\Kramo\updates\updater.json`. Existing customer configuration is deliberately preserved during reinstall/update. Before producing a customer installer, the publisher must set:

```json
{
  "feed_url": "https://YOUR-UPDATE-HOST/stable/windows-x64/latest.json",
  "public_key": "BASE64URL_ED25519_PUBLIC_KEY"
}
```

The feed is JSON with `channel`, `version`, `release_sequence`, `package_url`, `package_sha256`, `package_size`, `published_at`, and optional `notes`. `package_url` must be HTTPS and use the same host as `feed_url`; the feed must identify only `stable`. The ZIP must contain the complete signed Kramo staging directory at its root (`app/`, `runtime/`, `desktop/`, `update.ps1`, and the signed release manifest/signature).

The desktop checks that the feed sequence is newer than the installed signed sequence, limits package size, downloads over HTTPS, checks exact byte count and SHA-256, rejects unsafe ZIP paths/symlinks, and then starts the existing elevated updater. The PowerShell updater independently verifies the Ed25519 signature and every file digest before installation. The publisher private key must never be distributed; only the public key belongs in `update-config.json`.

**Deployment limitation:** no public update hostname or publisher key has been supplied yet, so the committed template intentionally has empty values and automatic checks remain disabled until configured. The release feed hosting/publishing endpoint and an initial signed bootstrap installer are still required. The feed is currently authenticated by HTTPS; package authenticity is independently guaranteed by the signed Ed25519 release manifest.
### Build the static stable feed and ZIP package

After signing the complete staging directory with `scripts/sign_release.py`, create the exact package and `latest.json` consumed by Desktop:

```powershell
python scripts/build_update_feed.py `
  --release deploy/windows/build/Kramo `
  --public-key BASE64URL_ED25519_PUBLIC_KEY `
  --package-output publish/windows/Kramo-0.2.0.zip `
  --package-url https://YOUR-UPDATE-HOST/stable/windows-x64/Kramo-0.2.0.zip `
  --feed-output publish/stable/windows-x64/latest.json `
  --notes "Виправлення помилок і покращення стабільності"
```

Upload the ZIP to the exact `package_url` and publish `latest.json` at the configured `feed_url` over HTTPS. Publish the ZIP first and `latest.json` last, so clients never see a feed entry pointing to a package that is not yet available. Keep the signed release directory and private key in publisher-controlled storage.
## Automatic 20-day beta activation

The Windows package can contain a signed beta token. After initial store setup, the first visit to the activation page automatically activates it. The 20-day clock starts at local first activation, not when the installer was built. Re-entering the same token does not restart the trial.

The beta token uses START, allows 2 users and 1 workstation, and is shared by copies of that specific beta build. It is not bound to one installation UUID; this is intentional for beta testing, not commercial licensing. Offline tokens cannot be revoked immediately. After 20 days, a regular license is required.

GitHub Actions creates an ephemeral Ed25519 keypair only for its CI artifact. That artifact is for installer verification, not a permanent release key. To build a beta installer signed by the real publisher, run scripts/issue_beta_license.py on the protected publisher machine with KRAMO_LICENSE_PUBLISHER_ENABLED=1, KRAMO_LICENSE_PRIVATE_KEY_FILE, KRAMO_LICENSE_KEY_PASSWORD and AUTOZAPAZ_LICENSE_PUBLIC_KEY configured. Set KRAMO_LICENSE_PUBLIC_KEY and KRAMO_BETA_LICENSE_TOKEN in the build environment, then run deploy/windows/build.ps1. Keep the private key out of the repository and client package; only the public key and signed token are embedded in license-config.json.
