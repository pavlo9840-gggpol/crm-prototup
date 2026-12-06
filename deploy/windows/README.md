# Kramo — Windows x64 package

This folder builds a self-contained Windows x64 package. Customers do not install Python or Django manually.

The build script stages the official CPython 3.12 embeddable runtime, installs the app dependencies into it, runs collectstatic and smoke imports, then adds the pinned WinSW service wrapper. The GitHub Actions workflow compiles the Inno Setup installer and uploads a temporary artifact.

The service listens only on 127.0.0.1:8000 and starts through the project's tested `manage.py serve` command. The installer includes a self-contained .NET 8 WinForms desktop shell with Microsoft Edge WebView2: users launch Kramo from the Start menu or desktop shortcut in a normal application window, without browser tabs or an address bar. WebView2 Evergreen Runtime must be present on Windows; the desktop shell shows a clear installation prompt if it is missing. Application files and the embedded Python runtime are installed below Program Files; the database, media, backups and logs are intended to live below %ProgramData%\\Kramo. Uninstall is designed to preserve customer data.

This is an initial packaging scaffold, not a production release. Before distributing it, the Windows build must pass, the service must receive the production secret and publisher public keys, and a clean Windows 10/11 acceptance test must verify first run, licensing, backup/restore, update/rollback and uninstall. The current package does not yet implement signed Windows updates or a complete rollback path. SQLite remains single-PC only; no LAN access is supported.