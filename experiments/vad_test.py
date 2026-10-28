import sounddevice as sd
from openwakeword import VAD

vad = VAD()


def on_audio(indata, frames, time_info, status):
    p = vad.predict(indata[:, 0], frame_size=640)
    print(f"{p:.2f} {'#' * int(p * 30)}")


with sd.InputStream(samplerate=16000, channels=1, dtype="int16",
                    blocksize=1280, callback=on_audio):
    print("Speak, stay quiet, watch the meter... (Ctrl+C to quit)")
    try:
        while True:
            sd.sleep(1000)
    except KeyboardInterrupt:
        print("Done")
