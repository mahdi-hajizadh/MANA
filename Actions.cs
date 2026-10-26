using System.Diagnostics;
using System.Drawing.Imaging;
using System.Globalization;
using System.Management;
using System.Text.Json.Nodes;
using NAudio.CoreAudioApi;

namespace Jarvis;

/// <summary>The "hands" of Jarvis: everything the assistant can actually do on Windows.</summary>
public sealed class Actions
{
    private readonly AppCatalog _catalog;
    public Actions(AppCatalog catalog) => _catalog = catalog;

    public async Task<string> ExecuteAsync(string? tool, JsonObject? a)
    {
        try
        {
            switch (tool)
            {
                case "open_app": return OpenApp(Str(a, "name"));
                case "close_app": return CloseApp(Str(a, "name"));
                case "set_volume": return SetVolume(Int(a, "level"));
                case "change_volume": return ChangeVolume(Int(a, "delta"));
                case "set_brightness": return SetBrightness(Int(a, "level"));
                case "take_screenshot": return TakeScreenshot();
                case "open_website": return OpenWebsite(Str(a, "name"));
                case "search_web": return SearchWeb(Str(a, "query"));
                default: return "این کار را بلد نیستم.";
            }
        }
        catch (Exception ex)
        {
            Log.Error($"Action {tool}", ex);
            return "خطایی پیش آمد.";
        }
    }

    // ---------- apps ----------
    public string OpenApp(string name)
    {
        var app = _catalog.Find(name);
        if (app == null) return $"برنامه‌ای به اسم {name} پیدا نکردم.";
        Process.Start(new ProcessStartInfo("explorer.exe", $"shell:AppsFolder\\{app.Id}") { UseShellExecute = true });
        return $"{app.Name} باز شد.";
    }

    public string CloseApp(string name)
    {
        var key = AppCatalog.Norm(_catalog.ResolveAlias(name));
        if (key.Length < 2) return "نام برنامه را متوجه نشدم.";

        int closed = 0;
        foreach (var p in Process.GetProcesses())
        {
            try
            {
                if (p.MainWindowHandle == IntPtr.Zero) continue;
                var pn = AppCatalog.Norm(p.ProcessName);
                var title = AppCatalog.Norm(p.MainWindowTitle);
                if (pn.Contains(key) || key.Contains(pn) || title.Contains(key))
                    if (p.CloseMainWindow()) closed++;   // graceful close, like taskkill without /F
            }
            catch { /* process exited or access denied */ }
        }
        return closed > 0 ? "بسته شد." : "برنامه‌ی بازی با این اسم پیدا نکردم.";
    }

    // ---------- volume ----------
    private static MMDevice Device() =>
        new MMDeviceEnumerator().GetDefaultAudioEndpoint(DataFlow.Render, Role.Multimedia);

    public string SetVolume(int level)
    {
        level = Math.Clamp(level, 0, 100);
        Device().AudioEndpointVolume.MasterVolumeLevelScalar = level / 100f;
        return $"صدا روی {level} شد.";
    }

    public string ChangeVolume(int delta)
    {
        var v = Device().AudioEndpointVolume;
        int cur = (int)Math.Round(v.MasterVolumeLevelScalar * 100);
        int now = Math.Clamp(cur + delta, 0, 100);
        v.MasterVolumeLevelScalar = now / 100f;
        return $"صدا روی {now} شد.";
    }

    // ---------- brightness (laptop panel via WMI) ----------
    public string SetBrightness(int level)
    {
        level = Math.Clamp(level, 0, 100);
        using var searcher = new ManagementObjectSearcher(@"root\WMI", "SELECT * FROM WmiMonitorBrightnessMethods");
        bool ok = false;
        foreach (ManagementObject mo in searcher.Get())
        {
            mo.InvokeMethod("WmiSetBrightness", new object[] { (uint)1, (byte)level });
            ok = true;
        }
        return ok ? $"روشنایی روی {level} شد." : "روشنایی این نمایشگر قابل تنظیم نیست.";
    }

    // ---------- screenshot ----------
    public string TakeScreenshot()
    {
        var bounds = SystemInformation.VirtualScreen;
        using var bmp = new Bitmap(bounds.Width, bounds.Height);
        using (var g = Graphics.FromImage(bmp))
            g.CopyFromScreen(bounds.Left, bounds.Top, 0, 0, bounds.Size);

        var dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyPictures), "Jarvis");
        Directory.CreateDirectory(dir);
        var file = Path.Combine(dir, $"screenshot_{DateTime.Now:yyyyMMdd_HHmmss}.png");
        bmp.Save(file, ImageFormat.Png);
        return "اسکرین‌شات گرفته شد.";
    }

    // ---------- web ----------
    public string OpenWebsite(string name)
    {
        // Google "I'm Feeling Lucky" jumps straight to the first result.
        OpenUrl($"https://www.google.com/search?q={Uri.EscapeDataString(name)}&btnI=1");
        return $"{name} باز شد.";
    }

    public string SearchWeb(string query)
    {
        OpenUrl($"https://www.google.com/search?q={Uri.EscapeDataString(query)}");
        return "جست‌وجو انجام شد.";
    }

    private static void OpenUrl(string url) =>
        Process.Start(new ProcessStartInfo(url) { UseShellExecute = true });

    // ---------- argument helpers ----------
    private static string Str(JsonObject? a, string key) => a?[key]?.ToString() ?? "";

    private static int Int(JsonObject? a, string key)
    {
        var s = ToAsciiDigits(a?[key]?.ToString() ?? "0");
        return double.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out var v) ? (int)Math.Round(v) : 0;
    }

    private static string ToAsciiDigits(string s)
    {
        var chars = s.Select(c =>
            c >= '\u06F0' && c <= '\u06F9' ? (char)('0' + (c - '\u06F0')) :
            c >= '\u0660' && c <= '\u0669' ? (char)('0' + (c - '\u0660')) : c);
        return new string(chars.ToArray());
    }
}
