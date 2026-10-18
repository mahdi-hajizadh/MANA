import time
from collections import deque

import numpy as np
from openwakeword import VAD

SR = 16000
FRAME = 1280                # ۸۰ میلی‌ثانیه
FRAME_S = FRAME / SR
SPEECH_THRESHOLD = 0.5
SILENCE_END = 0.9           # این‌قدر سکوت = جمله تمام شد
START_TIMEOUT = 5.0         # بعد از بیدارباش، این‌قدر صبر کن تا شروع کنی
MAX_SECONDS = 15

_vad = VAD()


def read_frame(stream):
    frame, _ = stream.read(FRAME)
    return frame[:, 0]


def record_sentence(stream):
    _vad.reset_states()
    preroll = deque(maxlen=4)       # ۴ فریم قبل از شروع حرف، تا اول کلمه بریده نشود
    frames = []
    started = False
    silence = 0.0
    t0 = time.monotonic()

    while True:
        frame = read_frame(stream)
        speech = _vad.predict(frame, frame_size=640) > SPEECH_THRESHOLD

        if not started:
            preroll.append(frame)
            if speech:
                started = True
                frames.extend(preroll)
            elif time.monotonic() - t0 > START_TIMEOUT:
                return None         # چیزی نگفت
        else:
            frames.append(frame)
            silence = 0.0 if speech else silence + FRAME_S
            if silence >= SILENCE_END or len(frames) * FRAME_S >= MAX_SECONDS:
                return np.concatenate(frames)