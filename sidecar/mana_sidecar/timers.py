"""Thread-safe in-process timers emitting JSON-RPC speak notifications via callback."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable

logger = logging.getLogger(__name__)


@dataclass
class ManaTimer:
    label: str
    fire_at: float
    message: str
    thread: threading.Thread | None = None
    cancelled: bool = False


class TimerManager:
    """Manage background reminder timers without touching audio hardware directly."""

    def __init__(self, on_fire: Callable[[str], None] | None = None) -> None:
        self._on_fire = on_fire
        self._lock = threading.Lock()
        self._timers: list[ManaTimer] = []

    def set_callback(self, on_fire: Callable[[str], None] | None) -> None:
        with self._lock:
            self._on_fire = on_fire

    def active_count(self) -> int:
        with self._lock:
            return len(self._timers)

    def set_timer(
        self,
        seconds: float,
        message: str = "زمان‌سنج تمام شد",
        label: str = "",
    ) -> str:
        duration = max(0.05, float(seconds))
        label = label or f"{int(round(duration))}s"
        message = message or "زمان‌سنج تمام شد"

        timer = ManaTimer(
            label=label,
            fire_at=time.monotonic() + duration,
            message=message,
        )

        def _worker() -> None:
            remaining = timer.fire_at - time.monotonic()
            while remaining > 0 and not timer.cancelled:
                time.sleep(min(0.25, remaining))
                remaining = timer.fire_at - time.monotonic()
            if not timer.cancelled:
                with self._lock:
                    cb = self._on_fire
                if cb is not None:
                    try:
                        cb(message)
                    except Exception:
                        logger.exception("Timer callback failed for %s", timer.label)
            with self._lock:
                if timer in self._timers:
                    self._timers.remove(timer)

        timer.thread = threading.Thread(target=_worker, daemon=True, name=f"mana-timer-{label}")
        with self._lock:
            self._timers.append(timer)
        timer.thread.start()

        if duration >= 60:
            mins = duration / 60.0
            return f"تایمر برای {mins:.1f} دقیقه تنظیم شد."
        return f"تایمر برای {max(1, int(round(duration)))} ثانیه تنظیم شد."

    def cancel_all(self) -> str:
        with self._lock:
            if not self._timers:
                return "تایمر فعالی نیست."
            timers = list(self._timers)
            for t in timers:
                t.cancelled = True
            self._timers.clear()
        return "تایمرها لغو شدند."

    def shutdown(self, timeout_s: float = 1.0) -> None:
        with self._lock:
            timers = list(self._timers)
            for t in timers:
                t.cancelled = True
            self._timers.clear()
        deadline = time.monotonic() + timeout_s
        for t in timers:
            if t.thread is not None and t.thread.is_alive():
                remaining = max(0.0, deadline - time.monotonic())
                t.thread.join(timeout=remaining)
