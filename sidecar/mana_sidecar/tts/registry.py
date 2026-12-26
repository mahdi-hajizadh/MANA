"""TTS provider factory with safe offline fallback (defaults to Piper)."""

from __future__ import annotations

import logging
import threading

from .base import SynthResult, TtsCancelledError, TtsProvider, normalize_for_speech
from .edge import EdgeTtsProvider
from .piper import PiperTtsProvider

logger = logging.getLogger(__name__)


class NullTtsProvider(TtsProvider):
    """No-op TTS provider used in mock mode or when audio synthesis is unavailable."""

    @property
    def name(self) -> str:
        return "null"

    def is_available(self) -> bool:
        return True

    def synthesize(
        self,
        text: str,
        *,
        cancel_event: threading.Event | None = None,
    ) -> SynthResult:
        if cancel_event is not None and cancel_event.is_set():
            raise TtsCancelledError("TTS synthesis cancelled")
        return SynthResult(
            provider=self.name,
            text=normalize_for_speech(text),
            audio_path=None,
            mime_type=None,
            cleanup_required=False,
        )


def create_tts_provider(
    provider: str = "piper",
    *,
    piper_bin: str = "piper",
    piper_model_path: str = "",
    piper_config_path: str = "",
    edge_voice: str = "fa-IR-DilaraNeural",
    edge_rate: str = "-5%",
    edge_pitch: str = "+0Hz",
) -> TtsProvider:
    """Create the requested TTS provider; safely fall back to NullTtsProvider."""
    choice = (provider or "piper").strip().lower()

    if choice in ("null", "mock", "none"):
        return NullTtsProvider()

    if choice == "piper":
        piper = PiperTtsProvider(
            model_path=piper_model_path,
            piper_bin=piper_bin,
            config_path=piper_config_path,
        )
        if piper.is_available():
            return piper
        logger.warning(
            "Piper TTS unavailable (bin=%r, model=%r); falling back to null TTS provider",
            piper_bin,
            piper_model_path,
        )
        return NullTtsProvider()

    if choice == "edge":
        edge = EdgeTtsProvider(voice=edge_voice, rate=edge_rate, pitch=edge_pitch)
        if edge.is_available():
            return edge
        logger.warning("edge-tts requested but not installed; falling back to null TTS provider")
        return NullTtsProvider()

    logger.warning("Unknown TTS provider %r; falling back to null TTS provider", provider)
    return NullTtsProvider()
