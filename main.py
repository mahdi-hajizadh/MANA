import time

import sounddevice as sd
import winsound
from audio.tts import speak
from actions import handle
from audio import wakeword
from audio.recorder import FRAME, SR, read_frame, record_sentence
from audio.stt import transcribe


def wait_for_wake(stream):
    while True:
        if wakeword.detect(read_frame(stream)):
            return


with sd.InputStream(samplerate=SR, channels=1, dtype="int16", blocksize=FRAME) as stream:
    print("بگو: Hey Jarvis  (Ctrl+C برای خروج)")
    try:
        while True:
            wait_for_wake(stream)
            print("🎤 شنیدم، بگو...")
            winsound.Beep(880, 100)
            for _ in range(5):          # صدای بوق و ته کلمه «Jarvis» را دور بریز
                read_frame(stream)
            wakeword.reset()

            audio = record_sentence(stream)
            if audio is None:
                print("چیزی نشنیدم")
            else:
                t = time.perf_counter()
                text = transcribe(audio)
                print(f"📝 {text}   ({time.perf_counter() - t:.2f} ثانیه)")
                reply = handle(text) or "این دستور را هنوز بلد نیستم"
                print("⚙️", reply)
                speak(reply)
                n = stream.read_available       # صدایی که میکروفون وقت حرف زدن جارویس شنیده را دور بریز
                if n:
                    stream.read(n)
                wakeword.reset()
    except KeyboardInterrupt:
        print("تمام")