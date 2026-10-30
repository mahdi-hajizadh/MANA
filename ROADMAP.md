# Mana roadmap

## Done
- [x] Conversation memory + focus for pronouns
- [x] Intent router (quit / chat / action / confirm) before Ollama
- [x] Multi-step tool calls + confirmation for sensitive actions
- [x] Persian chat (Dorna) + tools (`qwen3:8b`)
- [x] Session mode after wake until «خاموش شو»
- [x] Streaming / batched TTS + liquid-glass overlay
- [x] Files, Everything search, clipboard, timers, media, windows
- [x] Jarvis-like OS extras: time/date, battery, lock, settings, type-into-window, web lookup, sleep/shutdown/recycle (confirm)

## Next (real Jarvis gaps)
1. **Custom wake «Hey Mana» ONNX** — phrase wake works now («هی مانا»); train openWakeWord in WSL for lower CPU (see `wake_training/README.md`)
2. **Offline TTS** — Piper behind `speak()`
3. **Screen awareness** — OCR «این چی نوشته؟» + UI click automation
4. **Deeper OS** — calendar/email, smarter multi-app workflows, delete-file with confirm
5. **Packaged installer** — single setup.exe / Releases asset

Build overlay: `powershell -File build_overlay.ps1` (needs .NET 8+ SDK).

Note: Everything SDK / some wake training data may be **non-commercial** — re-check before selling Mana.
