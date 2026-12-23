using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Media.Animation;
using System.Windows.Threading;

namespace Mana.Overlay;

public partial class MainWindow : Window
{
    private readonly DispatcherTimer _hideTimer = new();
    private CancellationTokenSource? _stdinCts;
    private bool _isHiding;

    public MainWindow()
    {
        InitializeComponent();
        Closed += Window_Closed;
        _hideTimer.Tick += (_, _) =>
        {
            _hideTimer.Stop();
            PlayHide();
        };
    }

    private void Window_Loaded(object sender, RoutedEventArgs e)
    {
        PositionTopCenter();
        Hide();
        Opacity = 0;
        var cts = new CancellationTokenSource();
        _stdinCts = cts;
        _ = Task.Run(async () =>
        {
            try
            {
                await ReadStdinLoop(cts.Token);
            }
            finally
            {
                cts.Dispose();
            }
        });
    }

    private void Window_Closed(object? sender, EventArgs e)
    {
        _hideTimer.Stop();
        try
        {
            _stdinCts?.Cancel();
        }
        catch (ObjectDisposedException)
        {
        }
        _stdinCts = null;
    }

    private void PositionTopCenter()
    {
        // Measure after layout so SizeToContent is accurate
        UpdateLayout();
        var work = SystemParameters.WorkArea;
        Left = work.Left + (work.Width - ActualWidth) / 2;
        Top = work.Top + 40;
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
        }
        catch
        {
        }
        finally
        {
            if (!ct.IsCancellationRequested && !Dispatcher.HasShutdownStarted && !Dispatcher.HasShutdownFinished)
            {
                Dispatcher.Invoke(() => Application.Current?.Shutdown());
            }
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
        }
    }

    private void SetTexts(JsonElement root)
    {
        if (root.TryGetProperty("status", out var s))
            StatusText.Text = s.GetString() ?? StatusText.Text;
        if (root.TryGetProperty("body", out var b))
            BodyText.Text = b.GetString() ?? "";
        // Grow with body text; keep centered
        Dispatcher.BeginInvoke(PositionTopCenter, DispatcherPriority.Loaded);
    }

    private void PlayShow()
    {
        _hideTimer.Stop();
        _isHiding = false;
        var hide = (Storyboard)FindResource("HideStory");
        hide.Stop(this);
        Show();
        PositionTopCenter();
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
        _isHiding = true;
        var pulse = (Storyboard)FindResource("PulseStory");
        pulse.Stop(this);
        var hide = (Storyboard)FindResource("HideStory");
        hide.Begin(this, true);
    }

    private void HideStory_Completed(object? sender, EventArgs e)
    {
        if (!_isHiding)
            return;
        _isHiding = false;
        Hide();
        Opacity = 0;
    }
}
