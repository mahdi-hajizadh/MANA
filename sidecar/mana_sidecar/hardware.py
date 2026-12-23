"""Lightweight hardware auto-detection with zero mandatory heavy dependencies."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class HardwareProfile:
    """Detected compute capabilities and recommended Whisper model."""

    device: str  # "cuda" | "cpu"
    gpu_name: str | None
    vram_mb: int
    cpu_cores: int
    ram_mb: int
    recommended_whisper_model: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "device": self.device,
            "gpu_name": self.gpu_name,
            "vram_mb": self.vram_mb,
            "cpu_cores": self.cpu_cores,
            "ram_mb": self.ram_mb,
            "recommended_whisper_model": self.recommended_whisper_model,
        }


def recommend_whisper_model(device: str, vram_mb: int, cpu_cores: int) -> str:
    """Select an appropriate faster-whisper model size for the hardware."""
    if device == "cuda":
        if vram_mb >= 6144:
            return "large-v3"
        if vram_mb >= 3072:
            return "medium"
        return "small"
    if cpu_cores >= 8:
        return "small"
    return "base"


def recommend_compute_type(device: str) -> str:
    """Select an optimal CTranslate2 compute type for the target device."""
    return "float16" if device == "cuda" else "int8"


def _probe_nvidia_smi() -> tuple[str | None, int]:
    """Query GPU name and total VRAM (MB) via nvidia-smi CLI if present."""
    smi = shutil.which("nvidia-smi")
    if not smi:
        return None, 0
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            [smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            creationflags=creationflags,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None, 0
        first_line = proc.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in first_line.split(",")]
        name = parts[0] if parts and parts[0] else None
        vram_mb = 0
        if len(parts) >= 2:
            try:
                vram_mb = int(float(parts[1]))
            except ValueError:
                vram_mb = 0
        return name, vram_mb
    except Exception:
        return None, 0


def _detect_gpu() -> tuple[bool, str | None, int]:
    """Detect NVIDIA CUDA availability via torch, ctranslate2, or nvidia-smi."""
    # 1. PyTorch CUDA probe
    try:
        import torch  # type: ignore[import-not-found]

        if torch.cuda.is_available():
            props = torch.cuda.get_device_properties(0)
            name = getattr(props, "name", None) or torch.cuda.get_device_name(0)
            vram_mb = int(getattr(props, "total_memory", 0) // (1024 * 1024))
            return True, name, vram_mb
    except Exception:
        pass

    # 2. CTranslate2 CUDA probe
    try:
        import ctranslate2  # type: ignore[import-not-found]

        if ctranslate2.get_cuda_device_count() > 0:
            name, vram_mb = _probe_nvidia_smi()
            return True, name or "CUDA GPU", vram_mb
    except Exception:
        pass

    # 3. nvidia-smi fallback
    name, vram_mb = _probe_nvidia_smi()
    if name or vram_mb > 0:
        return True, name, vram_mb

    return False, None, 0


def _detect_ram_mb() -> int:
    """Detect total physical RAM in MB without external dependencies."""
    # Linux /proc/meminfo
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    kb = int(line.split()[1])
                    return kb // 1024
    except OSError:
        pass

    # POSIX sysconf
    if hasattr(os, "sysconf"):
        try:
            page_size = os.sysconf("SC_PAGE_SIZE")
            phys_pages = os.sysconf("SC_PHYS_PAGES")
            if page_size > 0 and phys_pages > 0:
                return int((page_size * phys_pages) // (1024 * 1024))
        except (ValueError, OSError):
            pass

    # Optional psutil fallback
    try:
        import psutil  # type: ignore[import-not-found]

        return int(psutil.virtual_memory().total // (1024 * 1024))
    except Exception:
        return 0


def detect_hardware(*, force_cpu: bool = False) -> HardwareProfile:
    """Return the detected HardwareProfile for this machine."""
    cpu_cores = os.cpu_count() or 1
    ram_mb = _detect_ram_mb()

    if force_cpu:
        device, gpu_name, vram_mb = "cpu", None, 0
    else:
        has_cuda, gpu_name, vram_mb = _detect_gpu()
        device = "cuda" if has_cuda else "cpu"

    recommended = recommend_whisper_model(device, vram_mb, cpu_cores)
    return HardwareProfile(
        device=device,
        gpu_name=gpu_name,
        vram_mb=vram_mb,
        cpu_cores=cpu_cores,
        ram_mb=ram_mb,
        recommended_whisper_model=recommended,
    )
