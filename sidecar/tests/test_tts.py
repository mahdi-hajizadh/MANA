"""Tests for TTS Persian normalizer, Piper CLI provider, and registry fallback."""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from mana_sidecar.tts import (  # noqa: E402
    NullTtsProvider,
    PiperTtsProvider,
    TtsCancelledError,
    create_tts_provider,
    normalize_for_speech,
    numbers_to_persian_words,
    split_sentences,
)


def test_persian_normalization_and_numbers() -> None:
    assert numbers_to_persian_words("۵۰ درصد") == "پنجاه درصد"
    assert numbers_to_persian_words("125") == "صد و بیست و پنج"
    assert numbers_to_persian_words("0") == "صفر"

    out = normalize_for_speech("سلام! مي روم به https://example.com/a/b با فایل /home/user/doc.txt 😊")
    assert "لینک" in out
    assert "مسیر فایل" in out
    assert "https://" not in out
    assert "😊" not in out
    assert "ی" in out and "ي" not in out

    win = normalize_for_speech(r"فایل C:\Users\demo\report.docx آماده است")
    assert "مسیر فایل" in win
    assert "C:\\" not in win


def test_split_sentences_chunks_long_text() -> None:
    long_text = " ".join(["این یک جمله آزمایشی فارسی است."] * 20)
    chunks = split_sentences(long_text, max_chars=200, max_chunks=3)
    assert 1 < len(chunks) <= 3
    assert all(chunks)


def test_piper_command_construction_and_synth(tmp_path: Path) -> None:
    model = tmp_path / "fa_IR-amir-medium.onnx"
    cfg = tmp_path / "fa_IR-amir-medium.onnx.json"
    fake_bin = tmp_path / "piper"
    model.write_bytes(b"onnx")
    cfg.write_text("{}", encoding="utf-8")
    fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")

    provider = PiperTtsProvider(model_path=str(model), piper_bin=str(fake_bin), length_scale=1.1)
    assert provider.is_available() is True

    cmd = provider.build_command("/tmp/out.wav")
    assert cmd[0] == str(fake_bin)
    assert "--model" in cmd and str(model) in cmd
    assert "--output_file" in cmd and "/tmp/out.wav" in cmd
    assert "--config" in cmd and str(cfg) in cmd
    assert "--length_scale" in cmd and "1.1" in cmd

    def _fake_run(args, input=None, **_kwargs):
        out_idx = args.index("--output_file") + 1
        Path(args[out_idx]).write_bytes(b"RIFF....WAVEfmt ")
        return MagicMock(returncode=0, stderr=b"")

    with patch("mana_sidecar.tts.piper.subprocess.run", side_effect=_fake_run) as mock_run:
        res = provider.synthesize("صدا روی 50 درصد تنظیم شد.")
    assert mock_run.called
    assert res.provider == "piper"
    assert res.audio_path is not None and os.path.isfile(res.audio_path)
    assert res.mime_type == "audio/wav"
    assert "پنجاه" in res.text
    wav_path = res.audio_path
    res.cleanup()
    assert not os.path.exists(wav_path)


def test_piper_cleans_temp_file_on_failure(tmp_path: Path) -> None:
    model = tmp_path / "voice.onnx"
    fake_bin = tmp_path / "piper"
    model.write_bytes(b"onnx")
    fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")

    provider = PiperTtsProvider(model_path=str(model), piper_bin=str(fake_bin))
    created: list[str] = []

    def _fail_run(args, **_kwargs):
        out_idx = args.index("--output_file") + 1
        created.append(args[out_idx])
        return MagicMock(returncode=1, stderr=b"boom")

    with patch("mana_sidecar.tts.piper.subprocess.run", side_effect=_fail_run):
        with pytest.raises(RuntimeError, match="Piper CLI failed"):
            provider.synthesize("سلام")
    assert len(created) == 1
    assert not os.path.exists(created[0])


def test_registry_defaults_to_piper_and_falls_back_safely() -> None:
    # Missing model/binary must never crash and must fall back to NullTtsProvider (NOT edge-tts).
    tts = create_tts_provider(provider="piper", piper_bin="definitely-missing-piper", piper_model_path="")
    assert isinstance(tts, NullTtsProvider)
    res = tts.synthesize("سلام 10")
    assert res.provider == "null"
    assert res.audio_path is None
    assert "ده" in res.text

    # Unknown provider also falls back cleanly.
    assert isinstance(create_tts_provider(provider="unknown_engine"), NullTtsProvider)
    assert isinstance(create_tts_provider(provider="mock"), NullTtsProvider)


def test_tts_cooperative_cancellation_and_piper_abort(tmp_path: Path) -> None:
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(TtsCancelledError):
        NullTtsProvider().synthesize("سلام", cancel_event=cancel)

    # Real cross-platform subprocess abort test for PiperTtsProvider (Windows + POSIX)
    model = tmp_path / "voice.onnx"
    model.write_bytes(b"onnx")

    provider = PiperTtsProvider(model_path=str(model), piper_bin=sys.executable)
    ev = threading.Event()

    def _trigger_cancel() -> None:
        time.sleep(0.1)
        ev.set()
        provider.cancel()

    t = threading.Thread(target=_trigger_cancel, daemon=True)
    t.start()
    started = time.monotonic()
    with patch.object(
        provider,
        "build_command",
        return_value=[sys.executable, "-c", "import time; time.sleep(10)"],
    ):
        with pytest.raises(TtsCancelledError):
            provider.synthesize("سلام دنیا", cancel_event=ev)
    elapsed = time.monotonic() - started
    t.join(timeout=2.0)
    assert elapsed < 3.0
