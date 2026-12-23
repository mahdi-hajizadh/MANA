# Mana v1.0 — Cross-Platform Desktop Architecture

> **Single source of truth** for the Mana v1.0 monorepo (`feat/mana-v1-crossplatform`).
> Legacy v0.4.0 Python files in the repository root remain untouched during migration so existing tests stay green.

---

## 1. Product Vision

Mana v1.0 is a **single-installer desktop voice assistant** for **Windows 10/11 (x64)** and **Linux (x86_64, X11 & Wayland)** built from one monorepo:

- **End users never install Python, .NET, Everything, or run terminal commands.**
- **Desktop shell & OS integration:** Rust + Tauri v2 (`app/`, `crates/*`).
- **AI brain & speech pipeline:** Standalone packaged Python sidecar (`sidecar/`), managed by the Rust host over versioned newline-delimited JSON-RPC (`stdin`/`stdout`).
- **Downloadable installers:** `.msi` / `.exe` (NSIS) on Windows; `.deb` / `.AppImage` on Linux.
- **Commercial-safe licensing:** Replaces Everything SDK with a native Rust file indexer (`mana-platform::indexer`) and defaults TTS to offline **Piper TTS** (MIT/Apache-compatible voices) rather than unofficial `edge-tts`.

---

## 2. Monorepo Layout & Module Ownership

```text
.
├── Cargo.toml                     # Rust workspace (crates/mana-protocol, mana-platform, mana-audio)
├── docs/
│   ├── ARCHITECTURE.md            # This document
│   ├── IPC_PROTOCOL.md            # Versioned JSON-RPC 2.0 contract (Rust <-> Python)
│   └── LICENSES.md                # Full third-party license audit
├── crates/
│   ├── mana-protocol/             # Shared Rust protocol types + JSON Schema + Python mirror contract
│   ├── mana-platform/             # Unified OS abstraction (trait SystemBackend)
│   │   ├── src/lib.rs             # Trait, factory, re-exports
│   │   ├── src/types.rs           # Shared DTOs (BatteryInfo, FileHit, AppEntry, SessionKind, ...)
│   │   ├── src/error.rs           # Typed PlatformError
│   │   ├── src/indexer.rs         # Native Rust fast file indexer/searcher (Windows + Linux)
│   │   ├── src/mock.rs            # Deterministic MockBackend for unit/E2E tests
│   │   ├── src/windows/           # Windows implementation (windows-rs)
│   │   └── src/linux/             # Linux implementation (zbus D-Bus, wpctl, sysfs, .desktop, X11/Wayland)
│   └── mana-audio/                # Low-CPU background audio capture, VAD, ring buffer, ONNX wake word
├── app/                           # Tauri v2 desktop application
│   ├── index.html                 # Frontend entry
│   ├── package.json               # Vite + TypeScript + React (or lightweight TS/Vite)
│   ├── src/                       # Liquid-glass RTL Overlay, Settings, Onboarding Wizard, Model Manager
│   └── src-tauri/                 # Tauri v2 Rust host: Tray, Windows, Sidecar supervisor, IPC router
├── sidecar/                       # Refactored OS-agnostic Python AI engine
│   ├── pyproject.toml
│   ├── mana_sidecar/
│   │   ├── __main__.py            # stdio JSON-RPC event loop
│   │   ├── protocol.py            # Python protocol models (mirroring crates/mana-protocol)
│   │   ├── hardware.py            # Auto-detect CUDA / CPU / Cloud API + recommended Whisper model
│   │   ├── stt.py                 # faster-whisper STT engine (auto device/model)
│   │   ├── tts/                   # Pluggable TTS providers: Piper (default offline), SAPI/espeak, Edge (optional)
│   │   ├── llm.py                 # Ollama local + any OpenAI-compatible HTTP endpoint
│   │   ├── brain.py               # Ported Mana brain dispatching OS actions via JSON-RPC `tool_call`
│   │   ├── intent.py              # Deterministic Persian intent router
│   │   ├── asr_fix.py             # Persian Whisper ASR normalizer
│   │   ├── memory.py              # Short-term memory, focus, pending confirmation
│   │   ├── timers.py              # In-process reminders emitting `speak` events
│   │   └── web_and_files.py       # Web lookup + Office/PDF document generation
│   └── tests/                     # Complete pytest suite (including E2E stdio JSON-RPC tests)
└── packaging/                     # Sidecar PyInstaller bundler, Tauri release scripts, CI workflows
```

---

## 3. Data Flow & Runtime Lifecycle

```text
[Mic (mana-audio)]
   │  PCM 16kHz mono frames -> Energy/Silero VAD -> Ring Buffer -> ONNX Wake ("hey_mana.onnx")
   ▼
[Tauri Rust Core (app/src-tauri)]
   │  1. Shows RTL Liquid-Glass Overlay (state: "listening")
   │  2. Sends `wake_detected` + `utterance_audio` (base64 PCM16) over stdin JSON-RPC
   ▼
[Python AI Sidecar (sidecar/)]
   │  3. Runs faster-whisper STT -> emits `transcript` & `overlay_state("thinking")`
   │  4. Runs intent router -> Ollama / OpenAI-compatible LLM
   │  5. For sensitive actions -> emits `confirm_request` (waits for `confirm_response`)
   │  6. For OS actions -> emits `tool_call` (e.g. `set_volume`, `lock_screen`, `find_files`)
   ▼
[Tauri Rust Core + mana-platform]
   │  7. Executes OS action via `SystemBackend` (Windows or Linux) -> returns `tool_result`
   ▼
[Python AI Sidecar]
   │  8. Streams spoken Persian reply via `speak` + Piper TTS (offline default) -> `overlay_state("speaking")`
```

### Confirmation & Safety Invariant
Sensitive actions (`close_app`, `print_file`, `delete_file`, `sleep`, `shutdown`, `restart`, `empty_recycle_bin`) **MUST NEVER** execute without explicit user confirmation. Confirmation is enforced in the sidecar state machine (`confirm_request` / `confirm_response`) AND guarded in the Rust dispatcher when `requires_confirmation` is set.

---

## 4. Platform Capability Matrix (`crates/mana-platform`)

| Capability | Windows (`windows-rs`) | Linux (`zbus` + PipeWire + sysfs) |
|---|---|---|
| Volume get/set/mute | Core Audio (`IAudioEndpointVolume`) | PipeWire `wpctl` (fallback `pactl`) |
| Brightness get/set | DXVA2 / WMI monitor brightness | `/sys/class/backlight/*` (fallback `brightnessctl`) |
| Lock screen | `LockWorkStation()` | D-Bus `org.freedesktop.login1` / `loginctl lock-session` |
| Sleep / Shutdown / Restart | `SetSuspendState` / `ExitWindowsEx` | D-Bus `org.freedesktop.login1` (`Suspend`/`PowerOff`/`Reboot`) |
| Battery status | `GetSystemPowerStatus` | D-Bus `org.freedesktop.UPower` (fallback `/sys/class/power_supply`) |
| Date & Time (Jalali/Shamsi) | Pure Rust Gregorian→Jalali | Pure Rust Gregorian→Jalali |
| Clipboard read/write | Win32 64-bit safe Clipboard API | Wayland (`wl-copy`/`wl-paste`) / X11 (`xclip`/`xsel`) with graceful fallback |
| Type into active window | Win32 `SendInput` (Unicode) | Wayland (`wtype` if available, else explicit guidance) / X11 (`xdotool`) |
| Active window & control | `GetForegroundWindow`, `ShowWindow` | X11 (`wmctrl`/`xdotool`) / Wayland safe unsupported message (no crash!) |
| Media keys | `SendInput` `VK_MEDIA_*` | D-Bus MPRIS (`org.mpris.MediaPlayer2.*`) |
| App discovery & launch | Start Menu / AppsFolder / ShellExecute | `.desktop` files (`/usr/share/applications`, `~/.local/share/applications`) + `gtk-launch`/`gio launch` |
| Fast file search | Native Rust Indexer (`mana-platform::indexer`) | Native Rust Indexer (`mana-platform::indexer`, optional `fd` accel) |

---

## 5. Host Machine Toolchain Audit (Ubuntu 26.04.1 LTS)

Checked during Phase 0:

| Tool / Library | Status | Notes |
|---|---|---|
| `rustc` / `cargo` | ✅ `1.100.1` | `clippy`, `rustfmt`, `x86_64-unknown-linux-gnu` installed |
| `node` / `npm` | ✅ `v22.22.1` / `9.2.0` | Ready for Vite + Tauri frontend build |
| `python3` / `pytest` | ✅ `3.14.4` / `9.0.2` | Ready for sidecar unit + E2E tests |
| `webkit2gtk-4.1`, `gtk+-3.0`, `ayatana-appindicator3-0.1`, `openssl`, `dbus-1`, `librsvg-2.0` | ✅ Installed | All Tauri v2 Linux build libraries present |
| `patchelf`, `dpkg-deb` | ✅ Installed | `.deb` / AppImage bundling tools available |
| `libasound2-dev` (`alsa.pc`) | ⚠️ Missing dev pkg | Runtime `libasound2t64` + `alsa-utils` + `wpctl` present; `cpal` feature-gated (`cpal-capture`) with PipeWire/ALSA subprocess & `MockAudioSource` fallback so builds/tests pass locally without root apt install; CI installs `libasound2-dev`. |
| `x86_64-pc-windows-msvc` / `mingw` | ⚠️ Not installed locally | Windows compilation & `.exe`/`.msi` bundling verified in GitHub Actions `windows-latest` workflow. |

---

## 6. Model Download & Packaging Strategy

- **Small installer footprint:** Whisper models, Piper Persian voice models (`.onnx` + `.onnx.json`), and `hey_mana.onnx` are **NOT** baked into the installer binary.
- **Onboarding Wizard + Model Manager** in the Tauri app downloads selected models into the OS user data directory (`%LOCALAPPDATA%\Mana\models` on Windows, `~/.local/share/mana/models` on Linux) using HTTP Range requests for **pause/resume** and SHA-256 verification.
- **Sidecar binary:** Built into a standalone executable via PyInstaller (`packaging/build_sidecar.py`) and placed in Tauri `externalBin` (`app/src-tauri/binaries/mana-sidecar-<target-triple>`).
