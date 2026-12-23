# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec file for building Mana (--onedir windowed Windows app)."""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = Path(SPECPATH).resolve()

datas = []
binaries = []

# Static project files bundled alongside Mana
for rel_file in ("app_aliases.json", "config.json", "VERSION", "LICENSE", "Everything64.dll"):
    src = ROOT / rel_file
    if src.is_file():
        datas.append((str(src), "."))

# Bundle WPF overlay binaries into overlay/ (prefer published output)
overlay_publish = ROOT / "overlay_wpf" / "bin" / "Release" / "net8.0-windows" / "publish"
overlay_release = ROOT / "overlay_wpf" / "bin" / "Release" / "net8.0-windows"
if (overlay_publish / "Mana.Overlay.exe").is_file():
    overlay_dir = overlay_publish
elif (overlay_release / "Mana.Overlay.exe").is_file():
    overlay_dir = overlay_release
else:
    overlay_dir = None

if overlay_dir is not None:
    for item in overlay_dir.glob("Mana.Overlay*"):
        if item.is_file():
            datas.append((str(item), "overlay"))

# Collect data files for runtime packages
for pkg in (
    "openwakeword",
    "faster_whisper",
    "ctranslate2",
    "onnxruntime",
    "pystray",
    "edge_tts",
    "certifi",
):
    datas += collect_data_files(pkg)

# Collect native dynamic libraries for speech/inference backends
for pkg in ("ctranslate2", "onnxruntime", "faster_whisper", "openwakeword"):
    binaries += collect_dynamic_libs(pkg)

hiddenimports = [
    "pystray._win32",
    "PIL._tkinter_finder",
    "pycaw",
    "comtypes",
    "screen_brightness_control",
    "faster_whisper",
    "onnxruntime",
    "openwakeword",
    "edge_tts",
    "pygame",
    "sounddevice",
    "ollama",
    "win32com.client",
]

block_cipher = None

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Mana",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "packaging" / "mana.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Mana",
)
