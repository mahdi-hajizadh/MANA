"""Simple in-process timers and reminders."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

_lock = threading.Lock()
_timers: list["ManaTimer"] = []


@dataclass
class ManaTimer:
    label: str
    fire_at: float
    message: str
    thread: threading.Thread | None = None
    cancelled: bool = False


def _speak_later(message: str):
    try:
        from audio.tts import speak
        speak(message)
    except Exception:
        pass


def set_timer(seconds: float, message: str = "Timer finished", label: str = "") -> str:
    seconds = max(1.0, float(seconds))
    label = label or f"{int(seconds)}s"
    message = message or "Timer finished"

    t = ManaTimer(label=label, fire_at=time.time() + seconds, message=message)

    def worker():
        remaining = t.fire_at - time.time()
        while remaining > 0 and not t.cancelled:
            time.sleep(min(0.5, remaining))
            remaining = t.fire_at - time.time()
        if not t.cancelled:
            _speak_later(message)
        with _lock:
            if t in _timers:
                _timers.remove(t)

    t.thread = threading.Thread(target=worker, daemon=True)
    with _lock:
        _timers.append(t)
    t.thread.start()
    mins = seconds / 60
    if mins >= 1:
        return f"OK, timer set for {mins:.1f} minutes"
    return f"OK, timer set for {int(seconds)} seconds"


def cancel_timers() -> str:
    with _lock:
        if not _timers:
            return "No active timers"
        for t in list(_timers):
            t.cancelled = True
        _timers.clear()
    return "OK, cancelled timers"
