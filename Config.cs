using System.Text.Json;

namespace Jarvis;

public sealed class Config
{
    public string OllamaUrl { get; set; } = "http://localhost:11434";
    public string OllamaModel { get; set; } = "qwen3:8b";
    public string WhisperModelPath { get; set; } = @"D:\python\models\ggml-large-v3.bin";
    public string WhisperPrompt { get; set; } = "";
    public string PorcupineAccessKey { get; set; } = "";
    public string PythonExe { get; set; } = "python";
    public string TtsVoice { get; set; } = "fa-IR-FaridNeural";
    public int SpeechRms { get; set; } = 500;
    public int SilenceMs { get; set; } = 1000;
    public int NoSpeechMs { get; set; } = 4000;
    public int MaxRecordMs { get; set; } = 12000;

    public static Config Load()
    {
        var path = Path.Combine(AppContext.BaseDirectory, "config.json");
        if (!File.Exists(path))
        {
            var c = new Config();
            File.WriteAllText(path, JsonSerializer.Serialize(c, new JsonSerializerOptions { WriteIndented = true }));
            return c;
        }
        return JsonSerializer.Deserialize<Config>(File.ReadAllText(path)) ?? new Config();
    }
}
