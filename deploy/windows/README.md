# Kramo — Windows x64 package

This folder builds a self-contained Windows x64 package. Customers do not install Python or Django manually.

The build script stages the official CPython 3.12 embeddable runtime, installs the app dependencies into it, runs collectstatic and smoke imports, then adds the pinned WinSW service wrapper. The GitHub Actions workflow compiles the Inno Setup installer and uploads a temporary artifact.

The service listens only on 127.0.0.1:8000 and starts through the project's tested `manage.py serve` command. The installer includes a self-contained .NET 8 WinForms desktop shell with Microsoft Edge WebView2: users launch Kramo from the Start menu or desktop shortcut in a normal application window, without browser tabs or an address bar. WebView2 Evergreen Runtime must be present on Windows; the desktop shell shows a clear installation prompt if it is missing. Application files and the embedded Python runtime are installed below Program Files; the database, media, backups and logs are intended to live below %ProgramData%\\Kramo. The installer writes a transcript to `%ProgramData%\\Kramo\\logs\\install.log`, verifies that Windows actually registered `KramoLocalCRM`, and shows the PowerShell installation output. Uninstall is designed to preserve customer data.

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
- enters maintenance mode by stopping the local writer, then creates and verifies a consistent SQLite + media backup before modifying program files;
- stages new app, embedded runtime and desktop files, records an update journal, runs migrations, Django checks and a local HTTP health-check;
- on failure, stops the service, restores the previous program directories and restores database/media from the verified backup; if recovery itself fails, it leaves the service stopped and retains diagnostics and recovery material.

### Preparing a signed Windows release

1. Run deploy/windows/build.ps1 to produce deploy/windows/build/Kramo.
2. Sign the complete staging directory, not only its app subdirectory, using the publisher's offline Ed25519 private key and a new sequence number:
```powershell
python scripts/sign_release.py --release deploy/windows/build/Kramo --private-key C:\secure\kramo-release-private.pem --version 0.2.0 --sequence 2
```
The signing command prompts for the private-key password. Never place the private key in the release folder, client installer, repository, or customer PC.
3. Compile the Inno Setup installer only after the signed manifest and signature have been created. Distribute the same signed Kramo directory as the updater payload, for example as a ZIP, alongside the installer.
4. Configure the publisher's release public key as AUTOZAPAZ_RELEASE_PUBLIC_KEY in the protected Kramo environment. The matching private key remains with the publisher only.

**Important limitation:** this block implements the Windows-side confirmed updater for a locally supplied signed stable payload. Automatic HTTPS polling, the publisher's stable release index, in-app notification UI, and automatic download are a separate next step. The updater has not yet been executed on a real Windows 10/11 machine; CI static regression tests do not replace acceptance tests with a copied customer database.

## Політика клієнтських оновлень

Затверджена політика: клієнт отримує сповіщення та сам підтверджує встановлення; доступний лише канал `stable`, beta-канал вимкнений. Звичайне оновлення можна відкласти, воно не запускається під час активної касової операції. Спільний архітектурний контракт: [update-policy.json](../update-policy.json), детальний потік і критерії приймання: [docs/update-policy.md](../../docs/update-policy.md).

Поточний Windows-пакет **ще не містить клієнтського updater-а**. Реалізація має включити перевірку стабільного маніфесту, підтвердження клієнта, підпис Ed25519/SHA-256, резервне копіювання, контрольоване перемикання версії, міграції, health-check і rollback. До завершення цих пунктів Windows оновлення не вважається готовим для production.
