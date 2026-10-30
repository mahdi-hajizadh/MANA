# Custom wake word «Hey Mana»

Mana already wakes on:

1. Spoken English phrase: **Hey Mana** (Whisper phrase spotter — primary)
2. openWakeWord `hey_jarvis` (built-in fallback)

## Next step — real trained ONNX (higher accuracy, lower CPU)

Needs **WSL Ubuntu** (not installed on this PC yet):

```powershell
wsl --install -d Ubuntu
# reboot if asked, then open Ubuntu once to finish setup
```

Then collect ~50–100 clips of you saying **Hey Mana** (1–2s each, 16 kHz mono wav) into:

`wake_training/positive/`

And random other speech into:

`wake_training/negative/`

Training follows the official [openWakeWord](https://github.com/dscripka/openWakeWord) custom model guide inside WSL. Point `config.json`:

```json
"wake_model": "D:\\\\path\\\\to\\\\hey_mana.onnx",
"wake_phrase_enabled": false
```

(`wake_phrase_enabled: false` after the ONNX is good — saves Whisper CPU while idle.)
