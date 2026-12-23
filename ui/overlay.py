"""Bridge to the soft WPF Mana overlay (falls back to nothing if missing)."""

from __future__ import annotations

import json
import logging
import subprocess
import threading
import time
from pathlib import Path

import paths

ROOT = Path(__file__).resolve().parents[1]

_RESTART_COOLDOWN_SEC = 3.0
_MAX_CONSECUTIVE_FAILURES = 5

# Prefer Release build next to the project
_DEV_CANDIDATES = [
    ROOT / "overlay_wpf" / "bin" / "Release" / "net8.0-windows" / "publish" / "Mana.Overlay.exe",
    ROOT / "overlay_wpf" / "bin" / "Release" / "net8.0-windows" / "Mana.Overlay.exe",
    ROOT / "overlay_wpf" / "bin" / "Debug" / "net8.0-windows" / "Mana.Overlay.exe",
    ROOT / "ui" / "Mana.Overlay.exe",
]


def _candidate_paths() -> list[Path]:
    app = paths.app_dir()
    bundle = paths.bundle_dir()
    return [
        app / "overlay" / "Mana.Overlay.exe",
        app / "Mana.Overlay.exe",
        bundle / "overlay" / "Mana.Overlay.exe",
        bundle / "Mana.Overlay.exe",
        *_DEV_CANDIDATES,
    ]


def _find_exe() -> Path | None:
    for p in _candidate_paths():
        if p.is_file():
            return p
    return None


class ManaOverlay:
    """Talks to Mana.Overlay.exe over stdin JSON lines."""

    def __init__(self):
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._closed = False
        self._last_start_attempt: float | None = None
        self._consecutive_failures = 0
        with self._lock:
            self._start_proc(force=True)

    def _start_proc(self, *, force: bool = False) -> bool:
        """Start Mana.Overlay.exe with rate-limiting. Caller must hold self._lock."""
        if self._closed:
            return False
        if self._consecutive_failures >= _MAX_CONSECUTIVE_FAILURES:
            return False
        now = time.monotonic()
        if (
            not force
            and self._last_start_attempt is not None
            and (now - self._last_start_attempt) < _RESTART_COOLDOWN_SEC
        ):
            return False
        self._last_start_attempt = now

        exe = _find_exe()
        if not exe:
            self._consecutive_failures += 1
            if self._consecutive_failures == 1:
                logging.warning("Mana.Overlay.exe not found — UI disabled until WPF is built")
            return False
        try:
            self._proc = subprocess.Popen(
                [str(exe)],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                cwd=str(exe.parent),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return True
        except Exception:
            self._consecutive_failures += 1
            logging.exception(
                "Failed to start Mana.Overlay.exe (attempt %d/%d)",
                self._consecutive_failures,
                _MAX_CONSECUTIVE_FAILURES,
            )
            self._proc = None
            return False

    def _cleanup_proc(self) -> None:
        """Close and clear the current process handle. Caller must hold self._lock."""
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        except Exception:
            pass
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def _write_line(self, data: bytes) -> None:
        if not self._proc or not self._proc.stdin:
            raise BrokenPipeError("Overlay stdin unavailable")
        self._proc.stdin.write(data)
        self._proc.stdin.flush()

    def _send(self, payload: dict):
        data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        with self._lock:
            if self._closed:
                return
            if self._proc is None or self._proc.poll() is not None:
                if self._proc is not None:
                    self._cleanup_proc()
                if not self._start_proc():
                    return

            try:
                self._write_line(data)
                self._consecutive_failures = 0
                return
            except (BrokenPipeError, OSError) as exc:
                self._consecutive_failures += 1
                logging.warning(
                    "Overlay send failed (%s); attempting restart (%d/%d)",
                    exc,
                    self._consecutive_failures,
                    _MAX_CONSECUTIVE_FAILURES,
                )
                self._cleanup_proc()

            if self._closed or not self._start_proc():
                return

            try:
                self._write_line(data)
                self._consecutive_failures = 0
            except (BrokenPipeError, OSError) as exc:
                self._consecutive_failures += 1
                logging.warning(
                    "Overlay resend after restart failed (%s) (%d/%d)",
                    exc,
                    self._consecutive_failures,
                    _MAX_CONSECUTIVE_FAILURES,
                )
                self._cleanup_proc()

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
        with self._lock:
            self._closed = True
            proc = self._proc
            self._proc = None
            if proc is None:
                return
            try:
                if proc.poll() is None and proc.stdin and not proc.stdin.closed:
                    line = json.dumps({"cmd": "quit"}, ensure_ascii=False) + "\n"
                    proc.stdin.write(line.encode("utf-8"))
                    proc.stdin.flush()
            except Exception:
                pass
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


_overlay: ManaOverlay | None = None


def get_overlay() -> ManaOverlay:
    global _overlay
    if _overlay is None:
        _overlay = ManaOverlay()
    return _overlay
