# Mana v1.2.0 — Cross-Platform Persian AI Voice Assistant

A single-installer desktop voice assistant for **Windows 10/11 (x64)** and **Linux (x86_64, X11 & Wayland)**, built with **Rust**, **Tauri v2**, **React/TypeScript**, and a standalone **Python AI sidecar** (`faster-whisper`, **Piper TTS**, **Ollama** / **OpenAI-compatible LLMs**).

- **Latest Release:** [Mana v1.0.0 on GitHub Releases](https://github.com/mahdi-hajizadh/MANA/releases/tag/v1.0.0)
- **Zero manual setup:** End users do **not** need Python, .NET, or voidtools Everything installed.
- **Commercial-safe defaults:** Native Rust file indexer (replaces Everything SDK) and offline **Piper TTS** (replaces mandatory online `edge-tts`).

---

## Download & Install

Grab installers from [GitHub Releases (`v1.0.0`)](https://github.com/mahdi-hajizadh/MANA/releases/tag/v1.0.0):

| Platform | Package | Notes |
|---|---|---|
| **Windows 10/11 (x64)** | `Mana_1.0.0_x64-setup.exe` | NSIS per-user installer (recommended) |
| **Windows 10/11 (x64)** | `Mana_1.0.0_x64_en-US.msi` | MSI installer |
| **Linux (Ubuntu/Debian x86_64)** | `Mana_1.0.0_amd64.deb` | `sudo dpkg -i Mana_1.0.0_amd64.deb && sudo apt-get install -f` |
| **Linux (x86_64)** | `Mana_1.0.0_amd64.AppImage` | `chmod +x Mana_1.0.0_amd64.AppImage && ./Mana_1.0.0_amd64.AppImage` |

On first launch, the **Onboarding Wizard** detects your GPU/CPU, lets you pick a microphone, and downloads selected speech/voice models (`faster-whisper`, Piper Persian voice, `hey_mana.onnx`) with **pause/resume** and SHA-256 verification.

For LLM responses, use either:
- **Local [Ollama](https://ollama.com):** e.g. `qwen3:8b` (tools) + `partai/dorna-llama3:8b-instruct-q4_0` (Persian chat)
- **Any OpenAI-compatible HTTP endpoint:** OpenAI, OpenRouter, LM Studio, vLLM, Groq, DeepSeek, etc.

---

## Architecture

```text
Mic (crates/mana-audio: 16kHz PCM, VAD, ring buffer, ONNX wake interface)
   │
   ▼
Tauri v2 Desktop Host (app/src-tauri + React/TS RTL liquid-glass overlay & tray)
   │  NDJSON JSON-RPC 2.0 over stdin/stdout (crates/mana-protocol)
   ▼
Standalone Python AI Sidecar (sidecar/mana_sidecar, PyInstaller bundle)
   │  faster-whisper STT -> intent router -> Ollama / OpenAI-compatible LLM
   │  confirm_request/confirm_response for sensitive actions
   │  offline Piper TTS (default)
   ▼
Native OS Actions (crates/mana-platform: windows-rs / Linux zbus + PipeWire + sysfs + FileIndexer)
```

### Key Features
- **Liquid-glass RTL overlay & Visual Guide** with 6 states (`idle`, `listening`, `thinking`, `speaking`, `confirm`, `error`), interactive confirmation buttons, on-screen annotations (`box`, `arrow`, `label`, `cursor_target`, `dry_run_click`), and live multi-step workflow progress HUD.
- **Live audio capture, VAD barge-in & global kill switch (`v1.2.0`):** Continuous background mic capture (`cpal` / PipeWire / PulseAudio / ALSA), real-time barge-in while Mana speaks/acts, OS-wide `Esc × 2` hook (Win32 / X11 with graceful Wayland fallback), and automatic **Mouse Override** interrupt when the user moves the pointer.
- **Hybrid screen awareness & multi-step GUI workflows (`v1.1.0` / `v1.2.0`):** On-demand UI tree inspection, screenshot capture, OCR fallback, VLM planning, and bounded `Plan → Act → Observe → Verify` loops with stuck detection and per-step dry-run confirmation.
- **MCP client support (`v1.1.0`):** Connect external stdio and HTTP/SSE MCP servers with hot-reload, namespaced tools, and safe-by-default confirmation policies.
- **Safety-first confirmations:** Sensitive actions (`close_app`, `print_file`, `delete_file`, `sleep`, `shutdown`, `restart`, `empty_recycle_bin`) require explicit user approval in both the sidecar and the Rust host.
- **Native Rust file search (`mana-platform::indexer`):** Fast in-memory search with Persian/Arabic normalization (`ي`/`ك`) and Persian extension aliases.
- **Cross-platform OS control:** Volume, brightness, battery, Jalali/Shamsi date & time, clipboard, typing, window/media control, app launcher, screenshots, web lookup, reminders, and `.docx`/`.xlsx`/`.pptx`/`.pdf` creation.
- **Full Wayland resilience:** Graceful localized errors for restricted Wayland operations — never crashes.

---

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Monorepo layout, runtime data flow, and platform capability matrix
- [docs/V1_1_DESIGN.md](docs/V1_1_DESIGN.md) — v1.1 screen awareness, visual guide overlay, barge-in/kill switch, and MCP client spec
- [docs/V1_2_DESIGN.md](docs/V1_2_DESIGN.md) — v1.2 live audio runtime, OS input guard, and multi-step GUI workflow spec
- [docs/IPC_PROTOCOL.md](docs/IPC_PROTOCOL.md) — Versioned NDJSON JSON-RPC 2.0 specification (18 canonical methods)
- [docs/MIGRATION_V1.md](docs/MIGRATION_V1.md) — Upgrading from v0.4.0 and step-by-step build instructions
- [docs/LICENSES.md](docs/LICENSES.md) — Full third-party license audit and v1.0 commercial-safety changes
- [CHANGELOG.md](CHANGELOG.md) · [ROADMAP.md](ROADMAP.md)

---

## Building from Source

### Prerequisites
- **Rust** (stable toolchain + `clippy`)
- **Node.js 22+** & `npm`
- **Python 3.12+** (`pyinstaller`, `faster-whisper`, `ctranslate2`, `onnxruntime`, `piper-tts`, `certifi`)
- **Linux system deps (Ubuntu/Debian):** `libwebkit2gtk-4.1-dev libgtk-3-dev libayatana-appindicator3-dev librsvg2-dev libasound2-dev libssl-dev patchelf pkg-config file`

### One-Click Release Scripts
```powershell
# Windows (.msi + .exe)
.\packaging\build_v1.ps1
```
```bash
# Linux (.deb + .AppImage)
./packaging/build_v1.sh
```

### Verification & Tests
```bash
# Rust workspace (protocol, platform, audio)
cargo test --workspace
cargo clippy --workspace --all-targets -- -D warnings

# Python AI sidecar (incl. E2E stdio JSON-RPC)
pytest -v sidecar/tests

# Frontend & Tauri host (incl. Rust↔Python e2e_sidecar)
cd app && npm ci && npm run typecheck && npm run build && cd ..
cargo test --manifest-path app/src-tauri/Cargo.toml
cargo clippy --manifest-path app/src-tauri/Cargo.toml --all-targets -- -D warnings

# Legacy v0.4.0 regression tests
pytest -v
```

---

## License

Released under the [MIT License](LICENSE). See [docs/LICENSES.md](docs/LICENSES.md) for the complete dependency and downloadable-model license audit.
