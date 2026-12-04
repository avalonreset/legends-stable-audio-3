from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
import sys
import warnings
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ._runtime import resolve_executable, write_json_atomic
from .hosted import _is_symlink_or_junction, reject_symlink_path

UNDERFIT_REPO_URL = "https://github.com/dada-bots/underfit"
UNDERFIT_COMMIT = "3cb098f6b402940a09bf950c934d8b2a1e250f9f"
UNDERFIT_LICENSE = "MIT"
UNDERFIT_LICENSE_SHA256 = "073a815ba79b8f629ef29f6a0699c14233fe18ae40daea8245941bb410bc8a09"
UNDERFIT_BACKENDS = ("sa3", "sat")
MAX_UNDERFIT_LICENSE_BYTES = 65_536
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
DEFAULT_STUDIO_DIR = Path(".legends") / "lora-studio" / "underfit"
DEFAULT_ADAPTERS_DIR = Path(".legends") / "adapters"


@dataclass(frozen=True)
class AdapterImport:
    adapter_path: Path
    manifest_path: Path
    sha256: str


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def slugify_adapter_name(value: str) -> str:
    cleaned = []
    previous_dash = False
    for char in value.lower():
        if char.isalnum():
            cleaned.append(char)
            previous_dash = False
        elif not previous_dash:
            cleaned.append("-")
            previous_dash = True
    slug = "".join(cleaned).strip("-")
    return slug or "adapter"


def default_adapter_name(source: Path) -> str:
    name = source.stem
    if name.isdigit() and source.parent.name:
        name = f"{source.parent.name}-{name}"
    return slugify_adapter_name(name)


def _is_loopback_host(host: str) -> bool:
    normalized = host.strip().lower().strip("[]")
    return normalized in _LOOPBACK_HOSTS


def ensure_git_available() -> str:
    git = resolve_executable("git")
    if git is None:
        raise RuntimeError(
            "git is required to install Underfit. Install git and rerun lora-studio install."
        )
    return git


def ensure_bash_available() -> str:
    bash = resolve_executable("bash")
    if bash is None:
        raise RuntimeError(
            "Underfit ships Linux shell scripts. Install Git Bash, use WSL/Linux, or use the Pinokio wrapper, "
            "then rerun the command."
        )
    return bash


def normalize_git_url(value: str) -> str:
    normalized = value.strip().replace("\\", "/").rstrip("/")
    if normalized.lower().endswith(".git"):
        normalized = normalized[:-4]
    return normalized.lower()


def git_text(root: Path, *args: str) -> str:
    git = ensure_git_available()
    result = subprocess.run(
        [git, "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _git_has_head(root: Path, git: str) -> bool:
    result = subprocess.run(
        [git, "-C", str(root), "rev-parse", "--verify", "HEAD"],
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def _verify_underfit_origin(root: Path) -> None:
    origin = git_text(root, "remote", "get-url", "origin")
    if normalize_git_url(origin) != normalize_git_url(UNDERFIT_REPO_URL):
        raise RuntimeError(f"Unexpected Underfit origin: {origin}")


def _verify_underfit_worktree(
    root: Path,
    *,
    allow_crlf: bool,
    message: str | None = None,
) -> None:
    git = ensure_git_available()
    command = [git, "-C", str(root), "-c", "core.autocrlf=false", "diff"]
    if allow_crlf:
        command.append("--ignore-cr-at-eol")
    command.extend(["--quiet", "HEAD", "--"])
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode == 0:
        return
    if result.returncode == 1:
        if not allow_crlf:
            crlf_only = subprocess.run(
                [
                    git,
                    "-C",
                    str(root),
                    "-c",
                    "core.autocrlf=false",
                    "diff",
                    "--ignore-cr-at-eol",
                    "--quiet",
                    "HEAD",
                    "--",
                ],
                capture_output=True,
                text=True,
            )
            if crlf_only.returncode == 0:
                raise RuntimeError(
                    "Underfit tracked files have CRLF line endings on disk; "
                    "re-run `legends-sa3 lora-studio install --update` to normalize to pure LF."
                )
        raise RuntimeError(
            message
            or "Underfit checkout has local modifications to tracked files; "
            "refusing to trust or execute modified scripts."
        )
    detail = (result.stderr or result.stdout).strip()
    raise RuntimeError(f"Failed to verify Underfit working tree integrity: {detail}")


def clone_or_update_underfit(
    *,
    root: Path,
    update: bool = False,
) -> Path:
    git = ensure_git_available()
    reject_symlink_path(root, "Underfit root directory")
    root = root.expanduser()
    git_dir = root / ".git"
    if _is_symlink_or_junction(git_dir):
        raise ValueError(f"Refusing symlinked or junctioned Underfit git metadata: {git_dir}")
    root.parent.mkdir(parents=True, exist_ok=True)
    if git_dir.exists():
        if not update:
            verify_underfit_checkout(root)
            return root
        has_head = _git_has_head(root, git)
        if has_head:
            _verify_underfit_origin(root)
            _verify_underfit_worktree(
                root,
                allow_crlf=True,
                message="Refusing to update an Underfit checkout with local changes.",
            )
        else:
            unexpected = [entry for entry in root.iterdir() if entry.name != ".git"]
            if unexpected:
                raise RuntimeError(
                    f"Refusing to recover interrupted Underfit checkout with unexpected files: {root}"
                )
            try:
                _verify_underfit_origin(root)
            except subprocess.CalledProcessError:
                subprocess.run(
                    [git, "-C", str(root), "remote", "add", "origin", UNDERFIT_REPO_URL],
                    check=True,
                )
        subprocess.run([git, "-C", str(root), "config", "core.autocrlf", "false"], check=True)
        subprocess.run(
            [
                git,
                "-C",
                str(root),
                "-c",
                "core.autocrlf=false",
                "fetch",
                "--depth",
                "1",
                "origin",
                UNDERFIT_COMMIT,
            ],
            check=True,
        )
        subprocess.run(
            [
                git,
                "-C",
                str(root),
                "-c",
                "core.autocrlf=false",
                "checkout",
                "--force",
                "--detach",
                "FETCH_HEAD",
            ],
            check=True,
        )
        index_path = git_dir / "index"
        if _is_symlink_or_junction(index_path):
            raise ValueError(f"Refusing symlinked or junctioned Underfit git index: {index_path}")
        index_path.unlink(missing_ok=True)
        subprocess.run(
            [
                git,
                "-C",
                str(root),
                "-c",
                "core.autocrlf=false",
                "reset",
                "--hard",
                "HEAD",
            ],
            check=True,
        )
        verify_underfit_checkout(root, allow_crlf=False)
    elif root.exists() and any(root.iterdir()):
        raise FileExistsError(f"Underfit root exists and is not an empty git checkout: {root}")
    else:
        root.mkdir(parents=True, exist_ok=True)
        subprocess.run([git, "-C", str(root), "init"], check=True)
        subprocess.run([git, "-C", str(root), "config", "core.autocrlf", "false"], check=True)
        subprocess.run(
            [git, "-C", str(root), "remote", "add", "origin", UNDERFIT_REPO_URL],
            check=True,
        )
        subprocess.run(
            [
                git,
                "-C",
                str(root),
                "-c",
                "core.autocrlf=false",
                "fetch",
                "--depth",
                "1",
                "origin",
                UNDERFIT_COMMIT,
            ],
            check=True,
        )
        subprocess.run(
            [
                git,
                "-C",
                str(root),
                "-c",
                "core.autocrlf=false",
                "checkout",
                "--detach",
                "FETCH_HEAD",
            ],
            check=True,
        )
        verify_underfit_checkout(root, allow_crlf=False)
    return root


def _verify_underfit_license(root: Path, *, allow_crlf: bool) -> None:
    license_path = root / "LICENSE"
    if _is_symlink_or_junction(license_path):
        raise ValueError(f"Refusing symlinked or junctioned Underfit LICENSE: {license_path}")
    if license_path.stat().st_size > MAX_UNDERFIT_LICENSE_BYTES:
        raise RuntimeError(
            f"Underfit LICENSE exceeds {MAX_UNDERFIT_LICENSE_BYTES}-byte safety limit"
        )
    license_hash = sha256_file(license_path)
    if license_hash == UNDERFIT_LICENSE_SHA256:
        return
    raw_license = license_path.read_bytes()
    lf_hash = hashlib.sha256(raw_license.replace(b"\r\n", b"\n")).hexdigest()
    if b"\r\n" in raw_license and lf_hash == UNDERFIT_LICENSE_SHA256:
        if not allow_crlf:
            raise RuntimeError(
                "Underfit LICENSE has CRLF line endings (git core.autocrlf=true); "
                "re-run `legends-sa3 lora-studio install --update` or check out with "
                "`git -c core.autocrlf=false` to keep pure LF line endings."
            )
        warnings.warn(
            "Underfit LICENSE has CRLF line endings on disk; LF-normalized SHA-256 matches "
            "the pinned MIT license. Re-run `legends-sa3 lora-studio install --update` to "
            "normalize LICENSE, install.sh, and run.sh to LF.",
            UserWarning,
            stacklevel=3,
        )
        return
    raise RuntimeError(
        f"Unexpected Underfit LICENSE hash: {license_hash}; expected {UNDERFIT_LICENSE_SHA256}"
    )


def _check_required_underfit_paths(root: Path) -> None:
    required = ["README.md", "LICENSE", "install.sh", "run.sh", "dashboard/server.py"]
    missing: list[str] = []
    for item in required:
        target = root / item
        current = target
        while current != root and current.parent != current:
            if _is_symlink_or_junction(current):
                raise ValueError(f"Refusing symlinked or junctioned Underfit path: {current}")
            current = current.parent
        if not target.exists():
            missing.append(item)
    if missing:
        raise FileNotFoundError(
            f"Underfit checkout is missing required files: {', '.join(missing)}"
        )


def _verify_underfit_scripts_lf(root: Path) -> None:
    for script in ("install.sh", "run.sh"):
        script_path = root / script
        if b"\r" in script_path.read_bytes():
            raise RuntimeError(
                f"Underfit {script} has CRLF line endings on disk; "
                "re-run `legends-sa3 lora-studio install --update` to normalize to pure LF."
            )


def verify_underfit_checkout(root: Path, *, allow_crlf: bool = True) -> None:
    reject_symlink_path(root, "Underfit root directory")
    root = root.expanduser()
    git_dir = root / ".git"
    if _is_symlink_or_junction(git_dir):
        raise ValueError(f"Refusing symlinked or junctioned Underfit git metadata: {git_dir}")
    if not git_dir.exists():
        raise RuntimeError(f"Underfit root is not a git checkout: {root}")
    _verify_underfit_origin(root)
    try:
        commit = git_text(root, "rev-parse", "HEAD").lower()
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(
            "Underfit checkout has an unborn HEAD (interrupted install); "
            "rerun `legends-sa3 lora-studio install --update` to recover."
        ) from exc
    if commit != UNDERFIT_COMMIT:
        raise RuntimeError(f"Unexpected Underfit commit: {commit}; expected {UNDERFIT_COMMIT}")
    _check_required_underfit_paths(root)
    _verify_underfit_license(root, allow_crlf=allow_crlf)
    _verify_underfit_worktree(root, allow_crlf=allow_crlf)
    if not allow_crlf:
        _verify_underfit_scripts_lf(root)


def run_underfit_install(*, root: Path, backend: str | None = "sa3", no_setup: bool = False) -> None:
    if backend is not None and backend not in UNDERFIT_BACKENDS:
        raise ValueError(
            f"Unsupported Underfit backend {backend!r}; expected one of: {', '.join(UNDERFIT_BACKENDS)}"
        )
    verify_underfit_checkout(root, allow_crlf=False)
    bash = ensure_bash_available()
    command = [bash, "install.sh"]
    if no_setup:
        command.append("--no-setup")
    if backend:
        command.extend(["--backend", backend])
    subprocess.run(command, cwd=root, check=True)


def run_underfit_dashboard(
    *,
    root: Path,
    host: str | None = None,
    port: int | None = None,
    state_dir: Path | None = None,
    models_dir: Path | None = None,
) -> None:
    if port is not None:
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise ValueError("port must be an integer between 1 and 65535")
    if host is not None and not _is_loopback_host(host):
        warnings.warn(
            f"Binding Underfit dashboard to non-loopback host {host!r} exposes the local UI on the network.",
            UserWarning,
            stacklevel=2,
        )
    if state_dir is not None:
        reject_symlink_path(state_dir, "Underfit state directory")
    if models_dir is not None:
        reject_symlink_path(models_dir, "Underfit models directory")
    verify_underfit_checkout(root, allow_crlf=False)
    bash = ensure_bash_available()
    env = os.environ.copy()
    if host:
        env["UNDERFIT_DASHBOARD_HOST"] = host
    if port is not None:
        env["UNDERFIT_DASHBOARD_PORT"] = str(port)
    if state_dir is not None:
        env["UNDERFIT_STATE_DIR"] = str(state_dir.expanduser())
    if models_dir is not None:
        env["UNDERFIT_MODELS_DIR"] = str(models_dir.expanduser())
    subprocess.run([bash, "run.sh"], cwd=root, env=env, check=True)


def _copy_regular_file_atomic(
    source: Path,
    destination: Path,
    *,
    overwrite: bool,
    label: str = "adapter destination",
) -> str:
    reject_symlink_path(source, "adapter checkpoint")
    reject_symlink_path(destination, label)
    resolved_dest = destination.expanduser().resolve()
    if resolved_dest.exists() and not overwrite:
        raise FileExistsError(
            f"Refusing to overwrite existing {label} without --overwrite: {resolved_dest}"
        )
    resolved_dest.parent.mkdir(parents=True, exist_ok=True)
    temporary = resolved_dest.with_name(f".{resolved_dest.name}.{secrets.token_hex(6)}.tmp")
    digest = hashlib.sha256()
    try:
        if _is_symlink_or_junction(source):
            raise ValueError(f"Refusing symlinked or junctioned adapter checkpoint: {source}")
        with source.open("rb") as src_handle, temporary.open("wb") as dst_handle:
            for chunk in iter(lambda: src_handle.read(1024 * 1024), b""):
                digest.update(chunk)
                dst_handle.write(chunk)
            dst_handle.flush()
            os.fsync(dst_handle.fileno())
        reject_symlink_path(destination, label)
        reject_symlink_path(resolved_dest, label)
        if resolved_dest.exists() and not overwrite:
            raise FileExistsError(
                f"Refusing to overwrite {label} created concurrently without --overwrite: {resolved_dest}"
            )
        os.replace(temporary, resolved_dest)
    finally:
        temporary.unlink(missing_ok=True)
    return digest.hexdigest()


def import_adapter(
    *,
    source: Path,
    adapters_dir: Path = DEFAULT_ADAPTERS_DIR,
    name: str | None = None,
    source_run: str | None = None,
    overwrite: bool = False,
) -> AdapterImport:
    reject_symlink_path(source, "adapter checkpoint")
    source = source.expanduser()
    if not source.exists():
        raise FileNotFoundError(f"Adapter checkpoint not found: {source}")
    if not source.is_file():
        raise ValueError(f"Adapter checkpoint must be a regular file: {source}")
    if source.suffix.lower() != ".safetensors":
        raise ValueError("LoRA Studio imports only .safetensors adapter checkpoints.")

    reject_symlink_path(adapters_dir, "adapters directory")
    adapters_dir = adapters_dir.expanduser()
    adapters_dir.mkdir(parents=True, exist_ok=True)
    adapter_name = slugify_adapter_name(name) if name else default_adapter_name(source)
    destination = adapters_dir / f"{adapter_name}.safetensors"
    manifest_path = adapters_dir / f"{adapter_name}.json"
    reject_symlink_path(destination, "adapter destination")
    reject_symlink_path(manifest_path, "adapter manifest")
    if (destination.exists() or manifest_path.exists()) and not overwrite:
        raise FileExistsError(
            f"Adapter or manifest already exists: {destination}. Use --overwrite or choose --name."
        )

    digest = _copy_regular_file_atomic(
        source,
        destination,
        overwrite=overwrite,
        label="adapter destination",
    )
    manifest = {
        "name": adapter_name,
        "adapter_path": str(destination),
        "source_path": str(source),
        "source_run": source_run,
        "format": "native-stable-audio-3-lora",
        "sha256": digest,
        "imported_at": datetime.now(timezone.utc).isoformat(),
        "loader_hint": f"legends-sa3 generate --lora-ckpt-path {destination}",
        "notes": [
            "Do not commit adapter checkpoints unless you have explicit rights to redistribute them.",
            "Stable Audio model terms are separate from the Underfit MIT license.",
        ],
    }
    write_json_atomic(manifest_path, manifest, overwrite=overwrite, label="adapter manifest")
    return AdapterImport(adapter_path=destination, manifest_path=manifest_path, sha256=digest)


def list_imported_adapters(adapters_dir: Path = DEFAULT_ADAPTERS_DIR) -> list[dict[str, object]]:
    reject_symlink_path(adapters_dir, "adapters directory")
    adapters_dir = adapters_dir.expanduser()
    if not adapters_dir.exists():
        return []
    rows: list[dict[str, object]] = []
    for manifest_path in sorted(adapters_dir.glob("*.json")):
        reject_symlink_path(manifest_path, "adapter manifest")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        adapter_path = Path(str(manifest.get("adapter_path", "")))
        adapter_exists = (
            bool(str(manifest.get("adapter_path", "")).strip())
            and not _is_symlink_or_junction(adapter_path)
            and adapter_path.is_file()
        )
        rows.append(
            {
                "name": manifest.get("name", manifest_path.stem),
                "adapter_path": str(adapter_path),
                "exists": adapter_exists,
                "sha256": manifest.get("sha256", ""),
                "manifest_path": str(manifest_path),
            }
        )
    return rows


def underfit_status(*, root: Path = DEFAULT_STUDIO_DIR, adapters_dir: Path = DEFAULT_ADAPTERS_DIR) -> dict[str, object]:
    raw_root = root
    root = root.expanduser()
    installed = False
    verified = False
    verification_error = "not installed"
    commit = "not installed"
    origin = "not installed"
    try:
        reject_symlink_path(raw_root, "Underfit root directory")
        git_dir = root / ".git"
        if _is_symlink_or_junction(git_dir):
            raise ValueError(f"Refusing symlinked or junctioned Underfit git metadata: {git_dir}")
        installed = git_dir.exists()
        if installed:
            origin = git_text(root, "remote", "get-url", "origin")
            if _git_has_head(root, ensure_git_available()):
                commit = git_text(root, "rev-parse", "HEAD")
            else:
                commit = "unborn"
            verify_underfit_checkout(root)
            verified = True
            verification_error = ""
    except (OSError, subprocess.CalledProcessError, RuntimeError, ValueError) as exc:
        verification_error = str(exc)
    return {
        "underfit_root": str(root),
        "underfit_repo": UNDERFIT_REPO_URL,
        "underfit_expected_commit": UNDERFIT_COMMIT,
        "underfit_origin": origin,
        "underfit_commit": commit,
        "underfit_installed": installed,
        "underfit_verified": verified,
        "underfit_verification_error": verification_error,
        "underfit_license": UNDERFIT_LICENSE if verified else "unknown",
        "adapters_dir": str(adapters_dir.expanduser()),
        "adapter_count": len(list_imported_adapters(adapters_dir)),
        "python": sys.executable,
    }
