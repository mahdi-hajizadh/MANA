import threading
import time
from collections import deque

try:
    import numpy as np
except ImportError:
    np = None

try:
    from openwakeword import VAD
except ImportError:
    VAD = None

SR = 16000
FRAME = 1280                # 80 ms
FRAME_S = FRAME / SR
SPEECH_THRESHOLD = 0.5
SILENCE_END = 0.9           # this much silence ends the utterance
START_TIMEOUT = 5.0         # wait this long after wake before giving up
MAX_SECONDS = 15

_vad = None
_vad_lock = threading.Lock()


def _get_vad():
    global _vad
    with _vad_lock:
        if _vad is None:
            if VAD is None:
                raise RuntimeError("openwakeword is not installed")
            _vad = VAD()
        return _vad


def read_frame(stream):
    frame, _ = stream.read(FRAME)
    return frame[:, 0]


def record_sentence(stream, start_timeout: float | None = None):
    """
    Record one utterance after speech starts.
    start_timeout: seconds to wait for the user to start talking (None = START_TIMEOUT).
    Use a large value in conversation session so they need not re-wake.
    """
    wait = START_TIMEOUT if start_timeout is None else float(start_timeout)
    vad = _get_vad()
    vad.reset_states()
    preroll = deque(maxlen=4)       # keep a few frames so the first word is not cut
    frames = []
    started = False
    silence = 0.0
    t0 = time.monotonic()

    while True:
        frame = read_frame(stream)
        speech = vad.predict(frame, frame_size=640) > SPEECH_THRESHOLD

        if not started:
            preroll.append(frame)
            if speech:
                started = True
                frames.extend(preroll)
            elif time.monotonic() - t0 > wait:
                return None
        else:
            frames.append(frame)
            silence = 0.0 if speech else silence + FRAME_S
            if silence >= SILENCE_END or len(frames) * FRAME_S >= MAX_SECONDS:
                return np.concatenate(frames)
