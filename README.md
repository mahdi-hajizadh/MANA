# Mana — Always-On Voice Assistant (Python)

Jarvis-style Windows assistant: tray icon, always listens for the wake word, then runs commands with memory, confirmations, and multi-step tools.

```
Wake word → Whisper STT → Mana brain (memory + tools) → actions → sentence TTS
```

## Quick start
```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python main.py
```

Always-on at login:
```bash
.venv\Scripts\python main.py --install-startup
```

Say **Hey Jarvis**, then a Persian command.

## What works now
| Area | Features |
|------|----------|
| Brain | Conversation memory, pronoun focus («بازش کن»), multi-tool steps, yes/no confirm for print/close, Persian chat replies |
| Voice | Sentence-by-sentence TTS, barge-in (loud speech / «بس کن»), always-listen tray |
| Files | Create / open / print (with copies) under Desktop/Documents/Downloads |
| System | Volume, brightness, screenshot, websites, apps |
| Context | Clipboard summarize/translate, active window title |
| Extra | Timers/reminders, media keys, minimize/maximize window |

## Config (`config.json`)
- `ollama_model` — tool-calling model
- `chat_model` — optional separate model for free chat / clipboard (defaults to same)
- Whisper / TTS / wake settings

## Not done yet (roadmap)
- Custom wake word **«مانا»** (train openWakeWord; still `hey_jarvis`)
- Offline TTS (Piper) for air-gapped / sellable builds
- Everything SDK fast file search
- Screen OCR / UI click («این چی نوشته؟», «روی ارسال کلیک کن»)
- Richer calendar/email integrations

See `ROADMAP.md` for the full backlog.

## Layout
`main.py`, `brain.py`, `memory.py`, `actions.py`, `files.py`, `windows_ctx.py`, `timers.py`, `startup.py`, `audio/`, `config.json`
