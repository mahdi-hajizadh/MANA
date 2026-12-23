"""Pluggable speech-to-text providers for Mana v1.0."""

from __future__ import annotations

import logging
import struct
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from .asr_fix import fix_asr
from .hardware import detect_hardware, recommend_compute_type

logger = logging.getLogger(__name__)

DEFAULT_PERSIAN_PROMPT = (
    "کروم رو باز کن. گوگل کروم رو باز کن. یوتیوب رو باز کن. "
    "صدا رو زیاد کن. صدا رو کم کن. صفحه رو قفل کن. خاموش شو. بسته شو. Hey Mana."
)


@dataclass(frozen=True)
class SttResult:
    """Output of transcribing a single audio utterance."""

    text: str
    language: str
    duration_ms: int


def decode_pcm_s16le(pcm_bytes: bytes) -> Any:
    """Convert raw signed 16-bit little-endian mono PCM bytes to normalized floats."""
    if not pcm_bytes:
        return []
    sample_count = len(pcm_bytes) // 2
    trimmed = pcm_bytes[: sample_count * 2]
    try:
        import numpy as np  # type: ignore[import-not-found]

        return np.frombuffer(trimmed, dtype="<i2").astype(np.float32) / 32768.0
    except ImportError:
        samples = struct.unpack(f"<{sample_count}h", trimmed)
        return [s / 32768.0 for s in samples]


class SttProvider(ABC):
    """Abstract speech-to-text engine."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Short identifier reported in health responses."""

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if dependencies and model config are usable."""

    @abstractmethod
    def transcribe(
        self,
        pcm_s16le: bytes,
        sample_rate: int = 16000,
        language: str = "fa",
    ) -> SttResult:
        """Transcribe raw PCM16 mono audio bytes into Persian text."""

    def warm_up(self) -> None:
        """Optional model pre-loading hook."""


class FasterWhisperProvider(SttProvider):
    """faster-whisper STT engine with automatic hardware detection."""

    def __init__(
        self,
        model_name: str = "auto",
        device: str = "auto",
        compute_type: str = "auto",
        prompt: str = DEFAULT_PERSIAN_PROMPT,
    ) -> None:
        hw = detect_hardware(force_cpu=(device == "cpu"))
        resolved_device = hw.device if device == "auto" else device
        resolved_model = (
            hw.recommended_whisper_model
            if not model_name or model_name == "auto"
            else model_name
        )
        resolved_compute = (
            recommend_compute_type(resolved_device)
            if not compute_type or compute_type == "auto"
            else compute_type
        )
        self.model_name = resolved_model
        self.device = resolved_device
        self.compute_type = resolved_compute
        self.prompt = prompt
        self._lock = threading.Lock()
        self._model: Any = None

    @property
    def name(self) -> str:
        return "faster-whisper"

    def is_available(self) -> bool:
        try:
            import faster_whisper  # type: ignore[import-not-found]  # noqa: F401

            return True
        except ImportError:
            return False

    def _load_model_locked(self) -> Any:
        if self._model is None:
            try:
                from faster_whisper import WhisperModel  # type: ignore[import-not-found]
            except ImportError as exc:
                raise RuntimeError("faster-whisper is not installed") from exc
            logger.info(
                "Loading faster-whisper model=%s device=%s compute_type=%s",
                self.model_name,
                self.device,
                self.compute_type,
            )
            self._model = WhisperModel(
                self.model_name,
                device=self.device,
                compute_type=self.compute_type,
            )
        return self._model

    def warm_up(self) -> None:
        with self._lock:
            self._load_model_locked()

    def transcribe(
        self,
        pcm_s16le: bytes,
        sample_rate: int = 16000,
        language: str = "fa",
    ) -> SttResult:
        del sample_rate  # faster-whisper expects 16kHz PCM array
        started = time.monotonic()
        audio = decode_pcm_s16le(pcm_s16le)
        if len(audio) == 0:
            return SttResult(text="", language=language, duration_ms=0)

        with self._lock:
            model = self._load_model_locked()
            segments, _ = model.transcribe(
                audio,
                language=language,
                beam_size=1,
                best_of=1,
                vad_filter=True,
                condition_on_previous_text=False,
                without_timestamps=True,
                initial_prompt=self.prompt,
            )
            raw_text = " ".join(s.text.strip() for s in segments).strip()

        fixed = fix_asr(raw_text)
        elapsed_ms = int((time.monotonic() - started) * 1000)
        return SttResult(text=fixed, language=language, duration_ms=elapsed_ms)


class MockSttProvider(SttProvider):
    """Deterministic STT provider for tests and --mock mode."""

    def __init__(self, default_text: str = "") -> None:
        self.default_text = default_text
        self.calls: list[dict[str, Any]] = []

    @property
    def name(self) -> str:
        return "mock"

    def is_available(self) -> bool:
        return True

    def transcribe(
        self,
        pcm_s16le: bytes,
        sample_rate: int = 16000,
        language: str = "fa",
    ) -> SttResult:
        self.calls.append(
            {
                "num_bytes": len(pcm_s16le),
                "sample_rate": sample_rate,
                "language": language,
            }
        )
        return SttResult(
            text=fix_asr(self.default_text),
            language=language,
            duration_ms=1,
        )


def create_stt_provider(
    *,
    provider: str = "faster-whisper",
    model: str = "auto",
    device: str = "auto",
    compute_type: str = "auto",
    mock: bool = False,
) -> SttProvider:
    """Instantiate the configured STT provider with safe fallback in mock mode."""
    if mock or provider in ("mock", "null"):
        return MockSttProvider()
    return FasterWhisperProvider(
        model_name=model,
        device=device,
        compute_type=compute_type,
    )
