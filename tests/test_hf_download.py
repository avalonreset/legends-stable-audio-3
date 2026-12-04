import io
import json
import os
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from legends_sa3.cli import main
from legends_sa3.doctor import assert_model_dir
from legends_sa3.hf_download import (
    COMMIT_SHA_RE,
    DEFAULT_MODEL_REVISIONS,
    FORBIDDEN_BINARY_PATTERNS,
    FORBIDDEN_WEIGHT_PATTERNS,
    MODEL_ALIASES,
    MODEL_REPOS,
    MODEL_SPECS,
    download_model,
    list_models,
    resolve_model_spec,
)
from legends_sa3.sa3_runner import validate_lora_ckpt_paths

EXPECTED_CANONICAL_MODELS = {
    "stable-audio-3-medium": (
        "stabilityai/stable-audio-3-medium",
        "d4d3579395a8ac0df4ab13b5b1d7138ce7290f81",
        True,
    ),
    "stable-audio-3-medium-base": (
        "stabilityai/stable-audio-3-medium-base",
        "c397d9a6912dc8b1f71a80e7b9673f4d307e7f8c",
        False,
    ),
    "stable-audio-3-small-music": (
        "stabilityai/stable-audio-3-small-music",
        "8bdfb53c6b0fbc62113cd571fd37373efe15fa14",
        True,
    ),
    "stable-audio-3-small-sfx": (
        "stabilityai/stable-audio-3-small-sfx",
        "05ca3857881c94a2b84026b1111c537d78f5f9f0",
        True,
    ),
    "stable-audio-3-optimized": (
        "stabilityai/stable-audio-3-optimized",
        "30cb2644da54bfa63275d1bc7f1fa67fc718680f",
        False,
    ),
    "stable-audio-open-small": (
        "stabilityai/stable-audio-open-small",
        "ea2772170fc06f80dfd02bea6e57a44d9d4bc9d3",
        True,
    ),
}


def _populate_fake_bundle(spec_key: str, output: Path) -> None:
    spec = resolve_model_spec(spec_key)
    if spec.has_t5gemma:
        conditioner = output / "t5gemma-b-b-ul2"
        conditioner.mkdir(parents=True, exist_ok=True)
        (output / "model.safetensors").write_bytes(b"model")
        (conditioner / "model.safetensors").write_bytes(b"conditioner")
        (conditioner / "config.json").write_text("{}", encoding="utf-8")
        (conditioner / "tokenizer.json").write_text("{}", encoding="utf-8")
        (output / "model_config.json").write_text(
            json.dumps(
                {
                    "model": {
                        "conditioning": {
                            "configs": [
                                {
                                    "type": "t5gemma",
                                    "config": {"model_path": "stale/path"},
                                }
                            ]
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
    elif spec.has_model_config:
        (output / "model.safetensors").write_bytes(b"open-small")
        (output / "model_config.json").write_text('{"model_type": "diffusion_cond"}\n', encoding="utf-8")
    else:
        (output / "MLX").mkdir(parents=True, exist_ok=True)
        (output / "MLX" / "dit_medium_f16.npz").write_bytes(b"npz")
        (output / "tokenizer.model").write_bytes(b"tok")


class ModelDownloadTests(unittest.TestCase):
    def test_registry_contains_all_six_verified_models_and_aliases(self):
        self.assertEqual(set(MODEL_SPECS), set(EXPECTED_CANONICAL_MODELS))
        for key, (repo_id, sha, gated) in EXPECTED_CANONICAL_MODELS.items():
            spec = MODEL_SPECS[key]
            self.assertEqual(spec.repo_id, repo_id)
            self.assertEqual(spec.revision, sha)
            self.assertRegex(spec.revision, COMMIT_SHA_RE)
            self.assertEqual(spec.gated, gated)
            self.assertEqual(MODEL_REPOS[key], repo_id)
            self.assertEqual(DEFAULT_MODEL_REVISIONS[key], sha)
            for alias in spec.aliases:
                self.assertEqual(MODEL_ALIASES[alias], key)
                self.assertEqual(MODEL_REPOS[alias], repo_id)
                self.assertEqual(DEFAULT_MODEL_REVISIONS[alias], sha)
                self.assertEqual(resolve_model_spec(alias), spec)

    def test_download_fetches_and_wires_complete_conditioner_bundle(self):
        calls = []

        def snapshot_download(**kwargs):
            calls.append(kwargs)
            _populate_fake_bundle("stable-audio-3-medium", Path(kwargs["local_dir"]))

        fake_hub = types.SimpleNamespace(snapshot_download=snapshot_download)
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            sys.modules, {"huggingface_hub": fake_hub}
        ):
            output = download_model("medium", Path(temp) / "model")
            assert_model_dir(output)
            config = json.loads((output / "model_config.json").read_text(encoding="utf-8"))
            path = config["model"]["conditioning"]["configs"][0]["config"]["model_path"]
            self.assertEqual(path, str((output / "t5gemma-b-b-ul2").resolve()))

        self.assertIn("t5gemma-b-b-ul2/*", calls[0]["allow_patterns"])
        self.assertEqual(calls[0]["revision"], "d4d3579395a8ac0df4ab13b5b1d7138ce7290f81")
        self.assertEqual(calls[0]["revision"], DEFAULT_MODEL_REVISIONS["medium"])
        self.assertIs(calls[0]["token"], True)
        self.assertIn("*.ckpt", calls[0]["ignore_patterns"])
        self.assertIn("*.pickle", calls[0]["ignore_patterns"])
        self.assertIn("*.pkl", calls[0]["ignore_patterns"])
        self.assertIn("*.so", calls[0]["ignore_patterns"])
        self.assertIn("*.so.*", calls[0]["ignore_patterns"])
        self.assertIn("*.pyd", calls[0]["ignore_patterns"])
        self.assertIn("*.exe", calls[0]["ignore_patterns"])
        self.assertIn("*.py", calls[0]["ignore_patterns"])

    def test_huggingface_hub_2x_strict_snapshot_download_signature_for_all_models(self):
        """Enforce exact huggingface_hub 2.x snapshot_download kwargs (no removed 0.x/1.x kwargs)."""
        calls = []

        def strict_snapshot_download_2x(
            repo_id,
            *,
            repo_type=None,
            revision=None,
            cache_dir=None,
            local_dir=None,
            library_name=None,
            library_version=None,
            user_agent=None,
            etag_timeout=10,
            force_download=False,
            token=None,
            local_files_only=False,
            allow_patterns=None,
            ignore_patterns=None,
            max_workers=8,
            tqdm_class=None,
            headers=None,
            endpoint=None,
            dry_run=False,
        ):
            calls.append(
                {
                    "repo_id": repo_id,
                    "revision": revision,
                    "local_dir": local_dir,
                    "token": token,
                    "allow_patterns": allow_patterns,
                    "ignore_patterns": ignore_patterns,
                }
            )
            matching_key = next(k for k, s in MODEL_SPECS.items() if s.repo_id == repo_id)
            _populate_fake_bundle(matching_key, Path(local_dir))
            return str(local_dir)

        fake_hub = types.SimpleNamespace(snapshot_download=strict_snapshot_download_2x)
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            sys.modules, {"huggingface_hub": fake_hub}
        ):
            for key, (repo_id, sha, gated) in EXPECTED_CANONICAL_MODELS.items():
                with self.subTest(model=key):
                    dest = Path(temp) / key
                    result = download_model(key, dest)
                    self.assertEqual(result, dest)
                    last_call = calls[-1]
                    self.assertEqual(last_call["repo_id"], repo_id)
                    self.assertEqual(last_call["revision"], sha)
                    self.assertEqual(last_call["token"], True if gated else None)
                    for pattern in (*FORBIDDEN_WEIGHT_PATTERNS, *FORBIDDEN_BINARY_PATTERNS):
                        self.assertIn(pattern, last_call["ignore_patterns"])

    def test_download_rejects_unknown_model_and_non_sha_revisions(self):
        fake_hub = types.SimpleNamespace(snapshot_download=lambda **_: "")
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            sys.modules, {"huggingface_hub": fake_hub}
        ):
            with self.assertRaisesRegex(ValueError, "Unknown model"):
                download_model("nonexistent-model", Path(temp) / "bad")
            for bad_rev in ("main", "v1.0", "../escape", "d4d3579", "z" * 40):
                with self.subTest(revision=bad_rev), self.assertRaisesRegex(
                    ValueError, "40-character hex commit SHA"
                ):
                    download_model("stable-audio-3-medium", Path(temp) / "bad", revision=bad_rev)

    def test_download_normalizes_uppercase_sha_override(self):
        seen = []

        def fake_dl(**kwargs):
            seen.append(kwargs["revision"])
            _populate_fake_bundle("stable-audio-3-optimized", Path(kwargs["local_dir"]))

        fake_hub = types.SimpleNamespace(snapshot_download=fake_dl)
        override = "ABCDEF0123456789ABCDEF0123456789ABCDEF01"
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            sys.modules, {"huggingface_hub": fake_hub}
        ):
            download_model("optimized", Path(temp) / "opt", revision=override)
        self.assertEqual(seen, [override.lower()])

    def test_cli_list_models_outputs_all_six_entries_without_huggingface_hub(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["download-model", "--list-models", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(len(payload["models"]), len(list_models()))
        self.assertEqual({m["key"] for m in payload["models"]}, set(EXPECTED_CANONICAL_MODELS))

    def test_cli_download_model_requires_output_without_list_models(self):
        with self.assertRaisesRegex(SystemExit, "--output is required"):
            main(["download-model", "--model", "stable-audio-3-small-music"])

    def test_lora_ckpt_validation_rejects_non_safetensors(self):
        with tempfile.TemporaryDirectory() as temp:
            bad = Path(temp) / "adapter.ckpt"
            bad.write_bytes(b"pickle")
            with self.assertRaisesRegex(ValueError, r"\.safetensors"):
                validate_lora_ckpt_paths([bad])
            good = Path(temp) / "adapter.safetensors"
            good.write_bytes(b"safetensors")
            self.assertEqual(validate_lora_ckpt_paths([good]), [good.resolve()])

    def test_incomplete_bundle_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "model_config.json").write_text("{}", encoding="utf-8")
            (root / "model.safetensors").write_bytes(b"model")
            with self.assertRaisesRegex(FileNotFoundError, "T5Gemma|t5gemma"):
                assert_model_dir(root)

    def test_download_rejects_junction_detected_during_post_download_walk(self):
        def fake_dl(**kwargs):
            local_dir = Path(kwargs["local_dir"])
            _populate_fake_bundle("stable-audio-3-optimized", local_dir)

        fake_hub = types.SimpleNamespace(snapshot_download=fake_dl)
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            sys.modules, {"huggingface_hub": fake_hub}
        ):
            dest = Path(temp) / "opt"
            bad_subdir = dest / "MLX"
            with patch(
                "legends_sa3.hf_download._is_symlink_or_junction",
                side_effect=lambda p: Path(p) == bad_subdir,
            ):
                with self.assertRaisesRegex(ValueError, "symlinked or junctioned downloaded directory"):
                    download_model("optimized", dest)

    @unittest.skipUnless(sys.platform == "win32", "Windows NTFS directory junction test")
    def test_download_rejects_windows_ntfs_junction_output_and_downloaded_subdir(self):
        import _winapi

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            outside = root / "outside"
            outside.mkdir()
            (outside / "secret.txt").write_text("do-not-read", encoding="utf-8")

            junc_out = root / "junc-out"
            _winapi.CreateJunction(str(outside), str(junc_out))
            try:
                calls = []
                fake_hub = types.SimpleNamespace(snapshot_download=lambda **kw: calls.append(kw))
                with patch.dict(sys.modules, {"huggingface_hub": fake_hub}):
                    with self.assertRaisesRegex(ValueError, "symlinked or junctioned"):
                        download_model("optimized", junc_out / "sub")
                    self.assertEqual(calls, [])
            finally:
                os.rmdir(junc_out)

            dest = root / "downloaded"
            nested_junc = dest / "MLX"

            def fake_dl_with_junction(**kwargs):
                local_dir = Path(kwargs["local_dir"])
                (local_dir / "tokenizer.model").write_bytes(b"tok")
                _winapi.CreateJunction(str(outside), str(nested_junc))

            fake_hub = types.SimpleNamespace(snapshot_download=fake_dl_with_junction)
            try:
                with patch.dict(sys.modules, {"huggingface_hub": fake_hub}):
                    with self.assertRaisesRegex(ValueError, "symlinked or junctioned downloaded directory"):
                        download_model("optimized", dest)
            finally:
                if nested_junc.exists() or os.path.isjunction(nested_junc):
                    os.rmdir(nested_junc)

    def test_download_rejects_preexisting_symlink_before_snapshot_download(self):
        calls = []
        fake_hub = types.SimpleNamespace(snapshot_download=lambda **kw: calls.append(kw))
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            sys.modules, {"huggingface_hub": fake_hub}
        ):
            dest = Path(temp) / "existing-model"
            nested = dest / "t5gemma-b-b-ul2"
            nested.mkdir(parents=True)
            with patch(
                "legends_sa3.hf_download._is_symlink_or_junction",
                side_effect=lambda p: Path(p) == nested,
            ):
                with self.assertRaisesRegex(ValueError, "symlinked or junctioned downloaded directory"):
                    download_model("medium", dest)
            self.assertEqual(calls, [])

    @unittest.skipUnless(sys.platform == "win32", "Windows NTFS pre-download junction clobber test")
    def test_download_rejects_preexisting_windows_junction_before_snapshot_download(self):
        import _winapi

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            victim = root / "victim"
            victim.mkdir()
            sentinel = victim / "keep.txt"
            sentinel.write_text("untouched", encoding="utf-8")

            dest = root / "model-dir"
            dest.mkdir()
            pre_junc = dest / "t5gemma-b-b-ul2"
            _winapi.CreateJunction(str(victim), str(pre_junc))
            calls = []
            fake_hub = types.SimpleNamespace(snapshot_download=lambda **kw: calls.append(kw))
            try:
                with patch.dict(sys.modules, {"huggingface_hub": fake_hub}):
                    with self.assertRaisesRegex(ValueError, "symlinked or junctioned downloaded directory"):
                        download_model("medium", dest)
                self.assertEqual(calls, [])
                self.assertEqual(sentinel.read_text(encoding="utf-8"), "untouched")
            finally:
                os.rmdir(pre_junc)

    def test_sa3_runner_records_model_dir_name_instead_of_hardcoded_medium(self):
        from legends_sa3.sa3_runner import generate_track_batch

        class FakeTensor:
            def to(self, _dtype):
                return self

            def clamp(self, _lo, _hi):
                return self

            def cpu(self):
                return self

            def __getitem__(self, _idx):
                return self

        class FakeModel:
            model = types.SimpleNamespace(sample_rate=44100)
            model_config = {"sample_size": 441000}

            def generate(self, **_kwargs):
                return FakeTensor()

        fake_torch = types.SimpleNamespace(float32="float32")
        fake_torchaudio = types.SimpleNamespace(
            save=lambda path, _data, _sr: Path(path).write_bytes(b"RIFFfake")
        )
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            model_dir = root / "stable-audio-3-small-music"
            model_dir.mkdir()
            out_dir = root / "out"
            with patch(
                "legends_sa3.sa3_runner.load_model",
                return_value=(FakeModel(), fake_torch, fake_torchaudio),
            ), patch(
                "legends_sa3.sa3_runner.convert_audio_to_mp3",
                side_effect=lambda _w, mp3, _b: mp3.write_bytes(b"ID3fake"),
            ):
                tracks = generate_track_batch(
                    model_dir=model_dir,
                    stable_audio_repo=None,
                    lora_ckpt_paths=None,
                    lora_strength=None,
                    output_dir=out_dir,
                    recipe=None,
                    style="deep dub techno, 118 BPM",
                    track_count=1,
                    track_seconds=10,
                    steps=8,
                    cfg_scale=1.0,
                    seed_base=1,
                    mp3_bitrate="320k",
                )
            self.assertEqual(len(tracks), 1)
            manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["model"], "stable-audio-3-small-music")


if __name__ == "__main__":
    unittest.main()
