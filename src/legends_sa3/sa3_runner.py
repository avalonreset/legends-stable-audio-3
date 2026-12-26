from __future__ import annotations

import json
import math
import re
import subprocess
import sys
import time
from pathlib import Path

from ._runtime import require_executable, write_json_atomic
from .doctor import assert_model_dir
from .hosted import _is_symlink_or_junction, reject_symlink_path
from .prompts import NEGATIVE_PROMPT_INSTRUMENTAL, build_prompt

BITRATE_RE = re.compile(r"^[1-9]\d{1,3}[kK]?$")
MAX_CONFIG_BYTES = 1_048_576
DEFAULT_INSTRUMENTAL_CFG_SCALE = 2.0
DEFAULT_VOCAL_CFG_SCALE = 1.0


def add_stable_audio_repo(repo: Path | None) -> None:
    if repo is not None:
        reject_symlink_path(repo, "stable_audio_repo path")
        sys.path.insert(0, str(repo.resolve()))


def load_model(model_dir: Path, stable_audio_repo: Path | None = None):
    add_stable_audio_repo(stable_audio_repo)
    assert_model_dir(model_dir)

    try:
        import torch
        import torchaudio
        from stable_audio_3 import StableAudioModel
        from stable_audio_3.loading_utils import load_diffusion_cond
    except Exception as exc:
        raise RuntimeError(
            "Stable Audio 3 runtime is not importable. Install the official repo and pass "
            "--stable-audio-repo, or run from an environment where stable_audio_3 is installed."
        ) from exc

    config_path = model_dir / "model_config.json"
    weights_path = model_dir / "model.safetensors"
    if _is_symlink_or_junction(config_path) or _is_symlink_or_junction(weights_path):
        raise ValueError("Refusing symlinked or junctioned model configuration or safetensors weights")
    if config_path.stat().st_size > MAX_CONFIG_BYTES:
        raise ValueError("model_config.json exceeds 1 MiB safety limit")
    with config_path.open("r", encoding="utf-8") as f:
        model_config = json.load(f)

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model_half = device == "cuda"
    model = load_diffusion_cond(
        model_config,
        str(weights_path.resolve()),
        device=device,
        model_half=model_half,
    )
    model.use_lora = False
    model.lora_names = []
    return StableAudioModel(model, model_config, device, model_half), torch, torchaudio


def convert_audio_to_mp3(
    input_path: Path,
    output_path: Path,
    bitrate: str,
    *,
    timeout: float = 300.0,
) -> None:
    if not BITRATE_RE.fullmatch(bitrate):
        raise ValueError(f"Invalid MP3 bitrate: {bitrate!r}")
    reject_symlink_path(input_path, "audio input path")
    reject_symlink_path(output_path, "MP3 output path")
    ffmpeg = require_executable("ffmpeg")
    subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(input_path.resolve()),
            "-codec:a",
            "libmp3lame",
            "-b:a",
            bitrate,
            "--",
            str(output_path.resolve()),
        ],
        check=True,
        timeout=timeout,
    )


def validate_lora_ckpt_paths(lora_ckpt_paths: list[Path]) -> list[Path]:
    validated: list[Path] = []
    missing_loras: list[str] = []
    for path in lora_ckpt_paths:
        reject_symlink_path(path, "LoRA checkpoint")
        if path.suffix.lower() != ".safetensors":
            raise ValueError(
                f"LoRA checkpoint must be a .safetensors file (pickle checkpoints are forbidden): {path}"
            )
        if not path.is_file():
            missing_loras.append(str(path))
        else:
            validated.append(path.resolve())
    if missing_loras:
        raise FileNotFoundError(f"LoRA checkpoint not found: {', '.join(missing_loras)}")
    return validated


def generate_track_batch(
    *,
    model_dir: Path,
    stable_audio_repo: Path | None,
    lora_ckpt_paths: list[Path] | None,
    lora_strength: float | None,
    output_dir: Path,
    recipe: str | None,
    style: str | None,
    track_count: int,
    track_seconds: int,
    steps: int,
    cfg_scale: float | None = None,
    seed_base: int,
    mp3_bitrate: str,
    bpm: int | None = None,
    omit_bpm: bool = False,
    negative_prompt: str | None = NEGATIVE_PROMPT_INSTRUMENTAL,
    instrumental: bool = True,
    custom_style: str | None = None,
    overwrite: bool = False,
) -> list[Path]:
    if cfg_scale is None:
        resolved_cfg = DEFAULT_INSTRUMENTAL_CFG_SCALE if instrumental else DEFAULT_VOCAL_CFG_SCALE
    else:
        if isinstance(cfg_scale, bool) or not isinstance(cfg_scale, (int, float)):
            raise ValueError("cfg_scale must be a finite positive number")
        resolved_cfg = float(cfg_scale)
        if not math.isfinite(resolved_cfg) or resolved_cfg <= 0:
            raise ValueError("cfg_scale must be a finite positive number")
    cfg_scale = resolved_cfg

    if not BITRATE_RE.fullmatch(mp3_bitrate):
        raise ValueError(f"Invalid MP3 bitrate: {mp3_bitrate!r}")
    reject_symlink_path(output_dir, "output directory")
    manifest_file = output_dir / "manifest.json"
    if _is_symlink_or_junction(manifest_file):
        raise ValueError(f"Refusing symlinked or junctioned manifest path: {manifest_file}")
    if manifest_file.exists() and not overwrite:
        raise FileExistsError(
            f"Refusing to overwrite existing generation manifest without --overwrite: {manifest_file}"
        )

    lora_ckpt_paths = lora_ckpt_paths or []
    if lora_strength is not None and not lora_ckpt_paths:
        raise ValueError("--lora-strength requires at least one --lora-ckpt-path")
    validated_loras = validate_lora_ckpt_paths(lora_ckpt_paths)

    negative_prompt_applied = bool(negative_prompt) and cfg_scale != 1.0
    effective_negative_prompt = negative_prompt if negative_prompt_applied else None
    if negative_prompt and not negative_prompt_applied:
        if instrumental:
            print(
                "WARNING: --cfg-scale 1.0 bypasses the negative prompt; vocal, speech, "
                "choir, chant, and riser suppression is inactive at cfg_scale=1.0. "
                "Omit --cfg-scale (defaults to 2.0 for instrumental runs) or pass "
                "--cfg-scale 2.0 to enforce negative guidance.",
                file=sys.stderr,
                flush=True,
            )
        else:
            print(
                "WARNING: --cfg-scale 1.0 bypasses the negative prompt; "
                "pass --cfg-scale above 1.0 (for example --cfg-scale 2.0) to apply negative guidance.",
                file=sys.stderr,
                flush=True,
            )

    model, torch, torchaudio = load_model(model_dir, stable_audio_repo)
    sample_rate = model.model.sample_rate
    sample_size = model.model_config["sample_size"]
    if validated_loras:
        print(f"Loading {len(validated_loras)} Stable Audio 3 LoRA adapter(s)", flush=True)
        model.load_lora([str(path) for path in validated_loras])
        if lora_strength is not None:
            model.set_lora_strength(lora_strength)

    track_dir = output_dir / "tracks_mp3"
    temp_dir = output_dir / "tmp_wav"
    if _is_symlink_or_junction(track_dir) or _is_symlink_or_junction(temp_dir):
        raise ValueError(
            f"Refusing symlinked or junctioned track or temporary directory inside {output_dir}"
        )
    track_dir.mkdir(parents=True, exist_ok=True)
    temp_dir.mkdir(parents=True, exist_ok=True)

    manifest = {
        "model": model_dir.resolve().name or model_dir.name,
        "recipe": recipe,
        "style": style,
        "track_seconds": track_seconds,
        "track_count": track_count,
        "steps": steps,
        "cfg_scale": cfg_scale,
        "negative_prompt": negative_prompt,
        "negative_prompt_applied": negative_prompt_applied,
        "effective_negative_prompt": effective_negative_prompt,
        "instrumental": instrumental,
        "sample_rate": sample_rate,
        "sample_size": sample_size,
        "lora_ckpt_paths": [str(path) for path in lora_ckpt_paths],
        "lora_strength": lora_strength,
        "tracks": [],
    }

    track_paths: list[Path] = []
    for index in range(1, track_count + 1):
        slug = f"{index:03d}"
        mp3_path = track_dir / f"{slug}.mp3"
        wav_path = temp_dir / f"{slug}.wav"
        if _is_symlink_or_junction(mp3_path) or _is_symlink_or_junction(wav_path):
            raise ValueError(
                f"Refusing symlinked or junctioned track or temporary audio file: {mp3_path}"
            )
        track_paths.append(mp3_path)
        if mp3_path.exists():
            if not overwrite:
                if mp3_path.stat().st_size > 1_000_000:
                    print(f"[{index:03d}/{track_count:03d}] Skipping existing {mp3_path.name}", flush=True)
                    continue
                raise RuntimeError(
                    f"Refusing to overwrite existing track without --overwrite: {mp3_path}"
                )

        prompt, track_bpm = build_prompt(
            recipe,
            index,
            style=style,
            custom_style=custom_style,
            bpm=bpm,
            instrumental=instrumental,
            omit_bpm=omit_bpm,
        )
        seed = seed_base + index - 1
        print(f"[{index:03d}/{track_count:03d}] Generating seed={seed} bpm={track_bpm}", flush=True)
        started = time.time()
        audio = model.generate(
            prompt=prompt,
            negative_prompt=effective_negative_prompt,
            duration=track_seconds,
            sample_size=sample_size,
            steps=steps,
            cfg_scale=cfg_scale,
            seed=seed,
            chunked_decode=True,
        )
        audio = audio.to(torch.float32).clamp(-1, 1).cpu()
        torchaudio.save(str(wav_path), audio[0], sample_rate)
        del audio
        convert_audio_to_mp3(wav_path, mp3_path, mp3_bitrate)
        wav_path.unlink(missing_ok=True)
        manifest["tracks"].append(
            {
                "index": index,
                "seed": seed,
                "bpm": track_bpm,
                "prompt": prompt,
                "negative_prompt": negative_prompt,
                "negative_prompt_applied": negative_prompt_applied,
                "effective_negative_prompt": effective_negative_prompt,
                "mp3_path": str(mp3_path),
                "elapsed_seconds": round(time.time() - started, 2),
            }
        )
        write_json_atomic(
            manifest_file,
            manifest,
            overwrite=(overwrite or index > 1),
            label="generation manifest",
        )
        print(f"[{index:03d}/{track_count:03d}] Saved {mp3_path.name}", flush=True)

    return track_paths
