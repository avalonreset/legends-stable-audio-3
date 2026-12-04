from __future__ import annotations

import hashlib
import json
import math
import mimetypes
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

API_BASE = "https://api.stability.ai/v2beta/audio"
MODEL = "stable-audio-3"
REFERENCE_CREDITS = 26
CONSERVATIVE_REFERENCE_CREDITS = REFERENCE_CREDITS
PUBLISHED_REFERENCE_CREDITS = 8
PRICING_VERIFIED_DATE = "2026-12-03"
CREDIT_DISCREPANCY_WARNING = (
    "Stability AI live pricing (platform.stability.ai/pricing, llms.txt, v2beta API "
    f"reference, Stability Docs MCP, and live {PRICING_VERIFIED_DATE} canary balance-delta "
    f"verification) confirms {PUBLISHED_REFERENCE_CREDITS} credits ($0.08) per successful "
    "Stable Audio 3 generation, while earlier v2beta references listed "
    f"{CONSERVATIVE_REFERENCE_CREDITS} credits ($0.26). Preflight estimators default to the "
    f"conservative {CONSERVATIVE_REFERENCE_CREDITS}-credit ceiling (override with "
    f"--credits-per-job {PUBLISHED_REFERENCE_CREDITS}) so budgets never silently underestimate "
    "spend. Note: GET /v2beta/audio/results/{id} returns no billing headers, "
    "GET /v1/user/balance has ~30-45s eventual-consistency lag after completion, and repeated "
    "result GETs return bit-exact identical PCM audio with a freshly signed C2PA JUMBF chunk "
    "per download (container SHA-256 changes per GET)."
)
OPERATIONS = ("text-to-audio", "audio-to-audio", "inpaint")
GENERATION_ID = re.compile(r"^[A-Za-z0-9_-]+$")
RETRYABLE_RESULT_STATUS = {429, 500, 502, 503, 504}
MAX_UPLOAD_BYTES = 100 * 1024 * 1024
MAX_JSON_RESPONSE_BYTES = 1 * 1024 * 1024
MAX_AUDIO_RESPONSE_BYTES = 250 * 1024 * 1024
_MACOS_SYSTEM_SYMLINKS = {Path("/var"), Path("/tmp"), Path("/etc")}
_IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003
_IO_REPARSE_TAG_SYMLINK = 0xA000000C
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_BILLING_HEADER_RE = re.compile(
    r"^(?:x-)?(?:stability-)?(?:billed-|used-|remaining-|cost-)?credits?(?:-[a-z0-9-]+)?$"
)
_PRIMARY_BILLED_CREDIT_HEADERS = (
    "x-credits-used",
    "x-credits-billed",
    "credits-used",
    "credits-billed",
    "x-billed-credits",
    "billed-credits",
    "x-stability-credits-used",
    "stability-credits-used",
    "x-cost-credits",
    "content-cost",
)


class HostedAPIError(RuntimeError):
    pass


def _is_symlink_or_junction(path: Path) -> bool:
    """Return True if path is a symlink or Windows NTFS directory junction.

    Checks ``Path.is_symlink()`` and Python 3.12+ ``os.path.isjunction()``, with an
    ``os.lstat()`` reparse-point fallback for Windows Python 3.11 that avoids
    false positives on OneDrive/cloud placeholders (for example tag ``0x9000001A``).
    """
    try:
        if path.is_symlink():
            return True
    except OSError:
        return False
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None:
        try:
            if isjunction(path):
                return True
        except OSError:
            pass
        return False
    if sys.platform != "win32":
        return False
    try:
        st = os.lstat(path)
    except OSError:
        return False
    reparse_tag = getattr(st, "st_reparse_tag", 0)
    if reparse_tag in (_IO_REPARSE_TAG_MOUNT_POINT, _IO_REPARSE_TAG_SYMLINK):
        return True
    file_attrs = getattr(st, "st_file_attributes", 0)
    return reparse_tag == 0 and bool(file_attrs & _FILE_ATTRIBUTE_REPARSE_POINT)


def _check_symlink_or_junction_chain(candidate: Path, *, original: Path, label: str) -> None:
    if _is_symlink_or_junction(candidate):
        raise ValueError(f"Refusing symlinked or junctioned {label}: {original}")
    current = candidate.parent
    while True:
        if _is_symlink_or_junction(current):
            if sys.platform == "darwin" and current in _MACOS_SYSTEM_SYMLINKS:
                break
            raise ValueError(
                f"Refusing symlinked or junctioned parent directory for {label}: {current}"
            )
        if current.parent == current:
            break
        current = current.parent


def _check_anchored_chain(candidate: Path, *, original: Path, label: str) -> None:
    if candidate.is_absolute():
        anchored = candidate
    elif candidate.drive:
        _check_symlink_or_junction_chain(candidate, original=original, label=label)
        anchored = Path(os.path.abspath(candidate))
    else:
        anchored = Path(os.getcwd()) / candidate
    _check_symlink_or_junction_chain(anchored, original=original, label=label)
    if ".." in anchored.parts:
        normalized = Path(os.path.normpath(anchored))
        if normalized != anchored:
            _check_symlink_or_junction_chain(normalized, original=original, label=label)


def reject_symlink_path(path: Path, label: str = "path") -> None:
    """Refuse symlinked or junctioned files and non-system parent directories before resolving."""
    expanded = path.expanduser()
    if expanded != path:
        _check_anchored_chain(Path(os.getcwd()) / path, original=path, label=label)
    _check_anchored_chain(expanded, original=path, label=label)


def _safe_multipart_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", Path(name).name)
    return cleaned or "audio.bin"


def _read_bounded(stream, max_bytes: int) -> bytes:
    try:
        payload = stream.read(max_bytes + 1)
    except TypeError:
        payload = stream.read()
    if len(payload) > max_bytes:
        raise HostedAPIError(
            f"Stability API response exceeded maximum size ({max_bytes} bytes)"
        )
    return payload


class _RejectRedirects(urllib.request.HTTPRedirectHandler):
    """Keep bearer credentials on the fixed Stability API origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        raise HostedAPIError(
            f"Refusing Stability API redirect ({code}) from {req.full_url} to {newurl}"
        )


def _open_url(request: urllib.request.Request, *, timeout: float):
    return urllib.request.build_opener(_RejectRedirects()).open(request, timeout=timeout)


def _finite_real(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def _integer(name: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    return value


@dataclass(frozen=True)
class LargeRequest:
    operation: str
    prompt: str
    duration: float = 380
    seed: int = 0
    steps: int = 8
    cfg_scale: float = 1.0
    output_format: str = "wav"
    audio: Path | None = None
    strength: float = 1.0
    mask_start: float = 30
    mask_end: float | None = None

    def validate(self) -> None:
        if self.operation not in OPERATIONS:
            raise ValueError(f"operation must be one of: {', '.join(OPERATIONS)}")
        if not self.prompt.strip() or len(self.prompt) > 10_000:
            raise ValueError("prompt must contain 1-10000 characters")
        duration = _finite_real("duration", self.duration)
        seed = _integer("seed", self.seed)
        steps = _integer("steps", self.steps)
        cfg_scale = _finite_real("cfg_scale", self.cfg_scale)
        if not 1 <= duration <= 380:
            raise ValueError("duration must be between 1 and 380 seconds")
        if not 0 <= seed <= 4_294_967_294:
            raise ValueError("seed must be between 0 and 4294967294")
        if not 4 <= steps <= 8:
            raise ValueError("steps must be between 4 and 8")
        if not 1 <= cfg_scale <= 25:
            raise ValueError("cfg_scale must be between 1 and 25")
        if self.output_format not in {"mp3", "wav"}:
            raise ValueError("output_format must be mp3 or wav")
        if self.operation == "text-to-audio":
            if self.audio is not None:
                raise ValueError("text-to-audio does not accept --audio")
            return
        if self.audio is None:
            raise ValueError(f"{self.operation} requires --audio")
        reject_symlink_path(self.audio, "audio input")
        audio_path = self.audio.expanduser()
        if not audio_path.is_file():
            raise ValueError(f"audio file does not exist: {self.audio}")
        if audio_path.suffix.lower() not in {".mp3", ".wav"}:
            raise ValueError("audio must be an mp3 or wav file")
        if audio_path.stat().st_size > MAX_UPLOAD_BYTES:
            raise ValueError("audio must not exceed 100 MiB")
        if self.operation == "audio-to-audio":
            strength = _finite_real("strength", self.strength)
            if not 0 <= strength <= 1:
                raise ValueError("strength must be between 0 and 1")
        if self.operation == "inpaint":
            mask_end = self.duration if self.mask_end is None else self.mask_end
            mask_start = _finite_real("mask_start", self.mask_start)
            mask_end = _finite_real("mask_end", mask_end)
            if not 0 <= mask_start < mask_end <= duration:
                raise ValueError("inpaint mask must satisfy 0 <= start < end <= duration")

    @property
    def endpoint(self) -> str:
        return f"{API_BASE}/stable-audio/{self.operation}"

    def form_fields(self) -> dict[str, str]:
        self.validate()
        fields = {
            "prompt": self.prompt,
            "model": MODEL,
            "duration": str(self.duration),
            "seed": str(self.seed),
            "steps": str(self.steps),
            "cfg_scale": str(self.cfg_scale),
            "output_format": self.output_format,
        }
        if self.operation == "audio-to-audio":
            fields["strength"] = str(self.strength)
        elif self.operation == "inpaint":
            fields["mask_start"] = str(self.mask_start)
            fields["mask_end"] = str(self.duration if self.mask_end is None else self.mask_end)
        return fields

    def public_plan(self, *, credits_per_job: float | None = None) -> dict[str, object]:
        fields = self.form_fields()
        if credits_per_job is None:
            estimated_credits: int | float = REFERENCE_CREDITS
        else:
            numeric = _finite_real("credits_per_job", credits_per_job)
            if numeric <= 0:
                raise ValueError("credits_per_job must be greater than zero")
            estimated_credits = int(numeric) if numeric.is_integer() else numeric
        return {
            "surface": "large-rest",
            "operation": self.operation,
            "endpoint": self.endpoint,
            "model": MODEL,
            "request": fields,
            "audio_file": self.audio.name if self.audio else None,
            "response": "202 generation id; poll /v2beta/audio/results/{id}",
            "reference_credits": REFERENCE_CREDITS,
            "estimated_credits": estimated_credits,
            "published_reference_credits": PUBLISHED_REFERENCE_CREDITS,
            "conservative_reference_credits": CONSERVATIVE_REFERENCE_CREDITS,
            "credit_estimate_range": {
                "low": PUBLISHED_REFERENCE_CREDITS,
                "high": CONSERVATIVE_REFERENCE_CREDITS,
            },
            "pricing_verified_date": PRICING_VERIFIED_DATE,
            "cost_warning": CREDIT_DISCREPANCY_WARNING,
        }


def _encode_multipart(request: LargeRequest) -> tuple[bytes, str]:
    boundary = f"----legends-sa3-{secrets.token_hex(12)}"
    body = bytearray()
    for name, value in request.form_fields().items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        body.extend(value.encode("utf-8"))
        body.extend(b"\r\n")
    if request.audio:
        reject_symlink_path(request.audio, "audio input")
        audio_path = request.audio.expanduser()
        safe_name = _safe_multipart_filename(audio_path.name)
        mime = mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(
            f'Content-Disposition: form-data; name="audio"; filename="{safe_name}"\r\n'.encode()
        )
        body.extend(f"Content-Type: {mime}\r\n\r\n".encode())
        body.extend(audio_path.read_bytes())
        body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())
    return bytes(body), f"multipart/form-data; boundary={boundary}"


def _normalize_api_key(api_key: str) -> str:
    if not isinstance(api_key, str):
        raise ValueError("STABILITY_API_KEY is required")
    cleaned = api_key.strip()
    if not cleaned:
        raise ValueError("STABILITY_API_KEY is required")
    if not cleaned.isascii() or any(ord(ch) <= 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError(
            "STABILITY_API_KEY contains invalid whitespace, control, or non-ASCII characters"
        )
    return cleaned


def _scrub_secret(text: str, secret: str | None) -> str:
    if secret and secret in text:
        return text.replace(secret, "[REDACTED]")
    return text


def _api_error(error: urllib.error.HTTPError, *, secret: str | None = None) -> HostedAPIError:
    payload = _read_bounded(error, MAX_JSON_RESPONSE_BYTES).decode("utf-8", errors="replace")
    sanitized = _scrub_secret(payload, secret)
    return HostedAPIError(f"Stability API HTTP {error.code}: {sanitized[:1000]}")


def _network_error(
    error: BaseException,
    *,
    submission: bool,
    secret: str | None = None,
) -> HostedAPIError:
    if submission:
        guidance = (
            "The submission outcome is unknown. Do not blindly submit again: check the "
            "Stability account/job history first to avoid a duplicate paid generation."
        )
    else:
        guidance = "The paid job can be polled again with its existing generation id."
    detail = _scrub_secret(str(error), secret)
    return HostedAPIError(f"Stability API network error: {detail}. {guidance}")


def _header_get_ci(headers: object, name: str) -> str | None:
    if headers is None:
        return None
    target = name.lower()
    items = headers.items() if hasattr(headers, "items") else ()
    for key, value in items:
        if str(key).lower() == target:
            return str(value)
    return None


def extract_billing_headers(headers: object) -> tuple[str | None, dict[str, str]]:
    """Extract billed-credit and balance headers case-insensitively when returned by the API."""
    if headers is None or not hasattr(headers, "items"):
        return None, {}
    billing_headers: dict[str, str] = {}
    for key, value in headers.items():
        lowered = str(key).strip().lower()
        if lowered == "content-cost" or _BILLING_HEADER_RE.fullmatch(lowered):
            cleaned = str(value).strip()
            if cleaned:
                billing_headers[lowered] = cleaned
    billed_credits: str | None = None
    for candidate in _PRIMARY_BILLED_CREDIT_HEADERS:
        if candidate in billing_headers:
            billed_credits = billing_headers[candidate]
            break
    if billed_credits is None and billing_headers:
        non_balance = [
            value
            for key, value in billing_headers.items()
            if "remaining" not in key and "balance" not in key
        ]
        if len(non_balance) == 1:
            billed_credits = non_balance[0]
    return billed_credits, billing_headers


def _safe_generation_id(generation_id: str) -> str:
    generation_id = generation_id.strip()
    if not generation_id or not GENERATION_ID.fullmatch(generation_id):
        raise ValueError("generation_id must contain only letters, numbers, hyphens, or underscores")
    return generation_id


def _audio_payload_error(payload: bytes, content_type: str, output_format: str) -> str | None:
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type and media_type not in {"audio/wav", "audio/x-wav", "audio/mpeg", "application/octet-stream"}:
        return f"unexpected Content-Type {content_type!r}"
    if output_format == "wav":
        if len(payload) < 12 or payload[:4] != b"RIFF" or payload[8:12] != b"WAVE":
            return "response is not a RIFF/WAVE payload"
    elif not (payload.startswith(b"ID3") or (len(payload) >= 2 and payload[0] == 0xFF and payload[1] & 0xE0 == 0xE0)):
        return "response is not a recognizable MP3 payload"
    return None


def submit_large(request: LargeRequest, api_key: str, *, timeout: float = 120) -> str:
    cleaned_key = _normalize_api_key(api_key)
    timeout = _finite_real("timeout", timeout)
    if timeout <= 0:
        raise ValueError("timeout must be greater than zero")
    body, content_type = _encode_multipart(request)
    http_request = urllib.request.Request(
        request.endpoint,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {cleaned_key}",
            "Accept": "application/json",
            "Content-Type": content_type,
        },
    )
    try:
        with _open_url(http_request, timeout=timeout) as response:
            status = response.getcode()
            raw_payload = _read_bounded(response, MAX_JSON_RESPONSE_BYTES)
            response_content_type = response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as error:
        raise _api_error(error, secret=cleaned_key) from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise _network_error(error, submission=True, secret=cleaned_key) from error
    if status != 202:
        snippet = _scrub_secret(repr(raw_payload[:1000]), cleaned_key)
        raise HostedAPIError(f"Unexpected submission status {status}: {snippet}")
    media_type = response_content_type.split(";", 1)[0].strip().lower()
    if media_type not in {"application/json", "application/problem+json"}:
        raise HostedAPIError(
            f"Stability API submission returned unexpected Content-Type {response_content_type!r}"
        )
    try:
        payload = json.loads(raw_payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise HostedAPIError("Stability API submission returned invalid JSON") from error
    if not isinstance(payload, dict):
        raise HostedAPIError("Stability API submission JSON must be an object")
    generation_id = payload.get("id")
    if not isinstance(generation_id, str) or not generation_id:
        safe_payload = _scrub_secret(str(payload), cleaned_key)
        raise HostedAPIError(f"Stability API did not return a generation id: {safe_payload}")
    return _safe_generation_id(generation_id)


def poll_large_result(
    generation_id: str,
    api_key: str,
    output: Path,
    *,
    output_format: str,
    poll_interval: float = 10,
    timeout: float = 1800,
    max_retries: int = 5,
    overwrite: bool = False,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, object]:
    cleaned_key = _normalize_api_key(api_key)
    if output_format not in {"mp3", "wav"}:
        raise ValueError("output_format must be mp3 or wav")
    generation_id = _safe_generation_id(generation_id)
    poll_interval = _finite_real("poll_interval", poll_interval)
    timeout = _finite_real("timeout", timeout)
    max_retries = _integer("max_retries", max_retries)
    if poll_interval < 0:
        raise ValueError("poll_interval must be zero or greater")
    if timeout <= 0:
        raise ValueError("timeout must be greater than zero")
    if max_retries < 0:
        raise ValueError("max_retries must be zero or greater")
    raw_output = output
    reject_symlink_path(raw_output, "output path")
    output = raw_output.expanduser().resolve()
    if output.suffix.lower() != f".{output_format}":
        raise ValueError(f"output path must end in .{output_format}")
    if output.exists() and not overwrite:
        raise FileExistsError(f"Refusing to overwrite existing output without --overwrite: {output}")
    deadline = time.monotonic() + timeout
    # The result endpoint accepts audio/*, not format-specific audio MIME types.
    # The submitted output_format determines encoding; validate returned bytes below.
    accept = "audio/*"
    endpoint = f"{API_BASE}/results/{generation_id}"
    consecutive_retries = 0
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"Stable Audio generation {generation_id} did not finish in {timeout}s")
        http_request = urllib.request.Request(
            endpoint,
            method="GET",
            headers={"Authorization": f"Bearer {cleaned_key}", "Accept": accept},
        )
        try:
            with _open_url(http_request, timeout=min(120, remaining)) as response:
                status = response.getcode()
                payload = _read_bounded(response, MAX_AUDIO_RESPONSE_BYTES)
                headers = response.headers
        except urllib.error.HTTPError as error:
            if error.code not in RETRYABLE_RESULT_STATUS or consecutive_retries >= max_retries:
                raise _api_error(error, secret=cleaned_key) from error
            headers = error.headers or {}
            retry_after = headers.get("Retry-After", "")
            try:
                delay = max(0.0, float(retry_after))
            except (TypeError, ValueError):
                delay = min(60.0, max(1.0, poll_interval) * (2**consecutive_retries))
            consecutive_retries += 1
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    f"Stable Audio generation {generation_id} did not finish in {timeout}s"
                )
            sleep(min(delay, remaining))
            continue
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            if consecutive_retries >= max_retries:
                raise _network_error(error, submission=False, secret=cleaned_key) from error
            delay = min(60.0, max(1.0, poll_interval) * (2**consecutive_retries))
            consecutive_retries += 1
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    f"Stable Audio generation {generation_id} did not finish in {timeout}s"
                ) from error
            sleep(min(delay, remaining))
            continue
        consecutive_retries = 0
        if status == 202:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    f"Stable Audio generation {generation_id} did not finish in {timeout}s"
                )
            sleep(min(poll_interval, remaining))
            continue
        if status != 200:
            snippet = _scrub_secret(repr(payload[:1000]), cleaned_key)
            raise HostedAPIError(f"Unexpected result status {status}: {snippet}")
        content_type = _header_get_ci(headers, "Content-Type") or ""
        payload_error = _audio_payload_error(payload, content_type, output_format)
        if payload_error:
            raise HostedAPIError(f"Stable Audio result validation failed: {payload_error}")
        reject_symlink_path(raw_output, "output path")
        reject_symlink_path(output, "output path")
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_name(f".{output.name}.{secrets.token_hex(6)}.tmp")
        try:
            with temporary.open("wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            reject_symlink_path(raw_output, "output path")
            reject_symlink_path(output, "output path")
            if output.exists() and not overwrite:
                raise FileExistsError(
                    f"Refusing to overwrite output created while polling without --overwrite: {output}"
                )
            os.replace(temporary, output)
        finally:
            temporary.unlink(missing_ok=True)
        billed_credits, billing_headers = extract_billing_headers(headers)
        return {
            "generation_id": generation_id,
            "result_endpoint": endpoint,
            "output": output.name,
            "output_format": output_format,
            "bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "seed": _header_get_ci(headers, "seed"),
            "finish_reason": _header_get_ci(headers, "finish-reason"),
            "request_id": _header_get_ci(headers, "x-request-id"),
            "billed_credits": billed_credits,
            "billing_headers": billing_headers,
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }


def write_public_receipt(
    path: Path,
    request: LargeRequest,
    result: dict[str, object],
    *,
    confirmed_live_credits: int,
    overwrite: bool = False,
) -> Path:
    if confirmed_live_credits <= 0:
        raise ValueError("confirmed_live_credits must be greater than zero")
    receipt = request.public_plan(credits_per_job=confirmed_live_credits)
    receipt["confirmed_live_credits"] = confirmed_live_credits
    if result.get("billed_credits") is not None:
        receipt["billed_credits"] = result["billed_credits"]
    public_result = dict(result)
    if "output" in public_result:
        public_result["output"] = Path(str(public_result["output"])).name
    receipt["result"] = public_result
    return _write_receipt(path, receipt, overwrite=overwrite)


def write_submission_receipt(
    path: Path,
    request: LargeRequest,
    generation_id: str,
    *,
    confirmed_live_credits: int,
    output_file: str,
    overwrite: bool = False,
) -> Path:
    if confirmed_live_credits <= 0:
        raise ValueError("confirmed_live_credits must be greater than zero")
    receipt = request.public_plan(credits_per_job=confirmed_live_credits)
    receipt["confirmed_live_credits"] = confirmed_live_credits
    receipt["status"] = "submitted"
    receipt["generation_id"] = _safe_generation_id(generation_id)
    receipt["output_file"] = Path(output_file).name
    receipt["submitted_at"] = datetime.now(timezone.utc).isoformat()
    receipt["resume"] = "legends-sa3 large result --generation-id <id> ..."
    return _write_receipt(path, receipt, overwrite=overwrite)


def write_recovery_receipt(
    path: Path,
    result: dict[str, object],
    *,
    overwrite: bool = False,
) -> Path:
    public_result = dict(result)
    if "output" in public_result:
        public_result["output"] = Path(str(public_result["output"])).name
    receipt = {
        "surface": "large-rest",
        "operation": "result-recovery",
        "result": public_result,
        "claim_boundary": "Recovered an existing generation; no new paid submission was made.",
    }
    if result.get("billed_credits") is not None:
        receipt["billed_credits"] = result["billed_credits"]
    return _write_receipt(path, receipt, overwrite=overwrite)


def _write_receipt(path: Path, receipt: dict[str, object], *, overwrite: bool) -> Path:
    raw_path = path
    reject_symlink_path(raw_path, "receipt path")
    path = raw_path.expanduser().resolve()
    if path.exists() and not overwrite:
        raise FileExistsError(f"Refusing to overwrite existing receipt without --overwrite: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(receipt, indent=2) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        reject_symlink_path(raw_path, "receipt path")
        reject_symlink_path(path, "receipt path")
        if path.exists() and not overwrite:
            raise FileExistsError(
                f"Refusing to overwrite receipt created concurrently without --overwrite: {path}"
            )
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path
