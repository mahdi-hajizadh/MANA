import sounddevice as sd
import numpy as np

SAMPLE_RATE = 16000
FRAME = 1280  # 80 ms


def on_audio(indata, frames, time, status):
    level = int(np.abs(indata).max())
    bar = "#" * (level // 500)
    print(f"{level:6d} {bar}")


with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                    blocksize=FRAME, callback=on_audio):
    print("Listening... (Ctrl+C to quit)")
    try:
        while True:
            sd.sleep(1000)
    except KeyboardInterrupt:
        print("Done")
