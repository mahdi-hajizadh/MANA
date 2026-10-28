import json
import os

_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")

with open(_PATH, encoding="utf-8") as _f:
    _CFG = json.load(_f)


def get(key, default=None):
    return _CFG.get(key, default)
