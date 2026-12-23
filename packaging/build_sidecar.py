#!/usr/bin/env python3
"""Build the standalone Mana v1.0 Python sidecar for Tauri externalBin.

Detects the host Rust target triple (via ``rustc -vV`` or platform fallback),
runs PyInstaller on ``packaging/mana_sidecar.spec``, and copies the resulting
executable to ``app/src-tauri/binaries/mana-sidecar-<target-triple>[.exe]``
with executable permissions set on POSIX systems.
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import stat
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC_PATH = ROOT / "packaging" / "mana_sidecar.spec"
BOOTSTRAP_ENTRY = ROOT / "packaging" / "sidecar_entry.py"
SIDECAR_ENTRY = ROOT / "sidecar" / "mana_sidecar" / "__main__.py"
BINARIES_DIR = ROOT / "app" / "src-tauri" / "binaries"
DEFAULT_DIST_DIR = ROOT / "dist" / "sidecar"
DEFAULT_WORK_DIR = ROOT / "build" / "sidecar"


def detect_rust_target_triple() -> str:
    """Detect the host Rust target triple via ``rustc -vV`` or platform info."""
    try:
        proc = subprocess.run(
            ["rustc", "-vV"],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        for line in proc.stdout.splitlines():
            if line.startswith("host:"):
                triple = line.split(":", 1)[1].strip()
                if triple:
                    return triple
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        pass

    return _fallback_target_triple()


def _fallback_target_triple() -> str:
    """Map Python platform metadata to a standard Rust target triple."""
    system = platform.system().lower()
    machine = platform.machine().lower()

    arch_map = {
        "x86_64": "x86_64",
        "amd64": "x86_64",
        "aarch64": "aarch64",
        "arm64": "aarch64",
        "armv7l": "armv7",
    }
    arch = arch_map.get(machine, machine or "x86_64")

    if system == "windows":
        return f"{arch}-pc-windows-msvc"
    if system == "linux":
        if arch == "armv7":
            return "armv7-unknown-linux-gnueabihf"
        return f"{arch}-unknown-linux-gnu"
    if system == "darwin":
        return f"{arch}-apple-darwin"

    raise RuntimeError(f"Unsupported host platform for target detection: {system} / {machine}")


def target_binary_name(target_triple: str) -> str:
    """Return the Tauri externalBin filename for a given Rust target triple."""
    ext = ".exe" if "windows" in target_triple.lower() else ""
    return f"mana-sidecar-{target_triple}{ext}"


def pyinstaller_output_name(target_triple: str) -> str:
    """Return the raw PyInstaller output executable name."""
    ext = ".exe" if "windows" in target_triple.lower() else ""
    return f"mana-sidecar{ext}"


def is_pyinstaller_available(python_exe: str) -> bool:
    """Check whether PyInstaller can be invoked via ``python_exe``."""
    try:
        proc = subprocess.run(
            [python_exe, "-m", "PyInstaller", "--version"],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
        return proc.returncode == 0
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        return False


def ensure_executable(path: Path) -> None:
    """Ensure POSIX executable bits are set on the copied sidecar binary."""
    if os.name == "nt":
        return
    mode = path.stat().st_mode
    path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH | stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)


def run_check(target_triple: str, python_exe: str, strict: bool) -> int:
    """Validate packaging paths, target triple, and toolchain without building."""
    dest_path = BINARIES_DIR / target_binary_name(target_triple)
    print(f"Repository root : {ROOT}")
    print(f"Target triple   : {target_triple}")
    print(f"Spec file       : {SPEC_PATH} ({'OK' if SPEC_PATH.is_file() else 'MISSING'})")
    print(f"Bootstrap entry : {BOOTSTRAP_ENTRY} ({'OK' if BOOTSTRAP_ENTRY.is_file() else 'MISSING'})")
    print(f"Sidecar entry   : {SIDECAR_ENTRY} ({'OK' if SIDECAR_ENTRY.is_file() else 'NOT FOUND'})")
    print(f"Output binary   : {dest_path}")
    print(f"Binaries dir    : {BINARIES_DIR} ({'exists' if BINARIES_DIR.is_dir() else 'will be created'})")
    print(f"Python exe      : {python_exe}")

    pyi_ok = is_pyinstaller_available(python_exe)
    print(f"PyInstaller     : {'OK' if pyi_ok else 'NOT INSTALLED'}")

    errors = []
    if not SPEC_PATH.is_file():
        errors.append(f"Missing PyInstaller spec file: {SPEC_PATH}")
    if not BOOTSTRAP_ENTRY.is_file():
        errors.append(f"Missing PyInstaller bootstrap entrypoint: {BOOTSTRAP_ENTRY}")
    if not target_triple:
        errors.append("Failed to determine Rust target triple")
    if strict and not SIDECAR_ENTRY.is_file():
        errors.append(f"Missing sidecar entrypoint: {SIDECAR_ENTRY}")
    if strict and not pyi_ok:
        errors.append("PyInstaller is not installed in the selected Python environment")

    if errors:
        for err in errors:
            print(f"[ERROR] {err}", file=sys.stderr)
        return 1

    if not SIDECAR_ENTRY.is_file():
        print("[WARN] Sidecar entrypoint not present yet; dry-run path validation passed.")
    if not pyi_ok:
        print("[WARN] PyInstaller not installed; install it before running a real build.")
    print("[OK] Sidecar packaging configuration check passed.")
    return 0


def build_sidecar(
    target_triple: str,
    python_exe: str,
    dist_dir: Path,
    work_dir: Path,
    clean: bool,
) -> Path:
    """Run PyInstaller and copy the standalone binary for Tauri externalBin."""
    if not SPEC_PATH.is_file():
        raise FileNotFoundError(f"PyInstaller spec file not found: {SPEC_PATH}")
    if not BOOTSTRAP_ENTRY.is_file():
        raise FileNotFoundError(f"PyInstaller bootstrap entrypoint not found: {BOOTSTRAP_ENTRY}")
    if not SIDECAR_ENTRY.is_file():
        raise FileNotFoundError(
            f"Sidecar entrypoint not found: {SIDECAR_ENTRY}. "
            "Ensure sidecar/mana_sidecar/__main__.py exists before building."
        )
    if not is_pyinstaller_available(python_exe):
        raise RuntimeError(
            f"PyInstaller is not available via '{python_exe}'. "
            "Install it with: python -m pip install pyinstaller"
        )

    dist_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        python_exe,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(work_dir),
    ]
    if clean:
        cmd.append("--clean")
    cmd.append(str(SPEC_PATH))

    print(f"Building Mana sidecar for target '{target_triple}'...")
    print(f"Running: {' '.join(cmd)}")
    subprocess.run(cmd, cwd=str(ROOT), check=True)

    built_bin = dist_dir / pyinstaller_output_name(target_triple)
    if not built_bin.is_file():
        raise FileNotFoundError(f"Expected PyInstaller output not found: {built_bin}")

    BINARIES_DIR.mkdir(parents=True, exist_ok=True)
    dest_bin = BINARIES_DIR / target_binary_name(target_triple)
    shutil.copy2(built_bin, dest_bin)
    ensure_executable(dest_bin)

    size_mb = dest_bin.stat().st_size / (1024 * 1024)
    print(f"[OK] Installed sidecar binary: {dest_bin} ({size_mb:.2f} MiB)")
    return dest_bin


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build Mana v1.0 standalone Python sidecar for Tauri externalBin."
    )
    parser.add_argument(
        "--target",
        default=None,
        help="Override detected Rust target triple (e.g. x86_64-unknown-linux-gnu).",
    )
    parser.add_argument(
        "--python",
        default=sys.executable,
        help="Python executable used to run PyInstaller (default: current interpreter).",
    )
    parser.add_argument(
        "--dist-dir",
        type=Path,
        default=DEFAULT_DIST_DIR,
        help="Temporary PyInstaller dist directory.",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=DEFAULT_WORK_DIR,
        help="Temporary PyInstaller work directory.",
    )
    parser.add_argument(
        "--no-clean",
        action="store_true",
        help="Skip PyInstaller --clean flag for faster incremental rebuilds.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Dry-run mode: validate paths and target triple without running PyInstaller.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="With --check, treat missing sidecar entrypoint or PyInstaller as an error.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    target_triple = args.target or detect_rust_target_triple()

    if args.check:
        return run_check(target_triple=target_triple, python_exe=args.python, strict=args.strict)

    try:
        build_sidecar(
            target_triple=target_triple,
            python_exe=args.python,
            dist_dir=args.dist_dir.resolve(),
            work_dir=args.work_dir.resolve(),
            clean=not args.no_clean,
        )
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
