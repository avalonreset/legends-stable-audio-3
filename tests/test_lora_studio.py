import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import call, patch

import legends_sa3.lora_studio as lora_studio
from legends_sa3._runtime import resolve_executable
from legends_sa3.cli import main as cli_main
from legends_sa3.lora_studio import (
    UNDERFIT_COMMIT,
    UNDERFIT_LICENSE_SHA256,
    UNDERFIT_REPO_URL,
    clone_or_update_underfit,
    default_adapter_name,
    import_adapter,
    list_imported_adapters,
    normalize_git_url,
    run_underfit_dashboard,
    run_underfit_install,
    sha256_file,
    slugify_adapter_name,
    underfit_status,
    verify_underfit_checkout,
)


class LoraStudioTests(unittest.TestCase):
    def make_underfit_layout(self, root: Path) -> None:
        for relative in (".git/config", "README.md", "LICENSE", "install.sh", "run.sh", "dashboard/server.py"):
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("test", encoding="utf-8")

    def test_git_url_normalization_accepts_canonical_dot_git_form(self):
        self.assertEqual(
            normalize_git_url("https://github.com/dada-bots/underfit.git/"),
            normalize_git_url(UNDERFIT_REPO_URL),
        )

    @patch("legends_sa3.lora_studio._verify_underfit_worktree")
    @patch("legends_sa3.lora_studio.sha256_file", return_value=UNDERFIT_LICENSE_SHA256)
    @patch("legends_sa3.lora_studio.git_text")
    def test_underfit_checkout_verifies_origin_commit_license_and_layout(
        self, git_text_mock, _hash_mock, worktree_mock
    ):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.make_underfit_layout(root)
            git_text_mock.side_effect = [UNDERFIT_REPO_URL + ".git", UNDERFIT_COMMIT]

            verify_underfit_checkout(root)
            worktree_mock.assert_called_once_with(root, allow_crlf=True)

    @patch("legends_sa3.lora_studio.sha256_file", return_value=UNDERFIT_LICENSE_SHA256)
    @patch("legends_sa3.lora_studio.git_text", side_effect=["https://example.invalid/underfit", UNDERFIT_COMMIT])
    def test_underfit_checkout_rejects_wrong_origin(self, _git_text_mock, _hash_mock):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.make_underfit_layout(root)

            with self.assertRaisesRegex(RuntimeError, "Unexpected Underfit origin"):
                verify_underfit_checkout(root)

    @patch("legends_sa3.lora_studio.sha256_file", return_value=UNDERFIT_LICENSE_SHA256)
    @patch("legends_sa3.lora_studio.git_text", side_effect=[UNDERFIT_REPO_URL, "0" * 40])
    def test_underfit_checkout_rejects_wrong_commit(self, _git_text_mock, _hash_mock):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.make_underfit_layout(root)

            with self.assertRaisesRegex(RuntimeError, "Unexpected Underfit commit"):
                verify_underfit_checkout(root)

    @patch("legends_sa3.lora_studio.sha256_file", return_value="0" * 64)
    @patch("legends_sa3.lora_studio.git_text", side_effect=[UNDERFIT_REPO_URL, UNDERFIT_COMMIT])
    def test_underfit_checkout_rejects_license_mismatch(self, _git_text_mock, _hash_mock):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.make_underfit_layout(root)

            with self.assertRaisesRegex(RuntimeError, "Unexpected Underfit LICENSE hash"):
                verify_underfit_checkout(root)

    @patch("legends_sa3.lora_studio.verify_underfit_checkout")
    @patch("legends_sa3.lora_studio._verify_underfit_worktree")
    @patch("legends_sa3.lora_studio._git_has_head", return_value=True)
    @patch("legends_sa3.lora_studio.subprocess.run")
    @patch("legends_sa3.lora_studio.git_text", return_value=UNDERFIT_REPO_URL)
    @patch("legends_sa3.lora_studio.ensure_git_available", return_value="/trusted/git")
    def test_underfit_update_fetches_only_the_pinned_commit(
        self, _git_mock, _git_text_mock, run_mock, _has_head_mock, worktree_mock, verify_mock
    ):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / ".git").mkdir()
            stale_index = root / ".git" / "index"
            stale_index.write_bytes(b"DIRC")

            clone_or_update_underfit(root=root, update=True)

            self.assertFalse(stale_index.exists())
            verify_mock.assert_called_once_with(root, allow_crlf=False)
            worktree_mock.assert_called_once_with(
                root,
                allow_crlf=True,
                message="Refusing to update an Underfit checkout with local changes.",
            )
            self.assertIn(
                call(["/trusted/git", "-C", str(root), "config", "core.autocrlf", "false"], check=True),
                run_mock.call_args_list,
            )
            self.assertIn(
                call(
                    [
                        "/trusted/git",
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
                ),
                run_mock.call_args_list,
            )
            self.assertIn(
                call(
                    [
                        "/trusted/git",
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
                ),
                run_mock.call_args_list,
            )
            self.assertIn(
                call(
                    [
                        "/trusted/git",
                        "-C",
                        str(root),
                        "-c",
                        "core.autocrlf=false",
                        "reset",
                        "--hard",
                        "HEAD",
                    ],
                    check=True,
                ),
                run_mock.call_args_list,
            )

    @patch("legends_sa3.lora_studio.verify_underfit_checkout")
    @patch("legends_sa3.lora_studio.subprocess.run")
    @patch("legends_sa3.lora_studio.ensure_git_available", return_value="/trusted/git")
    def test_fresh_clone_disables_autocrlf_before_fetch_and_checkout(
        self, _git_mock, run_mock, verify_mock
    ):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "underfit"

            clone_or_update_underfit(root=root, update=False)

            self.assertEqual(
                run_mock.call_args_list,
                [
                    call(["/trusted/git", "-C", str(root), "init"], check=True),
                    call(["/trusted/git", "-C", str(root), "config", "core.autocrlf", "false"], check=True),
                    call(["/trusted/git", "-C", str(root), "remote", "add", "origin", UNDERFIT_REPO_URL], check=True),
                    call(
                        [
                            "/trusted/git",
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
                    ),
                    call(
                        [
                            "/trusted/git",
                            "-C",
                            str(root),
                            "-c",
                            "core.autocrlf=false",
                            "checkout",
                            "--detach",
                            "FETCH_HEAD",
                        ],
                        check=True,
                    ),
                ],
            )
            verify_mock.assert_called_once_with(root, allow_crlf=False)

    def test_verify_underfit_checkout_handles_crlf_license_drift_and_rejects_tampering(self):
        lf_license = b"MIT License\n\nCopyright (c) Test\nPermission is hereby granted.\n"
        crlf_license = lf_license.replace(b"\n", b"\r\n")
        expected_sha = hashlib.sha256(lf_license).hexdigest()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.make_underfit_layout(root)
            (root / "LICENSE").write_bytes(crlf_license)
            with patch.object(lora_studio, "UNDERFIT_LICENSE_SHA256", expected_sha), patch(
                "legends_sa3.lora_studio._verify_underfit_worktree"
            ), patch(
                "legends_sa3.lora_studio.git_text",
                side_effect=[
                    UNDERFIT_REPO_URL,
                    UNDERFIT_COMMIT,
                    UNDERFIT_REPO_URL,
                    UNDERFIT_COMMIT,
                    UNDERFIT_REPO_URL,
                    UNDERFIT_COMMIT,
                ],
            ):
                with warnings.catch_warnings(record=True) as caught:
                    warnings.simplefilter("always")
                    verify_underfit_checkout(root)
                self.assertTrue(
                    any("CRLF" in str(item.message) for item in caught),
                    "Expected CRLF UserWarning on legacy CRLF LICENSE",
                )

                with self.assertRaisesRegex(RuntimeError, "CRLF line endings"):
                    verify_underfit_checkout(root, allow_crlf=False)

                (root / "LICENSE").write_bytes(b"Tampered License\r\nNot MIT\r\n")
                with self.assertRaisesRegex(RuntimeError, "Unexpected Underfit LICENSE hash"):
                    verify_underfit_checkout(root)

    @unittest.skipUnless(resolve_executable("git"), "git CLI required for CRLF integration test")
    def test_clone_and_update_preserve_lf_even_under_git_autocrlf_true(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            upstream = base / "upstream"
            upstream.mkdir()
            subprocess.run(["git", "-C", str(upstream), "init"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(upstream), "config", "core.autocrlf", "false"], check=True)
            subprocess.run(["git", "-C", str(upstream), "config", "user.email", "test@example.invalid"], check=True)
            subprocess.run(["git", "-C", str(upstream), "config", "user.name", "Test"], check=True)
            lf_license = b"MIT License\n\nLine two\nLine three\n"
            files = {
                "README.md": b"# Underfit test\n",
                "LICENSE": lf_license,
                "install.sh": b"#!/usr/bin/env bash\necho install\n",
                "run.sh": b"#!/usr/bin/env bash\necho run\n",
                "dashboard/server.py": b"print('ok')\n",
            }
            for rel, content in files.items():
                target = upstream / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
            subprocess.run(["git", "-C", str(upstream), "add", "."], check=True, capture_output=True)
            subprocess.run(
                ["git", "-C", str(upstream), "commit", "-m", "init"],
                check=True,
                capture_output=True,
            )
            commit_sha = subprocess.run(
                ["git", "-C", str(upstream), "rev-parse", "HEAD"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip().lower()
            license_sha = hashlib.sha256(lf_license).hexdigest()

            forced_autocrlf_env = {
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "core.autocrlf",
                "GIT_CONFIG_VALUE_0": "true",
            }
            with patch.dict(os.environ, forced_autocrlf_env), patch.object(
                lora_studio, "UNDERFIT_REPO_URL", str(upstream)
            ), patch.object(lora_studio, "UNDERFIT_COMMIT", commit_sha), patch.object(
                lora_studio, "UNDERFIT_LICENSE_SHA256", license_sha
            ):
                fresh = base / "fresh-underfit"
                clone_or_update_underfit(root=fresh, update=False)
                self.assertEqual(sha256_file(fresh / "LICENSE"), license_sha)
                self.assertNotIn(b"\r\n", (fresh / "LICENSE").read_bytes())
                self.assertNotIn(b"\r\n", (fresh / "install.sh").read_bytes())
                self.assertNotIn(b"\r\n", (fresh / "run.sh").read_bytes())
                local_autocrlf = subprocess.run(
                    ["git", "-C", str(fresh), "config", "--local", "--get", "core.autocrlf"],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.strip()
                self.assertEqual(local_autocrlf, "false")

                legacy = base / "legacy-crlf-underfit"
                legacy.mkdir()
                subprocess.run(["git", "-C", str(legacy), "init"], check=True, capture_output=True)
                subprocess.run(
                    ["git", "-C", str(legacy), "remote", "add", "origin", str(upstream)],
                    check=True,
                )
                subprocess.run(
                    ["git", "-C", str(legacy), "-c", "core.autocrlf=true", "fetch", "--depth", "1", "origin", commit_sha],
                    check=True,
                    capture_output=True,
                )
                subprocess.run(
                    ["git", "-C", str(legacy), "-c", "core.autocrlf=true", "checkout", "--detach", "FETCH_HEAD"],
                    check=True,
                    capture_output=True,
                )
                self.assertIn(b"\r\n", (legacy / "LICENSE").read_bytes())
                with warnings.catch_warnings(record=True):
                    warnings.simplefilter("always")
                    clone_or_update_underfit(root=legacy, update=True)
                self.assertEqual(sha256_file(legacy / "LICENSE"), license_sha)
                self.assertNotIn(b"\r\n", (legacy / "LICENSE").read_bytes())
                self.assertNotIn(b"\r\n", (legacy / "install.sh").read_bytes())
                self.assertNotIn(b"\r\n", (legacy / "run.sh").read_bytes())

    def test_slugify_adapter_name(self):
        self.assertEqual(slugify_adapter_name("My Custom Style!"), "my-custom-style")
        self.assertEqual(slugify_adapter_name("  Weird___Name  "), "weird-name")

    def test_default_adapter_name_uses_parent_for_numeric_checkpoint(self):
        source = Path("state/runs/dadabots-breaks/5000.safetensors")

        self.assertEqual(default_adapter_name(source), "dadabots-breaks-5000")

    def test_import_adapter_copies_checkpoint_and_writes_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "state" / "runs" / "my-run" / "5000.safetensors"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"fake adapter")

            imported = import_adapter(
                source=source,
                adapters_dir=root / "adapters",
                name="My Style",
                source_run="my-run",
            )

            self.assertTrue(imported.adapter_path.exists())
            self.assertEqual(imported.adapter_path.name, "my-style.safetensors")
            manifest = json.loads(imported.manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["name"], "my-style")
            self.assertEqual(manifest["source_run"], "my-run")
            self.assertEqual(manifest["format"], "native-stable-audio-3-lora")
            self.assertEqual(manifest["sha256"], imported.sha256)
            self.assertIn("legends-sa3 generate --lora-ckpt-path", manifest["loader_hint"])

    def test_list_imported_adapters_reads_manifests(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "checkpoint.safetensors"
            source.write_bytes(b"fake adapter")
            import_adapter(source=source, adapters_dir=root / "adapters", name="Listed")

            adapters = list_imported_adapters(root / "adapters")

            self.assertEqual(len(adapters), 1)
            self.assertEqual(adapters[0]["name"], "listed")
            self.assertTrue(adapters[0]["exists"])

    def test_import_rejects_non_safetensors(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "checkpoint.pt"
            source.write_bytes(b"not supported")

            with self.assertRaises(ValueError):
                import_adapter(source=source, adapters_dir=Path(temp) / "adapters")

    def test_underfit_pin_targets_audited_3cb098f_commit_and_mit_hash(self):
        self.assertEqual(UNDERFIT_COMMIT, "3cb098f6b402940a09bf950c934d8b2a1e250f9f")
        self.assertEqual(
            UNDERFIT_LICENSE_SHA256,
            "073a815ba79b8f629ef29f6a0699c14233fe18ae40daea8245941bb410bc8a09",
        )
        with tempfile.TemporaryDirectory() as temp:
            status = underfit_status(
                root=Path(temp) / "missing-underfit",
                adapters_dir=Path(temp) / "adapters",
            )
            self.assertEqual(status["underfit_expected_commit"], UNDERFIT_COMMIT)
            self.assertFalse(status["underfit_installed"])

    @unittest.skipUnless(resolve_executable("git"), "git CLI required for Underfit upgrade tests")
    def test_update_upgrades_v018_commit_recovers_unborn_head_and_rejects_dirty_worktree(self):
        git = resolve_executable("git")
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            upstream = base / "upstream"
            upstream.mkdir()
            subprocess.run([git, "-C", str(upstream), "init"], check=True, capture_output=True)
            subprocess.run([git, "-C", str(upstream), "config", "core.autocrlf", "false"], check=True)
            subprocess.run([git, "-C", str(upstream), "config", "user.email", "test@example.invalid"], check=True)
            subprocess.run([git, "-C", str(upstream), "config", "user.name", "Test"], check=True)

            lf_license = b"MIT License\n\nCopyright (c) Test\n"
            v018_files = {
                "README.md": b"# Underfit v0.1.8\n",
                "LICENSE": lf_license,
                "install.sh": b"#!/usr/bin/env bash\necho v018\n",
                "run.sh": b"#!/usr/bin/env bash\necho run-v018\n",
                "dashboard/server.py": b"print('v018')\n",
            }
            for rel, content in v018_files.items():
                p = upstream / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(content)
            subprocess.run([git, "-C", str(upstream), "add", "."], check=True, capture_output=True)
            subprocess.run([git, "-C", str(upstream), "commit", "-m", "v0.1.8"], check=True, capture_output=True)
            old_sha = subprocess.run(
                [git, "-C", str(upstream), "rev-parse", "HEAD"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip().lower()

            (upstream / "README.md").write_bytes(b"# Underfit v0.2.0\n")
            (upstream / "install.sh").write_bytes(b"#!/usr/bin/env bash\necho v020\n")
            subprocess.run([git, "-C", str(upstream), "add", "."], check=True, capture_output=True)
            subprocess.run([git, "-C", str(upstream), "commit", "-m", "v0.2.0"], check=True, capture_output=True)
            new_sha = subprocess.run(
                [git, "-C", str(upstream), "rev-parse", "HEAD"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip().lower()
            self.assertNotEqual(old_sha, new_sha)
            license_sha = hashlib.sha256(lf_license).hexdigest()

            forced_autocrlf_env = {
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "core.autocrlf",
                "GIT_CONFIG_VALUE_0": "true",
            }
            with patch.dict(os.environ, forced_autocrlf_env), patch.object(
                lora_studio, "UNDERFIT_REPO_URL", str(upstream)
            ), patch.object(lora_studio, "UNDERFIT_COMMIT", new_sha), patch.object(
                lora_studio, "UNDERFIT_LICENSE_SHA256", license_sha
            ):
                # 1. Legacy v0.1.8 checkout with CRLF drift, untracked .venv, and pre-flipped core.autocrlf=false.
                legacy = base / "legacy-v018"
                legacy.mkdir()
                subprocess.run([git, "-C", str(legacy), "init"], check=True, capture_output=True)
                subprocess.run([git, "-C", str(legacy), "remote", "add", "origin", str(upstream)], check=True)
                subprocess.run(
                    [git, "-C", str(legacy), "-c", "core.autocrlf=true", "fetch", "--depth", "1", "origin", old_sha],
                    check=True,
                    capture_output=True,
                )
                subprocess.run(
                    [git, "-C", str(legacy), "-c", "core.autocrlf=true", "checkout", "--detach", "FETCH_HEAD"],
                    check=True,
                    capture_output=True,
                )
                # Simulate interrupted previous --update that already set core.autocrlf=false.
                subprocess.run([git, "-C", str(legacy), "config", "core.autocrlf", "false"], check=True)
                venv_marker = legacy / ".venv" / "keep.txt"
                venv_marker.parent.mkdir(parents=True)
                venv_marker.write_text("venv", encoding="utf-8")

                clone_or_update_underfit(root=legacy, update=True)
                head_now = subprocess.run(
                    [git, "-C", str(legacy), "rev-parse", "HEAD"],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.strip().lower()
                self.assertEqual(head_now, new_sha)
                self.assertNotIn(b"\r\n", (legacy / "LICENSE").read_bytes())
                self.assertNotIn(b"\r\n", (legacy / "install.sh").read_bytes())
                self.assertIn(b"v020", (legacy / "install.sh").read_bytes())
                self.assertTrue(venv_marker.is_file())
                verify_underfit_checkout(legacy, allow_crlf=False)

                # 2. Tampering tracked install.sh must fail both verify_underfit_checkout and --update.
                (legacy / "install.sh").write_bytes(b"#!/usr/bin/env bash\necho pwned\n")
                with self.assertRaisesRegex(RuntimeError, "local modifications"):
                    verify_underfit_checkout(legacy, allow_crlf=True)
                with self.assertRaisesRegex(RuntimeError, "local modifications"):
                    verify_underfit_checkout(legacy, allow_crlf=False)
                status = underfit_status(root=legacy, adapters_dir=base / "adapters")
                self.assertFalse(status["underfit_verified"])
                self.assertIn("local modifications", str(status["underfit_verification_error"]))
                with self.assertRaisesRegex(RuntimeError, "local changes"):
                    clone_or_update_underfit(root=legacy, update=True)

                # 3. Interrupted initial clone (unborn HEAD) surfaces actionable status and recovers with --update.
                unborn = base / "interrupted-clone"
                unborn.mkdir()
                subprocess.run([git, "-C", str(unborn), "init"], check=True, capture_output=True)
                subprocess.run([git, "-C", str(unborn), "remote", "add", "origin", str(upstream)], check=True)
                unborn_status = underfit_status(root=unborn, adapters_dir=base / "adapters")
                self.assertTrue(unborn_status["underfit_installed"])
                self.assertFalse(unborn_status["underfit_verified"])
                self.assertEqual(unborn_status["underfit_commit"], "unborn")
                self.assertIn("unborn HEAD", str(unborn_status["underfit_verification_error"]))
                self.assertIn("install --update", str(unborn_status["underfit_verification_error"]))
                with self.assertRaisesRegex(RuntimeError, "unborn HEAD"):
                    verify_underfit_checkout(unborn)
                clone_or_update_underfit(root=unborn, update=True)
                verify_underfit_checkout(unborn, allow_crlf=False)

                # 4. Unborn HEAD with unexpected files is refused.
                dirty_unborn = base / "dirty-unborn"
                dirty_unborn.mkdir()
                subprocess.run([git, "-C", str(dirty_unborn), "init"], check=True, capture_output=True)
                subprocess.run([git, "-C", str(dirty_unborn), "remote", "add", "origin", str(upstream)], check=True)
                (dirty_unborn / "stray.txt").write_text("stray", encoding="utf-8")
                with self.assertRaisesRegex(RuntimeError, "unexpected files"):
                    clone_or_update_underfit(root=dirty_unborn, update=True)

    @unittest.skipUnless(resolve_executable("git"), "git CLI required for non-racy CRLF upgrade test")
    def test_non_racy_v018_crlf_checkout_upgrades_cleanly_to_lf_and_rejects_crlf_scripts(self):
        git = resolve_executable("git")
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            upstream = base / "upstream"
            upstream.mkdir()
            subprocess.run([git, "-C", str(upstream), "init"], check=True, capture_output=True)
            subprocess.run([git, "-C", str(upstream), "config", "core.autocrlf", "false"], check=True)
            subprocess.run([git, "-C", str(upstream), "config", "user.email", "test@example.invalid"], check=True)
            subprocess.run([git, "-C", str(upstream), "config", "user.name", "Test"], check=True)

            lf_license = b"MIT License\n\nCopyright (c) Test\n"
            v018_files = {
                "README.md": b"# Underfit v0.1.8\n",
                "LICENSE": lf_license,
                "install.sh": b"#!/usr/bin/env bash\necho v018\n",
                "run.sh": b"#!/usr/bin/env bash\necho run-unchanged\n",
                "dashboard/server.py": b"print('v018')\n",
            }
            for rel, content in v018_files.items():
                p = upstream / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(content)
            subprocess.run([git, "-C", str(upstream), "add", "."], check=True, capture_output=True)
            subprocess.run([git, "-C", str(upstream), "commit", "-m", "v0.1.8"], check=True, capture_output=True)
            old_sha = subprocess.run(
                [git, "-C", str(upstream), "rev-parse", "HEAD"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip().lower()

            # LICENSE and run.sh intentionally keep identical blob OIDs between v0.1.8 and v0.2.0.
            (upstream / "README.md").write_bytes(b"# Underfit v0.2.0\n")
            (upstream / "install.sh").write_bytes(b"#!/usr/bin/env bash\necho v020\n")
            subprocess.run([git, "-C", str(upstream), "add", "."], check=True, capture_output=True)
            subprocess.run([git, "-C", str(upstream), "commit", "-m", "v0.2.0"], check=True, capture_output=True)
            new_sha = subprocess.run(
                [git, "-C", str(upstream), "rev-parse", "HEAD"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip().lower()
            for unchanged in ("LICENSE", "run.sh"):
                old_blob = subprocess.run(
                    [git, "-C", str(upstream), "rev-parse", f"{old_sha}:{unchanged}"],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.strip()
                new_blob = subprocess.run(
                    [git, "-C", str(upstream), "rev-parse", f"{new_sha}:{unchanged}"],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.strip()
                self.assertEqual(old_blob, new_blob)
            license_sha = hashlib.sha256(lf_license).hexdigest()

            forced_autocrlf_env = {
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "core.autocrlf",
                "GIT_CONFIG_VALUE_0": "true",
            }
            with patch.dict(os.environ, forced_autocrlf_env), patch.object(
                lora_studio, "UNDERFIT_REPO_URL", str(upstream)
            ), patch.object(lora_studio, "UNDERFIT_COMMIT", new_sha), patch.object(
                lora_studio, "UNDERFIT_LICENSE_SHA256", license_sha
            ):
                # Real v0.1.8 CRLF checkout without pre-setting core.autocrlf=false.
                legacy = base / "legacy-nonracy"
                legacy.mkdir()
                subprocess.run([git, "-C", str(legacy), "init"], check=True, capture_output=True)
                subprocess.run([git, "-C", str(legacy), "remote", "add", "origin", str(upstream)], check=True)
                subprocess.run(
                    [git, "-C", str(legacy), "-c", "core.autocrlf=true", "fetch", "--depth", "1", "origin", old_sha],
                    check=True,
                    capture_output=True,
                )
                subprocess.run(
                    [git, "-C", str(legacy), "-c", "core.autocrlf=true", "checkout", "--detach", "FETCH_HEAD"],
                    check=True,
                    capture_output=True,
                )
                venv_marker = legacy / ".venv" / "keep.txt"
                venv_marker.parent.mkdir(parents=True)
                venv_marker.write_text("venv", encoding="utf-8")

                # Also create a non-racy CRLF checkout already at new_sha to test direct script CRLF checks.
                stale_scripts = base / "stale-scripts-nonracy"
                stale_scripts.mkdir()
                subprocess.run([git, "-C", str(stale_scripts), "init"], check=True, capture_output=True)
                subprocess.run(
                    [git, "-C", str(stale_scripts), "remote", "add", "origin", str(upstream)], check=True
                )
                subprocess.run(
                    [
                        git,
                        "-C",
                        str(stale_scripts),
                        "-c",
                        "core.autocrlf=true",
                        "fetch",
                        "--depth",
                        "1",
                        "origin",
                        new_sha,
                    ],
                    check=True,
                    capture_output=True,
                )
                subprocess.run(
                    [git, "-C", str(stale_scripts), "-c", "core.autocrlf=true", "checkout", "--detach", "FETCH_HEAD"],
                    check=True,
                    capture_output=True,
                )

                # Wait >1s and refresh index with core.autocrlf=true so Git's stat-cache is non-racy.
                time.sleep(1.2)
                subprocess.run(
                    [git, "-C", str(legacy), "-c", "core.autocrlf=true", "status"],
                    check=True,
                    capture_output=True,
                )
                subprocess.run(
                    [git, "-C", str(stale_scripts), "-c", "core.autocrlf=true", "status"],
                    check=True,
                    capture_output=True,
                )

                self.assertIn(b"\r\n", (legacy / "LICENSE").read_bytes())
                self.assertIn(b"\r\n", (legacy / "run.sh").read_bytes())

                # Even if LICENSE is LF while install.sh/run.sh stay CRLF in a non-racy stat-cache,
                # verify_underfit_checkout(..., allow_crlf=False) must directly catch CRLF scripts.
                (stale_scripts / "LICENSE").write_bytes(lf_license)
                self.assertIn(b"\r\n", (stale_scripts / "install.sh").read_bytes())
                self.assertIn(b"\r\n", (stale_scripts / "run.sh").read_bytes())
                with self.assertRaisesRegex(RuntimeError, r"CRLF.*install --update"):
                    verify_underfit_checkout(stale_scripts, allow_crlf=False)

                # Updating the real non-racy v0.1.8 checkout must rewrite unchanged blobs to pure LF
                # while preserving untracked .venv/.
                clone_or_update_underfit(root=legacy, update=True)
                head_now = subprocess.run(
                    [git, "-C", str(legacy), "rev-parse", "HEAD"],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.strip().lower()
                self.assertEqual(head_now, new_sha)
                self.assertEqual(sha256_file(legacy / "LICENSE"), license_sha)
                for tracked in ("README.md", "LICENSE", "install.sh", "run.sh", "dashboard/server.py"):
                    self.assertNotIn(b"\r", (legacy / tracked).read_bytes(), f"{tracked} still has CR")
                self.assertTrue(venv_marker.is_file())
                verify_underfit_checkout(legacy, allow_crlf=False)

    def test_verify_underfit_checkout_caps_license_size_and_rejects_symlinks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.make_underfit_layout(root)
            (root / "LICENSE").write_bytes(b"A" * 70_000)
            with patch("legends_sa3.lora_studio.git_text", side_effect=[UNDERFIT_REPO_URL, UNDERFIT_COMMIT]):
                with self.assertRaisesRegex(RuntimeError, "safety limit"):
                    verify_underfit_checkout(root)

            (root / "LICENSE").write_bytes(b"small")
            with patch("legends_sa3.lora_studio.git_text", side_effect=[UNDERFIT_REPO_URL, UNDERFIT_COMMIT]), patch(
                "legends_sa3.lora_studio._is_symlink_or_junction",
                side_effect=lambda p: Path(p) == root / "install.sh",
            ):
                with self.assertRaisesRegex(ValueError, "symlinked or junctioned Underfit path"):
                    verify_underfit_checkout(root)

            def reject_only_root(path: Path, label: str = "path") -> None:
                if Path(path) == root:
                    raise ValueError(f"Refusing symlinked or junctioned {label}: {path}")

            with patch(
                "legends_sa3.lora_studio.reject_symlink_path",
                side_effect=reject_only_root,
            ), patch("legends_sa3.lora_studio.git_text") as git_mock:
                status = underfit_status(root=root, adapters_dir=Path(temp) / "adapters")
                self.assertFalse(status["underfit_verified"])
                self.assertIn("symlinked or junctioned", str(status["underfit_verification_error"]))
                git_mock.assert_not_called()

    def test_import_adapter_refuses_symlinks_and_existing_manifest_without_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "adapter.safetensors"
            source.write_bytes(b"weights")
            adapters_dir = root / "adapters"
            adapters_dir.mkdir()
            (adapters_dir / "taken.json").write_text("{}", encoding="utf-8")

            with self.assertRaisesRegex(FileExistsError, "already exists"):
                import_adapter(source=source, adapters_dir=adapters_dir, name="taken", overwrite=False)
            self.assertFalse((adapters_dir / "taken.safetensors").exists())

            with patch(
                "legends_sa3.hosted._is_symlink_or_junction",
                side_effect=lambda p: Path(p).name == "adapter.safetensors",
            ):
                with self.assertRaisesRegex(ValueError, "symlinked or junctioned"):
                    import_adapter(source=source, adapters_dir=adapters_dir, name="fresh")

            with patch(
                "legends_sa3.hosted._is_symlink_or_junction",
                side_effect=lambda p: Path(p).name == "adapters",
            ):
                with self.assertRaisesRegex(ValueError, "symlinked or junctioned"):
                    list_imported_adapters(adapters_dir)

    @unittest.skipUnless(sys.platform == "win32", "Windows NTFS junction LoRA Studio guard test")
    def test_windows_ntfs_junction_rejected_in_lora_studio(self):
        import _winapi

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            real_dir = root / "real"
            real_dir.mkdir()
            junc_dir = root / "junc"
            _winapi.CreateJunction(str(real_dir), str(junc_dir))
            try:
                with self.assertRaisesRegex(ValueError, "symlinked or junctioned"):
                    clone_or_update_underfit(root=junc_dir, update=False)
                status = underfit_status(root=junc_dir, adapters_dir=root / "adapters")
                self.assertFalse(status["underfit_verified"])
                self.assertIn("symlinked or junctioned", str(status["underfit_verification_error"]))

                ckpt = root / "good.safetensors"
                ckpt.write_bytes(b"ok")
                with self.assertRaisesRegex(ValueError, "symlinked or junctioned"):
                    import_adapter(source=ckpt, adapters_dir=junc_dir, name="bad")
                with self.assertRaisesRegex(ValueError, "symlinked or junctioned"):
                    list_imported_adapters(junc_dir)
            finally:
                os.rmdir(junc_dir)

    def test_backend_port_and_non_loopback_host_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaisesRegex(ValueError, "Unsupported Underfit backend"):
                run_underfit_install(root=root, backend="invalid")

            for bad_port in (0, -1, 65536, True):
                with self.subTest(port=bad_port), self.assertRaisesRegex(ValueError, "1 and 65535"):
                    run_underfit_dashboard(root=root, host="127.0.0.1", port=bad_port)

            with self.assertRaisesRegex(SystemExit, "1 and 65535"):
                cli_main(["lora-studio", "start", "--root", str(root), "--port", "70000"])
            with self.assertRaisesRegex(SystemExit, "1 and 65535"):
                cli_main(["lora-studio", "start", "--root", str(root), "--port", "0"])

            stderr_buf = io.StringIO()
            with patch("legends_sa3.cli.run_underfit_dashboard") as dash_mock, redirect_stderr(stderr_buf):
                rc = cli_main(
                    ["lora-studio", "start", "--root", str(root), "--host", "0.0.0.0", "--port", "8787"]
                )
            self.assertEqual(rc, 0)
            self.assertIn("non-loopback", stderr_buf.getvalue())
            dash_mock.assert_called_once()

            with warnings.catch_warnings(record=True) as caught, patch(
                "legends_sa3.lora_studio.verify_underfit_checkout"
            ), patch(
                "legends_sa3.lora_studio.ensure_bash_available", return_value="/trusted/bash"
            ), patch("legends_sa3.lora_studio.subprocess.run") as run_mock:
                warnings.simplefilter("always")
                run_underfit_dashboard(root=root, host="0.0.0.0", port=8787)
            self.assertTrue(any("non-loopback" in str(item.message) for item in caught))
            self.assertEqual(run_mock.call_args[0][0][0], "/trusted/bash")

    def test_lora_studio_cli_converts_subprocess_errors_to_system_exit(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "underfit"
            err = subprocess.CalledProcessError(128, ["git", "fetch"])
            with patch("legends_sa3.cli.clone_or_update_underfit", side_effect=err):
                with self.assertRaisesRegex(SystemExit, "128"):
                    cli_main(["lora-studio", "install", "--root", str(root)])

            install_err = subprocess.CalledProcessError(1, ["bash", "install.sh"])
            with patch("legends_sa3.cli.clone_or_update_underfit", return_value=root), patch(
                "legends_sa3.cli.run_underfit_install", side_effect=install_err
            ):
                with self.assertRaisesRegex(SystemExit, "install.sh"):
                    cli_main(
                        ["lora-studio", "install", "--root", str(root), "--run-underfit-install"]
                    )

            start_err = subprocess.CalledProcessError(1, ["bash", "run.sh"])
            with patch("legends_sa3.cli.run_underfit_dashboard", side_effect=start_err):
                with self.assertRaisesRegex(SystemExit, "run.sh"):
                    cli_main(["lora-studio", "start", "--root", str(root)])


if __name__ == "__main__":
    unittest.main()
