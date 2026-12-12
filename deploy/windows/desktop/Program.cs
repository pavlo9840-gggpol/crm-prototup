using System.Diagnostics;
using System.IO.Compression;
using System.Net;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace Kramo.Desktop;

internal static class Program
{
    [STAThread]
    private static void Main()
    {
        ApplicationConfiguration.Initialize();
        Application.Run(new MainForm());
    }
}

internal sealed class UpdateFeed
{
    public string channel { get; set; } = "";
    public string version { get; set; } = "";
    public long release_sequence { get; set; }
    public string package_url { get; set; } = "";
    public string package_sha256 { get; set; } = "";
    public long package_size { get; set; }
    public string notes { get; set; } = "";
    public string published_at { get; set; } = "";
}
internal sealed class UpdateConfig
{
    public string feed_url { get; set; } = "";
    public string public_key { get; set; } = "";
}
internal sealed class MainForm : Form
{
    private static readonly string DataRoot = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "Kramo");
    private static readonly Uri AppUri = LoadAppUri();

    private static Uri LoadAppUri()
    {
        var localFallback = new Uri("http://127.0.0.1:8000/");
        var configPath = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "..", "desktop.json"));
        if (!File.Exists(configPath)) return localFallback;
        try
        {
            using var document = JsonDocument.Parse(File.ReadAllText(configPath));
            if (!document.RootElement.TryGetProperty("app_url", out var value)) return localFallback;
            var configured = value.GetString();
            if (!Uri.TryCreate(configured, UriKind.Absolute, out var uri)) return localFallback;
            if (!string.IsNullOrEmpty(uri.UserInfo) || !string.IsNullOrEmpty(uri.Query) || !string.IsNullOrEmpty(uri.Fragment)) return localFallback;
            if (uri.Scheme == Uri.UriSchemeHttps && uri.IsDefaultPort) return uri;
            if (uri.Scheme == Uri.UriSchemeHttp &&
                (uri.Host.Equals("127.0.0.1", StringComparison.OrdinalIgnoreCase) ||
                 uri.Host.Equals("localhost", StringComparison.OrdinalIgnoreCase)) &&
                uri.Port == 8000) return uri;
        }
        catch (Exception) { }
        return localFallback;
    }
    private static readonly string UpdateRoot = Path.Combine(DataRoot, "updates");
    private static readonly string UserUpdateRoot = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Kramo", "updates");
    private static readonly string ConfigPath = Path.Combine(UpdateRoot, "updater.json");
    private readonly HttpClient _http = new() { Timeout = TimeSpan.FromMinutes(15) };
    private readonly WebView2 _browser = new() { Dock = DockStyle.Fill };
    private readonly System.Windows.Forms.Timer _updateTimer = new() { Interval = 6 * 60 * 60 * 1000 };
    private readonly Label _status = new() { AutoSize = false, Width = 620, Height = 100, TextAlign = ContentAlignment.MiddleCenter, Font = new Font("Segoe UI", 12F), ForeColor = Color.FromArgb(65, 76, 91) };
    private readonly Button _retry = new() { Text = "Повторити підключення", AutoSize = true, Padding = new Padding(16, 8, 16, 8), FlatStyle = FlatStyle.Flat, BackColor = Color.FromArgb(38, 91, 151), ForeColor = Color.White, Visible = false };
    private readonly Panel _welcome = new() { Dock = DockStyle.Fill, BackColor = Color.FromArgb(246, 248, 251), Visible = true };
    private readonly Panel _header = new() { Dock = DockStyle.Top, Height = 58, BackColor = Color.FromArgb(25, 38, 58), Padding = new Padding(22, 0, 22, 0) };
    private readonly Panel _updateBar = new() { Dock = DockStyle.Top, Height = 58, BackColor = Color.FromArgb(238, 244, 250), Padding = new Padding(18, 8, 18, 8), Visible = false };
    private readonly Label _updateMessage = new() { Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleLeft, ForeColor = Color.FromArgb(35, 53, 74), Font = new Font("Segoe UI", 9.5F) };
    private readonly Button _updateButton = new() { Text = "Завантажити та встановити", AutoSize = true, FlatStyle = FlatStyle.Flat, BackColor = Color.FromArgb(38, 91, 151), ForeColor = Color.White, Padding = new Padding(12, 5, 12, 5) };
    private readonly Button _laterButton = new() { Text = "Пізніше", AutoSize = true, FlatStyle = FlatStyle.Flat, Padding = new Padding(10, 5, 10, 5) };
    private readonly Button _checkButton = new() { Text = "Перевірити оновлення", AutoSize = true, FlatStyle = FlatStyle.Flat, BackColor = Color.FromArgb(47, 67, 94), ForeColor = Color.White, Padding = new Padding(12, 6, 12, 6) };
    private UpdateFeed? _availableUpdate;
    private string _releasePublicKey = "";
    private bool _checkingUpdate;
    private bool _connected;

    public MainForm()
    {
        Text = "Kramo CRM"; StartPosition = FormStartPosition.CenterScreen; MinimumSize = new Size(980, 640); Size = new Size(1440, 900); BackColor = Color.White;
        var brand = new Label { Text = "KRAMO", Dock = DockStyle.Left, Width = 180, TextAlign = ContentAlignment.MiddleLeft, ForeColor = Color.White, Font = new Font("Segoe UI Semibold", 17F, FontStyle.Bold) };
        var subtitle = new Label { Text = "Система управління бізнесом", Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleRight, ForeColor = Color.FromArgb(205, 216, 231), Font = new Font("Segoe UI", 9.5F) };
        _checkButton.Dock = DockStyle.Right; _checkButton.Click += async (_, _) => await CheckForUpdatesAsync(true);
        _header.Controls.Add(subtitle); _header.Controls.Add(_checkButton); _header.Controls.Add(brand);
        var actions = new FlowLayoutPanel { Dock = DockStyle.Right, FlowDirection = FlowDirection.LeftToRight, WrapContents = false, AutoSize = true };
        _updateButton.Click += async (_, _) => await DownloadAndInstallAsync(); _laterButton.Click += (_, _) => HideUpdateNotice();
        actions.Controls.Add(_updateButton); actions.Controls.Add(_laterButton); _updateBar.Controls.Add(_updateMessage); _updateBar.Controls.Add(actions);
        var welcomeLayout = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 1, Padding = new Padding(40), BackColor = _welcome.BackColor };
        welcomeLayout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100)); welcomeLayout.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        var center = new Panel { Dock = DockStyle.Fill };
        var stack = new FlowLayoutPanel { FlowDirection = FlowDirection.TopDown, WrapContents = false, AutoSize = true, MaximumSize = new Size(680, 300), Anchor = AnchorStyles.None, Padding = new Padding(10) };
        _status.Text = "Підключення до Kramo…"; _retry.Click += async (_, _) => await ConnectAndNavigateAsync(); stack.Controls.Add(_status); stack.Controls.Add(_retry); center.Controls.Add(stack);
        center.Resize += (_, _) => stack.Location = new Point(Math.Max(0, (center.ClientSize.Width - stack.Width) / 2), Math.Max(0, (center.ClientSize.Height - stack.Height) / 2));
        welcomeLayout.Controls.Add(center, 0, 0); _welcome.Controls.Add(welcomeLayout);
        Controls.Add(_browser); Controls.Add(_welcome); Controls.Add(_updateBar); Controls.Add(_header); _browser.Visible = false;
        Shown += async (_, _) => await ConnectAndNavigateAsync();
        _updateTimer.Tick += async (_, _) => await CheckForUpdatesAsync(false);
        FormClosed += (_, _) => { _updateTimer.Stop(); _updateTimer.Dispose(); _http.Dispose(); };
    }

    private async Task ConnectAndNavigateAsync()
    {
        _retry.Visible = false; _status.Text = "Запускаємо Kramo та перевіряємо локальну службу…"; _status.ForeColor = Color.FromArgb(65, 76, 91); _retry.Enabled = false;
        var ready = false;
        for (var attempt = 0; attempt < 45; attempt++)
        {
            try { using var response = await _http.GetAsync(AppUri); if ((int)response.StatusCode < 500) { ready = true; break; } }
            catch (HttpRequestException) { } catch (TaskCanceledException) { }
            await Task.Delay(1000);
        }
        if (!ready) { ShowConnectionError(); return; }
        try
        {
            _status.Text = "Відкриваємо робоче середовище…"; await _browser.EnsureCoreWebView2Async();
            _browser.CoreWebView2.Settings.AreDefaultContextMenusEnabled = false; _browser.CoreWebView2.Settings.AreDevToolsEnabled = false; _browser.CoreWebView2.Settings.IsZoomControlEnabled = false;
            _browser.CoreWebView2.NavigationStarting += (_, args) => { if (!Uri.TryCreate(args.Uri, UriKind.Absolute, out var target)) return; if (target.Scheme == AppUri.Scheme && target.Host.Equals(AppUri.Host, StringComparison.OrdinalIgnoreCase) && target.Port == AppUri.Port) return; args.Cancel = true; try { Process.Start(new ProcessStartInfo(args.Uri) { UseShellExecute = true }); } catch { } };
            _browser.Source = AppUri; _welcome.Visible = false; _browser.Visible = true; _connected = true;
            _updateTimer.Start(); _ = CheckForUpdatesAsync(false);
        }
        catch (Exception) { ShowWebViewRuntimeError(); }
    }

    private async Task CheckForUpdatesAsync(bool manual)
    {
        if (_checkingUpdate) return; _checkingUpdate = true; _checkButton.Enabled = false;
        try
        {
            if (!File.Exists(ConfigPath)) { if (manual) MessageBox.Show("Сервер оновлень ще не налаштований для цієї інсталяції.", "Оновлення Kramo", MessageBoxButtons.OK, MessageBoxIcon.Information); return; }
            var config = JsonSerializer.Deserialize<UpdateConfig>(await File.ReadAllTextAsync(ConfigPath));
            if (config is null || !Uri.TryCreate(config.feed_url, UriKind.Absolute, out var feedUri) || feedUri.Scheme != Uri.UriSchemeHttps || string.IsNullOrWhiteSpace(config.public_key))
            { if (manual) MessageBox.Show("Налаштування стабільного каналу оновлень неповне або некоректне.", "Оновлення Kramo", MessageBoxButtons.OK, MessageBoxIcon.Warning); return; }
            _releasePublicKey = config.public_key;
            using var request = new HttpRequestMessage(HttpMethod.Get, feedUri); request.Headers.CacheControl = new System.Net.Http.Headers.CacheControlHeaderValue { NoCache = true };
            using var response = await _http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead); response.EnsureSuccessStatusCode();
            if (response.RequestMessage?.RequestUri is not Uri finalFeedUri || finalFeedUri.Scheme != Uri.UriSchemeHttps || !string.Equals(finalFeedUri.Host, feedUri.Host, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException("Перенаправлення на інший сервер оновлень заборонено.");
            if (response.Content.Headers.ContentLength is > 1024 * 1024) throw new InvalidDataException("Маніфест оновлення завеликий.");
            var json = await response.Content.ReadAsStringAsync(); if (json.Length > 1024 * 1024) throw new InvalidDataException("Маніфест оновлення завеликий.");
            var feed = JsonSerializer.Deserialize<UpdateFeed>(json, new JsonSerializerOptions { PropertyNameCaseInsensitive = true }) ?? throw new InvalidDataException("Порожній маніфест.");
            ValidateFeed(feed, feedUri);
            var installedSequence = ReadInstalledSequence(config.public_key);
            if (feed.release_sequence <= installedSequence) { HideUpdateNotice(); if (manual) MessageBox.Show("Встановлено останню стабільну версію Kramo.", "Оновлення Kramo", MessageBoxButtons.OK, MessageBoxIcon.Information); return; }
            _availableUpdate = feed; _updateMessage.Text = $"Доступне стабільне оновлення Kramo {feed.version} (реліз №{feed.release_sequence}). {feed.notes}"; _updateBar.Visible = true;
        }
        catch (Exception ex)
        {
            if (manual) MessageBox.Show("Не вдалося перевірити оновлення. Перевірте підключення до Інтернету або зверніться до підтримки.\n\n" + ex.Message, "Оновлення Kramo", MessageBoxButtons.OK, MessageBoxIcon.Warning);
        }
        finally { _checkButton.Enabled = true; _checkingUpdate = false; }
    }

    private static void ValidateFeed(UpdateFeed feed, Uri feedUri)
    {
        if (feed.channel != "stable") throw new InvalidDataException("Дозволено лише стабільний канал.");
        if (!Regex.IsMatch(feed.version, "^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")) throw new InvalidDataException("Некоректна версія релізу.");
        if (feed.release_sequence < 1) throw new InvalidDataException("Некоректний номер релізу.");
        if (!Uri.TryCreate(feed.package_url, UriKind.Absolute, out var packageUri) || packageUri.Scheme != Uri.UriSchemeHttps || !string.Equals(packageUri.Host, feedUri.Host, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException("Пакет має завантажуватися через HTTPS з того самого сервера.");
        if (!Regex.IsMatch(feed.package_sha256, "^[0-9a-fA-F]{64}$")) throw new InvalidDataException("Некоректна контрольна сума пакета.");
        if (feed.package_size < 1 || feed.package_size > 2L * 1024 * 1024 * 1024) throw new InvalidDataException("Розмір пакета поза дозволеними межами.");
        if (feed.notes.Length > 4000) throw new InvalidDataException("Опис релізу завеликий.");
    }

    private long ReadInstalledSequence(string publicKey)
    {
        var python = Path.Combine(AppContext.BaseDirectory, "..", "runtime", "python.exe");
        var verifier = Path.Combine(AppContext.BaseDirectory, "..", "app", "scripts", "verify_release.py");
        var root = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, ".."));
        python = Path.GetFullPath(python); verifier = Path.GetFullPath(verifier);
        if (!File.Exists(python) || !File.Exists(verifier)) throw new FileNotFoundException("Не знайдено локальний механізм перевірки підпису.");
        var info = new ProcessStartInfo(python) { UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true, CreateNoWindow = true };
        info.ArgumentList.Add(verifier); info.ArgumentList.Add("--release"); info.ArgumentList.Add(root); info.ArgumentList.Add("--public-key"); info.ArgumentList.Add(publicKey); info.ArgumentList.Add("--print-sequence");
        using var process = Process.Start(info) ?? throw new InvalidOperationException("Не вдалося запустити перевірку підпису.");
        var output = process.StandardOutput.ReadToEnd().Trim(); var error = process.StandardError.ReadToEnd(); process.WaitForExit(30000);
        if (!process.HasExited || process.ExitCode != 0 || !long.TryParse(output, out var sequence)) throw new InvalidDataException("Поточна інсталяція не має чинного підписаного маніфесту. " + error);
        return sequence;
    }

    private async Task DownloadAndInstallAsync()
    {
        var feed = _availableUpdate; if (feed is null) return;
        _updateButton.Enabled = false; _laterButton.Enabled = false; _updateMessage.Text = "Завантаження стабільного оновлення… Не закривайте Kramo.";
        try
        {
            Directory.CreateDirectory(Path.Combine(UserUpdateRoot, "downloads"));
            var zipPath = Path.Combine(UserUpdateRoot, "downloads", $"Kramo-{feed.version}-{feed.release_sequence}.zip");
            using (var response = await _http.GetAsync(feed.package_url, HttpCompletionOption.ResponseHeadersRead))
            {
                response.EnsureSuccessStatusCode();
                if (response.RequestMessage?.RequestUri is not Uri finalPackageUri || finalPackageUri.Scheme != Uri.UriSchemeHttps || !string.Equals(finalPackageUri.Host, new Uri(feed.package_url).Host, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException("Перенаправлення пакета на інший сервер заборонено.");
                if (response.Content.Headers.ContentLength is long length && length != feed.package_size) throw new InvalidDataException("Розмір завантаження не відповідає маніфесту.");
                await using var source = await response.Content.ReadAsStreamAsync(); await using var target = new FileStream(zipPath, FileMode.Create, FileAccess.Write, FileShare.None);
                var buffer = new byte[1024 * 128]; long total = 0; int read;
                while ((read = await source.ReadAsync(buffer)) > 0) { total += read; if (total > feed.package_size) throw new InvalidDataException("Завантажений пакет перевищує заявлений розмір."); await target.WriteAsync(buffer.AsMemory(0, read)); }
                if (total != feed.package_size) throw new InvalidDataException("Завантаження неповне.");
            }
            await using (var stream = File.OpenRead(zipPath)) { var hash = Convert.ToHexString(await SHA256.HashDataAsync(stream)); if (!hash.Equals(feed.package_sha256, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException("SHA-256 пакета не збігається. Файл відхилено."); }
            var releaseDirectory = Path.Combine(UserUpdateRoot, "staging", $"{feed.version}-{feed.release_sequence}");
            if (Directory.Exists(releaseDirectory)) Directory.Delete(releaseDirectory, true); Directory.CreateDirectory(releaseDirectory);
            ExtractSafe(zipPath, releaseDirectory);
            VerifyDownloadedRelease(releaseDirectory, feed);
            var readyToInstall = MessageBox.Show("Перед оновленням завершіть активні продажі, оплати, повернення та збережіть документи. Під час встановлення локальна служба Kramo буде зупинена. Продовжити?", "Підготовка до оновлення Kramo", MessageBoxButtons.YesNo, MessageBoxIcon.Warning) == DialogResult.Yes;
            if (!readyToInstall) { _updateMessage.Text = $"Оновлення {feed.version} завантажено. Ви можете встановити його пізніше."; return; }
            var updater = Path.Combine(AppContext.BaseDirectory, "..", "update.ps1"); updater = Path.GetFullPath(updater);
            if (!File.Exists(updater)) throw new FileNotFoundException("Не знайдено Windows Updater.", updater);
            var info = new ProcessStartInfo("powershell.exe") { UseShellExecute = true, Verb = "runas", WorkingDirectory = Path.GetDirectoryName(updater)! };
            info.ArgumentList.Add("-NoProfile"); info.ArgumentList.Add("-ExecutionPolicy"); info.ArgumentList.Add("Bypass"); info.ArgumentList.Add("-File"); info.ArgumentList.Add(updater); info.ArgumentList.Add("-ReleaseDirectory"); info.ArgumentList.Add(releaseDirectory);
            Process.Start(info);
            MessageBox.Show("Пакет завантажено та перевірено. Windows Updater відкриється з правами адміністратора й попросить підтвердити встановлення. Kramo буде тимчасово недоступна під час оновлення.", "Оновлення Kramo", MessageBoxButtons.OK, MessageBoxIcon.Information);
            _updateBar.Visible = false;
        }
        catch (Exception ex) { MessageBox.Show("Не вдалося підготувати оновлення. Поточна версія Kramo не змінена.\n\n" + ex.Message, "Оновлення Kramo", MessageBoxButtons.OK, MessageBoxIcon.Error); _updateMessage.Text = $"Оновлення {feed.version} доступне. Спробуйте ще раз."; }
        finally { _updateButton.Enabled = true; _laterButton.Enabled = true; }
    }

    private void VerifyDownloadedRelease(string releaseDirectory, UpdateFeed feed)
    {
        var python = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "..", "runtime", "python.exe"));
        var verifier = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "..", "app", "scripts", "verify_release.py"));
        if (!File.Exists(python) || !File.Exists(verifier)) throw new FileNotFoundException("Не знайдено локальний засіб перевірки підпису релізу.");
        var info = new ProcessStartInfo(python) { UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true, CreateNoWindow = true };
        info.ArgumentList.Add(verifier); info.ArgumentList.Add("--release"); info.ArgumentList.Add(releaseDirectory);
        info.ArgumentList.Add("--public-key"); info.ArgumentList.Add(_releasePublicKey);
        info.ArgumentList.Add("--version"); info.ArgumentList.Add(feed.version);
        info.ArgumentList.Add("--minimum-sequence"); info.ArgumentList.Add(feed.release_sequence.ToString(System.Globalization.CultureInfo.InvariantCulture));
        using var process = Process.Start(info) ?? throw new InvalidOperationException("Не вдалося запустити перевірку підпису пакета.");
        var output = process.StandardOutput.ReadToEnd(); var error = process.StandardError.ReadToEnd(); process.WaitForExit(60000);
        if (!process.HasExited || process.ExitCode != 0) throw new InvalidDataException("Пакет не відповідає підписаному релізу з каналу stable. " + error + output);
    }

    private static void ExtractSafe(string zipPath, string destination)
    {
        using var archive = ZipFile.OpenRead(zipPath); if (archive.Entries.Count > 100000) throw new InvalidDataException("У пакеті забагато файлів.");
        long expanded = 0; var root = Path.GetFullPath(destination) + Path.DirectorySeparatorChar;
        foreach (var entry in archive.Entries)
        {
            if (string.IsNullOrEmpty(entry.FullName) || entry.FullName.Contains("\\") || Path.IsPathRooted(entry.FullName)) throw new InvalidDataException("Небезпечний шлях у ZIP.");
            var output = Path.GetFullPath(Path.Combine(destination, entry.FullName)); if (!output.StartsWith(root, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException("ZIP містить вихід за межі каталогу.");
            var unixType = (entry.ExternalAttributes >> 16) & 0xF000; if (unixType == 0xA000) throw new InvalidDataException("Символічні посилання у ZIP заборонені.");
            expanded += entry.Length; if (expanded > 8L * 1024 * 1024 * 1024) throw new InvalidDataException("Розпакований пакет завеликий.");
            if (entry.FullName.EndsWith("/", StringComparison.Ordinal)) { Directory.CreateDirectory(output); continue; }
            Directory.CreateDirectory(Path.GetDirectoryName(output)!); entry.ExtractToFile(output, false);
        }
    }

    private void HideUpdateNotice() { _availableUpdate = null; _updateBar.Visible = false; }
    private void ShowConnectionError() { _browser.Visible = false; _welcome.Visible = true; _status.Text = "Не вдалося підключитися до локальної служби Kramo. Переконайтеся, що служба KramoLocalCRM запущена, і повторіть спробу."; _status.ForeColor = Color.FromArgb(166, 57, 57); _retry.Enabled = true; _retry.Visible = true; }
    private void ShowWebViewRuntimeError() { _browser.Visible = false; _welcome.Visible = true; _status.Text = "Для вікна Kramo потрібен Microsoft Edge WebView2 Runtime. Встановіть компонент і перезапустіть програму."; _status.ForeColor = Color.FromArgb(166, 57, 57); _retry.Enabled = true; _retry.Visible = true; var help = new LinkLabel { Text = "Завантажити WebView2 Runtime", AutoSize = true, LinkColor = Color.FromArgb(38, 91, 151), Margin = new Padding(0, 16, 0, 0) }; help.LinkClicked += (_, _) => { try { Process.Start(new ProcessStartInfo("https://developer.microsoft.com/microsoft-edge/webview2/") { UseShellExecute = true }); } catch { } }; if (_retry.Parent is FlowLayoutPanel stack && !stack.Controls.Contains(help)) stack.Controls.Add(help); }
}