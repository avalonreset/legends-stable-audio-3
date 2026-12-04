"""Shared runtime safety helpers for executable resolution and atomic JSON writes."""
from __future__ import annotations

import json
import os
import secrets
import sys
from pathlib import Path

from .hosted import _is_symlink_or_junction, reject_symlink_path


def resolve_executable(name: str) -> str | None:
    """Resolve an executable from explicit, trusted absolute PATH directories.

    Iterates explicit ``PATH`` entries directly without consulting CWD, skips
    empty/relative/symlink/junction directories, skips ``Path.cwd().resolve()``
    on Windows even if listed on ``PATH``, and matches only ``.exe`` binaries on
    Windows (never ``.cmd``, ``.bat``, ``.vbs``, or ``.ps1`` wrappers).
    """
    if (
        not isinstance(name, str)
        or not name
        or os.sep in name
        or (os.altsep and os.altsep in name)
        or Path(name).name != name
    ):
        return None

    is_windows = sys.platform == "win32"
    if is_windows:
        lowered = name.lower()
        if "." in lowered and not lowered.endswith(".exe"):
            return None
        target_name = name if lowered.endswith(".exe") else f"{name}.exe"
        try:
            cwd_resolved = os.path.normcase(str(Path.cwd().resolve()))
        except OSError:
            cwd_resolved = None
        try:
            cwd_abs = os.path.normcase(os.path.abspath(os.getcwd()))
        except OSError:
            cwd_abs = None
    else:
        target_name = name
        cwd_resolved = None
        cwd_abs = None

    raw_path = os.environ.get("PATH", "")
    for raw_entry in raw_path.split(os.pathsep):
        entry = raw_entry.strip()
        if is_windows:
            entry = entry.strip('"').strip()
        if not entry or entry in (".", "..", os.curdir, os.pardir):
            continue
        entry_path = Path(entry)
        if not entry_path.is_absolute() or ".." in entry_path.parts:
            continue
        if is_windows:
            try:
                reject_symlink_path(entry_path, "PATH directory")
            except ValueError:
                continue
            entry_abs = os.path.normcase(os.path.abspath(entry))
            if cwd_abs is not None and entry_abs == cwd_abs:
                continue
        elif _is_symlink_or_junction(entry_path):
            continue
        try:
            if not entry_path.is_dir():
                continue
            resolved_dir = entry_path.resolve()
        except OSError:
            continue
        if is_windows:
            resolved_norm = os.path.normcase(str(resolved_dir))
            if (cwd_resolved is not None and resolved_norm == cwd_resolved) or (
                cwd_abs is not None and resolved_norm == cwd_abs
            ):
                continue
        candidate = resolved_dir / target_name
        try:
            if not candidate.is_file():
                continue
        except OSError:
            continue
        if is_windows:
            if candidate.suffix.lower() != ".exe":
                continue
            return str(candidate)
        if os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def require_executable(name: str, *, message: str | None = None) -> str:
    """Resolve an executable from trusted PATH entries or raise FileNotFoundError."""
    resolved = resolve_executable(name)
    if resolved is None:
        raise FileNotFoundError(
            message
            or f"Required executable {name!r} was not found in trusted absolute PATH directories."
        )
    return resolved


def write_json_atomic(
    path: Path,
    data: object,
    *,
    overwrite: bool,
    label: str = "JSON output",
) -> Path:
    """Write JSON atomically via temp file + fsync + overwrite-checked os.replace."""
    raw_path = path
    reject_symlink_path(raw_path, label)
    resolved = raw_path.expanduser().resolve()
    if resolved.exists() and not overwrite:
        raise FileExistsError(
            f"Refusing to overwrite existing {label} without --overwrite: {resolved}"
        )
    resolved.parent.mkdir(parents=True, exist_ok=True)
    temporary = resolved.with_name(f".{resolved.name}.{secrets.token_hex(6)}.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(data, indent=2) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        reject_symlink_path(raw_path, label)
        reject_symlink_path(resolved, label)
        if resolved.exists() and not overwrite:
            raise FileExistsError(
                f"Refusing to overwrite {label} created concurrently without --overwrite: {resolved}"
            )
        os.replace(temporary, resolved)
    finally:
        temporary.unlink(missing_ok=True)
    return resolved
