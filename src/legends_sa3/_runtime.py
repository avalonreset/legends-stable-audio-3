"""Shared runtime safety helpers for executable resolution and atomic JSON writes."""
from __future__ import annotations

import json
import os
import secrets
import sys
from pathlib import Path

from .hosted import reject_symlink_path


def resolve_executable(name: str) -> str | None:
    """Resolve an executable from explicit, trusted absolute PATH directories.

    Iterates explicit ``PATH`` entries directly without consulting CWD, skips
    empty, relative, traversal, and control-character entries, rejects resolved
    directories or symlinked binary targets inside CWD, and matches only
    ``.exe`` binaries on Windows (never ``.cmd``, ``.bat``, ``.vbs``, or
    ``.ps1`` wrappers). Legitimate package-manager symlinks and NTFS junctions
    (Homebrew, WinGet, Scoop, Nix, Linux ``/bin``, macOS ``/var``) are allowed
    when their resolved targets stay outside CWD.
    """
    is_windows = sys.platform == "win32"
    if (
        not isinstance(name, str)
        or not name
        or any(ch in name for ch in ("\x00", "\r", "\n"))
        or os.sep in name
        or (os.altsep and os.altsep in name)
        or (is_windows and "\\" in name)
        or Path(name).name != name
    ):
        return None

    if is_windows:
        lowered = name.lower()
        if "." in lowered and not lowered.endswith(".exe"):
            return None
        target_name = name if lowered.endswith(".exe") else f"{name}.exe"
    else:
        target_name = name

    cwd_norms: set[str] = set()
    try:
        cwd_norms.add(os.path.normcase(str(Path.cwd().resolve())))
    except (OSError, RuntimeError):
        pass
    try:
        cwd_norms.add(os.path.normcase(os.path.abspath(os.getcwd())))
    except OSError:
        pass

    raw_path = os.environ.get("PATH", "")
    for raw_entry in raw_path.split(os.pathsep):
        if any(ch in raw_entry for ch in ("\x00", "\r", "\n")):
            continue
        entry = raw_entry.strip()
        if is_windows:
            entry = entry.strip('"').strip()
        if not entry or entry in (".", "..", os.curdir, os.pardir):
            continue
        entry_path = Path(entry)
        if not entry_path.is_absolute() or ".." in entry_path.parts:
            continue
        try:
            entry_abs = os.path.normcase(os.path.abspath(entry))
        except (OSError, ValueError):
            continue
        if entry_abs in cwd_norms:
            continue
        try:
            resolved_dir = entry_path.resolve()
            if not resolved_dir.is_dir():
                continue
        except (OSError, RuntimeError):
            continue
        resolved_dir_norm = os.path.normcase(str(resolved_dir))
        if resolved_dir_norm in cwd_norms:
            continue
        candidate = resolved_dir / target_name
        try:
            if not candidate.is_file():
                continue
            resolved_candidate = candidate.resolve()
            if not resolved_candidate.is_file():
                continue
        except (OSError, RuntimeError):
            continue
        resolved_parent_norm = os.path.normcase(str(resolved_candidate.parent))
        if resolved_parent_norm in cwd_norms:
            continue
        if is_windows:
            if (
                candidate.suffix.lower() != ".exe"
                or resolved_candidate.suffix.lower() != ".exe"
            ):
                continue
            return str(candidate)
        if os.access(resolved_candidate, os.X_OK):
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
