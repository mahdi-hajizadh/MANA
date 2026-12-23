"""Tests for actions.py confirmation safety, focus tracking, safe open_target, and brain.process confirmation."""

from __future__ import annotations

import subprocess
import webbrowser
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import actions
import brain
import memory


class TestActionsConfirmationSafety:
    def test_print_intent_does_not_execute_directly(self, monkeypatch, tmp_path):
        target = tmp_path / "report.pdf"
        target.write_bytes(b"%PDF-1.4\n%%EOF\n")

        print_mock = MagicMock(name="print_file")
        import files

        monkeypatch.setattr(actions, "find_file", lambda name: target)
        monkeypatch.setattr(files, "print_file", print_mock)

        out = actions.handle("فایل اسمش report را پرینت کن")
        assert out is not None
        assert "مطمئنی؟" in out
        assert "report.pdf" in out
        print_mock.assert_not_called()
        assert memory.MEM.pending is not None
        assert memory.MEM.pending.tool_name == "print_file_tool"
        assert memory.MEM.pending.args.get("name") == str(target)

    def test_close_app_does_not_execute_directly(self, monkeypatch):
        close_mock = MagicMock(name="close_app")
        monkeypatch.setattr(actions, "close_app", close_mock)

        out = actions.handle("کروم رو ببند")
        assert out is not None
        assert "مطمئنی؟" in out
        close_mock.assert_not_called()
        assert memory.MEM.pending is not None
        assert memory.MEM.pending.tool_name == "close_app_tool"
        assert memory.MEM.pending.args.get("name")

    def test_print_intent_multiple_everything_hits_asks_which_one(self, monkeypatch):
        hit1 = MagicMock(full_path=r"C:\Users\me\a.pdf", name="a.pdf")
        hit2 = MagicMock(full_path=r"C:\Users\me\b.pdf", name="b.pdf")
        hit1.name = "a.pdf"
        hit2.name = "b.pdf"

        import everything_search
        import files

        print_mock = MagicMock(name="print_file")
        monkeypatch.setattr(actions, "find_file", lambda name: None)
        monkeypatch.setattr(files, "print_file", print_mock)
        monkeypatch.setattr(everything_search, "search", lambda q, max_results=5: [hit1, hit2])

        out = actions.handle("فایل اسمش invoice را پرینت کن")
        assert out is not None
        assert memory.MEM.pending is None
        assert memory.MEM.focus.kind == "file"
        assert len(memory.MEM.focus.extra.get("hits", [])) == 2


class TestActionsFocusTracking:
    def test_focus_updated_on_file_creation(self, monkeypatch, tmp_path):
        created = tmp_path / "notes.docx"
        created.write_bytes(b"zip")
        monkeypatch.setattr(actions, "create_file", lambda *a, **kw: str(created))

        out = actions.handle("یه فایل وورد اسمش notes بساز")
        assert out is not None
        assert memory.MEM.focus.kind == "file"
        assert memory.MEM.focus.value == str(created)

    def test_focus_updated_on_folder_open(self, monkeypatch, tmp_path):
        monkeypatch.setattr(actions, "open_folder", lambda folder="desktop": str(tmp_path))

        out = actions.handle("پوشه دانلود را باز کن")
        assert out is not None
        assert memory.MEM.focus.kind == "folder"

    def test_focus_updated_on_volume(self, monkeypatch):
        monkeypatch.setattr(actions, "set_volume", lambda p: None)

        out = actions.handle("صدا رو بزار روی 40")
        assert out is not None
        assert memory.MEM.focus.kind == "volume"
        assert memory.MEM.focus.value == "40"

    def test_focus_updated_on_website(self, monkeypatch):
        wb_mock = MagicMock(name="webbrowser.open")
        monkeypatch.setattr(webbrowser, "open", wb_mock)

        out = actions.handle("سایت ویکی پدیا را باز کن")
        assert out is not None
        assert memory.MEM.focus.kind == "website"
        wb_mock.assert_called_once()

    def test_focus_updated_on_app_launch(self, monkeypatch):
        monkeypatch.setattr(actions, "find_app", lambda t: ("chrome", "app.chrome"))
        launch_mock = MagicMock(name="launch")
        monkeypatch.setattr(actions, "launch", launch_mock)

        out = actions.handle("کروم رو باز کن")
        assert out is not None
        assert memory.MEM.focus.kind == "app"
        launch_mock.assert_called_once_with("app.chrome")


class TestOpenTargetSafety:
    def test_open_target_url_uses_webbrowser(self, monkeypatch, ensure_startfile):
        wb_mock = MagicMock(name="webbrowser.open")
        popen_mock = MagicMock(name="subprocess.Popen")
        monkeypatch.setattr(webbrowser, "open", wb_mock)
        monkeypatch.setattr(subprocess, "Popen", popen_mock)

        actions.open_target("https://www.youtube.com")
        wb_mock.assert_called_once_with("https://www.youtube.com")
        ensure_startfile.assert_not_called()
        popen_mock.assert_not_called()

    def test_open_target_path_uses_startfile(self, monkeypatch, ensure_startfile):
        wb_mock = MagicMock(name="webbrowser.open")
        popen_mock = MagicMock(name="subprocess.Popen")
        monkeypatch.setattr(webbrowser, "open", wb_mock)
        monkeypatch.setattr(subprocess, "Popen", popen_mock)

        actions.open_target(r"C:\Temp\demo.txt")
        ensure_startfile.assert_called_once_with(r"C:\Temp\demo.txt")
        wb_mock.assert_not_called()
        popen_mock.assert_not_called()

    def test_actions_source_has_no_cmd_c_start(self):
        src = Path(actions.__file__).read_text(encoding="utf-8")
        assert '"/c", "start"' not in src
        assert "'/c', 'start'" not in src
        assert "cmd /c start" not in src.lower()


class TestBrainConfirmationFlow:
    def test_confirm_yes_executes_pending_tool(self, monkeypatch):
        memory.MEM.set_pending("close_app_tool", {"name": "chrome"}, "بستن chrome")
        run_tool_mock = MagicMock(return_value="چشم، chrome بسته شد.")
        monkeypatch.setattr(brain, "run_tool", run_tool_mock)

        out = brain.process("بله")
        assert out == "چشم، chrome بسته شد."
        assert memory.MEM.pending is None
        run_tool_mock.assert_called_once()
        _, kwargs = run_tool_mock.call_args
        assert kwargs.get("confirmed") is True

    def test_confirm_no_cancels_pending_without_executing(self, monkeypatch):
        memory.MEM.set_pending("print_file_tool", {"name": "a.pdf", "copies": 1, "index": 0}, "پرینت a.pdf")
        run_tool_mock = MagicMock(return_value="should not run")
        monkeypatch.setattr(brain, "run_tool", run_tool_mock)

        out = brain.process("نه")
        assert out == "لغو شد."
        assert memory.MEM.pending is None
        run_tool_mock.assert_not_called()

    def test_confirm_wait_keeps_pending(self, monkeypatch):
        memory.MEM.set_pending("close_app_tool", {"name": "chrome"}, "بستن chrome")
        run_tool_mock = MagicMock(return_value="should not run")
        monkeypatch.setattr(brain, "run_tool", run_tool_mock)

        out = brain.process("هوم")
        assert "منتظرم" in out
        assert memory.MEM.pending is not None
        run_tool_mock.assert_not_called()

    def test_dead_delete_file_tool_removed_from_sensitive(self):
        assert "delete_file_tool" not in brain.SENSITIVE


class TestTimerParsing:
    @pytest.mark.parametrize(
        "phrase,expected_seconds",
        [
            ("تایمر 10 ثانیه بگذار", 10),
            ("تایمر 5 دقیقه بگذار", 300),
            ("تایمر 2 ساعت بگذار", 7200),
            ("تایمر 15 بگذار", 900),
            ("تایمر 90 بگذار", 90),
        ],
    )
    def test_timer_unit_parsing(self, monkeypatch, phrase, expected_seconds):
        import timers

        captured: list[float] = []
        monkeypatch.setattr(
            timers,
            "set_timer",
            lambda seconds, message="": (captured.append(seconds), "ok")[1],
        )
        out = actions.handle(phrase)
        assert out == "ok"
        assert captured == [expected_seconds]
