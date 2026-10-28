# Mana — Always-On Voice Assistant (Python)

Jarvis-style Windows assistant: stays in the tray, **always listens** for the wake word, then runs your command. No need to open an app each time — install auto-start once and it comes up when Windows signs you in.

```
Wake word → Whisper STT → Ollama brain / keyword actions → edge-tts reply
```

## Quick start
1. Create a venv and install deps:
   ```bash
   python -m venv .venv
   .venv\Scripts\pip install -r requirements.txt
   ```
2. Edit `config.json` (Whisper path, Ollama model, TTS voice).
3. Keep **Ollama** installed (Mana will try to start `ollama serve` if needed).
4. Run once (console):
   ```bash
   .venv\Scripts\python main.py
   ```
5. Say **Hey Jarvis**, then your Persian command.

## Always on like Siri (recommended)
Install login auto-start (hidden tray, no console):

```bash
.venv\Scripts\python main.py --install-startup
```

After that:
- Sign out / reboot → Mana starts by itself
- Blue tray icon = listening in the background
- Quit from the tray menu if you need to stop it

Other commands:
```bash
.venv\Scripts\python main.py --startup-status
.venv\Scripts\python main.py --uninstall-startup
```

Silent launch without installing startup:
```bash
.venv\Scripts\pythonw main.py
```

## Layout
| Path | Role |
|------|------|
| `main.py` | Tray + always-listen loop + startup CLI |
| `startup.py` | Windows Startup shortcut / VBS installer |
| `config.json` | Settings |
| `audio/` | Wake word, recorder, STT, TTS |
| `brain.py` | Ollama tool calling |
| `actions.py` | Keyword fallback |
| `installed_apps.py` | Launch apps from Start menu |

## Wake word
Built-in openWakeWord model is still **`hey_jarvis`**. A custom **Hey Mana** model is needed to change the phrase.

## File & Windows actions
Examples (Persian speech → action):
- «یه فایل بساز اسمش notes» → creates `notes.txt` on Desktop and opens it
- «فایل notes رو باز کن» → finds and opens the file
- «فایل notes رو پرینت کن» → sends it to the default printer
- «پوشه دانلود رو باز کن» → opens Downloads in Explorer

Files are created under your user profile (Desktop / Documents / Downloads).

## Roadmap toward full Jarvis
Already in place: always-listen wake word, tray, login auto-start, apps / volume / brightness / screenshot / web / files.

Next: conversation memory, multi-step tools, calendar/email/music, proactive alerts, custom wake word.
