import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest.mock import call, patch

import legends_sa3.lora_studio as lora_studio
from legends_sa3.lora_studio import (
    UNDERFIT_COMMIT,
    UNDERFIT_LICENSE_SHA256,
    UNDERFIT_REPO_URL,
    clone_or_update_underfit,
    default_adapter_name,
    import_adapter,
    list_imported_adapters,
    normalize_git_url,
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

    @patch("legends_sa3.lora_studio.sha256_file", return_value=UNDERFIT_LICENSE_SHA256)
    @patch("legends_sa3.lora_studio.git_text")
    def test_underfit_checkout_verifies_origin_commit_license_and_layout(self, git_text_mock, _hash_mock):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.make_underfit_layout(root)
            git_text_mock.side_effect = [UNDERFIT_REPO_URL + ".git", UNDERFIT_COMMIT]

            verify_underfit_checkout(root)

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
    @patch("legends_sa3.lora_studio.subprocess.run")
    @patch("legends_sa3.lora_studio.git_text", return_value="")
    @patch("legends_sa3.lora_studio.ensure_git_available")
    def test_underfit_update_fetches_only_the_pinned_commit(
        self, _git_mock, _git_text_mock, run_mock, verify_mock
    ):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / ".git").mkdir()

            clone_or_update_underfit(root=root, update=True)

            self.assertEqual(verify_mock.call_count, 2)
            self.assertEqual(verify_mock.call_args_list[1], call(root, allow_crlf=False))
            self.assertIn(
                call(["git", "-C", str(root), "config", "core.autocrlf", "false"], check=True),
                run_mock.call_args_list,
            )
            self.assertIn(
                call(
                    [
                        "git",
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
                        "git",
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

    @patch("legends_sa3.lora_studio.verify_underfit_checkout")
    @patch("legends_sa3.lora_studio.subprocess.run")
    @patch("legends_sa3.lora_studio.ensure_git_available")
    def test_fresh_clone_disables_autocrlf_before_fetch_and_checkout(
        self, _git_mock, run_mock, verify_mock
    ):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "underfit"

            clone_or_update_underfit(root=root, update=False)

            self.assertEqual(
                run_mock.call_args_list,
                [
                    call(["git", "-C", str(root), "init"], check=True),
                    call(["git", "-C", str(root), "config", "core.autocrlf", "false"], check=True),
                    call(["git", "-C", str(root), "remote", "add", "origin", UNDERFIT_REPO_URL], check=True),
                    call(
                        [
                            "git",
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
                            "git",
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

    @unittest.skipUnless(shutil.which("git"), "git CLI required for CRLF integration test")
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


if __name__ == "__main__":
    unittest.main()
