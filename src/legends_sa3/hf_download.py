from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from .hosted import _is_symlink_or_junction, reject_symlink_path

SA3_STANDARD_ALLOW_PATTERNS: tuple[str, ...] = (
    "model_config.json",
    "model.safetensors",
    "t5gemma-b-b-ul2/*",
    "LICENSE.md",
    "LICENSE_GEMMA.md",
    "NOTICE",
    "README.md",
)

SA3_OPTIMIZED_ALLOW_PATTERNS: tuple[str, ...] = (
    "MLX/*.npz",
    "MLX/README.md",
    "onnx/*.onnx",
    "onnx/*.data",
    "onnx/**/*.onnx",
    "onnx/**/*.data",
    "tensorRT/**/*.trt",
    "tensorRT/**/*.json",
    "tensorRT/**/README.md",
    "tflite/**/*.tflite",
    "tflite/**/README.md",
    "tokenizer.model",
    "LICENSE.md",
    "LICENSE_GEMMA.md",
    "NOTICE",
    "README.md",
)

OPEN_SMALL_ALLOW_PATTERNS: tuple[str, ...] = (
    "model_config.json",
    "base_model_config.json",
    "model.safetensors",
    "LICENSE",
    "README.md",
)


@dataclass(frozen=True)
class ModelSpec:
    key: str
    aliases: tuple[str, ...]
    repo_id: str
    revision: str
    gated: bool
    license_summary: str
    approx_size_gb: float
    size_guidance: str
    allow_patterns: tuple[str, ...]
    has_model_config: bool
    has_t5gemma: bool
    notes: str

    def to_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "aliases": list(self.aliases),
            "repo_id": self.repo_id,
            "revision": self.revision,
            "gated": self.gated,
            "license": self.license_summary,
            "approx_size_gb": self.approx_size_gb,
            "size_guidance": self.size_guidance,
            "has_model_config": self.has_model_config,
            "has_t5gemma": self.has_t5gemma,
            "notes": self.notes,
        }


MODEL_SPECS: dict[str, ModelSpec] = {
    "stable-audio-3-medium": ModelSpec(
        key="stable-audio-3-medium",
        aliases=("medium",),
        repo_id="stabilityai/stable-audio-3-medium",
        revision="d4d3579395a8ac0df4ab13b5b1d7138ce7290f81",
        gated=True,
        license_summary=(
            "Stability AI Community License (stable-audio-community) + "
            "Gemma Terms (LICENSE_GEMMA.md); gated on Hugging Face"
        ),
        approx_size_gb=9.7,
        size_guidance="~9.7 GiB total (8.59 GiB model.safetensors + 1.14 GiB t5gemma-b-b-ul2)",
        allow_patterns=SA3_STANDARD_ALLOW_PATTERNS,
        has_model_config=True,
        has_t5gemma=True,
        notes=(
            "Post-trained Stable Audio 3 Medium default checkpoint (8 steps; CLI defaults to "
            "CFG 2.0 on instrumental runs to enforce vocal-blocking negative prompts, or 1.0 with --allow-vocals)."
        ),
    ),
    "stable-audio-3-medium-base": ModelSpec(
        key="stable-audio-3-medium-base",
        aliases=("medium-base",),
        repo_id="stabilityai/stable-audio-3-medium-base",
        revision="c397d9a6912dc8b1f71a80e7b9673f4d307e7f8c",
        gated=False,
        license_summary=(
            "Stability AI Community License (stable-audio-community) + "
            "Gemma Terms (LICENSE_GEMMA.md); public download"
        ),
        approx_size_gb=9.7,
        size_guidance=(
            "~9.7 GiB downloaded (8.59 GiB model.safetensors + 1.14 GiB t5gemma-b-b-ul2; "
            "excludes 3.6 GiB pickle svd_bases.pt)"
        ),
        allow_patterns=SA3_STANDARD_ALLOW_PATTERNS,
        has_model_config=True,
        has_t5gemma=True,
        notes="Pre-trained base Medium checkpoint intended for fine-tuning and LoRA/DoRA training.",
    ),
    "stable-audio-3-small-music": ModelSpec(
        key="stable-audio-3-small-music",
        aliases=("small-music",),
        repo_id="stabilityai/stable-audio-3-small-music",
        revision="8bdfb53c6b0fbc62113cd571fd37373efe15fa14",
        gated=True,
        license_summary=(
            "Stability AI Community License (stable-audio-community) + "
            "Gemma Terms (LICENSE_GEMMA.md); gated on Hugging Face"
        ),
        approx_size_gb=3.3,
        size_guidance="~3.3 GiB total (2.12 GiB model.safetensors + 1.14 GiB t5gemma-b-b-ul2)",
        allow_patterns=SA3_STANDARD_ALLOW_PATTERNS,
        has_model_config=True,
        has_t5gemma=True,
        notes="Smaller Stable Audio 3 music specialist checkpoint for lighter VRAM footprints.",
    ),
    "stable-audio-3-small-sfx": ModelSpec(
        key="stable-audio-3-small-sfx",
        aliases=("small-sfx",),
        repo_id="stabilityai/stable-audio-3-small-sfx",
        revision="05ca3857881c94a2b84026b1111c537d78f5f9f0",
        gated=True,
        license_summary=(
            "Stability AI Community License (stable-audio-community) + "
            "Gemma Terms (LICENSE_GEMMA.md); gated on Hugging Face"
        ),
        approx_size_gb=3.3,
        size_guidance="~3.3 GiB total (2.12 GiB model.safetensors + 1.14 GiB t5gemma-b-b-ul2)",
        allow_patterns=SA3_STANDARD_ALLOW_PATTERNS,
        has_model_config=True,
        has_t5gemma=True,
        notes="Smaller Stable Audio 3 sound-effects specialist checkpoint.",
    ),
    "stable-audio-3-optimized": ModelSpec(
        key="stable-audio-3-optimized",
        aliases=("optimized",),
        repo_id="stabilityai/stable-audio-3-optimized",
        revision="30cb2644da54bfa63275d1bc7f1fa67fc718680f",
        gated=False,
        license_summary=(
            "Stability AI Community License (stable-audio-community) + "
            "Gemma Terms (LICENSE_GEMMA.md); public download"
        ),
        approx_size_gb=135.1,
        size_guidance=(
            "~135 GiB across MLX (~13.0 GiB), ONNX (~29.7 GiB), TensorRT (~49.8 GiB), "
            "and TFLite (~42.7 GiB); excludes native cpu-amx .so/.bin artifacts"
        ),
        allow_patterns=SA3_OPTIMIZED_ALLOW_PATTERNS,
        has_model_config=False,
        has_t5gemma=False,
        notes=(
            "Experimental hardware-accelerated exports (MLX, ONNX, TensorRT, TFLite). "
            "Does not ship model_config.json or t5gemma-b-b-ul2; verify disk space first."
        ),
    ),
    "stable-audio-open-small": ModelSpec(
        key="stable-audio-open-small",
        aliases=("open-small",),
        repo_id="stabilityai/stable-audio-open-small",
        revision="ea2772170fc06f80dfd02bea6e57a44d9d4bc9d3",
        gated=True,
        license_summary=(
            "Stability AI Community License (stability-ai-community); gated on Hugging Face"
        ),
        approx_size_gb=1.6,
        size_guidance=(
            "~1.6 GiB downloaded (1.56 GiB model.safetensors + configs; "
            "excludes .ckpt pickle files and Arm TFLite pack)"
        ),
        allow_patterns=OPEN_SMALL_ALLOW_PATTERNS,
        has_model_config=True,
        has_t5gemma=False,
        notes=(
            "Stable Audio Open Small safetensors checkpoint (341M params, stereo up to 11s; "
            "uses a separate conditioner layout from Stable Audio 3 t5gemma)."
        ),
    ),
}

MODEL_ALIASES: dict[str, str] = {
    alias: spec.key for spec in MODEL_SPECS.values() for alias in spec.aliases
}

MODEL_REPOS: dict[str, str] = {
    **{spec.key: spec.repo_id for spec in MODEL_SPECS.values()},
    **{alias: MODEL_SPECS[key].repo_id for alias, key in MODEL_ALIASES.items()},
}

DEFAULT_MODEL_REVISIONS: dict[str, str] = {
    **{spec.key: spec.revision for spec in MODEL_SPECS.values()},
    **{alias: MODEL_SPECS[key].revision for alias, key in MODEL_ALIASES.items()},
}

FORBIDDEN_WEIGHT_PATTERNS = [
    "*.bin",
    "*.ckpt",
    "*.pickle",
    "*.pkl",
    "*.pt",
    "*.pth",
]
FORBIDDEN_BINARY_PATTERNS = [
    "*.dll",
    "*.dylib",
    "*.exe",
    "*.py",
    "*.pyd",
    "*.so",
    "*.so.*",
]
COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
MAX_CONFIG_BYTES = 1_048_576


def resolve_model_spec(model: str) -> ModelSpec:
    normalized = model.strip().lower()
    canonical = MODEL_ALIASES.get(normalized, normalized)
    if canonical not in MODEL_SPECS:
        available = ", ".join(sorted(MODEL_SPECS))
        raise ValueError(f"Unknown model {model!r}. Available: {available}")
    return MODEL_SPECS[canonical]


def list_models() -> list[dict[str, object]]:
    return [spec.to_dict() for spec in MODEL_SPECS.values()]


def _validate_commit_sha(revision: str) -> str:
    cleaned = revision.strip().lower()
    if not COMMIT_SHA_RE.fullmatch(cleaned):
        raise ValueError(
            f"Invalid Hugging Face revision {revision!r}: must be a full 40-character hex commit SHA"
        )
    return cleaned


def _reject_downloaded_symlinks(output: Path) -> None:
    """Refuse symlinks and Windows NTFS junctions anywhere in the downloaded model tree."""
    for dirpath, dirnames, filenames in os.walk(output, topdown=True, followlinks=False):
        base = Path(dirpath)
        for name in dirnames:
            candidate = base / name
            if _is_symlink_or_junction(candidate):
                raise ValueError(
                    f"Refusing symlinked or junctioned downloaded directory: {candidate}"
                )
        for name in filenames:
            candidate = base / name
            if _is_symlink_or_junction(candidate):
                raise ValueError(
                    f"Refusing symlinked or junctioned downloaded file: {candidate}"
                )


def download_model(model: str, output: Path, *, revision: str | None = None) -> Path:
    """Download allowlisted Stability AI model files at a pinned 40-char commit SHA."""
    try:
        from huggingface_hub import snapshot_download
    except Exception as exc:
        raise RuntimeError(
            "Install the download support first: `python -m pip install '.[download]'` "
            "from a source checkout, or `python -m pip install "
            "legends-stable-audio-3[download]` from a package index."
        ) from exc

    spec = resolve_model_spec(model)
    resolved_revision = _validate_commit_sha(spec.revision if revision is None else revision)

    reject_symlink_path(output, "model output directory")
    output = output.expanduser()
    if output.exists():
        _reject_downloaded_symlinks(output)
    output.mkdir(parents=True, exist_ok=True)

    # Uses only kwargs supported across huggingface_hub 0.23+, 1.x, and 2.x
    # (omits removed kwargs such as local_dir_use_symlinks and resume_download).
    snapshot_download(
        repo_id=spec.repo_id,
        revision=resolved_revision,
        local_dir=str(output),
        token=True if spec.gated else None,
        allow_patterns=list(spec.allow_patterns),
        ignore_patterns=[*FORBIDDEN_WEIGHT_PATTERNS, *FORBIDDEN_BINARY_PATTERNS],
    )

    _reject_downloaded_symlinks(output)

    if spec.has_model_config:
        config_path = output / "model_config.json"
        if _is_symlink_or_junction(config_path):
            raise ValueError(f"Refusing symlinked or junctioned model_config.json in {output}")
        if not config_path.is_file():
            raise FileNotFoundError(f"Downloaded bundle is missing model_config.json in {output}")
        if config_path.stat().st_size > MAX_CONFIG_BYTES:
            raise ValueError("model_config.json exceeds 1 MiB safety limit")
        config = json.loads(config_path.read_text(encoding="utf-8"))

        if spec.has_t5gemma:
            conditioner_dir = output / "t5gemma-b-b-ul2"
            if _is_symlink_or_junction(conditioner_dir):
                raise ValueError(
                    f"Refusing symlinked or junctioned model_config.json or conditioner directory in {output}"
                )
            conditioners = config.get("model", {}).get("conditioning", {}).get("configs", [])
            for conditioner in conditioners:
                if conditioner.get("type") == "t5gemma":
                    conditioner.setdefault("config", {})["model_path"] = str(
                        conditioner_dir.resolve()
                    )
            config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")

    return output
