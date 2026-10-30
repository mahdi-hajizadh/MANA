# Changelog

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
