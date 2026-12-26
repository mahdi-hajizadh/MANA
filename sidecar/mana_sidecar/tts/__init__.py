"""Pluggable TTS providers for Mana v1.0 (Piper offline default)."""

from .base import (
    SynthResult,
    TtsCancelledError,
    TtsProvider,
    cleanup_temp_file,
    normalize_for_speech,
    normalize_persian,
    numbers_to_persian_words,
    split_sentences,
)
from .edge import EdgeTtsProvider
from .piper import PiperTtsProvider
from .registry import NullTtsProvider, create_tts_provider

__all__ = [
    "EdgeTtsProvider",
    "NullTtsProvider",
    "PiperTtsProvider",
    "SynthResult",
    "TtsCancelledError",
    "TtsProvider",
    "cleanup_temp_file",
    "create_tts_provider",
    "normalize_for_speech",
    "normalize_persian",
    "numbers_to_persian_words",
    "split_sentences",
]
