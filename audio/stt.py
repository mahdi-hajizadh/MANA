import glob
import os
import site

for root in site.getsitepackages():
    for d in glob.glob(os.path.join(root, "nvidia", "*", "bin")):
        os.add_dll_directory(d)
        os.environ["PATH"] = d + os.pathsep + os.environ["PATH"]

import numpy as np
from faster_whisper import WhisperModel

from config import get

MODEL_PATH = get("whisper_model_path", r"D:\python\models\large-v3")
DEVICE = get("whisper_device", "cuda")
COMPUTE_TYPE = get("whisper_compute_type", "float16")
# Persian prompt biases Whisper toward common commands
PROMPT = get(
    "whisper_prompt",
    " کروم رو باز کن. گوگل کروم رو باز کن. یوتیوب رو باز کن. صدا رو زیاد کن. صدا رو کم کن.",
)

_model = None


def _get_model():
    global _model
    if _model is None:
        print("Loading Whisper...")
        _model = WhisperModel(MODEL_PATH, device=DEVICE, compute_type=COMPUTE_TYPE)
    return _model


def warm_up():
    """Load the model at startup so the first command is fast."""
    _get_model()


def transcribe(audio):
    from asr_fix import fix_asr

    audio = audio.astype(np.float32) / 32768.0
    # beam_size=1 is much faster; still accurate enough for short voice commands
    segments, _ = _get_model().transcribe(
        audio,
        language="fa",
        beam_size=1,
        best_of=1,
        vad_filter=True,
        condition_on_previous_text=False,
        without_timestamps=True,
        initial_prompt=PROMPT + " صفحه رو قفل کن. خاموش شو. بسته شو. Hey Mana.",
    )
    text = " ".join(s.text.strip() for s in segments).strip()
    return fix_asr(text)


def transcribe_wake_english(audio) -> str:
    """English-biased STT for spotting «Hey Mana» (Persian prompt would garble it)."""
    audio = audio.astype(np.float32) / 32768.0
    segments, _ = _get_model().transcribe(
        audio,
        language="en",
        beam_size=1,
        best_of=1,
        vad_filter=False,
        condition_on_previous_text=False,
        without_timestamps=True,
        initial_prompt="Hey Mana. Hey Mana. Hey Jarvis.",
    )
    return " ".join(s.text.strip() for s in segments).strip()
