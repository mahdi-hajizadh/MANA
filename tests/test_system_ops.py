"""Tests for system_ops.py: Jalali conversion, speakable date/now, typing, safe launchers."""

from __future__ import annotations

import datetime as dt
import io
import json
import subprocess
import urllib.request
import webbrowser
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import system_ops
import windows_ctx


SHAMSI_MONTHS = (
    "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
    "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند",
)
PERSIAN_DIGITS = set("۰۱۲۳۴۵۶۷۸۹")


class TestJalaliCalendar:
    @pytest.mark.parametrize(
        "gy,gm,gd,expected",
        [
            (2026, 3, 21, (1405, 1, 1)),    # Nowruz 1405
            (2025, 3, 20, (1403, 12, 30)),  # Leap year Esfand 30 (1403 is leap)
            (2025, 3, 21, (1404, 1, 1)),    # Nowruz 1404
            (2026, 12, 23, (1405, 10, 2)),  # Dey 2, 1405
            (2024, 2, 29, (1402, 12, 10)),  # Gregorian leap day
            (2024, 3, 20, (1403, 1, 1)),    # Nowruz 1403 (Gregorian leap year)
            (2000, 1, 1, (1378, 10, 11)),   # Y2K
            (1979, 2, 11, (1357, 11, 22)),  # Well-known historical date
        ],
    )
    def test_gregorian_to_jalali(self, gy, gm, gd, expected):
        assert system_ops.gregorian_to_jalali(gy, gm, gd) == expected


class TestSpeakableDateAndNow:
    def _freeze_datetime(self, monkeypatch, fixed_dt: dt.datetime):
        class FrozenDatetime(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed_dt

        monkeypatch.setattr(system_ops, "datetime", FrozenDatetime)

    def test_speakable_date_uses_shamsi_and_persian_digits(self, monkeypatch):
        self._freeze_datetime(monkeypatch, dt.datetime(2026, 12, 23, 14, 5))
        out = system_ops.speakable_date()
        assert "دی" in out
        assert "۱۴۰۵" in out
        assert "۲" in out
        assert any(ch in PERSIAN_DIGITS for ch in out)
        # No ASCII digits left in spoken output
        assert not any(ch.isascii() and ch.isdigit() for ch in out)

    def test_speakable_now_uses_shamsi_and_persian_digits(self, monkeypatch):
        self._freeze_datetime(monkeypatch, dt.datetime(2026, 3, 21, 9, 30))
        out = system_ops.speakable_now()
        assert "فروردین" in out
        assert "۱۴۰۵" in out
        assert "۹" in out
        assert "۳۰" in out
        assert any(m in out for m in SHAMSI_MONTHS)
        assert not any(ch.isascii() and ch.isdigit() for ch in out)


class TestTypeIntoForeground:
    def test_uses_keyeventf_keyup_and_restores_clipboard(self, monkeypatch, fake_windll):
        monkeypatch.setattr(system_ops.time, "sleep", lambda _s: None)
        clipboard_state = {"text": "قبلی"}
        writes: list[str] = []

        def fake_get_clip():
            return clipboard_state["text"]

        def fake_set_clip(val: str):
            writes.append(val)
            clipboard_state["text"] = val

        monkeypatch.setattr(windows_ctx, "get_clipboard_text", fake_get_clip)
        monkeypatch.setattr(windows_ctx, "set_clipboard_text", fake_set_clip)

        assert hasattr(system_ops, "KEYEVENTF_KEYUP")
        assert system_ops.KEYEVENTF_KEYUP == 0x0002

        res = system_ops.type_into_foreground("سلام دنیا")
        assert "نوشتم" in res
        assert writes == ["سلام دنیا", "قبلی"]
        assert clipboard_state["text"] == "قبلی"

        # Check keybd_event calls include keydown and KEYEVENTF_KEYUP
        flags = [call[2] for call in fake_windll.user32.keybd_event.calls]
        assert system_ops.KEYEVENTF_KEYUP in flags
        assert 0 in flags

    def test_empty_text_returns_prompt(self):
        assert "متنی" in system_ops.type_into_foreground("   ")


class TestNoUnsafeCmdStart:
    def test_open_settings_uses_startfile_not_cmd_start(self, monkeypatch, ensure_startfile):
        popen_mock = MagicMock(name="subprocess.Popen")
        monkeypatch.setattr(subprocess, "Popen", popen_mock)

        out = system_ops.open_settings("wifi")
        assert "تنظیمات" in out
        ensure_startfile.assert_called_once_with("ms-settings:network-wifi")
        popen_mock.assert_not_called()

    def test_web_lookup_fallback_uses_webbrowser_not_cmd_start(self, monkeypatch):
        def fail_urlopen(*args, **kwargs):
            raise OSError("offline")

        monkeypatch.setattr(urllib.request, "urlopen", fail_urlopen)
        wb_mock = MagicMock(name="webbrowser.open")
        monkeypatch.setattr(webbrowser, "open", wb_mock)
        popen_mock = MagicMock(name="subprocess.Popen")
        monkeypatch.setattr(subprocess, "Popen", popen_mock)

        out = system_ops.web_lookup("تهران")
        assert "گوگل" in out
        wb_mock.assert_called_once()
        assert "google.com/search" in wb_mock.call_args[0][0]
        popen_mock.assert_not_called()

    def test_web_lookup_returns_duckduckgo_answer(self, monkeypatch):
        payload = json.dumps({"Answer": "42"}).encode("utf-8")

        class FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **kw: FakeResp(payload))
        assert system_ops.web_lookup("meaning of life") == "42"

    def test_source_has_no_cmd_c_start(self):
        src = Path(system_ops.__file__).read_text(encoding="utf-8")
        assert '"/c", "start"' not in src
        assert "'/c', 'start'" not in src
        assert "cmd /c start" not in src.lower()
