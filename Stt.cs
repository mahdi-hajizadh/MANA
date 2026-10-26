using System.Text;
using NAudio.Wave;
using Whisper.net;

namespace Jarvis;

/// <summary>Persian speech-to-text with whisper.cpp (Whisper.net), GPU via CUDA runtime when available.</summary>
public sealed class Stt : IDisposable
{
    private readonly WhisperFactory _factory;
    private readonly WhisperProcessor _processor;

    public Stt(Config cfg)
    {
        _factory = WhisperFactory.FromPath(cfg.WhisperModelPath);
        _processor = _factory.CreateBuilder()
            .WithLanguage("fa")
            .WithPrompt(cfg.WhisperPrompt)
            .Build();
    }

    public async Task<string> TranscribeAsync(short[] pcm16k)
    {
        byte[] wavBytes;
        using (var ms = new MemoryStream())
        {
            using (var writer = new WaveFileWriter(ms, new WaveFormat(16000, 16, 1)))
            {
                var bytes = new byte[pcm16k.Length * 2];
                Buffer.BlockCopy(pcm16k, 0, bytes, 0, bytes.Length);
                writer.Write(bytes, 0, bytes.Length);
            }
            wavBytes = ms.ToArray();
        }

        var sb = new StringBuilder();
        using var wav = new MemoryStream(wavBytes);
        await foreach (var seg in _processor.ProcessAsync(wav))
            sb.Append(seg.Text);
        return sb.ToString().Trim();
    }

    public void Dispose()
    {
        _processor.Dispose();
        _factory.Dispose();
    }
}
