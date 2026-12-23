"""Tests for hardware auto-detection and Whisper model recommendations."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from mana_sidecar.hardware import (  # noqa: E402
    HardwareProfile,
    _probe_nvidia_smi,
    detect_hardware,
    recommend_compute_type,
    recommend_whisper_model,
)


def test_recommend_whisper_model_tiers() -> None:
    assert recommend_whisper_model("cuda", 8192, 4) == "large-v3"
    assert recommend_whisper_model("cuda", 6144, 4) == "large-v3"
    assert recommend_whisper_model("cuda", 4096, 4) == "medium"
    assert recommend_whisper_model("cuda", 2048, 4) == "small"
    assert recommend_whisper_model("cpu", 0, 8) == "small"
    assert recommend_whisper_model("cpu", 0, 16) == "small"
    assert recommend_whisper_model("cpu", 0, 4) == "base"


def test_recommend_compute_type() -> None:
    assert recommend_compute_type("cuda") == "float16"
    assert recommend_compute_type("cpu") == "int8"


def test_detect_hardware_force_cpu() -> None:
    hw = detect_hardware(force_cpu=True)
    assert isinstance(hw, HardwareProfile)
    assert hw.device == "cpu"
    assert hw.gpu_name is None
    assert hw.vram_mb == 0
    assert hw.cpu_cores >= 1
    d = hw.to_dict()
    for key in ("device", "gpu_name", "vram_mb", "cpu_cores", "ram_mb", "recommended_whisper_model"):
        assert key in d


def test_probe_nvidia_smi_parses_output() -> None:
    fake_proc = MagicMock(returncode=0, stdout="NVIDIA GeForce RTX 4060, 8188\n")
    with patch("mana_sidecar.hardware.shutil.which", return_value="/usr/bin/nvidia-smi"):
        with patch("mana_sidecar.hardware.subprocess.run", return_value=fake_proc):
            name, vram = _probe_nvidia_smi()
    assert name == "NVIDIA GeForce RTX 4060"
    assert vram == 8188


def test_detect_hardware_uses_detected_gpu() -> None:
    with patch("mana_sidecar.hardware._detect_gpu", return_value=(True, "RTX 4070", 12288)):
        hw = detect_hardware()
    assert hw.device == "cuda"
    assert hw.gpu_name == "RTX 4070"
    assert hw.vram_mb == 12288
    assert hw.recommended_whisper_model == "large-v3"
