# Mana v1.0 — Third-Party License Audit

Mana v1.0 itself is released under the **MIT License** (see [`../LICENSE`](../LICENSE)).
This document records the license status of every core dependency across the Rust desktop host, frontend UI, and Python AI sidecar, as well as components **removed in v1.0** for clean commercial distribution.

> **Disclaimer:** This audit is provided for engineering transparency and release preparation. It does not constitute legal advice. Verify exact transitive dependency versions and downloaded model licenses before commercial redistribution.

---

## 1. Rust Workspace & Tauri v2 Desktop Host

| Crate | Purpose | License | Notes |
|---|---|---|---|
| `tauri` (`2.x`) | Cross-platform desktop shell & system tray | MIT OR Apache-2.0 | |
| `tauri-plugin-single-instance` (`2.x`) | Single-instance app guard | MIT OR Apache-2.0 | |
| `tauri-plugin-autostart` (`2.x`) | OS login auto-start integration | MIT OR Apache-2.0 | |
| `tauri-plugin-updater` (`2.x`) | Signed in-app update framework | MIT OR Apache-2.0 | |
| `windows` (`windows-rs` `0.58`) | Native Win32/COM/Core Audio/DXVA2 APIs | MIT OR Apache-2.0 | Windows target only |
| `zbus` (`5.5`) | Native D-Bus client (`login1`, `UPower`, MPRIS) | MIT | Linux target only |
| `cpal` (`0.15`, optional `cpal-capture`) | Cross-platform audio capture | Apache-2.0 | Feature-gated |
| `ort` (`2.0.0-rc.9`, optional `onnx-wake`) | ONNX Runtime Rust bindings for wake word | MIT OR Apache-2.0 | Feature-gated |
| `serde` (`1.0`) | Serialization framework | MIT OR Apache-2.0 | |
| `serde_json` (`1.0`) | JSON / NDJSON IPC encoding | MIT OR Apache-2.0 | |
| `tokio` (`1.43`) | Async runtime, timers, subprocess I/O | MIT | |
| `walkdir` (`2.5`) | Native cross-platform file indexing | Unlicense OR MIT | |
| `chrono` (`0.4`) | Date/time handling (Jalali conversion is in-tree) | MIT OR Apache-2.0 | |
| `schemars` (`0.8`) | JSON Schema generation for IPC protocol | MIT | |
| `thiserror` (`2.0`) | Typed error definitions | MIT OR Apache-2.0 | |
| `tracing` / `tracing-subscriber` | Structured logging to stderr/log files | MIT | |
| `reqwest` | Resumable HTTP model downloader (`Range`) | MIT OR Apache-2.0 | |
| `sha2` | SHA-256 checksum verification for models | MIT OR Apache-2.0 | |
| `tempfile` (`3.15`, dev-only) | Isolated unit/integration test directories | MIT OR Apache-2.0 | Not bundled |

---

## 2. Frontend UI (`app/`)

| Package | Purpose | License | Notes |
|---|---|---|---|
| `react` | Component UI library | MIT | |
| `react-dom` | DOM renderer | MIT | |
| `@tauri-apps/api` | Frontend ↔ Tauri Rust IPC bindings | MIT OR Apache-2.0 | |
| `vite` | Build tool & dev server | MIT | Build-time only |
| `@vitejs/plugin-react` | React transform plugin for Vite | MIT | Build-time only |
| `typescript` | Static type checking | Apache-2.0 | Build-time only |
| `vitest` (dev-only) | Frontend unit testing | MIT | Not bundled |

---

## 3. Python AI Sidecar (`sidecar/`)

| Package | Purpose | License | Notes |
|---|---|---|---|
| `faster-whisper` | Speech-to-text engine | MIT | Whisper models downloaded separately |
| `ctranslate2` | Fast Transformer inference backend | MIT | |
| `onnxruntime` | ONNX inference runtime | MIT | |
| `piper-tts` | **Default offline TTS engine** | MIT | Voice models downloaded separately (see Section 4) |
| `ollama` | Local LLM client | MIT | Ollama daemon installed separately by user |
| `numpy` | Audio array processing | BSD-3-Clause | |
| `certifi` | Mozilla TLS root CA bundle | MPL-2.0 | File-level copyleft; distributed unmodified |
| `pyinstaller` (build-time) | Standalone sidecar bundler | GPL-2.0-or-later WITH Bootloader-exception | Bootloader exception permits commercial distribution of bundled binaries |
| `pytest` / `jsonschema` (dev-only) | Test suite & IPC schema checks | MIT | Not bundled |

---

## 4. Downloadable Models & Voice Licenses

Mana v1.0 installers do **not** embed large AI or voice model files. Users download models on demand through the Onboarding Wizard / Model Manager into:
- **Windows:** `%LOCALAPPDATA%\Mana\models`
- **Linux:** `~/.local/share/mana/models`

Before redistributing or bundling any model weights commercially, review the individual model card:

- **OpenAI Whisper models** (`base`, `small`, `medium`, `large-v3`): Weights released under MIT by OpenAI (verify any third-party converted CTranslate2 repository terms).
- **Piper Persian voice models** (e.g., `fa_IR-amir-medium`, `fa_IR-gyro-medium`): Verify each voice model's `MODEL_CARD` license individually (voices in the Piper ecosystem vary across MIT, CC0, CC-BY, or dataset-specific terms; not all voices are identical).
- **Wake-word ONNX model (`hey_mana.onnx`)**: Verify training dataset and derived model license terms before commercial bundling.
- **Local LLM models** (via Ollama or OpenAI-compatible endpoints): Governed by each model publisher's license (e.g., Apache-2.0, MIT, Llama Community License, etc.).

---

## 5. Removed / Made Optional in v1.0 for Commercial Safety

| Legacy Component (v0.4.0) | v1.0 Status | Replacement & Rationale |
|---|---|---|
| **Everything SDK (`Everything64.dll`)** | **Removed** | Replaced by the native Rust file indexer (`crates/mana-platform/src/indexer.rs`) built on `walkdir` (MIT/Unlicense). Eliminates the external voidtools Everything installation requirement and third-party SDK redistribution terms. |
| **Mandatory `edge-tts`** | **Removed as default; strictly optional & disabled by default** | Replaced by offline **Piper TTS** (`sidecar/mana_sidecar/tts/piper.py`) as the default speech synthesizer. `edge-tts` is excluded from default PyInstaller bundles and kept only as an opt-in plugin (`sidecar[tts-edge]`) with this notice: `edge-tts` relies on Microsoft's online Edge speech service/voices; review Microsoft's applicable service terms before enabling or distributing commercially. |
| **Windows-only WPF overlay & `pycaw`/`pywin32` desktop deps** | **Removed from v1.0 runtime** | Replaced by Tauri v2 (`app/`), `windows-rs` (`MIT OR Apache-2.0`), and `zbus` (`MIT`). |

---

## 6. Verification Checklist for Commercial Releases

- Confirm `Everything64.dll` is **not** included in any v1.0 `.msi`, `.exe`, `.deb`, or `.AppImage` bundle.
- Confirm `edge_tts` is **not** bundled by `packaging/mana_sidecar.spec` and `tts_provider` defaults to `"piper"`.
- Confirm any bundled or pre-recommended Piper Persian voice model card permits your intended distribution mode.
- Retain `LICENSE` and this `LICENSES.md` notice alongside distributed installers and source releases.
