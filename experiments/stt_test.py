import glob
import os
import site
import time
import wave

import numpy as np

# ویندوز باید بداند کتابخانه‌های CUDA که با pip نصب شدند کجا هستند
for root in site.getsitepackages():
    for d in glob.glob(os.path.join(root, "nvidia", "*", "bin")):
        os.add_dll_directory(d)
        os.environ["PATH"] = d + os.pathsep + os.environ["PATH"]

from faster_whisper import WhisperModel

print("بارگذاری مدل... (بار اول حدود ۳ گیگ دانلود می‌شود)")
model = WhisperModel(r"D:\python\models\large-v3", device="cuda", compute_type="float16")

with wave.open("last.wav", "rb") as w:
    audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
audio = audio.astype(np.float32) / 32768.0

for i in range(2):
    t = time.perf_counter()
    segments, info = model.transcribe(audio, language="fa", beam_size=5)
    text = " ".join(s.text.strip() for s in segments)
    print(f"تلاش {i + 1}: {time.perf_counter() - t:.2f} ثانیه ← {text}")