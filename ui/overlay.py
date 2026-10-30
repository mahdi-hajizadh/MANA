"""Bridge to the soft WPF Mana overlay (falls back to nothing if missing)."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Prefer Release build next to the project
_CANDIDATES = [
    ROOT / "overlay_wpf" / "bin" / "Release" / "net8.0-windows" / "Mana.Overlay.exe",
    ROOT / "overlay_wpf" / "bin" / "Debug" / "net8.0-windows" / "Mana.Overlay.exe",
    ROOT / "ui" / "Mana.Overlay.exe",
]


def _find_exe() -> Path | None:
    for p in _CANDIDATES:
        if p.is_file():
            return p
    return None


class ManaOverlay:
    """Talks to Mana.Overlay.exe over stdin JSON lines."""

    def __init__(self):
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        exe = _find_exe()
        if not exe:
            logging.warning("Mana.Overlay.exe not found — UI disabled until WPF is built")
            return
        try:
            self._proc = subprocess.Popen(
                [str(exe)],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                cwd=str(exe.parent),
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except Exception:
            logging.exception("Failed to start Mana.Overlay.exe")
            self._proc = None

    def _send(self, payload: dict):
        with self._lock:
            if not self._proc or not self._proc.stdin:
                return
            try:
                line = json.dumps(payload, ensure_ascii=False) + "\n"
                self._proc.stdin.write(line.encode("utf-8"))
                self._proc.stdin.flush()
            except Exception:
                logging.exception("Overlay send failed")

    def show(self, status: str = "Listening…", body: str = ""):
        self._send({"cmd": "show", "status": status, "body": body})

    def set_status(self, status: str, body: str | None = None):
        msg = {"cmd": "update", "status": status}
        if body is not None:
            msg["body"] = body
        self._send(msg)

    def hide(self, delay_ms: int = 0):
        self._send({"cmd": "hide", "delay_ms": int(delay_ms or 0)})

    def close(self):
        self._send({"cmd": "quit"})
        with self._lock:
            if self._proc:
                try:
                    self._proc.wait(timeout=2)
                except Exception:
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
                self._proc = None


_overlay: ManaOverlay | None = None


def get_overlay() -> ManaOverlay:
    global _overlay
    if _overlay is None:
        _overlay = ManaOverlay()
    return _overlay
