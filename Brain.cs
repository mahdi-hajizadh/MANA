using System.Text;
using System.Text.Json.Nodes;

namespace Jarvis;

/// <summary>Local LLM (Ollama, qwen3:8b, think=false, temperature 0) picks the tool; Actions executes it.</summary>
public sealed class Brain
{
    private const string SystemPrompt =
        "تو جارویس هستی، دستیار صوتی فارسی روی ویندوز. هر دستور کاربر را با فراخوانی ابزار مناسب انجام بده. " +
        "اسم برنامه یا سایت را همان‌طور که کاربر گفته به ابزار بده.";

    private readonly Config _cfg;
    private readonly Actions _actions;
    private readonly HttpClient _http = new() { Timeout = TimeSpan.FromSeconds(60) };

    public Brain(Config cfg, Actions actions)
    {
        _cfg = cfg;
        _actions = actions;
    }

    public async Task<string> HandleAsync(string text)
    {
        try
        {
            var body = new JsonObject
            {
                ["model"] = _cfg.OllamaModel,
                ["stream"] = false,
                ["think"] = false,
                ["options"] = new JsonObject { ["temperature"] = 0 },
                ["messages"] = new JsonArray(
                    new JsonObject { ["role"] = "system", ["content"] = SystemPrompt },
                    new JsonObject { ["role"] = "user", ["content"] = text }),
                ["tools"] = Tools.Schema()
            };

            using var resp = await _http.PostAsync(
                $"{_cfg.OllamaUrl.TrimEnd('/')}/api/chat",
                new StringContent(body.ToJsonString(), Encoding.UTF8, "application/json"));
            resp.EnsureSuccessStatusCode();

            var doc = JsonNode.Parse(await resp.Content.ReadAsStringAsync());
            var calls = doc?["message"]?["tool_calls"]?.AsArray();
            if (calls == null || calls.Count == 0)
                return "متوجه نشدم، دوباره بگو.";

            var replies = new List<string>();
            foreach (var call in calls)
            {
                var fn = call?["function"];
                var name = fn?["name"]?.ToString();
                var args = fn?["arguments"] as JsonObject;
                Log.Info($"Tool call: {name} {args?.ToJsonString()}");
                replies.Add(await _actions.ExecuteAsync(name, args));
            }
            return string.Join(". ", replies);
        }
        catch (Exception ex)
        {
            Log.Error("Brain/Ollama failed, using keyword fallback", ex);
            return Fallback(text);
        }
    }

    // Only used when Ollama is unreachable.
    private string Fallback(string text)
    {
        if (text.Contains("اسکرین")) return _actions.TakeScreenshot();
        if (text.Contains("باز کن"))
            return _actions.OpenApp(text.Replace("باز کن", "").Trim());
        return "مغز من در دسترس نیست.";
    }
}
