# Kramo — Windows x64 package

This folder builds a self-contained Windows x64 package. Customers do not install Python or Django manually.

## Інформативний інсталятор і відновлення після помилок

Майстер Inno Setup показує окрему сторінку перед встановленням: пояснює, що буде встановлено, де зберігаються робочі дані, як перевіряється ліцензія та де знайти журнал. Після копіювання файлів запускається PowerShell-сценарій у видимому вікні з шістьма підписаними етапами: перевірка пакета, ліцензії, підготовка служби й прав доступу, реєстрація служби, резервна копія/міграція бази та HTTP-перевірка готовності. Повний transcript записується в `%ProgramData%\Kramo\logs\install.log`.

Інсталяція тепер перевіряє код завершення PowerShell-сценарію: ненульовий код зупиняє майстер і показує шлях до журналу; запуск Desktop shell після невдалої інсталяції не виконується. Під час перевстановлення зберігається попередній XML служби. Для SQLite перед міграцією створюється окрема копія `db.sqlite3` у `%ProgramData%\Kramo\backups\preinstall-*.db.sqlite3`. Якщо оновлення не проходить, сценарій намагається прибрати невдалу реєстрацію, повернути попередній XML і SQLite-файл та запустити попередню службу. Успішна інсталяція зберігає резервну копію БД для ручного відновлення.

**Обмеження відновлення:** автоматичний знімок і відкат бази реалізовані для локальної SQLite. Для PostgreSQL потрібна окрема резервна копія засобами PostgreSQL перед оновленням; цей інсталятор не виконує автоматичний rollback PostgreSQL. Перед production-використанням обов'язково перевірити перше встановлення, перевстановлення, штучно перервану міграцію та відновлення на чистій Windows 10/11.

The build script stages the official CPython 3.12 embeddable runtime, verifies the pinned publisher key and beta-token signature before replacing staging output, installs dependencies, runs collectstatic and smoke imports, then adds the pinned WinSW service wrapper. Branch/PR CI uses a per-run test key and never uploads its installer; only a protected manual build or a `kramo-v*` release tag publishes the tested installer artifact.

The service listens only on 127.0.0.1:8000 and starts through the project's tested `manage.py serve` command. The installer includes a self-contained .NET 8 WinForms desktop shell with Microsoft Edge WebView2: users launch Kramo from the Start menu or desktop shortcut in a normal application window, without browser tabs or an address bar. During reinstall, Inno Setup first stops the existing KramoLocalCRM service and waits for the stopped state before replacing application/runtime files. If setup is cancelled before file replacement begins, it attempts to restart the previous service. The persistent ProgramData database, media, backups, environment file and existing stable-feed configuration are preserved. WebView2 Evergreen Runtime must be present on Windows; the desktop shell shows a clear installation prompt if it is missing. Application files and the embedded Python runtime are installed below Program Files; the database, media, backups and logs are intended to live below %ProgramData%\\Kramo. The installer writes a transcript to `%ProgramData%\\Kramo\\logs\\install.log`, verifies that Windows actually registered `KramoLocalCRM`, and shows the PowerShell installation output. Before Inno Setup removes installed program files, its uninstall preflight runs `uninstall.ps1` and requires successful service stop and service unregistration; if cleanup fails, uninstall is cancelled and the existing service is restarted when possible. The service wrapper is removed from ProgramData only after successful unregistration. Uninstall preserves the database, media, backups, environment and update configuration; business data is removed only by an explicit `-RemoveBusinessData` invocation of the script.

## Бета-ліцензії та адмін-панель видавця

Windows-інсталятор працює лише з обов'язковою перевіркою ліцензії. Під час збірки потрібні `KRAMO_LICENSE_PUBLIC_KEY`, відповідний підписаний `KRAMO_BETA_LICENSE_TOKEN` і закріплений fingerprint `KRAMO_LICENSE_PUBLIC_KEY_SHA256`. Build перевіряє, що ключ дорівнює закріпленому, а beta-токен підписаний відповідним приватним ключем; помилка зупиняє збірку до створення нового пакета. Це навмисний fail-closed захист.

Згенерувати пару ключів можна один раз на захищеному комп'ютері видавця:

```powershell
python scripts/generate_license_keys.py --private-output C:\secure\kramo-license-private.pem --public-output C:\secure\kramo-license-public.txt
$env:KRAMO_LICENSE_PUBLIC_KEY = (Get-Content C:\secure\kramo-license-public.txt -Raw).Trim()
$env:KRAMO_LICENSE_PUBLIC_KEY_SHA256 = python -c "import base64,hashlib,os; key=os.environ['KRAMO_LICENSE_PUBLIC_KEY']; print(hashlib.sha256(base64.urlsafe_b64decode(key+'=')).hexdigest())"
$env:KRAMO_BETA_LICENSE_TOKEN = python scripts/issue_beta_license.py
./deploy/windows/build.ps1 -AppVersion '0.1.6'
```

Це одноразова первинна ініціалізація ключа. Якщо вже є клієнтські інсталяції, **не генеруйте нову пару**: використовуйте ключ, записаний у довіреному `AUTOZAPAZ_LICENSE_PUBLIC_KEY` на цих інсталяціях. Закритий ключ шифрується паролем і не повинен потрапляти в Git, клієнтський інсталятор або комп'ютер клієнта. Публічний ключ і його SHA-256 fingerprint не є секретами. Збережіть fingerprint у GitHub Actions repository variable `KRAMO_LICENSE_PUBLIC_KEY_SHA256`; не перераховуйте pin після зміни ключового secret без узгодженої процедури міграції.

Якщо інсталятор відмовився від перевстановлення через різні ключі, журнал покаже SHA-256 fingerprints встановленого й пакетного ключів. Збірка з правильним старим ключем — безпечний шлях відновлення; ручна заміна ключа на ПК клієнта або вимкнення перевірки може зламати перевірку ліцензій.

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

Windows CI creates a fresh Ed25519 keypair for each branch/PR test run. Its private key exists only in runner memory, and those test builds are never published as downloadable artifacts. A release installer is built only by manually starting this workflow from the default branch or pushing a `kramo-v*` tag. Release builds use `KRAMO_LICENSE_PUBLIC_KEY`, `KRAMO_BETA_LICENSE_TOKEN`, and the repository Actions variable `KRAMO_LICENSE_PUBLIC_KEY_SHA256`.

`KRAMO_LICENSE_PUBLIC_KEY_SHA256` is the lowercase/uppercase-insensitive SHA-256 hex digest of the decoded 32-byte publisher public key. Set it once from the public key already trusted by customer installations; it is a non-secret pin. For example, with `KRAMO_LICENSE_PUBLIC_KEY` set in PowerShell:

```powershell
python -c "import base64,hashlib,os; key=os.environ['KRAMO_LICENSE_PUBLIC_KEY']; print(hashlib.sha256(base64.urlsafe_b64decode(key+'=')).hexdigest())"
```

Store that digest in GitHub **Settings → Secrets and variables → Actions → Variables** as `KRAMO_LICENSE_PUBLIC_KEY_SHA256`. Do not update the pin just because the secret changed. The build fails before replacing staging output if the key does not match the pin, and verifies the signed beta token against that same key before producing an installer. An installation with a different stored key reports both non-secret fingerprints and refuses replacement; use a publisher build with the original key. This guard prevents accidental key rotation, but does not migrate existing installations. A deliberate key rotation requires a separately designed, old-key-authorized migration; never bypass the check or manually replace the installed key.

To prepare the publisher beta token, run `scripts/issue_beta_license.py` on the protected publisher machine with `KRAMO_LICENSE_PUBLISHER_ENABLED=1`, `KRAMO_LICENSE_PRIVATE_KEY_FILE`, `KRAMO_LICENSE_KEY_PASSWORD`, and the matching `AUTOZAPAZ_LICENSE_PUBLIC_KEY` configured. Keep the private key out of the repository and client package; only the public key and signed token are embedded in `license-config.json`. **Until the fingerprint variable is configured from a known-good installation, release builds intentionally fail closed.**
