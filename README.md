# Mana v0.2.0 — Always-On Persian Voice Assistant (Windows)

Tray voice assistant: wake word → Whisper → Ollama tools → Windows actions → spoken reply.

**Release:** [v0.2.0 on GitHub](https://github.com/mahdi-hajizadh/MANA/releases/tag/v0.2.0)

```
Hey Jarvis → record → STT → brain/tools → TTS
```

## Install
1. Install **Python 3.11+**, **Ollama** (`ollama pull qwen3:8b`), and optionally **Everything**.
2. Clone or download this release.
3. Edit `config.json` (Whisper model path, voices, models).
4. Setup:
   ```bash
   python -m venv .venv
   .venv\Scripts\pip install -r requirements.txt
   .venv\Scripts\python main.py
   ```
5. Auto-start at login:
   ```bash
   .venv\Scripts\python main.py --install-startup
   ```

Say **Hey Jarvis**, then a Persian command. Keep **Everything** running if you want full-disk file search.

## Features (v0.2.0)
| Area | What you get |
|------|----------------|
| Brain | Memory, focus pronouns, multi-tool, print/close confirm, Persian chat |
| Voice | Sentence TTS, barge-in, tray always-listen |
| Files | Create / open / print + Everything search |
| System | Apps, volume, brightness, screenshot, web, clipboard, timers, media, windows |

## Config
See `config.json`: `ollama_model`, `chat_model`, Whisper path/device, `tts_voice`, wake settings.

## Roadmap (after this release)
1. Siri-like overlay UI when woken  
2. Custom wake word **Hey Mana**  
3. Offline TTS (Piper)  
4. Screen OCR / UI click  

Details: `ROADMAP.md` · history: `CHANGELOG.md`

## License / selling note
Personal use is fine. Before commercial sale, re-check licenses for Everything SDK usage, TTS voices, and any future custom wake-word training data.
