"""Default offline commercially-safe Piper TTS provider."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

from .base import SynthResult, TtsProvider, cleanup_temp_file, normalize_for_speech

logger = logging.getLogger(__name__)


class PiperTtsProvider(TtsProvider):
    """Offline Piper neural TTS using a local .onnx voice model."""

    def __init__(
        self,
        model_path: str = "",
        piper_bin: str = "piper",
        config_path: str = "",
        length_scale: float | None = None,
        timeout_s: float = 60.0,
    ) -> None:
        self.model_path = (model_path or "").strip()
        self.piper_bin = (piper_bin or "piper").strip()
        self.config_path = (config_path or "").strip()
        self.length_scale = length_scale
        self.timeout_s = timeout_s
        self._python_voice: object | None = None

    @property
    def name(self) -> str:
        return "piper"

    def resolve_binary(self) -> str | None:
        if not self.piper_bin:
            return None
        if os.path.isfile(self.piper_bin):
            return self.piper_bin
        return shutil.which(self.piper_bin)

    def _python_api_available(self) -> bool:
        try:
            import piper  # type: ignore[import-not-found]  # noqa: F401

            return True
        except ImportError:
            return False

    def is_available(self) -> bool:
        if not self.model_path or not os.path.isfile(self.model_path):
            return False
        return bool(self.resolve_binary()) or self._python_api_available()

    def build_command(self, output_wav: str) -> list[str]:
        """Construct the Piper CLI invocation command."""
        binary = self.resolve_binary() or self.piper_bin
        cmd = [binary, "--model", self.model_path, "--output_file", output_wav]
        cfg = self.config_path
        if not cfg and self.model_path:
            candidate = f"{self.model_path}.json"
            if os.path.isfile(candidate):
                cfg = candidate
        if cfg:
            cmd.extend(["--config", cfg])
        if self.length_scale is not None:
            cmd.extend(["--length_scale", str(self.length_scale)])
        return cmd

    def _synth_via_cli(self, text: str, output_wav: str) -> None:
        cmd = self.build_command(output_wav)
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            cmd,
            input=text.encode("utf-8"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=self.timeout_s,
            check=False,
            creationflags=creationflags,
        )
        if proc.returncode != 0:
            detail = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"Piper CLI failed ({proc.returncode}): {detail}")
        if not os.path.isfile(output_wav) or os.path.getsize(output_wav) == 0:
            raise RuntimeError("Piper CLI produced an empty WAV file")

    def _synth_via_python(self, text: str, output_wav: str) -> None:
        from piper.voice import PiperVoice  # type: ignore[import-not-found]

        if self._python_voice is None:
            cfg = self.config_path or None
            if not cfg:
                candidate = f"{self.model_path}.json"
                if os.path.isfile(candidate):
                    cfg = candidate
            self._python_voice = PiperVoice.load(self.model_path, config_path=cfg)
        voice = self._python_voice
        with wave.open(output_wav, "wb") as wav_file:
            voice.synthesize(text, wav_file)  # type: ignore[attr-defined]

    def synthesize(self, text: str) -> SynthResult:
        spoken = normalize_for_speech(text)
        if not spoken:
            return SynthResult(provider=self.name, text="")
        if not self.model_path or not os.path.isfile(self.model_path):
            raise RuntimeError(f"Piper voice model not found: {self.model_path!r}")

        fd, wav_path = tempfile.mkstemp(prefix="mana_piper_", suffix=".wav")
        os.close(fd)
        try:
            if self.resolve_binary():
                self._synth_via_cli(spoken, wav_path)
            elif self._python_api_available():
                self._synth_via_python(spoken, wav_path)
            else:
                raise RuntimeError("Neither piper CLI binary nor piper-tts package is available")
            return SynthResult(
                provider=self.name,
                text=spoken,
                audio_path=str(Path(wav_path)),
                mime_type="audio/wav",
                cleanup_required=True,
            )
        except Exception:
            cleanup_temp_file(wav_path)
            raise
