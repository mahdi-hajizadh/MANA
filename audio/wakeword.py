"""
Wake detection: openWakeWord model (default hey_jarvis) OR spoken phrases
like «هی مانا» / «Hey Mana» via a short Whisper check on speech bursts.

A fully trained openWakeWord «Hey Mana» ONNX can be set later with
config wake_model pointing at the .onnx path.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque

import numpy as np
from openwakeword import VAD
from openwakeword.model import Model

from config import get

THRESHOLD = float(get("wake_threshold", 0.5))
_WAKE_NAME = get("wake_model", "hey_jarvis")
_PHRASE_WAKE = bool(get("wake_phrase_enabled", True))
_PHRASE_LIST = get(
    "wake_phrases",
    [
        "hey mana",
        "هی مانا",
        "هیمانا",
        "hey manna",
        "مانا جان",
        "یا مانا",
        "گوش کن مانا",
    ],
)

_model = None
_vad = VAD()
_speech_buf: deque[np.ndarray] = deque(maxlen=28)  # ~2.2s @ 80ms
_speech_frames = 0
_busy = False
_phrase_hit = False
_last_phrase_check = 0.0
_cooldown_until = 0.0

_PHRASE_NORM = [re.sub(r"\s+", "", p.lower().replace("‌", "")) for p in _PHRASE_LIST]


def _get_model():
    global _model
    if _model is None:
        # Built-in id (hey_jarvis) or path to a custom .onnx
        _model = Model(wakeword_models=[_WAKE_NAME], inference_framework="onnx")
    return _model


def _rms(frame: np.ndarray) -> float:
    x = frame.astype(np.float32)
    return float(np.sqrt(np.mean(x * x)) + 1e-9)


def _normalize_heard(text: str) -> str:
    t = (text or "").lower().replace("ي", "ی").replace("ك", "ک").replace("‌", "")
    t = re.sub(r"[^\w\s]", " ", t)
    return re.sub(r"\s+", "", t)


def _matches_phrase(text: str) -> bool:
    compact = _normalize_heard(text)
    if not compact:
        return False
    for p in _PHRASE_NORM:
        if p and p in compact:
            return True
    # Loose: contains mana / مانا as whole wake after هی/hey
    if "مانا" in compact and any(x in compact for x in ("هی", "hey", "یا", "گوشکن")):
        return True
    if compact in ("مانا", "mana"):
        return True
    return False


def _check_phrases_worker(audio: np.ndarray):
    global _busy, _phrase_hit, _cooldown_until
    try:
        from audio.stt import transcribe

        text = transcribe(audio)
        if _matches_phrase(text):
            _phrase_hit = True
            _cooldown_until = time.monotonic() + 2.5
    except Exception:
        pass
    finally:
        _busy = False


def detect(frame) -> bool:
    """
    True when a wake is detected.
    openWakeWord scores every frame; phrase path runs Whisper only after
    a short burst of speech (so «هی مانا» works without a custom ONNX yet).
    """
    global _speech_frames, _busy, _phrase_hit, _last_phrase_check

    now = time.monotonic()
    if _phrase_hit:
        _phrase_hit = False
        return True

    scores = _get_model().predict(frame)
    if max(scores.values()) > THRESHOLD:
        return True

    if not _PHRASE_WAKE or now < _cooldown_until:
        return False

    _speech_buf.append(frame.copy())
    try:
        speech = _vad.predict(frame, frame_size=640) > 0.5
    except Exception:
        speech = _rms(frame) > 500

    if speech:
        _speech_frames += 1
    else:
        _speech_frames = max(0, _speech_frames - 2)

    # ~0.7s of speech + enough buffer, at most one check / 1.2s
    if (
        _speech_frames >= 9
        and len(_speech_buf) >= 16
        and not _busy
        and (now - _last_phrase_check) >= 1.2
    ):
        _last_phrase_check = now
        _busy = True
        audio = np.concatenate(list(_speech_buf))
        threading.Thread(
            target=_check_phrases_worker, args=(audio,), daemon=True
        ).start()
        _speech_frames = 0

    return False


def reset():
    global _speech_frames, _phrase_hit
    _speech_frames = 0
    _phrase_hit = False
    if _model is not None:
        _model.reset()
