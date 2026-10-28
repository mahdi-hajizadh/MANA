import time
import sounddevice as sd
from openwakeword.model import Model

model = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")

THRESHOLD = 0.5
COOLDOWN = 2.0
last_hit = 0.0


def on_audio(indata, frames, time_info, status):
    global last_hit
    scores = model.predict(indata[:, 0])
    score = max(scores.values())
    now = time.monotonic()
    if score > THRESHOLD and now - last_hit > COOLDOWN:
        last_hit = now
        print(f"شنیدم! امتیاز: {score:.2f}")


with sd.InputStream(samplerate=16000, channels=1, dtype="int16",
                    blocksize=1280, callback=on_audio):
    print("بگو: Hey Jarvis   (Ctrl+C برای خروج)  — مدل بیدارباش openWakeWord")
    try:
        while True:
            sd.sleep(1000)
    except KeyboardInterrupt:
        print("تمام")