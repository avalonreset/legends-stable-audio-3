from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from . import __version__
from ._runtime import write_json_atomic
from .doctor import ffprobe_duration, run_doctor
from .hf_download import MODEL_REPOS, download_model, list_models, resolve_model_spec
from .hosted import (
    CONSERVATIVE_REFERENCE_CREDITS,
    PUBLISHED_REFERENCE_CREDITS,
    REFERENCE_CREDITS,
    HostedAPIError,
    LargeRequest,
    _is_symlink_or_junction,
    _normalize_api_key,
    poll_large_result,
    reject_symlink_path,
    submit_large,
    write_public_receipt,
    write_recovery_receipt,
    write_submission_receipt,
)
from .lora_studio import (
    DEFAULT_ADAPTERS_DIR,
    DEFAULT_STUDIO_DIR,
    UNDERFIT_COMMIT,
    UNDERFIT_REPO_URL,
    _is_loopback_host,
    clone_or_update_underfit,
    import_adapter,
    list_imported_adapters,
    run_underfit_dashboard,
    run_underfit_install,
    underfit_status,
)
from .mixer import analyze_audio, decode_audio, mix_tracks
from .planning import build_mix_plan, recommend_track_seconds
from .prompts import (
    NEGATIVE_PROMPT_GENERAL,
    NEGATIVE_PROMPT_INSTRUMENTAL,
    build_prompt,
    list_presets,
    slugify_style,
)
from .sa3_runner import (
    DEFAULT_INSTRUMENTAL_CFG_SCALE,
    DEFAULT_VOCAL_CFG_SCALE,
    generate_track_batch,
)
from .skill_distribution import bundled_skill_path, install_bundled_skill, validate_skill


def add_prompt_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--style",
        "--prompt",
        dest="style",
        help="Free-form Stable Audio style prompt, e.g. 'trance hip hop jazz, 104 BPM'",
    )
    parser.add_argument(
        "--recipe",
        "--genre",
        dest="recipe",
        choices=list_presets(),
        default=None,
        help="Optional built-in recipe scaffold. --genre is kept as a compatibility alias.",
    )
    bpm_group = parser.add_mutually_exclusive_group()
    bpm_group.add_argument("--bpm", type=int, help="Force a BPM across all generated tracks")
    bpm_group.add_argument(
        "--omit-bpm",
        action="store_true",
        help="Do not add an automatic BPM (for free-time ambience, drone, or other unmetered work)",
    )
    parser.add_argument(
        "--allow-vocals",
        action="store_true",
        help=(
            "Allow vocal-like textures by omitting the default VocalType: Instrumental "
            "positive tag. This does not create intelligible lyrics."
        ),
    )
    parser.add_argument(
        "--negative-prompt",
        help=(
            "Override the default negative prompt. Applied automatically at the "
            "instrumental default --cfg-scale 2.0; bypassed at --cfg-scale 1.0."
        ),
    )


def add_mix_quality_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--mix-policy",
        choices=["active-cue", "strict"],
        default="active-cue",
        help="active-cue trims generated near-silence and starts incoming tracks at a usable cue",
    )
    parser.add_argument(
        "--quality-gate",
        choices=["warn", "fail", "off"],
        default="warn",
        help="warn, fail, or ignore quiet/silent cue-analysis findings before rendering",
    )
    parser.add_argument("--cue-threshold-db", type=float, default=-50.0)
    parser.add_argument("--silence-threshold-db", type=float, default=-80.0)
    parser.add_argument("--cue-padding-seconds", type=float, default=0.25)


def add_lora_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--lora-ckpt-path",
        dest="lora_ckpt_paths",
        action="append",
        help=(
            "Path to a native Stable Audio 3 LoRA or DoRA safetensors checkpoint. "
            "Repeat for multiple native adapters."
        ),
    )
    parser.add_argument(
        "--lora-strength",
        type=float,
        help="Strength for loaded native Stable Audio 3 LoRA adapters. Defaults to the runtime's native value.",
    )


def resolved_negative_prompt(args: argparse.Namespace) -> str:
    if args.negative_prompt is not None:
        return args.negative_prompt
    return NEGATIVE_PROMPT_GENERAL if args.allow_vocals else NEGATIVE_PROMPT_INSTRUMENTAL


def resolved_cfg_scale(args: argparse.Namespace) -> float:
    explicit = getattr(args, "cfg_scale", None)
    if explicit is not None:
        return float(explicit)
    if getattr(args, "allow_vocals", False):
        return DEFAULT_VOCAL_CFG_SCALE
    return DEFAULT_INSTRUMENTAL_CFG_SCALE


def resolved_recipe(args: argparse.Namespace) -> str | None:
    if args.recipe:
        return args.recipe
    if args.style:
        return None
    return "lofi-study"


def cmd_doctor(args: argparse.Namespace) -> int:
    report = run_doctor()
    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "ok": True,
                    "module": "legends-stable-audio-3",
                    "version": __version__,
                    "offline": bool(getattr(args, "offline", False)),
                    "platform": report.platform,
                    "architecture": report.architecture,
                    "python": report.python,
                    "ffmpeg": report.ffmpeg,
                    "ffprobe": report.ffprobe,
                    "torch": report.torch,
                    "cuda": report.cuda,
                    "mps": report.mps,
                    "stable_audio_runtime": report.stable_audio_runtime,
                    "flash_attn": report.flash_attn,
                    "gpu": report.gpu_name,
                    "vram_gb": report.vram_gb,
                    "local_medium_backend": report.local_medium_backend,
                },
                indent=2,
            )
        )
        return 0
    print(f"platform: {report.platform}")
    print(f"architecture: {report.architecture}")
    print(f"python: {report.python}")
    print(f"ffmpeg: {report.ffmpeg}")
    print(f"ffprobe: {report.ffprobe}")
    print(f"torch: {report.torch}")
    print(f"cuda: {report.cuda}")
    print(f"mps: {report.mps}")
    print(f"stable_audio_runtime: {report.stable_audio_runtime}")
    print(f"flash_attn: {report.flash_attn}")
    print(f"gpu: {report.gpu_name or 'not detected'}")
    print(f"vram_gb: {report.vram_gb if report.vram_gb is not None else 'unknown'}")
    print(f"local_medium_backend: {report.local_medium_backend}")
    if report.mps and not report.cuda:
        print("local_medium_note: Apple MPS detected, but this release uses the CPU path; use hosted Large for reliable Mac generation.")
    if not report.stable_audio_runtime:
        print(
            "local_medium_note: official stable_audio_3 runtime is not importable; "
            "install it or pass --stable-audio-repo to generate"
        )
    if report.cuda and not report.flash_attn:
        print(
            "local_medium_note: flash_attn is not importable; verify the official "
            "runtime's current attention requirements before a long render"
        )
    if report.vram_gb is not None:
        print(f"recommended_track_seconds: {recommend_track_seconds(report.vram_gb)}")
    return 0


def cmd_download_model(args: argparse.Namespace) -> int:
    if getattr(args, "list_models", False):
        models = list_models()
        if getattr(args, "json", False):
            print(json.dumps({"models": models}, indent=2))
            return 0
        for item in models:
            aliases = ", ".join(item["aliases"])
            gated_label = "gated (hf auth login required)" if item["gated"] else "public"
            print(f"{item['key']} (alias: {aliases})")
            print(f"  repo_id: {item['repo_id']}")
            print(f"  revision: {item['revision']}")
            print(f"  access: {gated_label}")
            print(f"  license: {item['license']}")
            print(f"  size: {item['size_guidance']}")
            print(f"  notes: {item['notes']}")
        return 0
    if not args.output:
        raise SystemExit("--output is required unless --list-models is specified")
    try:
        spec = resolve_model_spec(args.model)
        path = download_model(
            args.model,
            Path(args.output),
            revision=getattr(args, "revision", None),
        )
    except (OSError, RuntimeError, ValueError) as error:
        raise SystemExit(str(error)) from error
    resolved_revision = (args.revision or spec.revision).strip().lower()
    print(f"model: {spec.key}")
    print(f"repo_id: {spec.repo_id}")
    print(f"revision: {resolved_revision}")
    print(f"license: {spec.license_summary}")
    print(f"Downloaded model files to {path}")
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    track_seconds = args.track_seconds
    if track_seconds == "auto":
        track_seconds = recommend_track_seconds(args.vram_gb)
    else:
        track_seconds = int(track_seconds)
    plan = build_mix_plan(
        hours=args.hours,
        minutes=args.minutes,
        track_seconds=track_seconds,
        crossfade_seconds=args.crossfade,
    )
    print(f"target_seconds: {plan.target_seconds}")
    print(f"track_seconds: {plan.track_seconds}")
    print(f"crossfade_seconds: {plan.crossfade_seconds}")
    print(f"track_count: {plan.track_count}")
    print(f"final_seconds: {plan.final_seconds}")
    print(f"final_hours: {plan.final_hours:.3f}")
    return 0


def cmd_prompt(args: argparse.Namespace) -> int:
    recipe = resolved_recipe(args)
    instrumental = not args.allow_vocals
    for index in range(1, args.count + 1):
        prompt, bpm = build_prompt(
            recipe,
            index,
            style=args.style,
            custom_style=args.custom_style,
            bpm=args.bpm,
            instrumental=instrumental,
            omit_bpm=args.omit_bpm,
        )
        print(f"[{index:03d}] bpm={bpm if bpm is not None else 'omitted'}")
        print(prompt)
        print()
    print("negative_prompt:")
    print(resolved_negative_prompt(args))
    default_cfg = resolved_cfg_scale(args)
    if default_cfg != 1.0:
        print(
            f"negative_prompt_status: active at the instrumental generation default "
            f"cfg_scale={default_cfg:.1f} (bypassed if overridden to --cfg-scale 1.0)"
        )
    else:
        print(
            "negative_prompt_status: inactive at the --allow-vocals default cfg_scale=1.0 "
            "(pass --cfg-scale 2.0 or higher to apply negative guidance)"
        )
    return 0


def _collect_safe_tracks(
    input_dir: Path,
    pattern: str,
    *,
    max_tracks: int = 500,
) -> list[Path]:
    reject_symlink_path(input_dir, "input_dir")
    input_dir = input_dir.expanduser()
    if not input_dir.is_dir():
        raise ValueError(f"input_dir is not a directory: {input_dir}")
    if (
        not pattern
        or ".." in pattern
        or "/" in pattern
        or "\\" in pattern
        or ":" in pattern
    ):
        raise ValueError(
            f"Unsafe glob pattern {pattern!r}; directory traversal and path separators are forbidden"
        )
    if max_tracks <= 0 or max_tracks > 5000:
        raise ValueError("max_tracks must be between 1 and 5000")
    base = input_dir.resolve()
    tracks: list[Path] = []
    for candidate in sorted(input_dir.glob(pattern)):
        if _is_symlink_or_junction(candidate):
            raise ValueError(f"Refusing symlinked or junctioned track in {input_dir}: {candidate}")
        resolved = candidate.resolve()
        if not resolved.is_relative_to(base):
            raise ValueError(f"Track escapes input_dir ({base}): {candidate}")
        if resolved.is_file():
            tracks.append(resolved)
    if len(tracks) > max_tracks:
        raise ValueError(
            f"Found {len(tracks)} tracks in {input_dir}, exceeding --max-tracks limit ({max_tracks})"
        )
    return tracks


def cmd_mix(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir)
    max_tracks = getattr(args, "max_tracks", 500)
    overwrite = bool(getattr(args, "overwrite", False))
    try:
        tracks = _collect_safe_tracks(input_dir, args.pattern, max_tracks=max_tracks)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    if not tracks:
        raise SystemExit(f"No tracks found in {input_dir} using pattern {args.pattern}")
    raw_output = Path(args.output)
    output = raw_output.expanduser()
    manifest_target = raw_output.with_suffix(raw_output.suffix + ".manifest.json")
    try:
        reject_symlink_path(raw_output, "output")
        reject_symlink_path(manifest_target, "manifest")
        manifest = mix_tracks(
            tracks,
            raw_output,
            crossfade_seconds=args.crossfade,
            sample_rate=args.sample_rate,
            bitrate=args.bitrate,
            mix_policy=args.mix_policy,
            quality_gate=args.quality_gate,
            cue_threshold_db=args.cue_threshold_db,
            silence_threshold_db=args.silence_threshold_db,
            cue_padding_seconds=args.cue_padding_seconds,
            manifest_path=manifest_target,
            overwrite=overwrite,
        )
    except (FileExistsError, ValueError, RuntimeError) as error:
        raise SystemExit(str(error)) from error
    duration = ffprobe_duration(output)
    print(f"output: {output}")
    print(f"rendered_seconds_estimate: {manifest['rendered_seconds_estimate']:.2f}")
    print(f"ffprobe_duration: {duration:.2f}")
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir)
    max_tracks = getattr(args, "max_tracks", 500)
    overwrite = bool(getattr(args, "overwrite", False))
    try:
        tracks = _collect_safe_tracks(input_dir, args.pattern, max_tracks=max_tracks)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    if not tracks:
        raise SystemExit(f"No tracks found in {input_dir} using pattern {args.pattern}")
    if args.json_output:
        raw_output = Path(args.json_output)
        try:
            reject_symlink_path(raw_output, "json_output")
        except ValueError as error:
            raise SystemExit(str(error)) from error
        output = raw_output.expanduser()
        if output.exists() and not overwrite:
            raise SystemExit(
                f"Refusing to overwrite existing json_output without --overwrite: {output}"
            )

    rows = []
    for index, track in enumerate(tracks, start=1):
        audio = decode_audio(track, args.sample_rate, args.channels)
        analysis = analyze_audio(
            track,
            audio,
            sample_rate=args.sample_rate,
            cue_threshold_db=args.cue_threshold_db,
            silence_threshold_db=args.silence_threshold_db,
            cue_padding_seconds=args.cue_padding_seconds,
        )
        row = {
            "index": index,
            "file": track.name,
            "seconds": round(analysis.input_seconds, 2),
            "head_trim_seconds": round(analysis.cue_start_sample / args.sample_rate, 2),
            "tail_trim_seconds": round(
                max(0, analysis.input_samples - analysis.cue_end_sample) / args.sample_rate,
                2,
            ),
            "leading_quiet_seconds": round(analysis.leading_quiet_seconds, 2),
            "trailing_quiet_seconds": round(analysis.trailing_quiet_seconds, 2),
            "warnings": analysis.warnings,
        }
        rows.append(row)
        status = "WARN" if analysis.warnings else "OK"
        print(
            f"[{index:03d}] {status} {track.name} "
            f"head={row['head_trim_seconds']:.2f}s tail={row['tail_trim_seconds']:.2f}s "
            f"lead_quiet={row['leading_quiet_seconds']:.2f}s trail_quiet={row['trailing_quiet_seconds']:.2f}s",
            flush=True,
        )
        for warning in analysis.warnings:
            print(f"      - {warning}", flush=True)

    if args.json_output:
        raw_output = Path(args.json_output)
        try:
            written = write_json_atomic(
                raw_output,
                {"tracks": rows},
                overwrite=overwrite,
                label="json_output",
            )
        except (FileExistsError, ValueError, OSError) as error:
            raise SystemExit(str(error)) from error
        print(f"json_output: {written}")

    warnings = sum(1 for row in rows if row["warnings"])
    print(f"tracks: {len(rows)}")
    print(f"warnings: {warnings}")
    return 0


def cmd_generate(args: argparse.Namespace) -> int:
    raw_output = Path(args.output)
    overwrite = bool(getattr(args, "overwrite", False))
    try:
        reject_symlink_path(raw_output, "output")
        reject_symlink_path(Path(args.model_dir), "model_dir")
        if args.stable_audio_repo:
            reject_symlink_path(Path(args.stable_audio_repo), "stable_audio_repo")
        for lora_path in args.lora_ckpt_paths or []:
            reject_symlink_path(Path(lora_path), "lora_ckpt_path")
    except ValueError as error:
        raise SystemExit(str(error)) from error
    output = raw_output.expanduser()
    track_seconds = args.track_seconds
    if track_seconds == "auto":
        track_seconds = recommend_track_seconds(args.vram_gb)
    else:
        track_seconds = int(track_seconds)

    plan = build_mix_plan(
        hours=args.hours,
        minutes=args.minutes,
        track_seconds=track_seconds,
        crossfade_seconds=args.crossfade,
    )
    recipe = resolved_recipe(args)
    label = args.style or recipe or "custom-style"
    final = output / f"{slugify_style(label)}-{plan.final_seconds}s-master.mp3"
    final_manifest = final.with_suffix(final.suffix + ".manifest.json")
    if not overwrite and (final.exists() or final_manifest.exists()):
        raise SystemExit(
            f"Refusing to overwrite existing master mix without --overwrite: {final}"
        )
    instrumental = not args.allow_vocals
    cfg_scale = resolved_cfg_scale(args)
    negative_prompt = resolved_negative_prompt(args)
    print(
        f"Plan: {plan.track_count} tracks x {plan.track_seconds}s with "
        f"{plan.crossfade_seconds}s crossfades = {plan.final_seconds}s "
        f"(steps={args.steps}, cfg_scale={cfg_scale:g})"
    )
    try:
        tracks = generate_track_batch(
            model_dir=Path(args.model_dir),
            stable_audio_repo=Path(args.stable_audio_repo) if args.stable_audio_repo else None,
            lora_ckpt_paths=[Path(path) for path in (args.lora_ckpt_paths or [])],
            lora_strength=args.lora_strength,
            output_dir=output,
            recipe=recipe,
            style=args.style,
            track_count=plan.track_count,
            track_seconds=plan.track_seconds,
            steps=args.steps,
            cfg_scale=cfg_scale,
            seed_base=args.seed_base,
            mp3_bitrate=args.bitrate,
            bpm=args.bpm,
            omit_bpm=args.omit_bpm,
            negative_prompt=negative_prompt,
            instrumental=instrumental,
            custom_style=args.custom_style,
            overwrite=overwrite,
        )
        mix_tracks(
            tracks,
            final,
            crossfade_seconds=args.crossfade,
            bitrate=args.bitrate,
            mix_policy=args.mix_policy,
            quality_gate=args.quality_gate,
            cue_threshold_db=args.cue_threshold_db,
            silence_threshold_db=args.silence_threshold_db,
            cue_padding_seconds=args.cue_padding_seconds,
            manifest_path=final_manifest,
            overwrite=overwrite,
        )
    except (FileExistsError, FileNotFoundError, ValueError, RuntimeError) as error:
        raise SystemExit(str(error)) from error
    print(f"final_mp3: {final}")
    return 0


def _large_request(args: argparse.Namespace) -> LargeRequest:
    return LargeRequest(
        operation=args.operation,
        prompt=args.prompt,
        duration=args.duration,
        seed=args.seed,
        steps=args.steps,
        cfg_scale=args.cfg_scale,
        output_format=args.output_format,
        audio=Path(args.audio) if args.audio else None,
        strength=args.strength,
        mask_start=args.mask_start,
        mask_end=args.mask_end,
    )


def _preflight_large_audio(request: LargeRequest) -> float | None:
    if request.audio is None:
        return None
    try:
        actual_duration = ffprobe_duration(request.audio)
    except FileNotFoundError as error:
        raise ValueError(
            "ffprobe is required to validate paid audio uploads before submission"
        ) from error
    except (RuntimeError, ValueError) as error:
        raise ValueError(f"could not validate input audio with ffprobe: {error}") from error
    if not 6 <= actual_duration <= 380:
        raise ValueError(
            f"input audio duration must be 6-380 seconds; detected {actual_duration:.3f} seconds"
        )
    if request.operation == "inpaint":
        mask_end = request.duration if request.mask_end is None else request.mask_end
        if mask_end > actual_duration:
            raise ValueError(
                f"inpaint mask_end {mask_end:g}s exceeds input audio duration {actual_duration:.3f}s"
            )
    return actual_duration


def _require_large_api_key() -> str:
    raw = os.environ.get("STABILITY_API_KEY", "")
    if not raw.strip():
        raise SystemExit("STABILITY_API_KEY is required; never pass the secret on the command line.")
    try:
        return _normalize_api_key(raw)
    except ValueError as error:
        raise SystemExit(str(error)) from error


def _validate_polling_args(*, poll_interval: float, result_timeout: float, request_timeout: float | None = None) -> None:
    values = {"poll interval": poll_interval, "result timeout": result_timeout}
    if request_timeout is not None:
        values["request timeout"] = request_timeout
    for name, value in values.items():
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite")
    if poll_interval < 0:
        raise ValueError("poll interval must be non-negative")
    if result_timeout <= 0 or (request_timeout is not None and request_timeout <= 0):
        raise ValueError("timeouts must be positive")


def _large_output_paths(args: argparse.Namespace) -> tuple[Path, Path]:
    raw_output = Path(args.output)
    reject_symlink_path(raw_output, "output")
    output = raw_output.expanduser().resolve()
    if output.suffix.lower() != f".{args.output_format}":
        raise ValueError(f"output path must end in .{args.output_format}")
    if args.receipt:
        raw_receipt = Path(args.receipt)
        reject_symlink_path(raw_receipt, "receipt")
        receipt = raw_receipt.expanduser().resolve()
    else:
        raw_default_receipt = Path(str(raw_output.expanduser()) + ".receipt.json")
        reject_symlink_path(raw_default_receipt, "receipt")
        receipt = Path(str(output) + ".receipt.json")
    if output == receipt:
        raise ValueError("output and receipt paths must be different")
    if not args.overwrite:
        if output.exists():
            raise FileExistsError(
                f"Refusing to overwrite existing output without --overwrite: {output}"
            )
        if receipt.exists():
            raise FileExistsError(
                f"Refusing to overwrite existing receipt without --overwrite: {receipt}"
            )
    for target in (output, receipt):
        if target.exists() and target.is_dir():
            raise ValueError(f"file target is a directory: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".legends-sa3-write-test-"):
                pass
        except OSError as error:
            raise ValueError(f"target directory is not writable: {target.parent}: {error}") from error
    return output, receipt


def _print_billing_summary(result: dict[str, object]) -> None:
    billed = result.get("billed_credits")
    headers = result.get("billing_headers") or {}
    if billed is not None:
        print(f"billed_credits: {billed}")
    if isinstance(headers, dict):
        for key, value in sorted(headers.items()):
            print(f"billing_header.{key}: {value}")
    if billed is None and not headers:
        print(
            "billed_credits: not returned in API headers "
            "(verify live Stability account balance; /v1/user/balance has ~30-45s eventual-consistency lag)"
        )


def cmd_large_plan(args: argparse.Namespace) -> int:
    try:
        request = _large_request(args)
        plan = request.public_plan(credits_per_job=getattr(args, "credits_per_job", None))
        audio_duration = _preflight_large_audio(request)
        if audio_duration is not None:
            plan["audio_duration_seconds"] = round(audio_duration, 3)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    print(json.dumps(plan, indent=2))
    return 0


def cmd_large_generate(args: argparse.Namespace) -> int:
    if not args.confirm_paid:
        raise SystemExit(
            "Refusing paid Stable Audio Large request without --confirm-paid after live price/balance verification."
        )
    api_key = _require_large_api_key()
    request = _large_request(args)
    try:
        if args.confirmed_live_credits <= 0:
            raise ValueError("--confirmed-live-credits must be greater than zero")
        request.validate()
        _preflight_large_audio(request)
        output, receipt_path = _large_output_paths(args)
        _validate_polling_args(
            poll_interval=args.poll_interval,
            request_timeout=args.request_timeout,
            result_timeout=args.result_timeout,
        )
    except (FileExistsError, ValueError) as error:
        raise SystemExit(str(error)) from error
    print(f"confirmed_live_credits: {args.confirmed_live_credits}")
    print(
        f"pricing_reference: published={PUBLISHED_REFERENCE_CREDITS} credits (live-verified 2026-12-03), "
        f"conservative_ceiling={CONSERVATIVE_REFERENCE_CREDITS} credits"
    )
    print(f"endpoint: {request.endpoint}")
    try:
        generation_id = submit_large(request, api_key, timeout=args.request_timeout)
        print(f"generation_id: {generation_id}")
        write_submission_receipt(
            receipt_path,
            request,
            generation_id,
            confirmed_live_credits=args.confirmed_live_credits,
            output_file=output.name,
            overwrite=args.overwrite,
        )
        print(f"pending_receipt: {receipt_path}")
        result = poll_large_result(
            generation_id,
            api_key,
            output,
            output_format=args.output_format,
            poll_interval=args.poll_interval,
            timeout=args.result_timeout,
            max_retries=args.max_result_retries,
            overwrite=args.overwrite,
        )
        receipt = write_public_receipt(
            receipt_path,
            request,
            result,
            confirmed_live_credits=args.confirmed_live_credits,
            overwrite=True,
        )
    except (FileExistsError, HostedAPIError, TimeoutError, ValueError) as error:
        raise SystemExit(str(error)) from error
    print(f"output: {output}")
    print(f"sha256: {result['sha256']}")
    _print_billing_summary(result)
    print(f"receipt: {receipt}")
    return 0


def cmd_large_result(args: argparse.Namespace) -> int:
    api_key = _require_large_api_key()
    try:
        output, receipt_path = _large_output_paths(args)
        _validate_polling_args(
            poll_interval=args.poll_interval,
            result_timeout=args.result_timeout,
        )
        result = poll_large_result(
            args.generation_id,
            api_key,
            output,
            output_format=args.output_format,
            poll_interval=args.poll_interval,
            timeout=args.result_timeout,
            max_retries=args.max_result_retries,
            overwrite=args.overwrite,
        )
        receipt = write_recovery_receipt(
            receipt_path,
            result,
            overwrite=args.overwrite,
        )
    except (FileExistsError, HostedAPIError, TimeoutError, ValueError) as error:
        raise SystemExit(str(error)) from error
    print(f"generation_id: {args.generation_id}")
    print(f"output: {output}")
    print(f"sha256: {result['sha256']}")
    _print_billing_summary(result)
    print(f"receipt: {receipt}")
    return 0


def add_large_request_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--operation",
        choices=["text-to-audio", "audio-to-audio", "inpaint"],
        default="text-to-audio",
    )
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--duration", type=float, default=380,
                        help="Legends defaults to 380s for full songs; set explicitly for short cues/SFX")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--steps", type=int, default=8)
    parser.add_argument("--cfg-scale", type=float, default=1.0)
    parser.add_argument("--output-format", choices=["wav", "mp3"], default="wav")
    parser.add_argument("--audio", help="Required mp3/wav input for audio-to-audio and inpaint")
    parser.add_argument("--strength", type=float, default=1.0)
    parser.add_argument("--mask-start", type=float, default=30)
    parser.add_argument("--mask-end", type=float)


def cmd_lora_studio_status(args: argparse.Namespace) -> int:
    status = underfit_status(root=Path(args.root), adapters_dir=Path(args.adapters_dir))
    for key, value in status.items():
        print(f"{key}: {value}")
    return 0


def cmd_lora_studio_install(args: argparse.Namespace) -> int:
    try:
        root = clone_or_update_underfit(
            root=Path(args.root),
            update=args.update,
        )
    except (
        FileExistsError,
        FileNotFoundError,
        RuntimeError,
        subprocess.CalledProcessError,
        ValueError,
    ) as error:
        raise SystemExit(str(error)) from error
    print(f"underfit_root: {root}")
    print(f"underfit_origin: {UNDERFIT_REPO_URL}")
    print(f"underfit_commit: {UNDERFIT_COMMIT}")
    print("underfit_license: MIT")
    if args.run_underfit_install:
        try:
            run_underfit_install(root=root, backend=args.backend, no_setup=not args.with_setup)
        except (
            FileNotFoundError,
            RuntimeError,
            subprocess.CalledProcessError,
            ValueError,
        ) as error:
            raise SystemExit(str(error)) from error
        print("underfit_install: complete")
    else:
        print("underfit_install: skipped")
        print("next: rerun with --run-underfit-install after accepting Stable Audio model terms")
    return 0


def cmd_lora_studio_start(args: argparse.Namespace) -> int:
    if not 1 <= args.port <= 65535:
        raise SystemExit("port must be an integer between 1 and 65535")
    if args.host and not _is_loopback_host(args.host):
        print(
            f"warning: binding Underfit dashboard to non-loopback host {args.host!r} "
            "exposes the local training UI on the network",
            file=sys.stderr,
        )
    print(f"underfit_url: http://{args.host}:{args.port}")
    print("mode: foreground")
    try:
        run_underfit_dashboard(
            root=Path(args.root),
            host=args.host,
            port=args.port,
            state_dir=Path(args.state_dir) if args.state_dir else None,
            models_dir=Path(args.models_dir) if args.models_dir else None,
        )
    except (
        FileNotFoundError,
        RuntimeError,
        subprocess.CalledProcessError,
        ValueError,
    ) as error:
        raise SystemExit(str(error)) from error
    return 0


def cmd_lora_studio_import(args: argparse.Namespace) -> int:
    try:
        imported = import_adapter(
            source=Path(args.source),
            adapters_dir=Path(args.adapters_dir),
            name=args.name,
            source_run=args.source_run,
            overwrite=args.overwrite,
        )
    except (FileExistsError, FileNotFoundError, RuntimeError, ValueError) as error:
        raise SystemExit(str(error)) from error
    print(f"adapter_path: {imported.adapter_path}")
    print(f"manifest_path: {imported.manifest_path}")
    print(f"sha256: {imported.sha256}")
    print(f"generate_hint: legends-sa3 generate --lora-ckpt-path {imported.adapter_path} ...")
    return 0


def cmd_lora_studio_list_adapters(args: argparse.Namespace) -> int:
    try:
        adapters = list_imported_adapters(Path(args.adapters_dir))
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from error
    if not adapters:
        print(f"No imported adapters found in {Path(args.adapters_dir)}")
        return 0
    for adapter in adapters:
        status = "ok" if adapter["exists"] else "missing"
        print(f"{adapter['name']}: {status}")
        print(f"  adapter_path: {adapter['adapter_path']}")
        print(f"  manifest_path: {adapter['manifest_path']}")
        print(f"  sha256: {adapter['sha256']}")
    return 0


def cmd_skill_path(_: argparse.Namespace) -> int:
    print(bundled_skill_path())
    return 0


def cmd_skill_validate(args: argparse.Namespace) -> int:
    path = Path(args.path).expanduser() if args.path else bundled_skill_path()
    errors = validate_skill(path)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    print(f"skill: ok ({path.resolve()})")
    return 0


def cmd_skill_install(args: argparse.Namespace) -> int:
    try:
        installed = install_bundled_skill(Path(args.target))
    except (FileExistsError, OSError, ValueError) as error:
        raise SystemExit(str(error)) from error
    print(f"installed_skill: {installed}")
    print("The target was explicit; no global agent configuration was inferred or changed.")
    return 0


def cmd_production_plan(args: argparse.Namespace) -> int:
    from .production import plan_production
    try:
        result = plan_production(
            minutes=args.minutes, song_seconds=args.song_seconds,
            overlap_estimate=args.overlap_estimate, runtime_intent=args.runtime_intent,
            credits_per_job=args.credits_per_job,
        )
    except ValueError as error:
        raise SystemExit(str(error)) from error
    print(json.dumps(result, indent=2))
    return 0


def cmd_arrange(args: argparse.Namespace) -> int:
    from .production import render_arrangement
    raw_plan = Path(args.plan)
    raw_output = Path(args.output)
    try:
        reject_symlink_path(raw_plan, "arrangement plan")
        reject_symlink_path(raw_output, "arrangement output")
        expanded_plan = raw_plan.expanduser()
        if not expanded_plan.is_file():
            raise FileNotFoundError(f"Arrangement plan not found: {raw_plan}")
        if expanded_plan.stat().st_size > 1_048_576:
            raise ValueError("Arrangement plan exceeds 1 MiB safety limit")
        plan_path = expanded_plan.resolve()
        document = json.loads(plan_path.read_text(encoding="utf-8"))
        receipt = render_arrangement(
            document,
            raw_output,
            base=plan_path.parent,
            overwrite=bool(getattr(args, "overwrite", False)),
            allow_external_sources=bool(getattr(args, "allow_external_sources", False)),
        )
    except (ValueError, KeyError, OSError, RuntimeError) as error:
        raise SystemExit(str(error)) from error
    print(json.dumps(receipt, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="legends-sa3")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    production = sub.add_parser("production-plan", help="Plan full songs on hosted Large")
    production.add_argument("--minutes", type=float, required=True)
    production.add_argument("--song-seconds", type=float, default=380)
    production.add_argument("--overlap-estimate", type=float, default=12)
    production.add_argument("--runtime-intent", choices=["approximate", "minimum", "exact"],
                            default="approximate")
    production.add_argument(
        "--credits-per-job",
        type=float,
        default=REFERENCE_CREDITS,
        help=(
            "Reference credit cost per job for preflight budgeting. Defaults to the conservative "
            f"{REFERENCE_CREDITS}-credit ceiling; live Stability pricing lists "
            f"{PUBLISHED_REFERENCE_CREDITS} credits (verify live balance before spending)."
        ),
    )
    production.set_defaults(func=cmd_production_plan)

    arrange = sub.add_parser("arrange", help="Render explicit per-pair musical cues to WAV")
    arrange.add_argument("--plan", required=True)
    arrange.add_argument("--output", required=True)
    arrange.add_argument("--overwrite", action="store_true", help="Overwrite existing output WAV and receipt")
    arrange.add_argument(
        "--allow-external-sources",
        action="store_true",
        help="Allow track sources outside the arrangement plan's parent directory",
    )
    arrange.set_defaults(func=cmd_arrange)

    doctor = sub.add_parser("doctor")
    doctor.add_argument("--offline", action="store_true", help="Run offline readiness check")
    doctor_fmt = doctor.add_mutually_exclusive_group()
    doctor_fmt.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    doctor_fmt.add_argument("--text", action="store_true", help="Print human-readable key/value lines")
    doctor.set_defaults(func=cmd_doctor)

    download = sub.add_parser(
        "download-model",
        help="Download allowlisted Stability AI weights at a pinned 40-char Hugging Face commit SHA",
    )
    download.add_argument(
        "--model",
        default="medium",
        choices=sorted(MODEL_REPOS),
        help=(
            "Pinned Hugging Face model key or short alias (default: medium -> "
            "stable-audio-3-medium). Run --list-models for SHAs, license, and size guidance."
        ),
    )
    download.add_argument("--output", help="Destination directory for downloaded model files")
    download.add_argument(
        "--revision",
        default=None,
        help="Optional 40-char Hugging Face commit SHA override (defaults to the pinned upstream commit)",
    )
    download.add_argument(
        "--list-models",
        action="store_true",
        help="List all allowlisted models, pinned 40-char SHAs, license terms, and size guidance",
    )
    download.add_argument(
        "--json",
        action="store_true",
        help="Print --list-models output as JSON",
    )
    download.set_defaults(func=cmd_download_model)

    plan = sub.add_parser("plan")
    plan.add_argument("--hours", type=float)
    plan.add_argument("--minutes", type=float)
    plan.add_argument("--vram-gb", type=float)
    plan.add_argument("--track-seconds", default="auto")
    plan.add_argument("--crossfade", type=int, default=12)
    plan.set_defaults(func=cmd_plan)

    prompt = sub.add_parser("prompt")
    add_prompt_args(prompt)
    prompt.add_argument("--custom-style")
    prompt.add_argument("--count", type=int, default=3)
    prompt.set_defaults(func=cmd_prompt)

    mix = sub.add_parser("mix")
    mix.add_argument("--input-dir", required=True)
    mix.add_argument("--output", required=True)
    mix.add_argument("--pattern", default="*.mp3")
    mix.add_argument("--max-tracks", type=int, default=500)
    mix.add_argument("--crossfade", type=float, default=12)
    mix.add_argument("--sample-rate", type=int, default=44_100)
    mix.add_argument("--bitrate", default="320k")
    mix.add_argument("--overwrite", action="store_true", help="Overwrite existing output and manifest")
    add_mix_quality_args(mix)
    mix.set_defaults(func=cmd_mix)

    analyze = sub.add_parser("analyze")
    analyze.add_argument("--input-dir", required=True)
    analyze.add_argument("--pattern", default="*.mp3")
    analyze.add_argument("--max-tracks", type=int, default=500)
    analyze.add_argument("--sample-rate", type=int, default=44_100)
    analyze.add_argument("--channels", type=int, default=2)
    analyze.add_argument("--cue-threshold-db", type=float, default=-50.0)
    analyze.add_argument("--silence-threshold-db", type=float, default=-80.0)
    analyze.add_argument("--cue-padding-seconds", type=float, default=0.25)
    analyze.add_argument("--json-output")
    analyze.add_argument("--overwrite", action="store_true", help="Overwrite existing --json-output file")
    analyze.set_defaults(func=cmd_analyze)

    generate = sub.add_parser("generate")
    generate.add_argument("--model-dir", required=True)
    generate.add_argument("--stable-audio-repo")
    add_prompt_args(generate)
    generate.add_argument("--hours", type=float)
    generate.add_argument("--minutes", type=float)
    generate.add_argument("--vram-gb", type=float)
    generate.add_argument("--track-seconds", default="auto")
    generate.add_argument("--crossfade", type=int, default=12)
    generate.add_argument("--steps", type=int, default=8)
    generate.add_argument(
        "--cfg-scale",
        type=float,
        default=None,
        help=(
            "Classifier-free guidance scale. Defaults to 2.0 on instrumental runs so "
            "negative prompts suppress vocal leaks (1.0 when --allow-vocals is set). "
            "Explicit --cfg-scale 1.0 bypasses negative prompts with a warning."
        ),
    )
    generate.add_argument(
        "--seed-base",
        type=int,
        default=60470000,
        help="Seed used by the first track; later tracks increment by one",
    )
    generate.add_argument("--bitrate", default="320k")
    generate.add_argument("--custom-style")
    generate.add_argument("--output", required=True)
    generate.add_argument("--overwrite", action="store_true", help="Overwrite existing master output and manifests")
    add_lora_args(generate)
    add_mix_quality_args(generate)
    generate.set_defaults(func=cmd_generate)

    large = sub.add_parser("large", help="Plan or run guarded Stable Audio 3 Large REST requests")
    large_sub = large.add_subparsers(dest="large_command", required=True)

    large_plan = large_sub.add_parser("plan", help="Preview a request without spending credits")
    add_large_request_args(large_plan)
    large_plan.add_argument(
        "--credits-per-job",
        type=float,
        default=None,
        help=(
            "Optional credit estimate override for preflight budgeting; defaults to the conservative "
            f"{REFERENCE_CREDITS}-credit ceiling (live Stability pricing lists "
            f"{PUBLISHED_REFERENCE_CREDITS} credits vs historical {REFERENCE_CREDITS} credits)."
        ),
    )
    large_plan.set_defaults(func=cmd_large_plan)

    large_generate = large_sub.add_parser("generate", help="Submit and download one paid Large request")
    add_large_request_args(large_generate)
    large_generate.add_argument("--output", required=True)
    large_generate.add_argument("--receipt")
    large_generate.add_argument("--confirmed-live-credits", type=int, required=True)
    large_generate.add_argument("--confirm-paid", action="store_true")
    large_generate.add_argument("--poll-interval", type=float, default=10)
    large_generate.add_argument("--request-timeout", type=float, default=120)
    large_generate.add_argument("--result-timeout", type=float, default=1800)
    large_generate.add_argument(
        "--max-result-retries",
        type=int,
        default=5,
        help="Bounded retries for safe result GETs only; paid submissions are never retried",
    )
    large_generate.add_argument("--overwrite", action="store_true")
    large_generate.set_defaults(func=cmd_large_generate)

    large_result = large_sub.add_parser(
        "result", help="Resume polling and download an existing paid Large generation"
    )
    large_result.add_argument("--generation-id", required=True)
    large_result.add_argument("--output", required=True)
    large_result.add_argument("--output-format", choices=["wav", "mp3"], default="wav")
    large_result.add_argument("--receipt")
    large_result.add_argument("--poll-interval", type=float, default=10)
    large_result.add_argument("--result-timeout", type=float, default=1800)
    large_result.add_argument(
        "--max-result-retries",
        type=int,
        default=5,
        help="Bounded retries for safe result GETs",
    )
    large_result.add_argument("--overwrite", action="store_true")
    large_result.set_defaults(func=cmd_large_result)

    lora_studio = sub.add_parser("lora-studio", help="Manage Underfit-powered Stable Audio 3 LoRA training")
    lora_sub = lora_studio.add_subparsers(dest="lora_studio_command", required=True)

    lora_status = lora_sub.add_parser("status")
    lora_status.add_argument("--root", default=str(DEFAULT_STUDIO_DIR))
    lora_status.add_argument("--adapters-dir", default=str(DEFAULT_ADAPTERS_DIR))
    lora_status.set_defaults(func=cmd_lora_studio_status)

    lora_install = lora_sub.add_parser("install")
    lora_install.add_argument("--root", default=str(DEFAULT_STUDIO_DIR))
    lora_install.add_argument("--update", action="store_true")
    lora_install.add_argument(
        "--run-underfit-install",
        action="store_true",
        help="Run Underfit's install.sh after cloning. This can download large model packs.",
    )
    lora_install.add_argument(
        "--with-setup",
        action="store_true",
        help="Allow Underfit's setup wizard to run after dependency sync. Requires accepted Hugging Face terms.",
    )
    lora_install.add_argument("--backend", choices=["sa3", "sat"], default="sa3")
    lora_install.set_defaults(func=cmd_lora_studio_install)

    lora_start = lora_sub.add_parser("start")
    lora_start.add_argument("--root", default=str(DEFAULT_STUDIO_DIR))
    lora_start.add_argument("--host", default="127.0.0.1")
    lora_start.add_argument("--port", type=int, default=8787)
    lora_start.add_argument("--state-dir", default=str(Path(".legends") / "lora-studio" / "state"))
    lora_start.add_argument("--models-dir")
    lora_start.set_defaults(func=cmd_lora_studio_start)

    lora_import = lora_sub.add_parser("import")
    lora_import.add_argument("source", help="Path to an Underfit .safetensors checkpoint")
    lora_import.add_argument("--name")
    lora_import.add_argument("--source-run")
    lora_import.add_argument("--adapters-dir", default=str(DEFAULT_ADAPTERS_DIR))
    lora_import.add_argument("--overwrite", action="store_true")
    lora_import.set_defaults(func=cmd_lora_studio_import)

    lora_list = lora_sub.add_parser("list-adapters")
    lora_list.add_argument("--adapters-dir", default=str(DEFAULT_ADAPTERS_DIR))
    lora_list.set_defaults(func=cmd_lora_studio_list_adapters)

    skill = sub.add_parser("skill", help="Inspect, validate, or install the bundled agent skill")
    skill_sub = skill.add_subparsers(dest="skill_command", required=True)

    skill_path = skill_sub.add_parser("path", help="Print the installed canonical skill path")
    skill_path.set_defaults(func=cmd_skill_path)

    skill_validate = skill_sub.add_parser("validate", help="Validate the bundled or supplied skill")
    skill_validate.add_argument("--path", help="Optional skill directory; defaults to the bundled skill")
    skill_validate.set_defaults(func=cmd_skill_validate)

    skill_install = skill_sub.add_parser("install", help="Install the bundled skill into an explicit target")
    skill_install.add_argument(
        "--target",
        required=True,
        help="Existing or new parent directory that should receive legends-stable-audio-3/",
    )
    skill_install.set_defaults(func=cmd_skill_install)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
