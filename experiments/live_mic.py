import sounddevice as sd
import numpy as np

SAMPLE_RATE = 16000
FRAME = 1280  # ۸۰ میلی‌ثانیه


def on_audio(indata, frames, time, status):
    level = int(np.abs(indata).max())
    bar = "#" * (level // 500)
    print(f"{level:6d} {bar}")


with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                    blocksize=FRAME, callback=on_audio):
    print("گوش می‌دهم... (Ctrl+C برای خروج)")
    try:
        while True:
            sd.sleep(1000)
    except KeyboardInterrupt:
        print("تمام")