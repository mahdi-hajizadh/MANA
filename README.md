# Mana — Persian Voice Assistant (Python)

Windows tray voice assistant: wake word → speech-to-text → Ollama brain → actions + spoken reply.

## Run
1. Create a venv and install dependencies:
   ```bash
   python -m venv .venv
   .venv\Scripts\pip install -r requirements.txt
   ```
2. Set the Whisper model path and other options in `config.json`.
3. Start **Ollama** with the model in `ollama_model` (default: `qwen3:8b`).
4. Launch:
   ```bash
   .venv\Scripts\python main.py
   ```
5. Say **Hey Jarvis** (current openWakeWord model), then give a Persian command.

## Layout
| Path | Role |
|------|------|
| `main.py` | Tray icon + wake/command loop |
| `config.json` / `config.py` | Settings |
| `audio/` | Wake word, recorder, STT, TTS |
| `brain.py` | Ollama + tool calling |
| `actions.py` | Keyword fallback (volume, brightness, screenshot, web, close app) |
| `installed_apps.py` / `app_aliases.json` | Launch installed apps |

## Wake word
The built-in model is still `hey_jarvis`. A custom **Hey Mana** openWakeWord model is needed to change the phrase.

## Notes
- Spoken commands are expected in **Persian**; UI logs and assistant replies are in **English**.
- GPU Whisper needs a working CUDA stack for `whisper_device: cuda`.
