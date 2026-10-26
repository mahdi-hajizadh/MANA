using System.Diagnostics;
using NAudio.Wave;

namespace Jarvis;

/// <summary>Voice replies. Uses the edge-tts Python package (same voice as before) and plays the mp3 with NAudio.</summary>
public sealed class Tts
{
    private readonly Config _cfg;
    public Tts(Config cfg) => _cfg = cfg;

    public async Task SpeakAsync(string text)
    {
        if (string.IsNullOrWhiteSpace(text)) return;
        var mp3 = Path.Combine(Path.GetTempPath(), "jarvis_tts.mp3");
        try
        {
            var psi = new ProcessStartInfo(_cfg.PythonExe)
            {
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardError = true
            };
            foreach (var a in new[] { "-m", "edge_tts", "--voice", _cfg.TtsVoice, $"--text={text}", "--write-media", mp3 })
                psi.ArgumentList.Add(a);

            using var p = Process.Start(psi)!;
            string err = await p.StandardError.ReadToEndAsync();
            await p.WaitForExitAsync();
            if (p.ExitCode != 0) { Log.Error("edge-tts failed: " + err); return; }

            using var reader = new MediaFoundationReader(mp3);
            using var output = new WaveOutEvent();
            output.Init(reader);
            output.Play();
            while (output.PlaybackState == PlaybackState.Playing)
                await Task.Delay(50);
        }
        catch (Exception ex)
        {
            Log.Error("TTS", ex);
        }
    }
}
