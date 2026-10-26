using System.Drawing;
using System.Windows.Forms;

namespace Jarvis;

internal static class Program
{
    [STAThread]
    private static void Main()
    {
        using var mutex = new Mutex(true, "Jarvis.SingleInstance", out bool isFirst);
        if (!isFirst) return;   // single-instance guard

        Application.SetHighDpiMode(HighDpiMode.PerMonitorV2);
        Application.EnableVisualStyles();
        Application.Run(new TrayContext());
    }
}

/// <summary>Runs in the background with a tray icon; everything else happens on worker threads.</summary>
internal sealed class TrayContext : ApplicationContext
{
    private readonly NotifyIcon _tray;
    private Listener? _listener;
    private Stt? _stt;

    public TrayContext()
    {
        var menu = new ContextMenuStrip();
        menu.Items.Add("خروج", null, (_, _) => Quit());
        _tray = new NotifyIcon
        {
            Icon = SystemIcons.Application,
            Text = "JARVIS",
            Visible = true,
            ContextMenuStrip = menu
        };
        Task.Run(Init);
    }

    private async Task Init()
    {
        try
        {
            var cfg = Config.Load();
            if (cfg.PorcupineAccessKey.StartsWith("PUT_"))
            {
                Balloon("AccessKey پورکوپاین در config.json خالی است.");
                return;
            }

            var catalog = new AppCatalog();
            await catalog.LoadAsync();

            _stt = new Stt(cfg);
            var tts = new Tts(cfg);
            var brain = new Brain(cfg, new Actions(catalog));

            _listener = new Listener(cfg, async pcm =>
            {
                var text = await _stt.TranscribeAsync(pcm);
                Log.Info($"Heard: {text}");
                if (text.Length < 2) return;
                var reply = await brain.HandleAsync(text);
                Log.Info($"Reply: {reply}");
                await tts.SpeakAsync(reply);
            });
            _listener.Start();
            Balloon("جارویس آماده است.");
        }
        catch (Exception ex)
        {
            Log.Error("Init failed", ex);
            Balloon("خطا در راه‌اندازی؛ jarvis.log را ببین.");
        }
    }

    private void Balloon(string msg) => _tray.ShowBalloonTip(3000, "JARVIS", msg, ToolTipIcon.Info);

    private void Quit()
    {
        _tray.Visible = false;
        _listener?.Dispose();
        _stt?.Dispose();
        _tray.Dispose();
        Application.Exit();
    }
}
