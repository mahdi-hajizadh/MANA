from openwakeword.model import Model

from config import get

THRESHOLD = float(get("wake_threshold", 0.5))

# شناسه مدل ازپیش‌آموزش‌دیدهٔ openWakeWord (هنوز مدل سفارشی «Hey Mana» نداریم)
_WAKE_NAME = get("wake_model", "hey_jarvis")
_model = None


def _get_model():
    global _model
    if _model is None:
        _model = Model(wakeword_models=[_WAKE_NAME], inference_framework="onnx")
    return _model


def detect(frame):
    scores = _get_model().predict(frame)
    return max(scores.values()) > THRESHOLD


def reset():
    if _model is not None:
        _model.reset()
