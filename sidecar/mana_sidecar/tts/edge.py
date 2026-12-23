"""Optional non-default Edge TTS provider plugin."""

from __future__ import annotations

import asyncio
import os
import tempfile

from .base import SynthResult, TtsProvider, cleanup_temp_file, normalize_for_speech


class EdgeTtsProvider(TtsProvider):
    """Optional online TTS provider backed by edge-tts (not enabled by default)."""

    def __init__(
        self,
        voice: str = "fa-IR-DilaraNeural",
        rate: str = "-5%",
        pitch: str = "+0Hz",
    ) -> None:
        self.voice = voice
        self.rate = rate
        self.pitch = pitch

    @property
    def name(self) -> str:
        return "edge"

    def is_available(self) -> bool:
        try:
            import edge_tts  # type: ignore[import-not-found]  # noqa: F401

            return True
        except ImportError:
            return False

    async def _run_synth(self, text: str, output_mp3: str) -> None:
        import edge_tts  # type: ignore[import-not-found]

        communicator = edge_tts.Communicate(
            text,
            self.voice,
            rate=self.rate,
            pitch=self.pitch,
        )
        await communicator.save(output_mp3)

    def synthesize(self, text: str) -> SynthResult:
        spoken = normalize_for_speech(text)
        if not spoken:
            return SynthResult(provider=self.name, text="")
        if not self.is_available():
            raise RuntimeError("edge-tts package is not installed")

        fd, mp3_path = tempfile.mkstemp(prefix="mana_edge_", suffix=".mp3")
        os.close(fd)
        try:
            asyncio.run(self._run_synth(spoken, mp3_path))
            return SynthResult(
                provider=self.name,
                text=spoken,
                audio_path=mp3_path,
                mime_type="audio/mpeg",
                cleanup_required=True,
            )
        except Exception:
            cleanup_temp_file(mp3_path)
            raise
