# Mana v0.3.0 — Always-On Persian Voice Assistant (Windows)

Tray voice assistant: wake word → Whisper → Ollama tools → Windows actions → spoken reply.

**Release:** [v0.3.0 on GitHub](https://github.com/mahdi-hajizadh/MANA/releases/tag/v0.3.0)

```
Hey Jarvis → session (keep talking) → STT → brain/tools → TTS
«خاموش شو» / «بستش» → quit Mana
```

## Install
1. Install **Python 3.12**, **Ollama**, and optionally **Everything**.
2. Pull models:
   ```bash
   ollama pull partai/dorna-llama3:8b-instruct-q4_0
   ollama pull qwen3:8b
   ```
3. Clone or download this release.
4. Edit `config.json` (Whisper model path, voices, models).
5. Setup:
   ```bash
   py -3.12 -m venv .venv
   .venv\Scripts\pip install -r requirements.txt
   .venv\Scripts\python main.py
   ```
6. Optional soft overlay:
   ```powershell
   .\build_overlay.ps1
   ```
7. Auto-start at login:
   ```bash
   .venv\Scripts\python main.py --install-startup
   ```

Say **Hey Jarvis** once, then keep giving Persian commands until you say **خاموش شو**. Keep **Everything** running for full-disk file search.

## Features (v0.3.0)
| Area | What you get |
|------|----------------|
| Session | One wake → continuous commands; quit phrases close the app |
| Brain | Dorna Persian chat + qwen3 tools, memory/focus, confirm print/close |
| Voice | Batched streaming TTS, warm-up, faster Whisper |
| UI | Liquid-glass WPF overlay after wake |
| Files | Create / open / print + Everything search |
| System | Apps, volume, brightness, screenshot, web, clipboard, timers, media, windows |

To check or remove login auto-start later, run these from the repository root:

```powershell
.venv\Scripts\python main.py --startup-status
.venv\Scripts\python main.py --uninstall-startup
```

## Config
See `config.json`: `ollama_model`, `chat_model`, Whisper path/device, `tts_voice`, wake settings.

## Roadmap
1. Custom wake word **Hey Mana**
2. Offline TTS (Piper)
3. Packaged installer
4. Screen OCR / UI click

Details: `ROADMAP.md` · history: `CHANGELOG.md`

## License / selling note
Personal use is fine. Before commercial sale, re-check licenses for Everything SDK usage, TTS voices, and any future custom wake-word training data.
