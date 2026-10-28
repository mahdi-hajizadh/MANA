# Mana — دستیار صوتی فارسی (Python)

دستیار صوتی ویندوز: بیدارباش → تشخیص گفتار → مغز (Ollama) → اجرا و پاسخ صوتی.

## اجرا
1. ساخت venv و نصب وابستگی‌ها:
   ```bash
   python -m venv .venv
   .venv\Scripts\pip install -r requirements.txt
   ```
2. مسیر مدل Whisper و بقیه را در `config.json` تنظیم کن.
3. Ollama را روشن کن و مدل `qwen3:8b` (یا مقدار `ollama_model` در config) را داشته باش.
4. اجرا:
   ```bash
   .venv\Scripts\python main.py
   ```
5. بگو «Hey Jarvis» (مدل بیدارباش فعلی openWakeWord) و بعد دستور فارسی بده.

## ساختار
- `main.py` — tray + حلقه بیدارباش/دستور
- `config.json` / `config.py` — تنظیمات
- `audio/` — wakeword، recorder، STT، TTS
- `brain.py` — Ollama + tool calling
- `actions.py` — مسیر کلیدواژه‌ای (صدا، روشنایی، اسکرین، سایت، بستن)
- `installed_apps.py` / `app_aliases.json` — باز کردن برنامه‌ها

## نکته بیدارباش
مدل سخت‌افزاری هنوز `hey_jarvis` است. برای «Hey Mana» باید مدل سفارشی openWakeWord ساخته شود.
