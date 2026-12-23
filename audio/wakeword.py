"""
Wake detection: openWakeWord (hey_jarvis) OR English «Hey Mana» via Whisper-EN.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque

try:
    import numpy as np
except ImportError:
    np = None

try:
    from openwakeword import VAD
    from openwakeword.model import Model
except ImportError:
    VAD = None
    Model = None

from config import get

THRESHOLD = float(get("wake_threshold", 0.45))
_WAKE_NAME = get("wake_model", "hey_jarvis")
_PHRASE_WAKE = bool(get("wake_phrase_enabled", True))
_PHRASE_LIST = get(
    "wake_phrases",
    ["hey mana", "hey manna", "hey man a", "he mana", "hay mana"],
)

PHRASE_CHECK_INTERVAL = 1.5
PHRASE_VAD_THRESHOLD = 0.5
PHRASE_MIN_SPEECH_FRAMES = 8

_model = None
_vad = None
_state_lock = threading.Lock()
_model_lock = threading.Lock()
_vad_lock = threading.Lock()

_speech_buf: deque = deque(maxlen=30)  # ~2.4s
_speech_frames = 0
_busy = False
_phrase_hit = threading.Event()
_last_phrase_check = 0.0
_cooldown_until = 0.0

_WAKE_RE = re.compile(r"\b(?:hey|hay|hi|he)\s*man+a\b")


def _normalize_heard(text: str) -> str:
    t = (text or "").lower()
    t = re.sub(r"[^\w\s]", " ", t)
    t = re.sub(r"\bman\s+a\b", "mana", t)
    t = re.sub(r"\bmanna\b", "mana", t)
    return re.sub(r"\s+", " ", t).strip()


_PHRASE_PATTERNS: list[re.Pattern] = []
for _p in _PHRASE_LIST:
    _norm = _normalize_heard(_p)
    if not _norm or _norm in ("a mana", "mana"):
        continue
    _PHRASE_PATTERNS.append(re.compile(r"\b" + re.escape(_norm) + r"\b"))


def _get_model():
    global _model
    with _model_lock:
        if _model is None:
            if Model is None:
                raise RuntimeError("openwakeword is not installed")
            _model = Model(wakeword_models=[_WAKE_NAME], inference_framework="onnx")
        return _model


def _get_vad():
    global _vad
    with _vad_lock:
        if _vad is None:
            if VAD is None:
                raise RuntimeError("openwakeword is not installed")
            _vad = VAD()
        return _vad


def _rms(frame) -> float:
    x = frame.astype(np.float32)
    return float(np.sqrt(np.mean(x * x)) + 1e-9)


def _matches_phrase(text: str) -> bool:
    norm = _normalize_heard(text)
    if not norm:
        return False
    if _WAKE_RE.search(norm):
        return True
    return any(pat.search(norm) for pat in _PHRASE_PATTERNS)


def _check_phrases_worker(audio):
    global _busy, _cooldown_until
    try:
        from audio.stt import transcribe_wake_english

        text = transcribe_wake_english(audio)
        logging.info("Wake-phrase heard: %s", text)
        print(f"Wake-check: {text}")
        if _matches_phrase(text):
            with _state_lock:
                _cooldown_until = time.monotonic() + 2.0
            _phrase_hit.set()
            print("Wake-phrase: Hey Mana matched")
    except Exception:
        logging.exception("Wake phrase check failed")
    finally:
        with _state_lock:
            _busy = False


def detect(frame) -> bool:
    global _speech_frames, _busy, _last_phrase_check

    now = time.monotonic()
    if _phrase_hit.is_set():
        _phrase_hit.clear()
        return True

    scores = _get_model().predict(frame)
    if max(scores.values()) > THRESHOLD:
        return True

    if not _PHRASE_WAKE:
        return False

    with _state_lock:
        if now < _cooldown_until:
            return False
        _speech_buf.append(np.array(frame, copy=True))

    try:
        speech = _get_vad().predict(frame, frame_size=640) > PHRASE_VAD_THRESHOLD
    except Exception:
        speech = _rms(frame) > 400

    audio = None
    with _state_lock:
        if speech:
            _speech_frames += 1
        else:
            _speech_frames = max(0, _speech_frames - 1)

        # Require stronger sustained speech and throttle checks
        if (
            _speech_frames >= PHRASE_MIN_SPEECH_FRAMES
            and len(_speech_buf) >= 14
            and not _busy
            and (now - _last_phrase_check) >= PHRASE_CHECK_INTERVAL
        ):
            _last_phrase_check = now
            _busy = True
            audio = np.concatenate(list(_speech_buf))
            _speech_frames = 0

    if audio is not None:
        threading.Thread(
            target=_check_phrases_worker, args=(audio,), daemon=True
        ).start()

    return False


def reset():
    global _speech_frames
    with _state_lock:
        _speech_frames = 0
        _speech_buf.clear()
    _phrase_hit.clear()
    with _model_lock:
        if _model is not None:
            _model.reset()
