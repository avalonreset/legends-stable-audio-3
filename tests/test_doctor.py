import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from legends_sa3._runtime import require_executable, resolve_executable, write_json_atomic
from legends_sa3.doctor import ffprobe_duration, run_doctor
from legends_sa3.lora_studio import ensure_bash_available, ensure_git_available
from legends_sa3.mixer import decode_audio, start_encoder
from legends_sa3.sa3_runner import convert_audio_to_mp3


class DoctorTests(unittest.TestCase):
    def test_doctor_reports_platform_and_cuda_backend(self):
        with patch(
            "legends_sa3.doctor.detect_torch",
            return_value=(True, True, False, "Test GPU", 24.0),
        ), patch("legends_sa3.doctor.platform.system", return_value="Windows"), patch(
            "legends_sa3.doctor.platform.machine", return_value="AMD64"
        ), patch("legends_sa3.doctor.platform.python_version", return_value="3.12.1"), patch(
            "legends_sa3.doctor.resolve_executable", return_value="/usr/bin/tool"
        ), patch("legends_sa3.doctor.importlib.util.find_spec", return_value=None):
            report = run_doctor()
        self.assertEqual(report.platform, "windows")
        self.assertEqual(report.architecture, "amd64")
        self.assertEqual(report.local_medium_backend, "cuda")
        self.assertTrue(report.ffmpeg)
        self.assertTrue(report.ffprobe)

    def test_doctor_reports_mps_without_claiming_mps_generation(self):
        with patch(
            "legends_sa3.doctor.detect_torch",
            return_value=(True, False, True, None, None),
        ), patch("legends_sa3.doctor.platform.system", return_value="Darwin"), patch(
            "legends_sa3.doctor.platform.machine", return_value="arm64"
        ), patch("legends_sa3.doctor.platform.python_version", return_value="3.12.1"), patch(
            "legends_sa3.doctor.resolve_executable", return_value=None
        ), patch("legends_sa3.doctor.importlib.util.find_spec", return_value=None):
            report = run_doctor()
        self.assertEqual(report.platform, "darwin")
        self.assertTrue(report.mps)
        self.assertEqual(report.local_medium_backend, "cpu")
        self.assertFalse(report.ffmpeg)
        self.assertFalse(report.ffprobe)

    def test_resolve_executable_rejects_cwd_shims_relative_and_non_exe_on_windows(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cwd_dir = root / "untrusted-cwd"
            cwd_dir.mkdir()
            trusted_bin = root / "trusted-bin"
            trusted_bin.mkdir()
            rel_bin = cwd_dir / "relbin"
            rel_bin.mkdir()

            for tool in ("bash", "ffmpeg", "ffprobe", "git"):
                for ext in (".cmd", ".bat", ".vbs", ".ps1", ".exe"):
                    (cwd_dir / f"{tool}{ext}").write_text("@echo evil\n", encoding="utf-8")
                    (rel_bin / f"{tool}{ext}").write_text("@echo evil\n", encoding="utf-8")
                for ext in (".cmd", ".bat", ".vbs", ".ps1"):
                    (trusted_bin / f"{tool}{ext}").write_text("@echo wrapper\n", encoding="utf-8")

            previous_cwd = os.getcwd()
            try:
                os.chdir(cwd_dir)
                poisoned_path = os.pathsep.join(
                    ["", ".", "relbin", str(cwd_dir), str(trusted_bin)]
                )
                with patch.object(sys, "platform", "win32"), patch.dict(
                    os.environ, {"PATH": poisoned_path}
                ):
                    for tool in ("bash", "ffmpeg", "ffprobe", "git"):
                        self.assertIsNone(
                            resolve_executable(tool),
                            f"{tool} must not resolve CWD shims or non-.exe wrappers",
                        )
                    self.assertIsNone(resolve_executable("bash.cmd"))
                    self.assertIsNone(resolve_executable("subdir/ffmpeg"))
                    with self.assertRaises(RuntimeError):
                        ensure_bash_available()
                    with self.assertRaises(RuntimeError):
                        ensure_git_available()
                    with self.assertRaises(FileNotFoundError):
                        require_executable("ffmpeg")

                    # Now add real .exe files only in trusted_bin; CWD still comes earlier in PATH.
                    for tool in ("bash", "ffmpeg", "ffprobe", "git"):
                        (trusted_bin / f"{tool}.exe").write_bytes(b"MZ")
                        resolved = resolve_executable(tool)
                        self.assertEqual(resolved, str((trusted_bin / f"{tool}.exe").resolve()))
            finally:
                os.chdir(previous_cwd)

    @unittest.skipUnless(sys.platform == "win32", "Windows NTFS directory junction PATH test")
    def test_resolve_executable_skips_windows_ntfs_junction_path_entry(self):
        import _winapi

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "real-bin"
            target.mkdir()
            (target / "ffmpeg.exe").write_bytes(b"MZ")
            junc = root / "junc-bin"
            _winapi.CreateJunction(str(target), str(junc))
            try:
                with patch.dict(os.environ, {"PATH": str(junc)}):
                    self.assertIsNone(resolve_executable("ffmpeg"))
            finally:
                os.rmdir(junc)

    def test_resolve_executable_posix_skips_empty_relative_and_symlink_dirs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cwd_dir = root / "cwd"
            cwd_dir.mkdir()
            good_dir = root / "bin"
            good_dir.mkdir()
            exe = good_dir / "ffmpeg"
            exe.write_text("#!/bin/sh\n", encoding="utf-8")
            exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
            cwd_exe = cwd_dir / "ffmpeg"
            cwd_exe.write_text("#!/bin/sh\n", encoding="utf-8")
            cwd_exe.chmod(cwd_exe.stat().st_mode | stat.S_IXUSR)

            previous_cwd = os.getcwd()
            try:
                os.chdir(cwd_dir)
                path_val = os.pathsep.join(["", ".", "bin", str(good_dir)])
                with patch.object(sys, "platform", "linux"), patch.dict(
                    os.environ, {"PATH": path_val}
                ), patch("os.access", return_value=True):
                    self.assertEqual(resolve_executable("ffmpeg"), str(exe.resolve()))

                with patch.object(sys, "platform", "linux"), patch.dict(
                    os.environ, {"PATH": str(good_dir)}
                ), patch(
                    "legends_sa3._runtime._is_symlink_or_junction",
                    side_effect=lambda p: Path(p) == good_dir,
                ):
                    self.assertIsNone(resolve_executable("ffmpeg"))
            finally:
                os.chdir(previous_cwd)

    def test_audio_subprocess_wrappers_invoke_resolved_absolute_binary(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            audio = root / "clip.wav"
            audio.write_bytes(b"RIFFfake")
            out_mp3 = root / "out.mp3"

            fake_proc = MagicMock(returncode=0, stdout="12.5\n", stderr="")
            with patch(
                "legends_sa3.doctor.require_executable", return_value="/trusted/ffprobe"
            ), patch("legends_sa3.doctor.subprocess.run", return_value=fake_proc) as run_mock:
                self.assertEqual(ffprobe_duration(audio), 12.5)
                self.assertEqual(run_mock.call_args[0][0][0], "/trusted/ffprobe")

            fake_decode = MagicMock(returncode=0, stdout=b"\x00" * 16, stderr=b"")
            with patch(
                "legends_sa3.mixer.require_executable", return_value="/trusted/ffmpeg"
            ), patch("legends_sa3.mixer.subprocess.run", return_value=fake_decode) as run_mock:
                decode_audio(audio, 44100, 2)
                self.assertEqual(run_mock.call_args[0][0][0], "/trusted/ffmpeg")

            with patch(
                "legends_sa3.mixer.require_executable", return_value="/trusted/ffmpeg"
            ), patch("legends_sa3.mixer.subprocess.Popen") as popen_mock:
                start_encoder(out_mp3, 44100, 2, "320k")
                self.assertEqual(popen_mock.call_args[0][0][0], "/trusted/ffmpeg")

            with patch(
                "legends_sa3.sa3_runner.require_executable", return_value="/trusted/ffmpeg"
            ), patch("legends_sa3.sa3_runner.subprocess.run") as run_mock:
                convert_audio_to_mp3(audio, out_mp3, "320k")
                self.assertEqual(run_mock.call_args[0][0][0], "/trusted/ffmpeg")

    def test_write_json_atomic_enforces_overwrite_and_leaves_no_temp_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "manifest.json"
            written = write_json_atomic(target, {"ok": True}, overwrite=False, label="manifest")
            self.assertEqual(written, target.resolve())
            self.assertEqual(target.read_bytes(), b'{\n  "ok": true\n}\n')
            self.assertEqual(list(root.glob("*.tmp")), [])

            with self.assertRaisesRegex(FileExistsError, "--overwrite"):
                write_json_atomic(target, {"ok": False}, overwrite=False, label="manifest")
            self.assertEqual(target.read_bytes(), b'{\n  "ok": true\n}\n')
            self.assertEqual(list(root.glob("*.tmp")), [])

            write_json_atomic(target, {"ok": "replaced"}, overwrite=True, label="manifest")
            self.assertIn(b'"replaced"', target.read_bytes())


if __name__ == "__main__":
    unittest.main()
