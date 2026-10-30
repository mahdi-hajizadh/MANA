# Mana roadmap

**Current stable line:** `v0.2.0` (GitHub Releases). Next product push: Siri-like overlay UI, then custom wake word.

## Done in current tree
- [x] Conversation memory + focus for pronouns
- [x] Multi-step tool calls in one turn
- [x] Confirmation for sensitive print/close
- [x] Persian free-chat replies (+ optional `chat_model`)
- [x] Sentence TTS + barge-in / «بس کن»
- [x] File create/open/print, clipboard, timers, media, window controls
- [x] Login auto-start + always-listen tray
- [x] **Everything SDK** file search (`everything_search.py` + `Everything64.dll`) with find/open/print, Persian ext words, system-folder filter, hit focus for «اولی / همون»
- [ ] Note: Everything SDK / sample training data licenses are often **non-commercial**; re-check before selling Mana

## Next
1. **Custom wake word «مانا»** — collect clips, train openWakeWord, set `wake_model` (trained models from mixed-license sample data = personal use only until retrain)
2. **Offline TTS** — Piper (or similar) behind the same `speak()` API — prefer a commercially friendly voice license before sale
3. **Screen awareness** — OCR / vision for «این چی نوشته؟», then UI automation clicks
4. **Deeper OS** — calendar, email, smarter window layouts, delete-file with confirm
