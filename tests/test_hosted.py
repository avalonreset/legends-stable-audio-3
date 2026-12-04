import io
import json
import os
import stat
import sys
import tempfile
import types
import unittest
import urllib.error
import wave
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from legends_sa3.cli import main
from legends_sa3.hosted import (
    CONSERVATIVE_REFERENCE_CREDITS,
    PUBLISHED_REFERENCE_CREDITS,
    HostedAPIError,
    LargeRequest,
    _is_symlink_or_junction,
    extract_billing_headers,
    poll_large_result,
    reject_symlink_path,
    submit_large,
    write_public_receipt,
    write_recovery_receipt,
    write_submission_receipt,
)


class FakeResponse:
    def __init__(self, status, body, headers=None):
        self.status = status
        self.body = body
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def getcode(self):
        return self.status

    def read(self, amt=None):
        return self.body if amt is None else self.body[:amt]


class HostedLargeTests(unittest.TestCase):
    def test_result_negotiates_audio_wildcard_for_wav_and_mp3(self):
        for output_format, payload, content_type in [
            ("wav", b"RIFF\x04\x00\x00\x00WAVEdata", "audio/wav"),
            ("mp3", b"ID3\x04\x00\x00\x00\x00\x00\x00data", "audio/mpeg"),
        ]:
            requests = []

            def endpoint(request, timeout):
                requests.append(request)
                if request.get_header("Accept") != "audio/*":
                    raise urllib.error.HTTPError(
                        request.full_url, 400, "unsupported accept", {}, None
                    )
                return FakeResponse(200, payload, {"Content-Type": content_type})

            with self.subTest(output_format=output_format), tempfile.TemporaryDirectory() as temp:
                with patch("legends_sa3.hosted._open_url", side_effect=endpoint):
                    output = Path(temp) / f"result.{output_format}"
                    poll_large_result("existing-job", "secret", output, output_format=output_format)
                self.assertEqual(output.read_bytes(), payload)
                self.assertEqual([request.get_method() for request in requests], ["GET"])

    def test_text_plan_matches_live_schema(self):
        request = LargeRequest(operation="text-to-audio", prompt="Dark dub, 118 BPM")
        plan = request.public_plan()
        self.assertEqual(plan["model"], "stable-audio-3")
        self.assertTrue(plan["endpoint"].endswith("/stable-audio/text-to-audio"))
        self.assertEqual(plan["request"]["duration"], "380")
        self.assertEqual(plan["reference_credits"], 26)

    def test_audio_operations_require_supported_input(self):
        with self.assertRaisesRegex(ValueError, "requires --audio"):
            LargeRequest(operation="audio-to-audio", prompt="Transform").validate()
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "source.wav"
            source.write_bytes(b"RIFFfake")
            request = LargeRequest(
                operation="inpaint",
                prompt="Replace the break",
                duration=100,
                audio=source,
                mask_start=20,
                mask_end=40,
            )
            self.assertEqual(request.form_fields()["mask_end"], "40")

    def test_submit_and_poll_do_not_put_key_in_body_or_receipt(self):
        submitted = FakeResponse(
            202,
            json.dumps({"id": "gen-123"}).encode(),
            {"Content-Type": "application/json"},
        )
        pending = FakeResponse(202, json.dumps({"id": "gen-123", "status": "in-progress"}).encode())
        finished = FakeResponse(
            200,
            b"RIFF\x04\x00\x00\x00WAVEdata",
            {
                "Content-Type": "audio/wav",
                "seed": "42",
                "finish-reason": "SUCCESS",
                "x-request-id": "req-1",
            },
        )
        requests = []

        def fake_urlopen(request, timeout):
            requests.append(request)
            return [submitted, pending, finished][len(requests) - 1]

        with tempfile.TemporaryDirectory() as temp, patch(
            "legends_sa3.hosted._open_url", side_effect=fake_urlopen
        ):
            request = LargeRequest(operation="text-to-audio", prompt="One-shot impact", duration=10)
            generation_id = submit_large(request, "secret-test-key")
            output = Path(temp) / "result.wav"
            result = poll_large_result(
                generation_id,
                "secret-test-key",
                output,
                output_format="wav",
                poll_interval=0,
                sleep=lambda _: None,
            )
            self.assertEqual(result["output"], "result.wav")
            self.assertEqual(output.read_bytes(), b"RIFF\x04\x00\x00\x00WAVEdata")
            self.assertNotIn(b"secret-test-key", requests[0].data)

            receipt = Path(temp) / "receipt.json"
            write_public_receipt(receipt, request, result, confirmed_live_credits=26)
            receipt_text = receipt.read_text(encoding="utf-8")
            self.assertNotIn("secret-test-key", receipt_text)
            self.assertNotIn(str(Path(temp).resolve()), receipt_text)

    def test_submission_receipt_preserves_resume_id_without_private_path(self):
        with tempfile.TemporaryDirectory() as temp:
            request = LargeRequest(operation="text-to-audio", prompt="One-shot impact", duration=10)
            receipt = Path(temp) / "pending.json"
            write_submission_receipt(
                receipt,
                request,
                "gen_123-safe",
                confirmed_live_credits=26,
                output_file=str(Path(temp) / "private" / "result.wav"),
            )
            payload = json.loads(receipt.read_text(encoding="utf-8"))
            self.assertEqual(payload["generation_id"], "gen_123-safe")
            self.assertEqual(payload["output_file"], "result.wav")
            self.assertEqual(payload["status"], "submitted")
            self.assertNotIn(str(Path(temp).resolve()), receipt.read_text(encoding="utf-8"))

    def test_poll_refuses_overwrite_before_network(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "result.wav"
            output.write_bytes(b"existing")
            with patch("legends_sa3.hosted._open_url") as urlopen:
                with self.assertRaisesRegex(FileExistsError, "--overwrite"):
                    poll_large_result("gen-123", "secret", output, output_format="wav")
            urlopen.assert_not_called()

    def test_poll_rejects_non_audio_success_payload(self):
        response = FakeResponse(200, b'{"error":"not audio"}', {"Content-Type": "application/json"})
        with tempfile.TemporaryDirectory() as temp, patch(
            "legends_sa3.hosted._open_url", return_value=response
        ):
            output = Path(temp) / "result.wav"
            with self.assertRaisesRegex(HostedAPIError, "validation failed"):
                poll_large_result("gen-123", "secret", output, output_format="wav")
            self.assertFalse(output.exists())

    def test_submission_network_error_warns_against_duplicate_paid_call(self):
        request = LargeRequest(operation="text-to-audio", prompt="One-shot impact", duration=10)
        with patch(
            "legends_sa3.hosted._open_url",
            side_effect=urllib.error.URLError("connection reset"),
        ):
            with self.assertRaisesRegex(HostedAPIError, "Do not blindly submit again"):
                submit_large(request, "secret")

    def test_runtime_numeric_validation_rejects_bool_fractional_steps_and_nonfinite(self):
        bad_requests = [
            LargeRequest(operation="text-to-audio", prompt="test", steps=4.5),
            LargeRequest(operation="text-to-audio", prompt="test", steps=True),
            LargeRequest(operation="text-to-audio", prompt="test", seed=True),
            LargeRequest(operation="text-to-audio", prompt="test", duration=float("nan")),
            LargeRequest(operation="text-to-audio", prompt="test", cfg_scale=float("inf")),
        ]
        for request in bad_requests:
            with self.subTest(request=request), self.assertRaises(ValueError):
                request.validate()

    def test_poll_requires_nonblank_key_and_finite_timing_before_network(self):
        with tempfile.TemporaryDirectory() as temp, patch(
            "legends_sa3.hosted._open_url"
        ) as open_url:
            output = Path(temp) / "result.wav"
            with self.assertRaisesRegex(ValueError, "STABILITY_API_KEY"):
                poll_large_result("gen-123", "  ", output, output_format="wav")
            with self.assertRaisesRegex(ValueError, "finite"):
                poll_large_result(
                    "gen-123",
                    "secret",
                    output,
                    output_format="wav",
                    timeout=float("nan"),
                )
            with self.assertRaisesRegex(ValueError, "finite"):
                poll_large_result(
                    "gen-123",
                    "secret",
                    output,
                    output_format="wav",
                    poll_interval=float("inf"),
                )
            open_url.assert_not_called()

    def test_submit_requires_202_json_object(self):
        request = LargeRequest(operation="text-to-audio", prompt="test")
        responses = [
            FakeResponse(200, b'{"id":"gen-123"}', {"Content-Type": "application/json"}),
            FakeResponse(202, b"[]", {"Content-Type": "application/json"}),
            FakeResponse(202, b'{"id":"gen-123"}', {"Content-Type": "text/html"}),
        ]
        for response in responses:
            with self.subTest(status=response.status), patch(
                "legends_sa3.hosted._open_url", return_value=response
            ), self.assertRaises(HostedAPIError):
                submit_large(request, "secret")

    def test_poll_retries_transient_get_and_honors_retry_after(self):
        transient = urllib.error.HTTPError(
            "https://api.stability.ai/result",
            429,
            "rate limited",
            {"Retry-After": "3"},
            None,
        )
        finished = FakeResponse(
            200,
            b"RIFF\x04\x00\x00\x00WAVEdata",
            {"Content-Type": "audio/wav"},
        )
        sleeps = []
        with tempfile.TemporaryDirectory() as temp, patch(
            "legends_sa3.hosted._open_url", side_effect=[transient, finished]
        ):
            result = poll_large_result(
                "gen-123",
                "secret",
                Path(temp) / "result.wav",
                output_format="wav",
                poll_interval=1,
                sleep=sleeps.append,
            )
        self.assertEqual(sleeps, [3.0])
        self.assertEqual(result["generation_id"], "gen-123")

    def test_poll_bounds_transient_get_retries(self):
        with tempfile.TemporaryDirectory() as temp, patch(
            "legends_sa3.hosted._open_url",
            side_effect=urllib.error.URLError("offline"),
        ) as open_url:
            with self.assertRaisesRegex(HostedAPIError, "polled again"):
                poll_large_result(
                    "gen-123",
                    "secret",
                    Path(temp) / "result.wav",
                    output_format="wav",
                    poll_interval=0,
                    max_retries=2,
                    sleep=lambda _: None,
                )
        self.assertEqual(open_url.call_count, 3)

    def test_cli_refuses_paid_call_without_confirmation(self):
        with patch.dict(os.environ, {"STABILITY_API_KEY": "test"}):
            with self.assertRaisesRegex(SystemExit, "--confirm-paid"):
                main(
                    [
                        "large",
                        "generate",
                        "--prompt",
                        "test",
                        "--output",
                        "test.wav",
                        "--confirmed-live-credits",
                        "26",
                    ]
                )

    def test_cli_rejects_nonpositive_credit_confirmation(self):
        with patch.dict(os.environ, {"STABILITY_API_KEY": "test"}):
            with self.assertRaisesRegex(SystemExit, "greater than zero"):
                main(
                    [
                        "large",
                        "generate",
                        "--prompt",
                        "test",
                        "--output",
                        "test.wav",
                        "--confirmed-live-credits",
                        "0",
                        "--confirm-paid",
                    ]
                )

    def test_cli_refuses_existing_output_before_paid_submission(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            os.environ, {"STABILITY_API_KEY": "test"}
        ), patch("legends_sa3.cli.submit_large") as submit:
            output = Path(temp) / "result.wav"
            output.write_bytes(b"existing")
            with self.assertRaisesRegex(SystemExit, "--overwrite"):
                main(
                    [
                        "large",
                        "generate",
                        "--prompt",
                        "test",
                        "--output",
                        str(output),
                        "--confirmed-live-credits",
                        "26",
                        "--confirm-paid",
                    ]
                )
            submit.assert_not_called()

    def test_cli_rejects_wrong_output_extension_before_paid_submission(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            os.environ, {"STABILITY_API_KEY": "test"}
        ), patch("legends_sa3.cli.submit_large") as submit:
            with self.assertRaisesRegex(SystemExit, "must end in .wav"):
                main(
                    [
                        "large",
                        "generate",
                        "--prompt",
                        "test",
                        "--output",
                        str(Path(temp) / "result.mp3"),
                        "--confirmed-live-credits",
                        "26",
                        "--confirm-paid",
                    ]
                )
            submit.assert_not_called()

    def test_cli_rejects_directory_output_before_paid_submission(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            os.environ, {"STABILITY_API_KEY": "test"}
        ), patch("legends_sa3.cli.submit_large") as submit:
            output = Path(temp) / "result.wav"
            output.mkdir()
            with self.assertRaisesRegex(SystemExit, "file target is a directory"):
                main(
                    [
                        "large",
                        "generate",
                        "--prompt",
                        "test",
                        "--output",
                        str(output),
                        "--confirmed-live-credits",
                        "26",
                        "--confirm-paid",
                        "--overwrite",
                    ]
                )
            submit.assert_not_called()

    def test_cli_rejects_invalid_input_duration_before_paid_submission(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            os.environ, {"STABILITY_API_KEY": "test"}
        ), patch("legends_sa3.cli.ffprobe_duration", return_value=3.0), patch(
            "legends_sa3.cli.submit_large"
        ) as submit:
            source = Path(temp) / "short.wav"
            source.write_bytes(b"RIFFfake")
            with self.assertRaisesRegex(SystemExit, "6-380 seconds"):
                main(
                    [
                        "large",
                        "generate",
                        "--operation",
                        "audio-to-audio",
                        "--prompt",
                        "test",
                        "--audio",
                        str(source),
                        "--output",
                        str(Path(temp) / "result.wav"),
                        "--confirmed-live-credits",
                        "26",
                        "--confirm-paid",
                    ]
                )
            submit.assert_not_called()

    def test_paid_submission_writes_recovery_receipt_before_polling(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            os.environ, {"STABILITY_API_KEY": "test"}
        ), patch("legends_sa3.cli.submit_large", return_value="gen-123"), patch(
            "legends_sa3.cli.poll_large_result",
            side_effect=TimeoutError("still running"),
        ):
            output = Path(temp) / "result.wav"
            receipt = Path(temp) / "pending.json"
            with self.assertRaisesRegex(SystemExit, "still running"):
                main(
                    [
                        "large",
                        "generate",
                        "--prompt",
                        "test",
                        "--output",
                        str(output),
                        "--receipt",
                        str(receipt),
                        "--confirmed-live-credits",
                        "26",
                        "--confirm-paid",
                    ]
                )
            pending = json.loads(receipt.read_text(encoding="utf-8"))
            self.assertEqual(pending["generation_id"], "gen-123")
            self.assertEqual(pending["status"], "submitted")
            self.assertFalse(output.exists())

    def test_cli_can_resume_existing_generation_without_submission(self):
        result = {
            "generation_id": "gen-123",
            "output": "result.wav",
            "output_format": "wav",
            "bytes": 16,
            "sha256": "abc",
        }
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            os.environ, {"STABILITY_API_KEY": "test"}
        ), patch("legends_sa3.cli.poll_large_result", return_value=result) as poll, patch(
            "legends_sa3.cli.write_recovery_receipt",
            return_value=Path(temp) / "result.wav.receipt.json",
        ), patch("legends_sa3.cli.submit_large") as submit:
            output = Path(temp) / "result.wav"
            code = main(
                [
                    "large",
                    "result",
                    "--generation-id",
                    "gen-123",
                    "--output",
                    str(output),
                ]
            )
            self.assertEqual(code, 0)
            submit.assert_not_called()
            poll.assert_called_once()

    def test_multipart_filename_is_sanitized_against_header_injection(self):
        from legends_sa3.hosted import _safe_multipart_filename

        injected = _safe_multipart_filename('evil"\r\nX-Injected: 1; name="x.wav')
        self.assertNotIn('"', injected)
        self.assertNotIn("\r", injected)
        self.assertNotIn("\n", injected)
        self.assertNotIn(";", injected)

    def test_doctor_json_and_text_are_mutually_exclusive(self):
        from legends_sa3.cli import build_parser

        with self.assertRaises(SystemExit):
            build_parser().parse_args(["doctor", "--json", "--text"])

    def test_preflight_plan_exposes_8_vs_26_credit_discrepancy_and_override(self):
        request = LargeRequest(operation="text-to-audio", prompt="Warm dub chords, 118 BPM")
        default_plan = request.public_plan()
        self.assertEqual(default_plan["reference_credits"], 26)
        self.assertEqual(default_plan["estimated_credits"], 26)
        self.assertEqual(default_plan["published_reference_credits"], PUBLISHED_REFERENCE_CREDITS)
        self.assertEqual(default_plan["conservative_reference_credits"], CONSERVATIVE_REFERENCE_CREDITS)
        self.assertEqual(default_plan["credit_estimate_range"], {"low": 8, "high": 26})
        self.assertIn("8 credits", default_plan["cost_warning"])
        self.assertIn("26 credits", default_plan["cost_warning"])

        override_plan = request.public_plan(credits_per_job=8)
        self.assertEqual(override_plan["estimated_credits"], 8)
        self.assertEqual(override_plan["reference_credits"], 26)
        with self.assertRaisesRegex(ValueError, "greater than zero"):
            request.public_plan(credits_per_job=0)

        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["large", "plan", "--prompt", "Warm dub chords", "--credits-per-job", "8"])
        self.assertEqual(code, 0)
        cli_plan = json.loads(buf.getvalue())
        self.assertEqual(cli_plan["estimated_credits"], 8)
        self.assertEqual(cli_plan["conservative_reference_credits"], 26)

    def test_billing_headers_extracted_recorded_and_printed_by_cli(self):
        billed, billing_headers = extract_billing_headers(
            {
                "Content-Type": "audio/wav",
                "X-Credits-Used": "8",
                "X-Credits-Remaining": "92.5",
                "X-Request-Id": "req-99",
            }
        )
        self.assertEqual(billed, "8")
        self.assertEqual(
            billing_headers,
            {"x-credits-used": "8", "x-credits-remaining": "92.5"},
        )

        finished = FakeResponse(
            200,
            b"RIFF\x04\x00\x00\x00WAVEdata",
            {
                "Content-Type": "audio/wav",
                "Seed": "7",
                "Finish-Reason": "SUCCESS",
                "X-Request-Id": "req-billing",
                "X-Credits-Used": "8",
                "X-Credits-Remaining": "92",
            },
        )
        with tempfile.TemporaryDirectory() as temp, patch(
            "legends_sa3.hosted._open_url", return_value=finished
        ):
            out = Path(temp) / "track.wav"
            result = poll_large_result("gen-bill", "secret", out, output_format="wav")
            self.assertEqual(result["billed_credits"], "8")
            self.assertEqual(
                result["billing_headers"],
                {"x-credits-used": "8", "x-credits-remaining": "92"},
            )
            receipt_path = Path(temp) / "recovery.json"
            write_recovery_receipt(receipt_path, result)
            saved = json.loads(receipt_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["billed_credits"], "8")

        buf = io.StringIO()
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            os.environ, {"STABILITY_API_KEY": "test"}
        ), patch("legends_sa3.cli.submit_large", return_value="gen-bill"), patch(
            "legends_sa3.cli.poll_large_result",
            return_value={
                "generation_id": "gen-bill",
                "output": "track.wav",
                "output_format": "wav",
                "bytes": 16,
                "sha256": "deadbeef",
                "billed_credits": "8",
                "billing_headers": {"x-credits-used": "8", "x-credits-remaining": "92"},
            },
        ), redirect_stdout(buf):
            code = main(
                [
                    "large",
                    "generate",
                    "--prompt",
                    "test",
                    "--output",
                    str(Path(temp) / "track.wav"),
                    "--confirmed-live-credits",
                    "8",
                    "--confirm-paid",
                ]
            )
        self.assertEqual(code, 0)
        stdout = buf.getvalue()
        self.assertIn("billed_credits: 8", stdout)
        self.assertIn("billing_header.x-credits-used: 8", stdout)
        self.assertIn("billing_header.x-credits-remaining: 92", stdout)

    def test_cost_warning_records_empirical_live_api_behaviors(self):
        plan = LargeRequest(operation="text-to-audio", prompt="Warm dub chords").public_plan()
        warning = plan["cost_warning"]
        self.assertIn("8 credits", warning)
        self.assertIn("26 credits", warning)
        self.assertIn("/v1/user/balance", warning)
        self.assertIn("C2PA", warning)

    def test_is_symlink_or_junction_python311_windows_lstat_fallback(self):
        fake_path = Path("fake-reparse-target")
        cases = [
            ("mount_point_junction", 0xA0000003, 0x0410, True),
            ("ntfs_symlink_tag", 0xA000000C, 0x0410, True),
            ("zero_tag_reparse_point", 0x00000000, 0x0410, True),
            ("onedrive_cloud_placeholder", 0x9000001A, 0x0420, False),
            ("normal_directory", 0x00000000, 0x0010, False),
        ]
        for label, reparse_tag, file_attrs, expected in cases:
            fake_stat = types.SimpleNamespace(
                st_mode=stat.S_IFDIR,
                st_reparse_tag=reparse_tag,
                st_file_attributes=file_attrs,
            )
            with self.subTest(case=label), patch.object(
                Path, "is_symlink", return_value=False
            ), patch.object(os.path, "isjunction", None, create=True), patch.object(
                sys, "platform", "win32"
            ), patch("os.lstat", return_value=fake_stat):
                self.assertEqual(_is_symlink_or_junction(fake_path), expected)

        with patch.object(Path, "is_symlink", return_value=False), patch.object(
            os.path, "isjunction", None, create=True
        ), patch.object(sys, "platform", "linux"):
            self.assertFalse(_is_symlink_or_junction(fake_path))

    @unittest.skipUnless(sys.platform == "win32", "Windows NTFS directory junction test")
    def test_windows_ntfs_junction_rejected_by_guard_and_cli(self):
        import _winapi

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            real_dir = root / "real"
            real_dir.mkdir()
            wav_path = real_dir / "tone.wav"
            with wave.open(str(wav_path), "wb") as wav:
                wav.setnchannels(2)
                wav.setsampwidth(2)
                wav.setframerate(8000)
                wav.writeframes(b"\x00\x01" * 1600)

            junc_dir = root / "junc"
            _winapi.CreateJunction(str(real_dir), str(junc_dir))
            try:
                self.assertFalse(junc_dir.is_symlink())
                self.assertTrue(_is_symlink_or_junction(junc_dir))

                with self.assertRaisesRegex(ValueError, "symlinked or junctioned"):
                    reject_symlink_path(junc_dir, "input_dir")
                with self.assertRaisesRegex(ValueError, "parent directory"):
                    reject_symlink_path(junc_dir / "nested" / "out.wav", "output")
                with self.assertRaisesRegex(ValueError, "parent directory"):
                    reject_symlink_path(junc_dir / ".." / "real" / "tone.wav", "traversal")
                with self.assertRaisesRegex(ValueError, "parent directory"):
                    reject_symlink_path(real_dir / ".." / "junc" / "tone.wav", "traversal")

                with self.assertRaisesRegex(SystemExit, "symlinked or junctioned"):
                    main(["analyze", "--input-dir", str(junc_dir), "--pattern", "*.wav"])
                with self.assertRaisesRegex(SystemExit, "symlinked or junctioned"):
                    main(
                        [
                            "large",
                            "plan",
                            "--operation",
                            "audio-to-audio",
                            "--prompt",
                            "test",
                            "--audio",
                            str(junc_dir / "tone.wav"),
                        ]
                    )
            finally:
                os.rmdir(junc_dir)

    def test_api_key_normalization_and_scrubbing_prevent_secret_leakage(self):
        from legends_sa3.hosted import _api_error, _network_error, _normalize_api_key

        self.assertEqual(
            _normalize_api_key("  demo-valid-token-999\r\n"),
            "demo-valid-token-999",
        )

        bad_keys = [
            ("embedded_newline", "demo-SUPERSECRET-123\nX-Evil: 1"),
            ("embedded_cr", "demo-SUPERSECRET-456\rX-Evil: 1"),
            ("embedded_space", "demo-SUPERSECRET 789"),
            ("non_ascii", "demo-SUPERSECRET-\u201cquote"),
            ("control_char", "demo-SUPERSECRET-\x07bell"),
            ("del_char", "demo-SUPERSECRET-\x7fdel"),
        ]
        request = LargeRequest(operation="text-to-audio", prompt="test", duration=10)
        for label, secret in bad_keys:
            with self.subTest(case=label):
                with self.assertRaises(ValueError) as ctx:
                    _normalize_api_key(secret)
                self.assertNotIn("SUPERSECRET", str(ctx.exception))

                with patch("legends_sa3.hosted._open_url") as open_url:
                    with self.assertRaises(ValueError) as sub_ctx:
                        submit_large(request, secret)
                    self.assertNotIn("SUPERSECRET", str(sub_ctx.exception))
                    with tempfile.TemporaryDirectory() as temp:
                        with self.assertRaises(ValueError) as poll_ctx:
                            poll_large_result(
                                "gen-1", secret, Path(temp) / "out.wav", output_format="wav"
                            )
                        self.assertNotIn("SUPERSECRET", str(poll_ctx.exception))
                    open_url.assert_not_called()

                with tempfile.TemporaryDirectory() as temp, patch.dict(
                    os.environ, {"STABILITY_API_KEY": secret}
                ):
                    with self.assertRaises(SystemExit) as cli_ctx:
                        main(
                            [
                                "large",
                                "generate",
                                "--prompt",
                                "test",
                                "--output",
                                str(Path(temp) / "out.wav"),
                                "--confirmed-live-credits",
                                "8",
                                "--confirm-paid",
                            ]
                        )
                    self.assertNotIn("SUPERSECRET", str(cli_ctx.exception))

        # Trailing newline is stripped before header construction, so it never crashes http.client.
        captured_headers = []

        def capture_open(req, timeout):
            captured_headers.append(req.get_header("Authorization"))
            return FakeResponse(202, b'{"id":"gen-clean"}', {"Content-Type": "application/json"})

        with patch("legends_sa3.hosted._open_url", side_effect=capture_open):
            gen_id = submit_large(request, "demo-clean-trailing\r\n")
        self.assertEqual(gen_id, "gen-clean")
        self.assertEqual(captured_headers, ["Bearer demo-clean-trailing"])

        # Defense-in-depth scrubbing in _api_error and _network_error.
        secret_token = "demo-LEAKTEST-987654321"
        http_err = urllib.error.HTTPError(
            "https://api.stability.ai/v2beta/audio",
            401,
            "Unauthorized",
            {},
            io.BytesIO(f"Invalid Authorization: Bearer {secret_token}".encode("utf-8")),
        )
        scrubbed_api = _api_error(http_err, secret=secret_token)
        self.assertNotIn(secret_token, str(scrubbed_api))
        self.assertIn("[REDACTED]", str(scrubbed_api))

        scrubbed_net = _network_error(
            urllib.error.URLError(f"proxy rejected Bearer {secret_token}"),
            submission=True,
            secret=secret_token,
        )
        self.assertNotIn(secret_token, str(scrubbed_net))
        self.assertIn("[REDACTED]", str(scrubbed_net))

    def test_poll_large_result_rechecks_symlink_after_poll_window(self):
        pending = FakeResponse(202, b'{"status":"in-progress"}', {"Content-Type": "application/json"})
        finished = FakeResponse(200, b"RIFF\x04\x00\x00\x00WAVEdata", {"Content-Type": "audio/wav"})
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / "result.wav"
            poisoned = {"active": False}

            def poison_during_sleep(_seconds):
                poisoned["active"] = True

            def fake_is_link(path: Path) -> bool:
                return poisoned["active"] and Path(path).name == "result.wav"

            with patch("legends_sa3.hosted._open_url", side_effect=[pending, finished]), patch(
                "legends_sa3.hosted._is_symlink_or_junction", side_effect=fake_is_link
            ):
                with self.assertRaisesRegex(ValueError, "symlinked or junctioned"):
                    poll_large_result(
                        "gen-toctou",
                        "secret-key",
                        output,
                        output_format="wav",
                        poll_interval=0,
                        sleep=poison_during_sleep,
                    )
            self.assertFalse(output.exists())
            self.assertEqual(list(root.glob("*.tmp")), [])

    def test_reject_symlink_path_validates_literal_cwd_tilde_and_expanded_home(self):
        from legends_sa3.hf_download import download_model

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cwd_dir = root / "untrusted-cwd"
            cwd_dir.mkdir()
            fake_home = root / "fake-home"
            fake_home.mkdir()

            previous_cwd = os.getcwd()
            try:
                os.chdir(cwd_dir)
                cwd_tilde = cwd_dir.resolve() / "~"
                with patch.dict(
                    os.environ, {"HOME": str(fake_home), "USERPROFILE": str(fake_home)}
                ):
                    # Mocked symlink/junction at ./~ in CWD must be caught even though ~ expands to fake_home.
                    with patch(
                        "legends_sa3.hosted._is_symlink_or_junction",
                        side_effect=lambda p: Path(p).resolve() == cwd_tilde or Path(p).name == "~",
                    ):
                        with self.assertRaisesRegex(ValueError, "symlinked or junctioned"):
                            reject_symlink_path(Path("~/models"), "model output directory")

                    # Expanded target in home is also validated.
                    expanded_models = fake_home / "models"
                    with patch(
                        "legends_sa3.hosted._is_symlink_or_junction",
                        side_effect=lambda p: Path(p) == expanded_models,
                    ):
                        with self.assertRaisesRegex(ValueError, "symlinked or junctioned"):
                            reject_symlink_path(Path("~/models"), "model output directory")

                    # Consistent .expanduser() in download_model writes to fake_home, not ./~/...
                    captured_dirs = []

                    def fake_dl(**kwargs):
                        dest = Path(kwargs["local_dir"])
                        captured_dirs.append(dest)
                        (dest / "tokenizer.model").write_bytes(b"tok")

                    fake_hub = types.SimpleNamespace(snapshot_download=fake_dl)
                    with patch.dict(sys.modules, {"huggingface_hub": fake_hub}):
                        out = download_model("optimized", Path("~/models-out"))
                    self.assertEqual(out.resolve(), (fake_home / "models-out").resolve())
                    self.assertEqual(captured_dirs[0].resolve(), (fake_home / "models-out").resolve())
                    self.assertFalse((cwd_dir / "~").exists())

                    # cmd_analyze pre-check also uses .expanduser() so existing ~/report.json is caught before decode.
                    tracks_dir = root / "tracks"
                    tracks_dir.mkdir()
                    wav_path = tracks_dir / "001.wav"
                    with wave.open(str(wav_path), "wb") as wav:
                        wav.setnchannels(2)
                        wav.setsampwidth(2)
                        wav.setframerate(8000)
                        wav.writeframes(b"\x00\x01" * 1600)
                    existing_report = fake_home / "report.json"
                    existing_report.write_text('{"keep": true}\n', encoding="utf-8")
                    with patch("legends_sa3.cli.decode_audio") as decode_mock:
                        with self.assertRaisesRegex(SystemExit, "--overwrite"):
                            main(
                                [
                                    "analyze",
                                    "--input-dir",
                                    str(tracks_dir),
                                    "--pattern",
                                    "*.wav",
                                    "--json-output",
                                    "~/report.json",
                                ]
                            )
                    decode_mock.assert_not_called()
            finally:
                os.chdir(previous_cwd)

    @unittest.skipUnless(sys.platform == "win32", "Windows NTFS CWD tilde junction test")
    def test_windows_cwd_tilde_junction_rejected_by_guard_and_callers(self):
        import _winapi

        from legends_sa3.hf_download import download_model
        from legends_sa3.mixer import mix_tracks
        from legends_sa3.production import render_arrangement

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            victim = root / "victim"
            victim.mkdir()
            cwd_dir = root / "untrusted-cwd"
            cwd_dir.mkdir()
            tracks_dir = root / "tracks"
            tracks_dir.mkdir()
            wav_path = tracks_dir / "001.wav"
            with wave.open(str(wav_path), "wb") as wav:
                wav.setnchannels(2)
                wav.setsampwidth(2)
                wav.setframerate(8000)
                wav.writeframes(b"\x00\x01" * 1600)

            tilde_junc = cwd_dir / "~"
            _winapi.CreateJunction(str(victim), str(tilde_junc))
            previous_cwd = os.getcwd()
            try:
                os.chdir(cwd_dir)
                with self.assertRaisesRegex(ValueError, "symlinked or junctioned"):
                    reject_symlink_path(Path("~/models"), "output")

                calls = []
                fake_hub = types.SimpleNamespace(snapshot_download=lambda **kw: calls.append(kw))
                with patch.dict(sys.modules, {"huggingface_hub": fake_hub}):
                    with self.assertRaisesRegex(ValueError, "symlinked or junctioned"):
                        download_model("optimized", Path("~/models"))
                self.assertEqual(calls, [])

                with self.assertRaisesRegex(ValueError, "symlinked or junctioned"):
                    mix_tracks([wav_path], Path("~/mix.mp3"), crossfade_seconds=0.0)

                doc = {
                    "tracks": [
                        {
                            "source": "001.wav",
                            "selection_reason": "test",
                            "stage": "production",
                        }
                    ],
                    "transitions": [],
                }
                with self.assertRaisesRegex(ValueError, "symlinked or junctioned"):
                    render_arrangement(doc, Path("~/arranged.wav"), base=tracks_dir)

                with self.assertRaisesRegex(SystemExit, "symlinked or junctioned"):
                    main(
                        [
                            "analyze",
                            "--input-dir",
                            str(tracks_dir),
                            "--pattern",
                            "*.wav",
                            "--json-output",
                            "~/report.json",
                        ]
                    )
            finally:
                os.chdir(previous_cwd)
                os.rmdir(tilde_junc)


if __name__ == "__main__":
    unittest.main()
