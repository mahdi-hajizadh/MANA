import json
from pathlib import Path

import paths

_PATH: Path = paths.config_path()
_CFG: dict = {}


def reload() -> dict:
    """Reload configuration from paths.config_path()."""
    global _PATH, _CFG
    _PATH = paths.config_path()
    try:
        with open(_PATH, encoding="utf-8") as f:
            data = json.load(f)
        _CFG = data if isinstance(data, dict) else {}
    except FileNotFoundError:
        _CFG = {}
    return _CFG


def get(key, default=None):
    return _CFG.get(key, default)


reload()
