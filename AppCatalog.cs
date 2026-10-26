using System.Diagnostics;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace Jarvis;

/// <summary>Discovers every installed app (Get-StartApps) and fuzzy-matches spoken names (with Persian aliases).</summary>
public sealed class AppCatalog
{
    public sealed record AppEntry(string Name, string Id);

    private List<AppEntry> _apps = new();
    private readonly Dictionary<string, string> _aliases = new();

    public int Count => _apps.Count;

    public async Task LoadAsync()
    {
        var aliasPath = Path.Combine(AppContext.BaseDirectory, "app_aliases.json");
        if (File.Exists(aliasPath))
        {
            var d = JsonSerializer.Deserialize<Dictionary<string, string>>(File.ReadAllText(aliasPath));
            if (d != null) foreach (var (k, v) in d) _aliases[Norm(k)] = v;
        }

        var psi = new ProcessStartInfo("powershell.exe")
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            StandardOutputEncoding = Encoding.UTF8
        };
        psi.ArgumentList.Add("-NoProfile");
        psi.ArgumentList.Add("-Command");
        psi.ArgumentList.Add("[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress");

        using var p = Process.Start(psi)!;
        string json = await p.StandardOutput.ReadToEndAsync();
        await p.WaitForExitAsync();

        var list = new List<AppEntry>();
        var node = JsonNode.Parse(json);
        if (node is JsonArray arr)
            foreach (var n in arr) Add(list, n);
        else Add(list, node);
        _apps = list;
        Log.Info($"App catalog loaded: {_apps.Count} apps");
    }

    private static void Add(List<AppEntry> list, JsonNode? n)
    {
        var name = n?["Name"]?.ToString();
        var id = n?["AppID"]?.ToString();
        if (!string.IsNullOrWhiteSpace(name) && !string.IsNullOrWhiteSpace(id))
            list.Add(new AppEntry(name!, id!));
    }

    /// <summary>Maps a spoken Persian name to its English alias if one exists, else returns the input.</summary>
    public string ResolveAlias(string spoken) =>
        _aliases.TryGetValue(Norm(spoken), out var en) ? en : spoken;

    public AppEntry? Find(string spoken)
    {
        var target = Norm(ResolveAlias(spoken));
        if (target.Length == 0) return null;

        AppEntry? best = null;
        double bestScore = 0;
        foreach (var app in _apps)
        {
            var n = Norm(app.Name);
            double score;
            if (n == target) score = 1.0;
            else if (target.Length >= 3 && (n.Contains(target) || target.Contains(n))) score = 0.9;
            else score = Similarity(n, target);
            if (score > bestScore) { bestScore = score; best = app; }
        }
        return bestScore >= 0.6 ? best : null;
    }

    public static string Norm(string s) =>
        new string(s.ToLowerInvariant()
            .Replace('ي', 'ی').Replace('ك', 'ک')
            .Where(c => !char.IsWhiteSpace(c) && c != '\u200c')
            .ToArray());

    private static double Similarity(string a, string b)
    {
        int max = Math.Max(a.Length, b.Length);
        return max == 0 ? 1 : 1.0 - (double)Levenshtein(a, b) / max;
    }

    private static int Levenshtein(string a, string b)
    {
        var d = new int[a.Length + 1, b.Length + 1];
        for (int i = 0; i <= a.Length; i++) d[i, 0] = i;
        for (int j = 0; j <= b.Length; j++) d[0, j] = j;
        for (int i = 1; i <= a.Length; i++)
            for (int j = 1; j <= b.Length; j++)
                d[i, j] = Math.Min(Math.Min(d[i - 1, j] + 1, d[i, j - 1] + 1),
                                   d[i - 1, j - 1] + (a[i - 1] == b[j - 1] ? 0 : 1));
        return d[a.Length, b.Length];
    }
}
