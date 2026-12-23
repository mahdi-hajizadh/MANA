"""Shared pytest fixtures and Linux-safe stubs for optional/Windows dependencies."""

from __future__ import annotations

import os
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ensure_stub_module(name: str, attrs: dict | None = None) -> types.ModuleType:
    """Install a lightweight stub into sys.modules only if missing."""
    if name in sys.modules:
        return sys.modules[name]
    try:
        __import__(name)
        return sys.modules[name]
    except ImportError:
        mod = types.ModuleType(name)
        if attrs:
            for k, v in attrs.items():
                setattr(mod, k, v)
        sys.modules[name] = mod
        return mod


def _install_optional_stubs() -> None:
    """Stub Windows-only or heavy optional deps missing on the Linux test host."""
    # pygame
    if "pygame" not in sys.modules:
        mixer_music = MagicMock(name="pygame.mixer.music")
        mixer_music.get_busy.return_value = False
        mixer = MagicMock(name="pygame.mixer")
        mixer.music = mixer_music
        mixer.get_init.return_value = None
        time_mod = MagicMock(name="pygame.time")
        time_mod.wait = MagicMock(return_value=None)
        _ensure_stub_module("pygame", {"mixer": mixer, "time": time_mod})

    # sounddevice
    _ensure_stub_module("sounddevice", {"InputStream": MagicMock(name="InputStream")})

    # edge_tts
    _ensure_stub_module("edge_tts", {"Communicate": MagicMock(name="Communicate")})

    # faster_whisper
    _ensure_stub_module("faster_whisper", {"WhisperModel": MagicMock(name="WhisperModel")})

    # openwakeword + openwakeword.model
    oww_mod = _ensure_stub_module("openwakeword", {"VAD": MagicMock(name="VAD")})
    oww_model_mod = _ensure_stub_module("openwakeword.model", {"Model": MagicMock(name="Model")})
    if not hasattr(oww_mod, "model"):
        setattr(oww_mod, "model", oww_model_mod)

    # ollama
    _ensure_stub_module("ollama", {"chat": MagicMock(name="ollama.chat")})

    # pycaw + pycaw.utils
    pycaw_mod = _ensure_stub_module("pycaw")
    audio_utils = MagicMock(name="AudioUtilities")
    audio_utils.GetSpeakers.return_value.volume_percent = 50.0
    pycaw_utils = _ensure_stub_module("pycaw.utils", {"AudioUtilities": audio_utils})
    if not hasattr(pycaw_mod, "utils"):
        setattr(pycaw_mod, "utils", pycaw_utils)

    # screen_brightness_control
    _ensure_stub_module(
        "screen_brightness_control",
        {
            "get_brightness": MagicMock(return_value=[50]),
            "set_brightness": MagicMock(return_value=None),
        },
    )


_install_optional_stubs()


class FakeWinFunc:
    """Records argtypes/restype and delegates calls to a configurable side_effect."""

    def __init__(self, name: str, return_value=0):
        self.name = name
        self.argtypes = None
        self.restype = None
        self.return_value = return_value
        self.side_effect = None
        self.calls: list[tuple] = []

    def __call__(self, *args):
        self.calls.append(args)
        if self.side_effect is not None:
            return self.side_effect(*args)
        return self.return_value


class FakeWinDLLLib:
    """Attribute-accessible fake Win32 DLL returning FakeWinFunc instances."""

    def __init__(self, name: str):
        self.name = name
        self._funcs: dict[str, FakeWinFunc] = {}

    def __getattr__(self, item: str) -> FakeWinFunc:
        if item.startswith("_"):
            raise AttributeError(item)
        if item not in self._funcs:
            self._funcs[item] = FakeWinFunc(f"{self.name}.{item}")
        return self._funcs[item]


class FakeWinDLLNamespace:
    def __init__(self):
        self.user32 = FakeWinDLLLib("user32")
        self.kernel32 = FakeWinDLLLib("kernel32")
        self.shell32 = FakeWinDLLLib("shell32")
        self.powrprof = FakeWinDLLLib("powrprof")
        self.shcore = FakeWinDLLLib("shcore")


@pytest.fixture
def fake_windll(monkeypatch):
    """Provide a fresh fake ctypes.windll namespace for Win32 tests."""
    import ctypes

    ns = FakeWinDLLNamespace()
    monkeypatch.setattr(ctypes, "windll", ns, raising=False)
    return ns


@pytest.fixture(autouse=True)
def reset_memory():
    """Keep shared memory.MEM clean across every test."""
    import memory

    memory.MEM.messages.clear()
    memory.MEM.focus = memory.Focus()
    memory.MEM.pending = None
    memory.MEM.last_intent = ""
    memory.MEM.last_via = ""
    memory.MEM.last_user = ""
    memory.MEM.tool_failures = 0
    yield
    memory.MEM.messages.clear()
    memory.MEM.focus = memory.Focus()
    memory.MEM.pending = None
    memory.MEM.last_intent = ""
    memory.MEM.last_via = ""
    memory.MEM.last_user = ""
    memory.MEM.tool_failures = 0


@pytest.fixture
def ensure_startfile(monkeypatch):
    """Provide a mocked os.startfile even on Linux and return the mock."""
    mock = MagicMock(name="os.startfile")
    monkeypatch.setattr(os, "startfile", mock, raising=False)
    return mock
