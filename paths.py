"""Centralized PyInstaller-aware path resolution for Mana."""

import os
from pathlib import Path
import shutil
import sys


def is_frozen() -> bool:
    """Return True when running inside a PyInstaller frozen executable."""
    return bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    """Return the application directory (exe dir when frozen, repo root in dev)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def bundle_dir() -> Path:
    """Return the bundled resources directory (_MEIPASS when frozen, else app_dir)."""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return app_dir()


def resource_path(rel: str) -> Path:
    """Resolve a resource path, preferring app_dir() over bundle_dir()."""
    app_candidate = app_dir() / rel
    if app_candidate.exists():
        return app_candidate
    bundle_candidate = bundle_dir() / rel
    if bundle_candidate.exists():
        return bundle_candidate
    return bundle_candidate


def user_data_dir() -> Path:
    """Return the writable per-user data directory for config and logs."""
    if is_frozen():
        base = os.environ.get("LOCALAPPDATA")
        root = Path(base) if base else (Path.home() / "AppData" / "Local")
        data_dir = root / "Mana"
        data_dir.mkdir(parents=True, exist_ok=True)
        return data_dir
    return app_dir()


def config_path() -> Path:
    """Resolve the active config.json path.

    Priority:
    1. MANA_CONFIG environment variable (if set and non-empty).
    2. Portable config.json next to the executable / app_dir().
    3. When frozen, %LOCALAPPDATA%\\Mana\\config.json (auto-seeded from bundle default).
    4. Bundled default config.json.
    """
    env_override = os.environ.get("MANA_CONFIG", "").strip()
    if env_override:
        return Path(env_override)

    portable = app_dir() / "config.json"
    if portable.is_file():
        return portable

    if is_frozen():
        target = user_data_dir() / "config.json"
        if not target.exists():
            default_cfg = bundle_dir() / "config.json"
            if default_cfg.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(default_cfg, target)
        return target

    return bundle_dir() / "config.json"


def log_path() -> Path:
    """Return the path to mana.log, ensuring the parent directory exists when frozen."""
    target = user_data_dir() / "mana.log"
    if is_frozen():
        target.parent.mkdir(parents=True, exist_ok=True)
    return target
