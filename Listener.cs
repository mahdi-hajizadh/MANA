using System.Collections.Concurrent;
using System.Media;
using NAudio.Wave;
using Pv;

namespace Jarvis;

/// <summary>Mic capture + wake word ("JARVIS") + simple energy-based end-of-speech detection.</summary>
public sealed class Listener : IDisposable
{
    private enum State { WaitingForWake, Recording }

    private readonly Config _cfg;
    private readonly Func<short[], Task> _onUtterance;
    private readonly Porcupine _porcupine;
    private readonly WaveInEvent _mic;
    private readonly BlockingCollection<short[]> _frames = new(200);
    private readonly List<byte> _pending = new();
    private readonly Thread _worker;
    private readonly int _frameLen;
    private const double FrameMs = 32.0;   // 512 samples @ 16 kHz

    public Listener(Config cfg, Func<short[], Task> onUtterance)
    {
        _cfg = cfg;
        _onUtterance = onUtterance;

        _porcupine = Porcupine.FromBuiltInKeywords(
            cfg.PorcupineAccessKey,
            new List<BuiltInKeyword> { BuiltInKeyword.JARVIS });

        _frameLen = _porcupine.FrameLength;
        _mic = new WaveInEvent
        {
            WaveFormat = new WaveFormat(_porcupine.SampleRate, 16, 1),
            BufferMilliseconds = 32
        };
        _mic.DataAvailable += OnData;
        _worker = new Thread(Loop) { IsBackground = true, Name = "JarvisListener" };
    }

    public void Start()
    {
        _worker.Start();
        _mic.StartRecording();
        Log.Info("Listener started");
    }

    private void OnData(object? sender, WaveInEventArgs e)
    {
        try
        {
            _pending.AddRange(new ArraySegment<byte>(e.Buffer, 0, e.BytesRecorded));
            int bytesPerFrame = _frameLen * 2;
            while (_pending.Count >= bytesPerFrame)
            {
                var tmp = new byte[bytesPerFrame];
                _pending.CopyTo(0, tmp, 0, bytesPerFrame);
                _pending.RemoveRange(0, bytesPerFrame);
                var frame = new short[_frameLen];
                Buffer.BlockCopy(tmp, 0, frame, 0, bytesPerFrame);
                _frames.TryAdd(frame);   // drops frames if the consumer is busy
            }
        }
        catch (InvalidOperationException) { /* shutting down */ }
    }

    private void Loop()
    {
        var state = State.WaitingForWake;
        var rec = new List<short>();
        bool heardSpeech = false;
        int silentFrames = 0, totalFrames = 0;

        int silenceLimit = (int)(_cfg.SilenceMs / FrameMs);
        int noSpeechLimit = (int)(_cfg.NoSpeechMs / FrameMs);
        int maxFrames = (int)(_cfg.MaxRecordMs / FrameMs);

        foreach (var frame in _frames.GetConsumingEnumerable())
        {
            try
            {
                if (state == State.WaitingForWake)
                {
                    if (_porcupine.Process(frame) >= 0)
                    {
                        Log.Info("Wake word detected");
                        SystemSounds.Asterisk.Play();
                        state = State.Recording;
                        rec.Clear();
                        heardSpeech = false;
                        silentFrames = totalFrames = 0;
                    }
                    continue;
                }

                rec.AddRange(frame);
                totalFrames++;
                if (Rms(frame) > _cfg.SpeechRms) { heardSpeech = true; silentFrames = 0; }
                else silentFrames++;

                bool done = (heardSpeech && silentFrames >= silenceLimit)
                            || (!heardSpeech && totalFrames >= noSpeechLimit)
                            || totalFrames >= maxFrames;
                if (!done) continue;

                state = State.WaitingForWake;
                if (heardSpeech)
                {
                    _onUtterance(rec.ToArray()).GetAwaiter().GetResult();
                    while (_frames.TryTake(out _)) { }   // drop audio captured while Jarvis was busy/speaking
                }
            }
            catch (Exception ex)
            {
                Log.Error("Listener loop", ex);
                state = State.WaitingForWake;
            }
        }
    }

    private static double Rms(short[] f)
    {
        double sum = 0;
        foreach (var s in f) sum += (double)s * s;
        return Math.Sqrt(sum / f.Length);
    }

    public void Dispose()
    {
        try { _mic.StopRecording(); } catch { }
        _mic.Dispose();
        _frames.CompleteAdding();
        _porcupine.Dispose();
    }
}
