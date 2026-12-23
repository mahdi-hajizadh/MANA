# Changelog

## [0.4.0] — 2026-12-23 — Hardening, Packaging & Windows Installer

Major reliability, safety, packaging, and test-coverage release.

### New
- **Windows App & Installer**: PyInstaller (`--onedir`, `mana.spec`) + Inno Setup 6 (`packaging/mana_installer.iss`) producing `Mana-Setup-v0.4.0.exe` (per-user, no admin/UAC required) and portable `Mana-v0.4.0-windows-x64.zip`
- **One-click release build**: `build_release.ps1` publishes the WPF overlay, generates `packaging/mana.ico`, builds the PyInstaller bundle, creates the portable zip, and compiles the Inno Setup installer when `iscc` is available
- **PyInstaller-aware paths**: centralized `paths.py` supporting portable `config.json`, `MANA_CONFIG` override, auto-seeding user config in `%LOCALAPPDATA%\Mana\`, and safe log placement; frozen-mode support across `config.py`, `startup.py`, `ui/overlay.py`, `everything_search.py`, `installed_apps.py`, `audio/stt.py`, `system_ops.py`, and `main.py`
- **GitHub Actions CI & Releases**: `.github/workflows/ci.yml` (cross-platform pytest + Windows WPF overlay build) and `.github/workflows/release.yml` (automated tagged builds & GitHub Release asset uploads)
- **Shamsi (Jalali) calendar**: pure-Python Gregorian-to-Jalali conversion with Persian month names and digits in spoken date/time
- **Offline TTS fallback**: Piper CLI support (`tts_engine: "piper"` or fallback via `piper_bin`/`piper_model`) and safe Windows SAPI fallback (text passed via `MANA_TTS_TEXT` env var, no PowerShell string interpolation)
- **Lightweight wake STT**: dedicated `tiny.en` CPU/int8 Whisper model (`wake_whisper_model`) for **Hey Mana** phrase spotting with `Hey Jarvis` openWakeWord fallback
- **Rotating logs**: `RotatingFileHandler` on `mana.log` (2 MB max, 3 backups)
- **Automated test suite**: 176+ deterministic `pytest` tests (`pytest.ini`, `requirements-dev.txt`, `tests/`)
- **MIT License**: added `LICENSE` with third-party notices

### Fixed
- **Confirmation safety (P0)**: eliminated confirmation bypass in fast-path `print_intent` and `CLOSE_WORDS` app closing in `actions.py`; both now set `MEM.pending` and ask for confirmation
- **64-bit Win32 ctypes (P0)**: explicit `argtypes`/`restype` for all clipboard/window Win32 APIs and proper `GlobalLock`/`SetClipboardData` error cleanup in `windows_ctx.py`
- **Clipboard & safe launchers (P0)**: defined missing `KEYEVENTF_KEYUP`, restored previous clipboard in `type_into_foreground()`, and replaced `cmd /c start` with `os.startfile()` / `webbrowser.open()`
- **Overlay focus & recovery (P0)**: WPF overlay no longer steals focus (`ShowActivated="False"`, `Focusable="False"`, removed `Activate()`), fixed `HideStory` race, and added dead-process/broken-pipe auto-restart with cooldown in `ui/overlay.py`
- **Focus tracking (P0)**: fast-path `actions.handle()` now updates `MEM.set_focus(...)` consistently for follow-up pronoun commands
- **Intent & ASR routing (P1)**: removed `"چاربیس"` from `wants_quit()`, switched `is_yes()`/`is_no()` to Unicode word-boundary matching, cleaned up timer unit parsing, and removed dead `delete_file_tool` from `brain.SENSITIVE`
- **Files, Search & Startup (P1)**: fixed Windows FILETIME 1601 epoch in `everything_search.py`, made `startup.is_installed()` check both `Mana.lnk` and `Mana.vbs`, generated valid minimal PDF 1.4 and OpenXML `.pptx` files instead of 0-byte stubs, and made `installed_apps.py` lazy-loaded and thread-safe
- **Audio thread-safety & cleanup (P1)**: added locks around STT/wake/TTS, lazy VAD and `pygame.mixer` init, unique temp TTS files deleted in `finally:` (including full-queue stop/drain race), stricter wake phrase matching, and cleaner `_clean_for_speech()` URL/path ordering
- **Portable defaults & hygiene (P2)**: changed default `whisper_model_path` to `"large-v3"`, updated `pycaw` pin to `>=20240210`, guarded Windows-only imports for Linux testing, and updated `.gitignore` and docs

## [0.3.0] — 2026-10-30 — Conversation + Persian UX

Daily-use Mana with session mode, faster speech, and stronger Persian chat.

### New / improved
- Conversation session after one wake — no need to repeat «Hey Jarvis» until quit
- Quit phrases: «خاموش شو»، «بستش»، «خداحافظ» close Mana for real
- Silent tray start — overlay only after wake
- Liquid-glass WPF overlay (no black chrome box)
- Streaming + batched TTS (fewer gaps between sentences)
- Persian chat model: PartAI Dorna via Ollama (`partai/dorna-llama3:8b-instruct-q4_0`)
- Tools still on `qwen3:8b`
- Instant capability answer + early «چشم» on tool commands
- Faster Whisper decode + warm-up at startup
- Persian-only tool status lines for cleaner TTS

### Requirements (not bundled)
- Windows 10/11 x64
- Python 3.11+ (tested on 3.13) + venv
- [Ollama](https://ollama.com) with:
  - `partai/dorna-llama3:8b-instruct-q4_0` (chat)
  - `qwen3:8b` (tools)
- Whisper model path in `config.json` (e.g. `D:\python\models\large-v3`)
- [Everything](https://www.voidtools.com/) running for disk search
- Microphone; CUDA optional for faster Whisper
- Internet for edge-tts
- .NET 8 runtime to build/run `Mana.Overlay` (optional soft UI)

### Not in this release
- Custom wake word «Hey Mana»
- Offline TTS (Piper)
- Packaged installer / single .exe
- Screen OCR / UI clicking

## [0.2.0] — 2026-10-30 — Stable personal release

First stable **Mana** (Python) release for daily use on Windows.

### Included
- Always-on tray + Windows login auto-start
- Wake word: openWakeWord `hey_jarvis`
- Persian STT (faster-whisper) + Ollama tool calling (`qwen3:8b`)
- Memory / focus, confirm before print / close app
- Apps, volume, brightness, screenshot, web, files, Everything search
- Clipboard, timers, media keys, sentence TTS

## [0.1.0]
Legacy early JARVIS snapshot (pre-Mana rename).
