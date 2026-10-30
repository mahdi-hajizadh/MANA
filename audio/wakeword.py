"""
Wake detection: openWakeWord (hey_jarvis) OR English «Hey Mana» via Whisper-EN.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque

import numpy as np
from openwakeword import VAD
from openwakeword.model import Model

from config import get

THRESHOLD = float(get("wake_threshold", 0.45))
_WAKE_NAME = get("wake_model", "hey_jarvis")
_PHRASE_WAKE = bool(get("wake_phrase_enabled", True))
_PHRASE_LIST = get(
    "wake_phrases",
    ["hey mana", "hey manna", "hey man a", "he mana", "hay mana"],
)

_model = None
_vad = VAD()
_speech_buf: deque[np.ndarray] = deque(maxlen=30)  # ~2.4s
_speech_frames = 0
_busy = False
_phrase_hit = False
_last_phrase_check = 0.0
_cooldown_until = 0.0

_PHRASE_NORM = [re.sub(r"\s+", "", p.lower()) for p in _PHRASE_LIST]


def _get_model():
    global _model
    if _model is None:
        _model = Model(wakeword_models=[_WAKE_NAME], inference_framework="onnx")
    return _model


def _rms(frame: np.ndarray) -> float:
    x = frame.astype(np.float32)
    return float(np.sqrt(np.mean(x * x)) + 1e-9)


def _normalize_heard(text: str) -> str:
    t = (text or "").lower()
    t = t.replace("manna", "mana").replace("man a", "mana")
    t = re.sub(r"[^\w\s]", " ", t)
    return re.sub(r"\s+", "", t)


def _matches_phrase(text: str) -> bool:
    compact = _normalize_heard(text)
    if not compact:
        return False
    for p in _PHRASE_NORM:
        if p and p in compact:
            return True
    # «mana» with hey/hay/hi nearby
    if "mana" in compact and any(x in compact for x in ("hey", "hay", "hi", "he", "a")):
        return True
    return False


def _check_phrases_worker(audio: np.ndarray):
    global _busy, _phrase_hit, _cooldown_until
    try:
        from audio.stt import transcribe_wake_english

        text = transcribe_wake_english(audio)
        logging.info("Wake-phrase heard: %s", text)
        print(f"Wake-check: {text}")
        if _matches_phrase(text):
            _phrase_hit = True
            _cooldown_until = time.monotonic() + 2.0
            print("Wake-phrase: Hey Mana matched")
    except Exception:
        logging.exception("Wake phrase check failed")
    finally:
        _busy = False


def detect(frame) -> bool:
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

    _speech_buf.append(np.array(frame, copy=True))
    try:
        speech = _vad.predict(frame, frame_size=640) > 0.45
    except Exception:
        speech = _rms(frame) > 400

    if speech:
        _speech_frames += 1
    else:
        _speech_frames = max(0, _speech_frames - 1)

    # ~0.55s speech, check more often
    if (
        _speech_frames >= 7
        and len(_speech_buf) >= 14
        and not _busy
        and (now - _last_phrase_check) >= 0.9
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
