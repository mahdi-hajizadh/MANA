# Mana roadmap

## Done
- [x] Conversation memory + focus for pronouns
- [x] Intent router (quit / chat / action / confirm) before Ollama
- [x] Multi-step tool calls + confirmation safety for sensitive actions (including fast-path print and app close)
- [x] Persian chat (Dorna) + tools (`qwen3:8b`)
- [x] Session mode after wake until «خاموش شو»
- [x] Streaming / batched TTS + liquid-glass overlay (focus-safe, auto-restart)
- [x] Offline TTS fallback (Piper CLI when configured, Windows SAPI fallback)
- [x] Lightweight wake STT for «Hey Mana» (`tiny.en` CPU model, with `Hey Jarvis` openWakeWord fallback)
- [x] Shamsi (Jalali) date & time support (pure-Python Gregorian-to-Jalali conversion)
- [x] Rotating file logs (`mana.log`, 2 MB × 3 backups)
- [x] Automated test suite (`pytest`, 176+ tests)
- [x] Files (valid PDF/DOCX/XLSX/PPTX), Everything search, clipboard, timers, media, windows
- [x] Jarvis-like OS extras: time/date, battery, lock, settings, type-into-window, web lookup, sleep/shutdown/recycle (confirm)
- [x] Packaged installer (PyInstaller + Inno Setup `Mana-Setup-v0.4.0.exe`, portable zip, `build_release.ps1`, and automated GitHub Actions CI/Releases)
- [x] Cross-platform **Rust + Tauri v2** desktop rewrite (`v1.0.0`) with native file indexer, offline Piper TTS default, and resumable model manager
- [x] **Screen awareness & UI click automation** (`v1.1.0`) — on-demand `capture_screen`, `inspect_ui_tree`, OCR fallback, VLM planning, and dry-run GUI clicks
- [x] **Visual Guide & Dry-Run Overlay** (`v1.1.0`) — transparent RTL overlay with `box`, `arrow`, `label`, `cursor_target`, and interactive confirm cards
- [x] **Barge-in & Kill Switch** (`v1.1.0` / `v1.2.0`) — live background audio capture loop (`cpal` / PipeWire / ALSA), real-time VAD barge-in, OS-wide `Esc × 2` hook (Win32 / X11 with Wayland fallback), and human **Mouse Override** guard
- [x] **MCP Client Support** (`v1.1.0`) — stdio & HTTP/SSE MCP servers with hot-reload and confirmation gating
- [x] **Multi-step autonomous GUI workflows** (`v1.2.0`) — bounded `Plan → Act → Observe → Verify` loop with stuck detection, interruptible delays, and live RTL step progress pill

## Next
1. **Custom wake «Hey Mana» ONNX weights** — ONNX wake interface (`ort`) and lightweight phrase wake work now; train production `hey_mana.onnx` weights for lowest CPU usage (see `wake_training/README.md`)
2. **Deeper OS integrations** — calendar/email plugins, richer multi-app workflows, and native Wayland global shortcut portals

See [docs/V1_1_DESIGN.md](docs/V1_1_DESIGN.md) and [docs/V1_2_DESIGN.md](docs/V1_2_DESIGN.md) for current architecture details.
