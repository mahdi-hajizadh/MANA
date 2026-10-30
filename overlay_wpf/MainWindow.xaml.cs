using System.IO;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Windows;
using System.Windows.Interop;
using System.Windows.Media.Animation;
using System.Windows.Threading;

namespace Mana.Overlay;

public partial class MainWindow : Window
{
    private readonly DispatcherTimer _hideTimer = new();
    private CancellationTokenSource? _stdinCts;

    public MainWindow()
    {
        InitializeComponent();
        _hideTimer.Tick += (_, _) =>
        {
            _hideTimer.Stop();
            PlayHide();
        };
    }

    private void Window_Loaded(object sender, RoutedEventArgs e)
    {
        PositionTopCenter();
        TryEnableAcrylicBlur();
        Hide(); // start invisible until Python says show
        Opacity = 0;
        _stdinCts = new CancellationTokenSource();
        _ = Task.Run(() => ReadStdinLoop(_stdinCts.Token));
    }

    private void PositionTopCenter()
    {
        var work = SystemParameters.WorkArea;
        Left = work.Left + (work.Width - Width) / 2;
        Top = work.Top + 36;
    }

    /// <summary>Windows acrylic / blur-behind for iPhone-like frosted glass.</summary>
    private void TryEnableAcrylicBlur()
    {
        try
        {
            var hwnd = new WindowInteropHelper(this).EnsureHandle();
            var accent = new AccentPolicy
            {
                AccentState = AccentState.ACCENT_ENABLE_ACRYLICBLURBEHIND,
                GradientColor = unchecked((int)0x99_1A2332), // AARRGGBB tint
            };
            var size = Marshal.SizeOf(accent);
            var ptr = Marshal.AllocHGlobal(size);
            Marshal.StructureToPtr(accent, ptr, false);
            try
            {
                var data = new WindowCompositionAttributeData
                {
                    Attribute = WindowCompositionAttribute.WCA_ACCENT_POLICY,
                    SizeOfData = size,
                    Data = ptr,
                };
                SetWindowCompositionAttribute(hwnd, ref data);
            }
            finally
            {
                Marshal.FreeHGlobal(ptr);
            }
        }
        catch
        {
            // Visual glass gradient still applies without OS blur
        }
    }

    private async Task ReadStdinLoop(CancellationToken ct)
    {
        try
        {
            using var reader = new StreamReader(Console.OpenStandardInput());
            while (!ct.IsCancellationRequested)
            {
                var line = await reader.ReadLineAsync(ct);
                if (line is null)
                    break;
                if (string.IsNullOrWhiteSpace(line))
                    continue;
                Dispatcher.Invoke(() => ApplyCommand(line));
            }
        }
        catch (OperationCanceledException)
        {
            // shutting down
        }
        catch
        {
            // stdin closed
        }
        finally
        {
            Dispatcher.Invoke(() => Application.Current.Shutdown());
        }
    }

    private void ApplyCommand(string line)
    {
        try
        {
            using var doc = JsonDocument.Parse(line);
            var root = doc.RootElement;
            var cmd = root.GetProperty("cmd").GetString() ?? "";

            switch (cmd)
            {
                case "show":
                    SetTexts(root);
                    PlayShow();
                    break;
                case "update":
                    SetTexts(root);
                    if (!IsVisible || Opacity < 0.1)
                        PlayShow();
                    break;
                case "hide":
                {
                    var delay = root.TryGetProperty("delay_ms", out var d) ? d.GetInt32() : 0;
                    ScheduleHide(delay);
                    break;
                }
                case "quit":
                    Application.Current.Shutdown();
                    break;
            }
        }
        catch
        {
            // ignore malformed lines
        }
    }

    private void SetTexts(JsonElement root)
    {
        if (root.TryGetProperty("status", out var s))
            StatusText.Text = s.GetString() ?? StatusText.Text;
        if (root.TryGetProperty("body", out var b))
            BodyText.Text = b.GetString() ?? "";
    }

    private void PlayShow()
    {
        _hideTimer.Stop();
        PositionTopCenter();
        TryEnableAcrylicBlur();
        Show();
        Activate();
        var show = (Storyboard)FindResource("ShowStory");
        show.Begin(this);
        var pulse = (Storyboard)FindResource("PulseStory");
        pulse.Begin(this, true);
    }

    private void ScheduleHide(int delayMs)
    {
        _hideTimer.Stop();
        if (delayMs <= 0)
        {
            PlayHide();
            return;
        }
        _hideTimer.Interval = TimeSpan.FromMilliseconds(delayMs);
        _hideTimer.Start();
    }

    private void PlayHide()
    {
        var pulse = (Storyboard)FindResource("PulseStory");
        pulse.Stop(this);
        var hide = (Storyboard)FindResource("HideStory");
        hide.Begin(this);
    }

    private void HideStory_Completed(object? sender, EventArgs e)
    {
        Hide();
        Opacity = 0;
    }

    #region Win32 acrylic

    private enum AccentState
    {
        ACCENT_DISABLED = 0,
        ACCENT_ENABLE_GRADIENT = 1,
        ACCENT_ENABLE_TRANSPARENTGRADIENT = 2,
        ACCENT_ENABLE_BLURBEHIND = 3,
        ACCENT_ENABLE_ACRYLICBLURBEHIND = 4,
    }

    private enum WindowCompositionAttribute
    {
        WCA_ACCENT_POLICY = 19,
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct AccentPolicy
    {
        public AccentState AccentState;
        public int AccentFlags;
        public int GradientColor;
        public int AnimationId;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct WindowCompositionAttributeData
    {
        public WindowCompositionAttribute Attribute;
        public IntPtr Data;
        public int SizeOfData;
    }

    [DllImport("user32.dll")]
    private static extern int SetWindowCompositionAttribute(IntPtr hwnd, ref WindowCompositionAttributeData data);

    #endregion
}
