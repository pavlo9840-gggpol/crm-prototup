using System.Diagnostics;
using System.Net;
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

internal sealed class MainForm : Form
{
    private static readonly Uri AppUri = new("http://127.0.0.1:8000/");
    private readonly HttpClient _http = new() { Timeout = TimeSpan.FromSeconds(2) };
    private readonly WebView2 _browser = new() { Dock = DockStyle.Fill };
    private readonly Label _status = new()
    {
        AutoSize = false,
        Width = 620,
        Height = 100,
        TextAlign = ContentAlignment.MiddleCenter,
        Font = new Font("Segoe UI", 12F),
        ForeColor = Color.FromArgb(65, 76, 91)
    };
    private readonly Button _retry = new()
    {
        Text = "Повторити підключення",
        AutoSize = true,
        Padding = new Padding(16, 8, 16, 8),
        FlatStyle = FlatStyle.Flat,
        BackColor = Color.FromArgb(38, 91, 151),
        ForeColor = Color.White,
        Visible = false
    };
    private readonly Panel _welcome = new()
    {
        Dock = DockStyle.Fill,
        BackColor = Color.FromArgb(246, 248, 251),
        Visible = true
    };
    private readonly Panel _header = new()
    {
        Dock = DockStyle.Top,
        Height = 58,
        BackColor = Color.FromArgb(25, 38, 58),
        Padding = new Padding(22, 0, 22, 0)
    };

    public MainForm()
    {
        Text = "Kramo CRM";
        StartPosition = FormStartPosition.CenterScreen;
        MinimumSize = new Size(980, 640);
        Size = new Size(1440, 900);
        BackColor = Color.White;

        var brand = new Label
        {
            Text = "KRAMO",
            Dock = DockStyle.Left,
            Width = 180,
            TextAlign = ContentAlignment.MiddleLeft,
            ForeColor = Color.White,
            Font = new Font("Segoe UI Semibold", 17F, FontStyle.Bold)
        };
        var subtitle = new Label
        {
            Text = "Система управління бізнесом",
            Dock = DockStyle.Fill,
            TextAlign = ContentAlignment.MiddleRight,
            ForeColor = Color.FromArgb(205, 216, 231),
            Font = new Font("Segoe UI", 9.5F)
        };
        _header.Controls.Add(subtitle);
        _header.Controls.Add(brand);

        var welcomeLayout = new TableLayoutPanel
        {
            Dock = DockStyle.Fill,
            ColumnCount = 1,
            RowCount = 3,
            Padding = new Padding(40),
            BackColor = _welcome.BackColor
        };
        welcomeLayout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        welcomeLayout.RowStyles.Add(new RowStyle(SizeType.Percent, 42));
        welcomeLayout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        welcomeLayout.RowStyles.Add(new RowStyle(SizeType.Percent, 58));
        var center = new Panel { Dock = DockStyle.Fill };
        var stack = new FlowLayoutPanel
        {
            FlowDirection = FlowDirection.TopDown,
            WrapContents = false,
            AutoSize = true,
            MaximumSize = new Size(680, 300),
            Anchor = AnchorStyles.None,
            Padding = new Padding(10)
        };
        _status.Text = "Підключення до Kramo…";
        _retry.Click += async (_, _) => await ConnectAndNavigateAsync();
        stack.Controls.Add(_status);
        stack.Controls.Add(_retry);
        center.Controls.Add(stack);
        center.Resize += (_, _) => stack.Location = new Point(
            Math.Max(0, (center.ClientSize.Width - stack.Width) / 2),
            Math.Max(0, (center.ClientSize.Height - stack.Height) / 2));
        welcomeLayout.Controls.Add(new Panel(), 0, 0);
        welcomeLayout.Controls.Add(center, 0, 1);
        welcomeLayout.Controls.Add(new Panel(), 0, 2);
        _welcome.Controls.Add(welcomeLayout);

        Controls.Add(_browser);
        Controls.Add(_welcome);
        Controls.Add(_header);
        _browser.Visible = false;
        Shown += async (_, _) => await ConnectAndNavigateAsync();
        FormClosed += (_, _) => _http.Dispose();
    }

    private async Task ConnectAndNavigateAsync()
    {
        _retry.Visible = false;
        _status.Text = "Запускаємо Kramo та перевіряємо локальну службу…";
        _status.ForeColor = Color.FromArgb(65, 76, 91);
        _retry.Enabled = false;

        var ready = false;
        for (var attempt = 0; attempt < 45; attempt++)
        {
            try
            {
                using var response = await _http.GetAsync(AppUri);
                if ((int)response.StatusCode < 500)
                {
                    ready = true;
                    break;
                }
            }
            catch (HttpRequestException) { }
            catch (TaskCanceledException) { }

            await Task.Delay(1000);
        }

        if (!ready)
        {
            ShowConnectionError();
            return;
        }

        try
        {
            _status.Text = "Відкриваємо робоче середовище…";
            await _browser.EnsureCoreWebView2Async();
            _browser.CoreWebView2.Settings.AreDefaultContextMenusEnabled = false;
            _browser.CoreWebView2.Settings.AreDevToolsEnabled = false;
            _browser.CoreWebView2.Settings.IsZoomControlEnabled = false;
            _browser.CoreWebView2.NavigationStarting += (_, args) =>
            {
                if (!Uri.TryCreate(args.Uri, UriKind.Absolute, out var target)) return;
                if (target.Host is "127.0.0.1" or "localhost") return;
                args.Cancel = true;
                try
                {
                    Process.Start(new ProcessStartInfo(args.Uri) { UseShellExecute = true });
                }
                catch { }
            };
            _browser.Source = AppUri;
            _welcome.Visible = false;
            _browser.Visible = true;
        }
        catch (Exception)
        {
            ShowWebViewRuntimeError();
        }
    }

    private void ShowConnectionError()
    {
        _browser.Visible = false;
        _welcome.Visible = true;
        _status.Text = "Не вдалося підключитися до локальної служби Kramo. Переконайтеся, що служба KramoLocalCRM запущена, і повторіть спробу.";
        _status.ForeColor = Color.FromArgb(166, 57, 57);
        _retry.Enabled = true;
        _retry.Visible = true;
    }

    private void ShowWebViewRuntimeError()
    {
        _browser.Visible = false;
        _welcome.Visible = true;
        _status.Text = "Для вікна Kramo потрібен Microsoft Edge WebView2 Runtime. Встановіть компонент і перезапустіть програму.";
        _status.ForeColor = Color.FromArgb(166, 57, 57);
        _retry.Enabled = true;
        _retry.Visible = true;
        var help = new LinkLabel
        {
            Text = "Завантажити WebView2 Runtime",
            AutoSize = true,
            LinkColor = Color.FromArgb(38, 91, 151),
            Margin = new Padding(0, 16, 0, 0)
        };
        help.LinkClicked += (_, _) =>
        {
            try
            {
                Process.Start(new ProcessStartInfo(
                    "https://developer.microsoft.com/microsoft-edge/webview2/") { UseShellExecute = true });
            }
            catch { }
        };
        if (_retry.Parent is FlowLayoutPanel stack && !stack.Controls.Contains(help))
            stack.Controls.Add(help);
    }
}
