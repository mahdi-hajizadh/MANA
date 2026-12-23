# Mana v0.4.0 — Always-On Persian Voice Assistant (Windows)

Tray voice assistant: wake word → Whisper → Ollama tools → Windows actions → spoken reply.

**Release:** [v0.4.0 on GitHub](https://github.com/mahdi-hajizadh/MANA/releases/tag/v0.4.0)

```
Hey Mana (or Hey Jarvis fallback) → session (keep talking) → STT → brain/tools → TTS
«خاموش شو» / «بستش» → quit Mana
```

## Download & Install (Windows App)
1. Install **[Ollama](https://ollama.com)** and pull the models:
   ```bash
   ollama pull partai/dorna-llama3:8b-instruct-q4_0
   ollama pull qwen3:8b
   ```
   (Optional: install and keep **[Everything](https://www.voidtools.com/)** running for full-disk file search.)
2. Download from [GitHub Releases](https://github.com/mahdi-hajizadh/MANA/releases/tag/v0.4.0):
   - **Installer (recommended):** `Mana-Setup-v0.4.0.exe` — per-user install (no admin/UAC required), Start Menu & optional Desktop/Startup shortcuts.
   - **Portable:** `Mana-v0.4.0-windows-x64.zip` — extract and run `Mana.exe`.
3. On first run, Mana auto-downloads the default Whisper model (`"large-v3"`). Set a local path in `config.json` or via `MANA_WHISPER_MODEL` if you prefer an offline copy.

### Build the release locally
Requires Python 3.12, `.NET 8+ SDK`, and optionally [Inno Setup 6](https://jrsoftware.org/isinfo.php) (`iscc`):
```powershell
.\build_release.ps1
```
Produces `dist\Mana-v0.4.0-windows-x64.zip` and (when `iscc` is installed) `dist\Mana-Setup-v0.4.0.exe`.

## Install from Source (Dev)
1. Install **Python 3.12**, **Ollama**, and optionally **Everything**.
2. Pull models:
   ```bash
   ollama pull partai/dorna-llama3:8b-instruct-q4_0
   ollama pull qwen3:8b
   ```
3. Clone this repository.
4. Review `config.json` (default `whisper_model_path` is `"large-v3"`, auto-downloaded on first run).
   - Override `whisper_model_path` at runtime with `MANA_WHISPER_MODEL`, or point to an alternate config file with `MANA_CONFIG`.
5. Setup:
   ```bash
   py -3.12 -m venv .venv
   .venv\Scripts\pip install -r requirements.txt
   .venv\Scripts\python main.py
   ```
   > Note: `pycaw` and `screen_brightness_control` are Windows-only. Optionally install `pywin32` if you want a native `Mana.lnk` Startup shortcut (otherwise Mana falls back to `Mana.vbs`).
6. Optional soft overlay:
   ```powershell
   .\build_overlay.ps1
   ```
7. Auto-start at login:
   ```powershell
   .venv\Scripts\python main.py --install-startup
   ```

To check or remove login auto-start later, run these from the repository root:

```powershell
.venv\Scripts\python main.py --startup-status
.venv\Scripts\python main.py --uninstall-startup
```

Say **Hey Mana** once (or **Hey Jarvis** as fallback), then keep giving Persian commands until you say **خاموش شو**. Keep **Everything** running for full-disk file search.

## Features (v0.4.0)
| Area | What you get |
|------|--------------|
| Packaging | Per-user Windows installer (`Mana-Setup-v0.4.0.exe`) + portable zip + GitHub Actions CI/Releases |
| Wake word | **Hey Mana** primary phrase spotting via lightweight `tiny.en` CPU wake STT, with **Hey Jarvis** openWakeWord fallback |
| Session | One wake → continuous commands; quit phrases close the app |
| Brain | Dorna Persian chat + `qwen3:8b` tools, memory/focus, confirmation before print/close/power actions |
| Voice | Batched streaming TTS (`edge-tts`) with offline fallback (Piper CLI or Windows SAPI), warm-up, faster Whisper |
| UI | Liquid-glass WPF overlay after wake (focus-safe, auto-restart) |
| Files | Create valid `.docx`/`.xlsx`/`.pptx`/`.pdf`, open, print (confirm) + Everything search |
| System | Apps, volume, brightness, screenshot, web, clipboard, timers, media, windows, **Shamsi (Jalali)** date/time |
| Logging | Rotating logs in `mana.log` (2 MB max, 3 backups; `%LOCALAPPDATA%\Mana\mana.log` when installed) |

## Config
See `config.json` (in portable mode next to `Mana.exe`, or auto-seeded to `%LOCALAPPDATA%\Mana\config.json` for installed builds; override path with `MANA_CONFIG`):
- **Models**: `ollama_model`, `chat_model`
- **Main STT**: `whisper_model_path` (default `"large-v3"`, auto-downloaded on first run; overridable with a local path or `MANA_WHISPER_MODEL` env var), `whisper_device`, `whisper_compute_type`, `whisper_prompt`
- **Wake word**: `wake_phrase_enabled`, `wake_phrases`, `wake_whisper_model` (default `tiny.en`), `wake_whisper_device` (default `cpu`), `wake_whisper_compute_type` (default `int8`), `wake_model` (`hey_jarvis` fallback), `wake_threshold`
- **TTS**: `tts_engine` (`edge` or `piper`), `tts_voice`, `tts_rate`, `tts_pitch`, `piper_bin`, `piper_model`

### Offline TTS fallback
When `edge-tts` fails (e.g. offline or network error), Mana automatically falls back to:
1. **Piper** CLI (if `piper_bin` and `piper_model` are configured and exist on disk), or
2. **Windows SAPI** (`System.Speech.Synthesis.SpeechSynthesizer`).

Set `"tts_engine": "piper"` in `config.json` to use Piper by default.

## Tests
Install test dependencies and run the suite with `pytest`:
```bash
pip install -r requirements-dev.txt
pytest -v
```
`pytest.ini` scopes discovery to `tests/`, so bare `pytest -v` skips interactive scripts under `experiments/`.

## Roadmap
1. Custom trained **Hey Mana** ONNX wake model
2. Screen OCR / UI click automation
3. Deeper OS integrations (calendar/email, multi-app workflows, delete-file with confirm)

Details: [ROADMAP.md](ROADMAP.md) · history: [CHANGELOG.md](CHANGELOG.md)

## License / third-party note
Released under the [MIT License](LICENSE). Before commercial redistribution, review the third-party notices in `LICENSE` for Everything SDK usage, Edge TTS voices, and any future custom wake-word training data.
