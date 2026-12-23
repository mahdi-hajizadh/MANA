"""Tests for audio/*, ui/overlay.py, overlay_wpf/*, and main.py logging."""

from __future__ import annotations

import logging
import logging.handlers
import re
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import audio.stt as stt
import audio.tts as tts
import audio.wakeword as wakeword
import main
import ui.overlay as overlay_mod

ROOT = Path(__file__).resolve().parents[1]


class TestWakewordMatching:
    @pytest.mark.parametrize(
        "phrase",
        ["Hey Mana", "hi mana", "hey manna", "Hay Mana", "he mana", "okay, hey mana!"],
    )
    def test_matches_valid_wake_phrases(self, phrase):
        assert wakeword._matches_phrase(phrase) is True

    @pytest.mark.parametrize(
        "phrase",
        ["a mana", "mana", "I'm sorry", "Oh shoot", "", "   ", "banana"],
    )
    def test_rejects_loose_or_unrelated_phrases(self, phrase):
        assert wakeword._matches_phrase(phrase) is False


class TestTts:
    def test_clean_for_speech_persian_and_en(self):
        assert "کِروم" in tts._clean_for_speech("OK, opened Chrome")
        cleaned = tts._clean_for_speech("سلام 5 دقیقه صبر کن 😀")
        assert "😀" not in cleaned
        assert "پنج" in cleaned
        assert "دقیقه" in cleaned
        # Verify English OK replacement and word fixes
        assert tts._clean_for_speech("OK") == "باشه"

    def test_clean_for_speech_replaces_paths_and_urls(self):
        assert tts._clean_for_speech(r"C:\Users\test\file.txt") == "مسیر فایل"
        assert tts._clean_for_speech(r"فایل در D:\docs\notes.pdf ذخیره شد") == "فایل در مسیر فایل ذخیره شد"
        assert tts._clean_for_speech("https://example.com/a") == "لینک"
        assert tts._clean_for_speech("http://google.com/search?q=test باز شد") == "لینک باز شد"

    def test_split_sentences_short_and_long(self):
        short = tts._split_sentences("سلام مانا.")
        assert len(short) == 1
        long_text = " ".join(["این یک جمله آزمایشی طولانی برای تست تقسیم‌بندی است."] * 10)
        parts = tts._split_sentences(long_text)
        assert len(parts) >= 2
        assert all(isinstance(p, str) and p for p in parts)

    def test_temp_mp3_deleted_after_playback(self, monkeypatch, tmp_path):
        created_paths: list[Path] = []

        def fake_synth(text, *, allow_sapi=True):
            p = tmp_path / f"mana_tts_test_{len(created_paths)}.mp3"
            p.write_bytes(b"ID3fake")
            created_paths.append(p)
            return str(p)

        monkeypatch.setattr(tts, "_synth_to_file", fake_synth)
        monkeypatch.setattr(tts, "_ensure_mixer", lambda: None)

        fake_pygame = MagicMock()
        fake_pygame.mixer.music.get_busy.return_value = False
        monkeypatch.setattr(tts, "pygame", fake_pygame)

        tts.speak("سلام مانا تست حذف فایل")
        assert len(created_paths) >= 1
        for p in created_paths:
            assert not p.exists(), f"Temp TTS file was not deleted: {p}"

    def test_temp_mp3_deleted_even_on_playback_error(self, monkeypatch, tmp_path):
        p = tmp_path / "mana_tts_err.mp3"
        p.write_bytes(b"ID3fake")

        monkeypatch.setattr(tts, "_synth_to_file", lambda text, *, allow_sapi=True: str(p))
        monkeypatch.setattr(tts, "_play_file", MagicMock(side_effect=RuntimeError("mixer boom")))

        with pytest.raises(RuntimeError, match="mixer boom"):
            tts.speak("سلام مانا")
        assert not p.exists()

    def test_offline_fallback_sapi_when_edge_and_piper_unavailable(self, monkeypatch):
        sapi_calls: list[str] = []

        monkeypatch.setattr(tts, "TTS_ENGINE", "edge")
        monkeypatch.setattr(tts, "_piper_available", lambda: False)
        monkeypatch.setattr(tts, "_synth_sync", MagicMock(side_effect=RuntimeError("network offline")))
        monkeypatch.setattr(
            tts,
            "_speak_sapi_fallback",
            lambda text: (sapi_calls.append(text), True)[1],
        )

        res = tts._synth_to_file("سلام مانا", allow_sapi=True)
        assert res is None
        assert sapi_calls == ["سلام مانا"]

    def test_offline_fallback_piper_when_edge_fails(self, monkeypatch, tmp_path):
        piper_calls: list[tuple[str, str]] = []

        def fake_piper(text, wav_path):
            piper_calls.append((text, wav_path))
            Path(wav_path).write_bytes(b"RIFF")
            return wav_path

        monkeypatch.setattr(tts, "TTS_ENGINE", "edge")
        monkeypatch.setattr(tts, "_piper_available", lambda: True)
        monkeypatch.setattr(tts, "_synth_sync", MagicMock(side_effect=RuntimeError("network offline")))
        monkeypatch.setattr(tts, "_synth_piper", fake_piper)

        res = tts._synth_to_file("سلام مانا", allow_sapi=True)
        try:
            assert res is not None
            assert res.endswith(".wav")
            assert len(piper_calls) == 1
        finally:
            if res:
                Path(res).unlink(missing_ok=True)

    def test_speak_queue_loop_stop_drains_and_deletes_temp_files(self, monkeypatch, tmp_path):
        import queue as _q

        created: list[Path] = []
        started_playing = threading.Event()

        def fake_synth(text, *, allow_sapi=True):
            p = tmp_path / f"mana_tts_q_{len(created)}.mp3"
            p.write_bytes(b"ID3")
            created.append(p)
            return str(p)

        def fake_play(path):
            started_playing.set()
            # Wait until stop_speaking() is triggered
            deadline = time.monotonic() + 2.0
            while not tts._stop.is_set() and time.monotonic() < deadline:
                time.sleep(0.01)

        monkeypatch.setattr(tts, "_synth_to_file", fake_synth)
        monkeypatch.setattr(tts, "_play_file", fake_play)
        monkeypatch.setattr(tts, "_ensure_mixer", lambda: None)

        text_q: _q.Queue = _q.Queue()
        for i in range(6):
            text_q.put(f"این یک جمله آزمایشی شماره {i} برای تست صف صوتی است." * 3)
        text_q.put(None)

        th = threading.Thread(target=tts.speak_queue_loop, args=(text_q,), daemon=True)
        th.start()
        assert started_playing.wait(timeout=2.0)
        # Allow synthesizer to fill audio_q (maxsize=3)
        time.sleep(0.05)
        t0 = time.monotonic()
        tts.stop_speaking()
        th.join(timeout=1.5)
        elapsed = time.monotonic() - t0

        assert not th.is_alive(), "speak_queue_loop stalled on stop"
        assert elapsed < 1.0
        assert len(created) >= 1
        leftovers = [p for p in created if p.exists()]
        assert leftovers == [], f"Leaked temp TTS files after stop: {leftovers}"


class TestSttLocksAndConfig:
    def test_stt_has_locks_and_wake_model_config(self):
        lock_type = type(threading.Lock())
        assert isinstance(getattr(stt, "_stt_lock", None), lock_type)
        assert isinstance(getattr(stt, "_wake_lock", None), lock_type)
        assert hasattr(stt, "WAKE_MODEL_PATH") or hasattr(stt, "WAKE_MODEL") or hasattr(stt, "_get_wake_model")
        assert callable(getattr(stt, "transcribe_wake_english", None))


class TestManaOverlayRecovery:
    def _make_fake_proc(self, *, poll_val=None, write_error: Exception | None = None):
        proc = MagicMock(name="Popen")
        proc.poll.return_value = poll_val
        stdin = MagicMock(name="stdin")
        if write_error is not None:
            stdin.write.side_effect = write_error
        proc.stdin = stdin
        return proc

    def test_restarts_dead_process_with_backoff(self, monkeypatch, tmp_path):
        fake_exe = tmp_path / "Mana.Overlay.exe"
        fake_exe.write_bytes(b"MZ")
        monkeypatch.setattr(overlay_mod, "_find_exe", lambda: fake_exe)

        procs = [
            self._make_fake_proc(poll_val=None),  # initial launch
            self._make_fake_proc(poll_val=None),  # restart 1
            self._make_fake_proc(poll_val=None),  # restart 2
        ]
        popen_mock = MagicMock(side_effect=procs)
        monkeypatch.setattr(overlay_mod.subprocess, "Popen", popen_mock)

        ov = overlay_mod.ManaOverlay()
        assert popen_mock.call_count == 1

        # Simulate process death after cooldown elapses
        procs[0].poll.return_value = 1
        ov._last_start_attempt = time.monotonic() - 10.0
        ov.show("Listening…", "test")
        assert popen_mock.call_count == 2
        procs[1].stdin.write.assert_called_once()

        # Simulate immediate second death — backoff should prevent instant restart
        procs[1].poll.return_value = 1
        ov.set_status("Thinking…")
        assert popen_mock.call_count == 2  # rate-limited

        # After backoff window elapses, restart should proceed
        ov._last_start_attempt = time.monotonic() - 10.0
        ov.set_status("Again")
        assert popen_mock.call_count == 3

    def test_broken_pipe_clears_and_restarts(self, monkeypatch, tmp_path):
        fake_exe = tmp_path / "Mana.Overlay.exe"
        fake_exe.write_bytes(b"MZ")
        monkeypatch.setattr(overlay_mod, "_find_exe", lambda: fake_exe)

        dead_proc = self._make_fake_proc(poll_val=None, write_error=BrokenPipeError("broken"))
        new_proc = self._make_fake_proc(poll_val=None)
        popen_mock = MagicMock(side_effect=[dead_proc, new_proc])
        monkeypatch.setattr(overlay_mod.subprocess, "Popen", popen_mock)

        ov = overlay_mod.ManaOverlay()
        ov._last_start_attempt = time.monotonic() - 10.0

        ov.show("Hello", "world")
        assert popen_mock.call_count == 2
        new_proc.stdin.write.assert_called_once()

    def test_close_does_not_restart(self, monkeypatch, tmp_path):
        fake_exe = tmp_path / "Mana.Overlay.exe"
        fake_exe.write_bytes(b"MZ")
        monkeypatch.setattr(overlay_mod, "_find_exe", lambda: fake_exe)

        proc = self._make_fake_proc(poll_val=1)
        popen_mock = MagicMock(return_value=proc)
        monkeypatch.setattr(overlay_mod.subprocess, "Popen", popen_mock)

        ov = overlay_mod.ManaOverlay()
        ov.close()
        ov.show("Should not restart")
        assert popen_mock.call_count == 1


class TestOverlayWpfStaticChecks:
    def test_main_window_xaml_no_focus_steal(self):
        xaml = (ROOT / "overlay_wpf" / "MainWindow.xaml").read_text(encoding="utf-8")
        assert 'ShowActivated="False"' in xaml
        assert 'Focusable="False"' in xaml

    def test_main_window_cs_playshow_has_no_activate(self):
        cs = (ROOT / "overlay_wpf" / "MainWindow.xaml.cs").read_text(encoding="utf-8")
        m = re.search(r"void\s+PlayShow\s*\([^)]*\)\s*\{([^}]*)\}", cs, re.S)
        assert m is not None, "PlayShow() method not found"
        body = m.group(1)
        assert "Activate(" not in body
        assert "Show(" in body


class TestMainLogging:
    def test_main_configures_rotating_file_handler(self, monkeypatch, tmp_path):
        # Invoke setup_logging() if present, else inspect module source
        if hasattr(main, "setup_logging"):
            root_logger = logging.getLogger()
            old_handlers = list(root_logger.handlers)
            try:
                log_file = tmp_path / "mana.log"
                try:
                    main.setup_logging(str(log_file))
                except TypeError:
                    monkeypatch.chdir(tmp_path)
                    main.setup_logging()
                rotating = [
                    h for h in root_logger.handlers
                    if isinstance(h, logging.handlers.RotatingFileHandler)
                ]
                assert len(rotating) >= 1
                assert rotating[0].maxBytes > 0
                assert rotating[0].backupCount >= 1
                for h in rotating:
                    if h not in old_handlers:
                        h.close()
            finally:
                root_logger.handlers[:] = old_handlers
        else:
            src = Path(main.__file__).read_text(encoding="utf-8")
            assert "RotatingFileHandler" in src
