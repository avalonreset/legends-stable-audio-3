import io
import json
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from legends_sa3.cli import build_parser, main, resolved_cfg_scale
from legends_sa3.prompts import (
    NEGATIVE_PROMPT_INSTRUMENTAL,
    TRIP_HOP_TRANCE,
    build_prompt,
    extract_bpm,
    list_presets,
    slugify_style,
)
from legends_sa3.sa3_runner import generate_track_batch


class PromptTests(unittest.TestCase):
    def test_trip_hop_trance_preset_is_available(self):
        self.assertIn("trip-hop-trance", list_presets())

    def test_trip_hop_trance_preset_avoids_chill_positioning(self):
        prompt, bpm = build_prompt("trip-hop-trance", 1)

        self.assertGreaterEqual(bpm, 96)
        self.assertIn("trip hop trance", prompt)
        self.assertIn("breakbeat", prompt)
        self.assertNotIn("chill", prompt.lower())

    def test_trip_hop_trance_preset_excludes_vocal_like_synth_texture(self):
        for instrument in TRIP_HOP_TRANCE.instruments:
            lowered = instrument.lower()
            self.assertNotIn("vocal-like", lowered)
            self.assertNotIn("granular vocal-like synth texture", lowered)
        for index in range(1, len(TRIP_HOP_TRANCE.instruments) * 2 + 1):
            prompt, _ = build_prompt("trip-hop-trance", index)
            self.assertNotIn("vocal-like", prompt.lower())

    def test_freeform_style_does_not_pull_recipe_language(self):
        prompt, bpm = build_prompt(None, 1, style="trance hip hop jazz, smoky saxophone")

        self.assertEqual(bpm, 84)
        self.assertEqual(
            prompt,
            "TrackType: Music, VocalType: Instrumental, trance hip hop jazz, "
            "smoky saxophone, 84 BPM",
        )
        self.assertNotIn("lo-fi", prompt.lower())
        self.assertNotIn("trip hop trance", prompt.lower())

    def test_freeform_style_respects_explicit_bpm(self):
        prompt, bpm = build_prompt(None, 2, style="industrial jazz breaks at 112 BPM")

        self.assertEqual(bpm, 112)
        self.assertEqual(
            prompt,
            "TrackType: Music, VocalType: Instrumental, industrial jazz breaks at 112 BPM",
        )

    def test_free_time_prompt_can_omit_automatic_bpm(self):
        prompt, bpm = build_prompt(
            None,
            1,
            style="free-time glacial drone, slowly shifting bowed metal",
            omit_bpm=True,
        )

        self.assertIsNone(bpm)
        self.assertNotIn("BPM", prompt)

    def test_sfx_uses_current_tag_and_never_adds_music_or_bpm(self):
        prompt, bpm = build_prompt(
            None,
            1,
            style="TrackType: Sound Effect, one ceramic chime, sharp attack, short decay",
        )

        self.assertIsNone(bpm)
        self.assertTrue(prompt.startswith("TrackType: SFX"))
        self.assertNotIn("TrackType: Music", prompt)
        self.assertNotIn("BPM", prompt)

    def test_freeform_song_prompts_do_not_append_background_utility_language(self):
        for index in range(1, 7):
            prompt, _ = build_prompt(None, index, style="dark electro rock, live drums, baritone guitar")
            lowered = prompt.lower()
            self.assertNotIn("background-ready", lowered)
            self.assertNotIn("non-distracting", lowered)

    def test_freeform_prompt_adds_recommended_music_tags(self):
        instrumental_prompt, _ = build_prompt(None, 1, style="ambient techno instrumental", instrumental=True)
        vocal_prompt, _ = build_prompt(None, 1, style="ghost choir over ambient techno", instrumental=False)

        self.assertIn("TrackType: Music", instrumental_prompt)
        self.assertIn("VocalType: Instrumental", instrumental_prompt)
        self.assertIn("TrackType: Music", vocal_prompt)
        self.assertNotIn("VocalType: Instrumental", vocal_prompt)

    def test_user_supplied_music_tags_are_not_duplicated(self):
        prompt, _ = build_prompt(
            None,
            1,
            style="TrackType: Music, VocalType: Instrumental, Detroit techno, 130 BPM",
        )

        self.assertEqual(prompt.count("TrackType: Music"), 1)
        self.assertEqual(prompt.count("VocalType: Instrumental"), 1)

    def test_instrumental_negative_avoids_vocals_without_invoking_lyric_workflow(self):
        lowered = NEGATIVE_PROMPT_INSTRUMENTAL.lower()
        for required in (
            "vocals",
            "singing",
            "rapping",
            "speech",
            "spoken words",
            "chants",
            "choir",
            "vocal chops",
            "crowd noise",
            "piercing lead",
            "harsh upper mids",
            "sirens",
            "sudden drops",
            "trailer risers",
            "cinematic booms",
            "clipping",
            "abrupt genre switch",
            "jarring transition",
        ):
            self.assertIn(required, lowered)
        self.assertNotIn("lyrics", lowered)

    def test_slugify_style_is_filename_safe(self):
        self.assertEqual(slugify_style("Trance / Hip Hop + Jazz!"), "trance-hip-hop-jazz")

    def test_extract_bpm(self):
        self.assertEqual(extract_bpm("dark garage 126 BPM with swung drums"), 126)
        self.assertIsNone(extract_bpm("dark garage with swung drums"))

    def test_generate_accepts_style_first_cli(self):
        parser = build_parser()
        args = parser.parse_args(
            [
                "generate",
                "--model-dir",
                "models/stable-audio-3-medium",
                "--style",
                "trance hip hop jazz",
                "--minutes",
                "1",
                "--output",
                "out",
            ]
        )

        self.assertEqual(args.style, "trance hip hop jazz")
        self.assertIsNone(args.recipe)

    def test_prompt_and_generate_accept_omit_bpm(self):
        parser = build_parser()
        prompt_args = parser.parse_args(
            ["prompt", "--style", "free-time drone", "--omit-bpm"]
        )
        generate_args = parser.parse_args(
            [
                "generate",
                "--model-dir",
                "models/stable-audio-3-medium",
                "--style",
                "free-time drone",
                "--omit-bpm",
                "--minutes",
                "1",
                "--output",
                "out",
            ]
        )

        self.assertTrue(prompt_args.omit_bpm)
        self.assertTrue(generate_args.omit_bpm)

    def test_instrumental_generate_defaults_to_eight_steps_and_cfg_two(self):
        parser = build_parser()
        args = parser.parse_args(
            [
                "generate",
                "--model-dir",
                "models/stable-audio-3-medium",
                "--style",
                "ambient techno",
                "--minutes",
                "1",
                "--output",
                "out",
            ]
        )

        self.assertEqual(args.steps, 8)
        self.assertIsNone(args.cfg_scale)
        self.assertEqual(resolved_cfg_scale(args), 2.0)

    def test_generate_preserves_explicit_cfg_one_override_and_allow_vocals_default(self):
        parser = build_parser()
        explicit_one = parser.parse_args(
            [
                "generate",
                "--model-dir",
                "models/stable-audio-3-medium",
                "--style",
                "ambient techno",
                "--cfg-scale",
                "1.0",
                "--minutes",
                "1",
                "--output",
                "out",
            ]
        )
        allow_vocals_default = parser.parse_args(
            [
                "generate",
                "--model-dir",
                "models/stable-audio-3-medium",
                "--style",
                "ghost choir",
                "--allow-vocals",
                "--minutes",
                "1",
                "--output",
                "out",
            ]
        )
        allow_vocals_explicit = parser.parse_args(
            [
                "generate",
                "--model-dir",
                "models/stable-audio-3-medium",
                "--style",
                "ghost choir",
                "--allow-vocals",
                "--cfg-scale",
                "2.5",
                "--minutes",
                "1",
                "--output",
                "out",
            ]
        )

        self.assertEqual(explicit_one.cfg_scale, 1.0)
        self.assertEqual(resolved_cfg_scale(explicit_one), 1.0)
        self.assertEqual(resolved_cfg_scale(allow_vocals_default), 1.0)
        self.assertEqual(resolved_cfg_scale(allow_vocals_explicit), 2.5)

    def test_cmd_prompt_reports_active_cfg_two_for_instrumental(self):
        inst_out = io.StringIO()
        with redirect_stdout(inst_out):
            rc = main(["prompt", "--style", "deep dub techno, 118 BPM", "--count", "1"])
        self.assertEqual(rc, 0)
        self.assertIn("cfg_scale=2.0", inst_out.getvalue())
        self.assertIn("negative_prompt_status: active", inst_out.getvalue())

        vocal_out = io.StringIO()
        with redirect_stdout(vocal_out):
            rc = main(
                ["prompt", "--style", "ghost choir ambient", "--allow-vocals", "--count", "1"]
            )
        self.assertEqual(rc, 0)
        self.assertIn("negative_prompt_status: inactive", vocal_out.getvalue())
        self.assertIn("cfg_scale=1.0", vocal_out.getvalue())

    def test_cmd_generate_routes_cfg_two_default_and_explicit_one_override(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            model_dir = root / "stable-audio-3-medium"
            model_dir.mkdir()
            calls = []

            def fake_batch(**kwargs):
                calls.append(kwargs)
                return [root / "fake.mp3"]

            with patch("legends_sa3.cli.generate_track_batch", side_effect=fake_batch), patch(
                "legends_sa3.cli.mix_tracks"
            ):
                rc_default = main(
                    [
                        "generate",
                        "--model-dir",
                        str(model_dir),
                        "--style",
                        "dark dub techno",
                        "--minutes",
                        "1",
                        "--output",
                        str(root / "out-default"),
                    ]
                )
                rc_override = main(
                    [
                        "generate",
                        "--model-dir",
                        str(model_dir),
                        "--style",
                        "dark dub techno",
                        "--cfg-scale",
                        "1.0",
                        "--minutes",
                        "1",
                        "--output",
                        str(root / "out-override"),
                    ]
                )

            self.assertEqual(rc_default, 0)
            self.assertEqual(rc_override, 0)
            self.assertEqual(calls[0]["cfg_scale"], 2.0)
            self.assertEqual(calls[0]["negative_prompt"], NEGATIVE_PROMPT_INSTRUMENTAL)
            self.assertEqual(calls[1]["cfg_scale"], 1.0)
            self.assertEqual(calls[1]["negative_prompt"], NEGATIVE_PROMPT_INSTRUMENTAL)

    def test_generate_track_batch_applies_negative_at_cfg_two_and_warns_at_cfg_one(self):
        class FakeTensor:
            def to(self, _dtype):
                return self

            def clamp(self, _lo, _hi):
                return self

            def cpu(self):
                return self

            def __getitem__(self, _idx):
                return self

        recorded_calls = []

        class FakeModel:
            model = types.SimpleNamespace(sample_rate=44100)
            model_config = {"sample_size": 441000}

            def generate(self, **kwargs):
                recorded_calls.append(kwargs)
                return FakeTensor()

        fake_torch = types.SimpleNamespace(float32="float32")
        fake_torchaudio = types.SimpleNamespace(
            save=lambda path, _data, _sr: Path(path).write_bytes(b"RIFFfake")
        )

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            model_dir = root / "stable-audio-3-medium"
            model_dir.mkdir()

            with patch(
                "legends_sa3.sa3_runner.load_model",
                return_value=(FakeModel(), fake_torch, fake_torchaudio),
            ), patch(
                "legends_sa3.sa3_runner.convert_audio_to_mp3",
                side_effect=lambda _w, mp3, _b: mp3.write_bytes(b"ID3fake"),
            ):
                stderr_default = io.StringIO()
                with redirect_stderr(stderr_default):
                    generate_track_batch(
                        model_dir=model_dir,
                        stable_audio_repo=None,
                        lora_ckpt_paths=None,
                        lora_strength=None,
                        output_dir=root / "out-cfg2",
                        recipe=None,
                        style="dark technical trip-hop, 98 BPM",
                        track_count=1,
                        track_seconds=10,
                        steps=8,
                        seed_base=1,
                        mp3_bitrate="320k",
                    )

                stderr_one = io.StringIO()
                with redirect_stderr(stderr_one):
                    generate_track_batch(
                        model_dir=model_dir,
                        stable_audio_repo=None,
                        lora_ckpt_paths=None,
                        lora_strength=None,
                        output_dir=root / "out-cfg1",
                        recipe=None,
                        style="dark technical trip-hop, 98 BPM",
                        track_count=1,
                        track_seconds=10,
                        steps=8,
                        cfg_scale=1.0,
                        seed_base=1,
                        mp3_bitrate="320k",
                    )

            self.assertEqual(stderr_default.getvalue(), "")
            self.assertEqual(recorded_calls[0]["cfg_scale"], 2.0)
            self.assertEqual(recorded_calls[0]["negative_prompt"], NEGATIVE_PROMPT_INSTRUMENTAL)
            manifest_cfg2 = json.loads(
                (root / "out-cfg2" / "manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(manifest_cfg2["cfg_scale"], 2.0)
            self.assertTrue(manifest_cfg2["negative_prompt_applied"])
            self.assertEqual(manifest_cfg2["effective_negative_prompt"], NEGATIVE_PROMPT_INSTRUMENTAL)

            warning_text = stderr_one.getvalue()
            self.assertIn("WARNING", warning_text)
            self.assertIn("cfg_scale=1.0", warning_text)
            self.assertIn("bypasses", warning_text)
            self.assertEqual(recorded_calls[1]["cfg_scale"], 1.0)
            self.assertIsNone(recorded_calls[1]["negative_prompt"])
            manifest_cfg1 = json.loads(
                (root / "out-cfg1" / "manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(manifest_cfg1["cfg_scale"], 1.0)
            self.assertFalse(manifest_cfg1["negative_prompt_applied"])
            self.assertIsNone(manifest_cfg1["effective_negative_prompt"])

            with self.assertRaises(ValueError):
                generate_track_batch(
                    model_dir=model_dir,
                    stable_audio_repo=None,
                    lora_ckpt_paths=None,
                    lora_strength=None,
                    output_dir=root / "out-invalid",
                    recipe=None,
                    style="dark dub",
                    track_count=1,
                    track_seconds=10,
                    steps=8,
                    cfg_scale=0.0,
                    seed_base=1,
                    mp3_bitrate="320k",
                )

    def test_genre_alias_maps_to_recipe(self):
        parser = build_parser()
        args = parser.parse_args(
            [
                "generate",
                "--model-dir",
                "models/stable-audio-3-medium",
                "--genre",
                "trip-hop-trance",
                "--minutes",
                "1",
                "--output",
                "out",
            ]
        )

        self.assertEqual(args.recipe, "trip-hop-trance")

    def test_generate_accepts_native_lora_args(self):
        parser = build_parser()
        args = parser.parse_args(
            [
                "generate",
                "--model-dir",
                "models/stable-audio-3-medium",
                "--style",
                "industrial trance",
                "--minutes",
                "1",
                "--output",
                "out",
                "--lora-ckpt-path",
                "adapters/eisbach/model.safetensors",
                "--lora-ckpt-path",
                "adapters/other/model.safetensors",
                "--lora-strength",
                "0.75",
            ]
        )

        self.assertEqual(
            args.lora_ckpt_paths,
            ["adapters/eisbach/model.safetensors", "adapters/other/model.safetensors"],
        )
        self.assertEqual(args.lora_strength, 0.75)

    def test_lora_studio_import_cli(self):
        parser = build_parser()
        args = parser.parse_args(
            [
                "lora-studio",
                "import",
                "state/runs/my-style/5000.safetensors",
                "--name",
                "my-style",
                "--source-run",
                "my-style",
            ]
        )

        self.assertEqual(args.source, "state/runs/my-style/5000.safetensors")
        self.assertEqual(args.name, "my-style")
        self.assertEqual(args.source_run, "my-style")

    def test_lora_studio_install_is_clone_only_by_default(self):
        parser = build_parser()
        args = parser.parse_args(["lora-studio", "install"])

        self.assertFalse(args.run_underfit_install)
        self.assertFalse(args.with_setup)
        self.assertEqual(args.backend, "sa3")


if __name__ == "__main__":
    unittest.main()
