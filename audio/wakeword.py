from openwakeword.model import Model

THRESHOLD = 0.5

_model = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")


def detect(frame):
    scores = _model.predict(frame)
    return max(scores.values()) > THRESHOLD


def reset():
    _model.reset()