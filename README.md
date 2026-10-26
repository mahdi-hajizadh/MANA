# JARVIS (C# / .NET 8)

دستیار صوتی فارسی برای ویندوز — نسخه‌ی C#.

## اجرا
1. نصب **.NET 8 SDK** (و برای GPU: CUDA 12).
2. ساخت AccessKey رایگان از console.picovoice.ai و گذاشتن آن در `config.json` (`PorcupineAccessKey`).
3. دانلود مدل ggml (فرمت whisper.cpp؛ مدل CTranslate2 قبلی کار نمی‌کند):
   `curl.exe -L -o D:\python\models\ggml-large-v3.bin https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3.bin`
4. مطمئن شو Ollama روشن است و `qwen3:8b` دارد؛ `PythonExe` در config به venv فعلی (که edge-tts دارد) اشاره کند.
5. در پوشه‌ی پروژه: `dotnet run -c Release`  → آیکن در tray ظاهر می‌شود. بگو «Jarvis» و بعد دستور.

## ساختار
- `Listener.cs`  میکروفون + کلمه‌ی بیدارباش + تشخیص پایان صحبت
- `Stt.cs`       Whisper (فارسی)
- `Brain.cs` / `Tools.cs`  Ollama + tool calling
- `Actions.cs` / `AppCatalog.cs`  صدا، روشنایی، اسکرین‌شات، باز/بستن برنامه، سایت
- `Tts.cs`       پاسخ صوتی
- `Program.cs`   tray + single-instance
- `config.json`, `app_aliases.json`

## تفاوت با نسخه‌ی پایتون
- openWakeWord → Porcupine (کلمه‌ی JARVIS)
- faster-whisper → whisper.cpp (Whisper.net)
- VAD → تشخیص ساده با انرژی صدا (`SpeechRms` را در config تنظیم کن)
- تنظیم صدا/روشنایی/اسکرین‌شات با NAudio / WMI / GDI+
