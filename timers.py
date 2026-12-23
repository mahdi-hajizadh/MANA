"""Simple in-process timers and reminders."""

from __future__ import annotations

import logging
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
        logging.exception("Timer TTS playback failed")


def set_timer(seconds: float, message: str = "زمان‌سنج تمام شد", label: str = "") -> str:
    seconds = max(1.0, float(seconds))
    label = label or f"{int(seconds)}s"
    message = message or "زمان‌سنج تمام شد"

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
        return f"تایمر برای {mins:.1f} دقیقه تنظیم شد."
    return f"تایمر برای {int(seconds)} ثانیه تنظیم شد."


def cancel_timers() -> str:
    with _lock:
        if not _timers:
            return "تایمر فعالی نیست."
        for t in list(_timers):
            t.cancelled = True
        _timers.clear()
    return "تایمرها لغو شدند."
