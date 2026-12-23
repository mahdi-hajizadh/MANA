import glob
import logging
import os
import site
import threading

if hasattr(os, "add_dll_directory"):
    _dll_roots: list[str] = []
    try:
        _dll_roots.extend(site.getsitepackages())
    except AttributeError:
        pass
    try:
        import paths

        _dll_roots.append(str(paths.bundle_dir()))
    except Exception:
        pass
    for root in _dll_roots:
        for d in glob.glob(os.path.join(root, "nvidia", "*", "bin")):
            if os.path.isdir(d):
                try:
                    os.add_dll_directory(d)
                except OSError:
                    pass
                os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")

try:
    import numpy as np
except ImportError:
    np = None

try:
    from faster_whisper import WhisperModel
except ImportError:
    WhisperModel = None

from config import get

MODEL_PATH = os.environ.get("MANA_WHISPER_MODEL") or get(
    "whisper_model_path", "large-v3"
)
DEVICE = get("whisper_device", "cuda")
COMPUTE_TYPE = get("whisper_compute_type", "float16")

WAKE_MODEL_PATH = get("wake_whisper_model", "tiny.en")
WAKE_DEVICE = get("wake_whisper_device", "cpu")
WAKE_COMPUTE_TYPE = get("wake_whisper_compute_type", "int8")

# Persian prompt biases Whisper toward common commands
PROMPT = get(
    "whisper_prompt",
    " کروم رو باز کن. گوگل کروم رو باز کن. یوتیوب رو باز کن. صدا رو زیاد کن. صدا رو کم کن.",
)

_stt_lock = threading.Lock()
_wake_lock = threading.Lock()
_model = None
_wake_model = None
_wake_model_failed = False


def _load_model_locked():
    global _model
    if _model is None:
        if WhisperModel is None:
            raise RuntimeError("faster-whisper is not installed")
        print("Loading Whisper...")
        _model = WhisperModel(MODEL_PATH, device=DEVICE, compute_type=COMPUTE_TYPE)
    return _model


def _get_model():
    with _stt_lock:
        return _load_model_locked()


def _load_wake_model_locked():
    global _wake_model, _wake_model_failed
    if _wake_model is not None:
        return _wake_model
    if _wake_model_failed:
        return None
    if WhisperModel is None:
        _wake_model_failed = True
        return None
    try:
        logging.info(
            "Loading wake Whisper model: %s (%s/%s)",
            WAKE_MODEL_PATH,
            WAKE_DEVICE,
            WAKE_COMPUTE_TYPE,
        )
        _wake_model = WhisperModel(
            WAKE_MODEL_PATH,
            device=WAKE_DEVICE,
            compute_type=WAKE_COMPUTE_TYPE,
        )
        return _wake_model
    except Exception:
        _wake_model_failed = True
        logging.exception(
            "Failed to load lightweight wake model '%s'; falling back to main STT model",
            WAKE_MODEL_PATH,
        )
        return None


def _get_wake_model():
    with _wake_lock:
        return _load_wake_model_locked()


def warm_up():
    """Load the model at startup so the first command is fast."""
    _get_model()


def _prepare_audio(audio):
    if np is not None:
        return np.asarray(audio, dtype=np.float32) / 32768.0
    return audio


def transcribe(audio):
    from asr_fix import fix_asr

    audio = _prepare_audio(audio)
    # beam_size=1 is much faster; still accurate enough for short voice commands
    with _stt_lock:
        model = _load_model_locked()
        segments, _ = model.transcribe(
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
    audio = _prepare_audio(audio)
    # Prefer the dedicated lightweight wake model so idle wake checks never block or burn GPU.
    # Locks are never nested: release _wake_lock before ever touching _stt_lock.
    with _wake_lock:
        wake_model = _load_wake_model_locked()
        if wake_model is not None:
            segments, _ = wake_model.transcribe(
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

    with _stt_lock:
        model = _load_model_locked()
        segments, _ = model.transcribe(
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
