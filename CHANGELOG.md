# Changelog

## [0.2.0] — 2026-10-30 — Stable personal release

First stable **Mana** (Python) release for daily use on Windows.

### Included
- Always-on tray + Windows login auto-start
- Wake word: openWakeWord `hey_jarvis` (custom «Hey Mana» not yet)
- Persian STT (faster-whisper) + Ollama tool calling (`qwen3:8b`)
- Memory / focus («بازش کن», «همون», «اولی»)
- Confirm before print / close app
- Apps, volume, brightness, screenshot, web
- Files: create, open, print (copies)
- Everything SDK fast search (`Everything64.dll`)
- Clipboard summarize/translate, timers, media keys, window min/max
- Sentence TTS (edge-tts) + barge-in («بس کن»)

### Requirements (not bundled)
- Windows 10/11 x64
- Python 3.11+ (tested on 3.13) + venv
- [Ollama](https://ollama.com) with `qwen3:8b`
- Whisper model path in `config.json` (e.g. `D:\python\models\large-v3`)
- [Everything](https://www.voidtools.com/) running for disk search
- Microphone; CUDA optional for faster Whisper
- Internet for edge-tts

### Not in this release
- Custom wake word «Mana»
- Offline TTS (Piper)
- Siri-like overlay UI
- Screen OCR / UI clicking

## [0.1.0]
Legacy early JARVIS snapshot (pre-Mana rename).
