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

## Next (real Jarvis gaps)
1. **Custom wake «Hey Mana» ONNX** — lightweight phrase wake works now («Hey Mana»); train openWakeWord in WSL for lower CPU (see `wake_training/README.md`)
2. **Screen awareness** — OCR «این چی نوشته؟» + UI click automation
3. **Deeper OS** — calendar/email, smarter multi-app workflows, delete-file with confirm

Build overlay: `powershell -File build_overlay.ps1` (needs .NET 8+ SDK).
Build release: `powershell -File build_release.ps1` (PyInstaller + optional Inno Setup 6).

Note: Everything SDK / some wake training data may be **non-commercial** — re-check before selling Mana.
