# Mana v1.0 — Migration Guide (from v0.4.0) & Build Instructions

This guide covers upgrading from Mana **v0.4.0** (Python + WPF monolith) to **v1.0** (cross-platform Tauri v2 + Rust + standalone Python AI sidecar), as well as building installers locally on Windows and Linux.

---

## 1. What Changed from v0.4.0 to v1.0

| Area | v0.4.0 | v1.0 |
|---|---|---|
| Platforms | Windows 10/11 only | **Windows 10/11 (x64)** & **Linux (x86_64, X11 & Wayland)** |
| Desktop Shell & Overlay | Python `pystray` + .NET 8 WPF overlay | **Tauri v2** + React/TypeScript liquid-glass RTL overlay & Settings |
| OS Integration | Python `ctypes` / `pycaw` / `win32com` | Native Rust **`crates/mana-platform`** (`windows-rs` on Windows, `zbus`/PipeWire/sysfs on Linux) |
| File Search | voidtools Everything + `Everything64.dll` | Native Rust **`FileIndexer`** (no external app or SDK needed) |
| Default TTS | Online `edge-tts` | Offline **Piper TTS** (commercial-safe default; `edge-tts` strictly optional & disabled by default) |
| AI Runtime | Single Python process | Standalone **PyInstaller sidecar** over versioned NDJSON JSON-RPC (`docs/IPC_PROTOCOL.md`) |
| LLM Backends | Local Ollama | Local **Ollama** + any **OpenAI-compatible HTTP endpoint** |
| First-Run Setup | Manual Python/config/model setup | **Onboarding Wizard** + resumable **Model Manager** with SHA-256 verification |
| Installers | Inno Setup `.exe` / portable `.zip` | `.msi` + `.exe` (NSIS) on Windows; `.deb` + `.AppImage` on Linux |

---

## 2. Migrating as an End User

1. **Back up your v0.4.0 settings** (optional reference):
   - Portable install: copy `config.json` from the v0.4.0 directory.
   - Installed app: copy `%LOCALAPPDATA%\Mana\config.json`.
2. **Exit and uninstall v0.4.0** (optional, recommended to avoid duplicate tray icons / autostart entries):
   - Disable auto-start in the v0.4.0 tray menu or uninstall via Windows *Settings → Apps → Mana*.
3. **Install Mana v1.0:**
   - **Windows:** run `Mana_1.0.0_x64-setup.exe` (NSIS) or `Mana_1.0.0_x64_en-US.msi`.
   - **Linux (Debian/Ubuntu):** `sudo dpkg -i Mana_1.0.0_amd64.deb && sudo apt-get install -f` (or launch the `.AppImage` after `chmod +x`).
   - You do **not** need Python, .NET, or voidtools Everything installed.
4. **Complete the Onboarding Wizard:**
   - Verify auto-detected hardware (CUDA GPU / CPU) and choose your microphone.
   - Download the models you want (Whisper STT, Piper Persian voice, `hey_mana.onnx` wake word). Downloads support **pause & resume** and SHA-256 verification.
   - Configure your LLM provider: local **Ollama** (`http://127.0.0.1:11434`) or any OpenAI-compatible API endpoint (with optional API key).
   - Run the quick wake-word test and click Finish.

### Model & Data Directories

| Data | Windows | Linux |
|---|---|---|
| Downloaded models | `%LOCALAPPDATA%\Mana\models` | `~/.local/share/mana/models` |
| App configuration | `%APPDATA%\Mana` / `%LOCALAPPDATA%\Mana` | `~/.config/mana` / `~/.local/share/mana` |
| Screenshots | `%USERPROFILE%\Pictures\Mana` | `~/Pictures/Mana` |

> **Tip:** If you already downloaded Whisper models locally for v0.4.0, point the v1.0 Settings → Models / STT configuration to that directory or re-download via the Model Manager.

---

## 3. Building Mana v1.0 Locally

### Prerequisites (Both Platforms)
- **Rust** (stable toolchain with `cargo` and `clippy`)
- **Node.js 22+** and `npm`
- **Python 3.12+** with `pyinstaller` and sidecar dependencies installed (`pip install pyinstaller faster-whisper ctranslate2 onnxruntime piper-tts certifi`)

### Sidecar Build & Dry-Run Check
Validate your sidecar build configuration without running PyInstaller:

```bash
python3 packaging/build_sidecar.py --check
```

Build the standalone sidecar binary for the current host target triple:

```bash
python3 packaging/build_sidecar.py
```

This writes `app/src-tauri/binaries/mana-sidecar-<target-triple>[.exe]` ready for Tauri's `externalBin` bundler.

### Windows Build (`.msi` + `.exe`)
1. Install **Visual Studio Build Tools** (Desktop development with C++), **Rust**, **Node.js 22**, and **Python 3.12**.
2. From PowerShell at the repository root:

```powershell
.\packaging\build_v1.ps1
```

Outputs are generated under:
- `app\src-tauri\target\release\bundle\msi\*.msi`
- `app\src-tauri\target\release\bundle\nsis\*.exe`

### Linux Build (`.deb` + `.AppImage`)
1. Install Tauri v2 system libraries (Ubuntu/Debian):

```bash
sudo apt-get update && sudo apt-get install -y \
  libwebkit2gtk-4.1-dev \
  libgtk-3-dev \
  libayatana-appindicator3-dev \
  librsvg2-dev \
  libasound2-dev \
  libssl-dev \
  patchelf \
  pkg-config \
  file
```

2. Run the one-click build script:

```bash
./packaging/build_v1.sh
```

Outputs are generated under:
- `app/src-tauri/target/release/bundle/deb/*.deb`
- `app/src-tauri/target/release/bundle/appimage/*.AppImage`

---

## 4. Verification & Test Commands

```bash
# Rust core workspace
cargo test --workspace
cargo clippy --workspace --all-targets -- -D warnings
cargo check -p mana-audio --features cpal-capture

# Python v1.0 sidecar
pytest -v sidecar/tests

# Frontend & Tauri desktop host
cd app && npm ci && npm run typecheck && npm run build && cd ..
cargo test --manifest-path app/src-tauri/Cargo.toml
cargo clippy --manifest-path app/src-tauri/Cargo.toml --all-targets -- -D warnings

# Packaging checks
python3 -m py_compile packaging/build_sidecar.py
python3 packaging/build_sidecar.py --check
bash -n packaging/build_v1.sh
```

---

## 5. CI/CD & Automated Releases

- **CI (`.github/workflows/v1-ci.yml`):** Runs `rust-workspace`, `sidecar-tests`, `tauri-check`, and `packaging-sanity` on both `ubuntu-latest` and `windows-latest` for pushes and PRs to `main` and `feat/mana-v1-crossplatform`.
- **Releases (`.github/workflows/v1-release.yml`):** Triggered by tags matching `v1.*` (or manual `workflow_dispatch`). Builds standalone sidecars and publishes `.msi`, `.exe`, `.deb`, and `.AppImage` installers directly to GitHub Releases.

Legacy v0.4.0 files (`mana.spec`, `build_release.ps1`, `.github/workflows/ci.yml`, `.github/workflows/release.yml`) remain untouched during the transition window.

---

## 6. Troubleshooting

- **Linux Wayland typing / window control:** Wayland restricts synthetic input and global window manipulation for security. Install `wl-clipboard` (`wl-copy`/`wl-paste`) and optionally `wtype` for clipboard/typing support; unsupported window operations return a clean localized message instead of crashing.
- **Missing `alsa.pc` / `libasound2-dev`:** Install `libasound2-dev` on Ubuntu/Debian before compiling `mana-audio --features cpal-capture` or running `packaging/build_v1.sh`.
- **Ollama not running:** Either start Ollama locally (`ollama serve`) or switch the AI provider in Settings to any OpenAI-compatible HTTP endpoint.
- **Offline TTS unavailable:** Ensure a Piper Persian `.onnx` voice model and its companion `.onnx.json` metadata file are downloaded via the Model Manager.
