# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onefile spec for the Mana v1.0 standalone AI sidecar.

Outputs a single console executable (`mana-sidecar` / `mana-sidecar.exe`)
because communication with the Tauri Rust host uses stdio NDJSON JSON-RPC 2.0.
Hidden window spawning is handled by the Tauri parent process.
"""

from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
)

SPEC_DIR = Path(SPECPATH).resolve()
ROOT = SPEC_DIR.parent
SIDECAR_ROOT = ROOT / "sidecar"
SIDECAR_PKG_DIR = SIDECAR_ROOT / "mana_sidecar"
ENTRYPOINT = SIDECAR_PKG_DIR / "__main__.py"

datas = []
binaries = []

# Include repository LICENSE notice if present
license_file = ROOT / "LICENSE"
if license_file.is_file():
    datas.append((str(license_file), "."))

# Collect data files for inference, speech, and TLS certificate bundles
DATA_PACKAGES = (
    "faster_whisper",
    "ctranslate2",
    "onnxruntime",
    "piper",
    "certifi",
)
for pkg in DATA_PACKAGES:
    try:
        datas += collect_data_files(pkg)
    except Exception:
        pass

# Collect native dynamic libraries for local inference and offline TTS
BINARY_PACKAGES = (
    "ctranslate2",
    "onnxruntime",
    "faster_whisper",
    "piper",
)
for pkg in BINARY_PACKAGES:
    try:
        binaries += collect_dynamic_libs(pkg)
    except Exception:
        pass

# Collect all mana_sidecar submodules cleanly (with filesystem fallback)
sidecar_submodules = []
try:
    sidecar_submodules = collect_submodules("mana_sidecar")
except Exception:
    sidecar_submodules = []

if not sidecar_submodules and SIDECAR_PKG_DIR.is_dir():
    for py_file in sorted(SIDECAR_PKG_DIR.rglob("*.py")):
        rel = py_file.relative_to(SIDECAR_ROOT).with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        if parts:
            mod_name = ".".join(parts)
            if mod_name not in sidecar_submodules:
                sidecar_submodules.append(mod_name)

# Clean hidden imports for the OS-agnostic v1.0 AI sidecar
# Note: edge_tts is intentionally omitted from default bundling for
# commercial-safe redistribution; offline Piper TTS is the default.
hiddenimports = sorted(
    set(
        sidecar_submodules
        + [
            "mana_sidecar",
            "mana_sidecar.__main__",
            "faster_whisper",
            "ctranslate2",
            "onnxruntime",
            "piper",
            "certifi",
        ]
    )
)

# Exclude heavy desktop/legacy modules no longer used by the v1.0 sidecar
excludes = [
    "tkinter",
    "pystray",
    "pygame",
    "pycaw",
    "comtypes",
    "screen_brightness_control",
    "openwakeword",
    "win32com",
    "pywin32",
]

block_cipher = None

a = Analysis(
    [str(ENTRYPOINT)],
    pathex=[str(SIDECAR_ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

# --onefile layout: binaries, zipfiles, and datas are embedded directly in EXE
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="mana-sidecar",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
