"""Tests for thread-safe TimerManager callback emission."""

from __future__ import annotations

import sys
import threading
from pathlib import Path

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from mana_sidecar.timers import TimerManager  # noqa: E402


def test_timer_fires_callback() -> None:
    fired = threading.Event()
    messages: list[str] = []

    def _on_fire(msg: str) -> None:
        messages.append(msg)
        fired.set()

    tm = TimerManager(on_fire=_on_fire)
    reply = tm.set_timer(0.08, message="چای آماده است")
    assert "تایمر" in reply
    assert fired.wait(timeout=2.0)
    assert messages == ["چای آماده است"]


def test_timer_cancel_prevents_fire() -> None:
    fired = threading.Event()
    tm = TimerManager(on_fire=lambda _m: fired.set())
    tm.set_timer(0.25, message="should not fire")
    assert tm.active_count() == 1
    assert "لغو" in tm.cancel_all()
    assert tm.active_count() == 0
    assert not fired.wait(timeout=0.4)
