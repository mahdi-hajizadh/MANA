using System.Text.Json.Nodes;

namespace Jarvis;

/// <summary>Tool definitions sent to the local LLM (Ollama tool calling).</summary>
public static class Tools
{
    public static JsonArray Schema() => new(
        Tool("open_app", "باز کردن یک برنامه نصب‌شده روی ویندوز", Props(("name", Str("نام برنامه، همان‌طور که کاربر گفته"))), "name"),
        Tool("close_app", "بستن یک برنامه در حال اجرا", Props(("name", Str("نام برنامه"))), "name"),
        Tool("set_volume", "تنظیم دقیق صدای سیستم روی یک عدد", Props(("level", Int("عدد بین ۰ تا ۱۰۰"))), "level"),
        Tool("change_volume", "زیاد یا کم کردن صدا به اندازه‌ی مشخص؛ عدد مثبت یعنی بلندتر، منفی یعنی کم‌تر", Props(("delta", Int("مقدار تغییر بین ۱۰۰- تا ۱۰۰"))), "delta"),
        Tool("set_brightness", "تنظیم روشنایی صفحه روی یک عدد", Props(("level", Int("عدد بین ۰ تا ۱۰۰"))), "level"),
        Tool("take_screenshot", "گرفتن اسکرین‌شات از صفحه"),
        Tool("open_website", "باز کردن یک وب‌سایت با اسم آن", Props(("name", Str("نام سایت، مثل یوتیوب"))), "name"),
        Tool("search_web", "جست‌وجو در گوگل", Props(("query", Str("متن جست‌وجو"))), "query")
    );

    private static JsonObject Tool(string name, string desc, JsonObject? props = null, params string[] required) => new()
    {
        ["type"] = "function",
        ["function"] = new JsonObject
        {
            ["name"] = name,
            ["description"] = desc,
            ["parameters"] = new JsonObject
            {
                ["type"] = "object",
                ["properties"] = props ?? new JsonObject(),
                ["required"] = new JsonArray(required.Select(r => (JsonNode?)JsonValue.Create(r)).ToArray())
            }
        }
    };

    private static JsonObject Props(params (string Key, JsonObject Def)[] items)
    {
        var o = new JsonObject();
        foreach (var (k, d) in items) o[k] = d;
        return o;
    }

    private static JsonObject Str(string d) => new() { ["type"] = "string", ["description"] = d };
    private static JsonObject Int(string d) => new() { ["type"] = "integer", ["description"] = d };
}
