from audio.stt import transcribe
import time
import wave
from collections import deque
from actions import handle
import numpy as np
import sounddevice as sd
import winsound
from openwakeword import VAD
from openwakeword.model import Model

SR = 16000
FRAME = 1280                # ۸۰ میلی‌ثانیه
FRAME_S = FRAME / SR
WAKE_THRESHOLD = 0.5
SPEECH_THRESHOLD = 0.5
SILENCE_END = 0.9           # این‌قدر سکوت = جمله تمام شد
START_TIMEOUT = 5.0         # بعد از بیدارباش، این‌قدر صبر کن تا شروع کنی
MAX_SECONDS = 15

wake = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
vad = VAD()



def read_frame(stream):
    frame, _ = stream.read(FRAME)
    return frame[:, 0]


def wait_for_wake(stream):
    while True:
        scores = wake.predict(read_frame(stream))
        if max(scores.values()) > WAKE_THRESHOLD:
            return


def record_sentence(stream):
    vad.reset_states()
    preroll = deque(maxlen=4)       # ۴ فریم قبل از شروع حرف، تا اول کلمه بریده نشود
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
            elif time.monotonic() - t0 > START_TIMEOUT:
                return None         # چیزی نگفت
        else:
            frames.append(frame)
            silence = 0.0 if speech else silence + FRAME_S
            if silence >= SILENCE_END or len(frames) * FRAME_S >= MAX_SECONDS:
                return np.concatenate(frames)


def save_wav(audio, path="last.wav"):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(audio.tobytes())


with sd.InputStream(samplerate=SR, channels=1, dtype="int16", blocksize=FRAME) as stream:
    print("بگو: Hey Jarvis  (Ctrl+C برای خروج)  — مدل بیدارباش openWakeWord")
    try:
        while True:
            wait_for_wake(stream)
            print("🎤 شنیدم، بگو...")
            winsound.Beep(880, 100)
            for _ in range(5):          # صدای بوق و ته کلمه بیدارباش را دور بریز
                read_frame(stream)
            wake.reset()

            audio = record_sentence(stream)
            if audio is None:
                print("چیزی نشنیدم")
            else:
                t = time.perf_counter()
                text = transcribe(audio)
                print(f"📝 {text}   ({time.perf_counter() - t:.2f} ثانیه)")
                result = handle(text)
                print("⚙️", result or "این دستور را هنوز بلد نیستم")
    except KeyboardInterrupt:
        print("تمام")