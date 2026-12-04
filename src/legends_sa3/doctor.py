from __future__ import annotations

import importlib.util
import platform
import subprocess
from dataclasses import dataclass
from pathlib import Path

from ._runtime import require_executable, resolve_executable
from .hosted import _is_symlink_or_junction, reject_symlink_path


@dataclass(frozen=True)
class DoctorReport:
    platform: str
    architecture: str
    python: str
    ffmpeg: bool
    ffprobe: bool
    torch: bool
    cuda: bool
    mps: bool
    stable_audio_runtime: bool
    flash_attn: bool
    gpu_name: str | None
    vram_gb: float | None
    local_medium_backend: str


def detect_torch() -> tuple[bool, bool, bool, str | None, float | None]:
    try:
        import torch
    except Exception:
        return False, False, False, None, None

    mps_available = bool(
        hasattr(torch.backends, "mps") and torch.backends.mps.is_available()
    )
    if not torch.cuda.is_available():
        return True, False, mps_available, None, None

    device_index = torch.cuda.current_device()
    props = torch.cuda.get_device_properties(device_index)
    return True, True, mps_available, props.name, round(props.total_memory / (1024**3), 2)


def run_doctor() -> DoctorReport:
    torch_ok, cuda_ok, mps_ok, gpu_name, vram_gb = detect_torch()
    return DoctorReport(
        platform=platform.system().lower(),
        architecture=platform.machine().lower(),
        python=platform.python_version(),
        ffmpeg=resolve_executable("ffmpeg") is not None,
        ffprobe=resolve_executable("ffprobe") is not None,
        torch=torch_ok,
        cuda=cuda_ok,
        mps=mps_ok,
        stable_audio_runtime=importlib.util.find_spec("stable_audio_3") is not None,
        flash_attn=importlib.util.find_spec("flash_attn") is not None,
        gpu_name=gpu_name,
        vram_gb=vram_gb,
        local_medium_backend="cuda" if cuda_ok else "cpu",
    )


def assert_model_dir(model_dir: Path) -> None:
    reject_symlink_path(model_dir, "model directory")
    required = [
        model_dir / "model_config.json",
        model_dir / "model.safetensors",
        model_dir / "t5gemma-b-b-ul2" / "config.json",
        model_dir / "t5gemma-b-b-ul2" / "model.safetensors",
        model_dir / "t5gemma-b-b-ul2" / "tokenizer.json",
    ]
    if _is_symlink_or_junction(model_dir / "t5gemma-b-b-ul2"):
        raise ValueError(f"Refusing symlinked or junctioned conditioner directory in {model_dir}")
    for req in required:
        if _is_symlink_or_junction(req):
            raise ValueError(f"Refusing symlinked or junctioned model file: {req}")
    missing = [str(path.relative_to(model_dir)) for path in required if not path.exists()]
    if missing:
        raise FileNotFoundError(
            f"Incomplete Stable Audio 3 Medium bundle in {model_dir}; missing: {', '.join(missing)}. "
            "Run `legends-sa3 download-model --model medium --output <that-directory>` "
            "after accepting the gated Stability and Gemma terms."
        )


def ffprobe_duration(path: Path, *, timeout: float = 60.0) -> float:
    reject_symlink_path(path, "audio path")
    resolved = path.expanduser().resolve()
    ffprobe = require_executable("ffprobe")
    proc = subprocess.run(
        [
            ffprobe,
            "-hide_banner",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            "-i",
            str(resolved),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr)
    return float(proc.stdout.strip())
