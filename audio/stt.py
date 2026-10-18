import glob
import os
import site

for root in site.getsitepackages():
    for d in glob.glob(os.path.join(root, "nvidia", "*", "bin")):
        os.add_dll_directory(d)
        os.environ["PATH"] = d + os.pathsep + os.environ["PATH"]

import numpy as np
from faster_whisper import WhisperModel

MODEL_PATH = r"D:\python\models\large-v3"
PROMPT = " کروم رو باز کن. گوگل کروم رو باز کن. یوتیوب رو باز کن. صدا رو زیاد کن. صدا رو کم کن. اسکرین‌شات بگیر. برنامه رو ببند. صدا رو روی ۵۰ بذار. صدا رو ۱۰ تا زیاد کن. روشنایی رو روی ۷۰ بذار. روشنایی رو کم کن. سایت دیجی کالا رو باز کن. تو گوگل آب و هوا رو جستجو کن."

print("بارگذاری Whisper...")
_model = WhisperModel(MODEL_PATH, device="cuda", compute_type="float16")


def transcribe(audio):
    audio = audio.astype(np.float32) / 32768.0
    segments, _ = _model.transcribe(audio, language="fa", beam_size=5,
                                    condition_on_previous_text=False,
                                    initial_prompt=PROMPT)
    return " ".join(s.text.strip() for s in segments).strip()