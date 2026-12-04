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
                    [
                        "",
                        ".",
                        "..",
                        "relbin",
                        "C:bin",
                        f"{trusted_bin}\n",
                        f"{trusted_bin}\r",
                        str(trusted_bin / ".." / "trusted-bin"),
                        str(cwd_dir),
                        str(trusted_bin),
                    ]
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
                    self.assertIsNone(resolve_executable(r"subdir\ffmpeg"))
                    self.assertIsNone(resolve_executable("ffmpeg\n"))
                    self.assertIsNone(resolve_executable("ffmpeg\x00"))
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

                    # NUL/CR/LF-containing PATH entries are rejected even if targeting trusted_bin.
                    with patch("legends_sa3._runtime.os.environ", {"PATH": f"{trusted_bin}\x00"}):
                        self.assertIsNone(resolve_executable("ffmpeg"))

                    # A symlinked .exe resolving to a non-.exe wrapper or into CWD must be rejected.
                    resolved_trusted_bin = trusted_bin.resolve()
                    resolved_ffmpeg = resolved_trusted_bin / "ffmpeg.exe"
                    resolved_fake_shim = (trusted_bin / "ffmpeg.cmd").resolve()
                    resolved_cwd_ffmpeg = (cwd_dir / "ffmpeg.exe").resolve()
                    real_resolve = Path.resolve

                    def resolve_to_cmd(path_obj: Path, *args, **kwargs) -> Path:
                        if path_obj == resolved_ffmpeg:
                            return resolved_fake_shim
                        return real_resolve(path_obj, *args, **kwargs)

                    with patch.object(Path, "resolve", autospec=True, side_effect=resolve_to_cmd):
                        self.assertIsNone(resolve_executable("ffmpeg"))

                    def resolve_to_cwd_exe(path_obj: Path, *args, **kwargs) -> Path:
                        if path_obj == resolved_ffmpeg:
                            return resolved_cwd_ffmpeg
                        return real_resolve(path_obj, *args, **kwargs)

                    with patch.object(Path, "resolve", autospec=True, side_effect=resolve_to_cwd_exe):
                        self.assertIsNone(resolve_executable("ffmpeg"))

                    # Simulate macOS /var/folders/... symlinked parent directory under win32 platform.
                    with patch(
                        "legends_sa3.hosted._is_symlink_or_junction",
                        return_value=True,
                    ):
                        self.assertEqual(
                            resolve_executable("ffmpeg"),
                            str(resolved_ffmpeg),
                        )
            finally:
                os.chdir(previous_cwd)

    @unittest.skipUnless(sys.platform == "win32", "Windows NTFS directory junction PATH test")
    def test_resolve_executable_windows_ntfs_junction_allows_trusted_and_rejects_cwd(self):
        import _winapi

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "scoop" / "apps" / "ffmpeg" / "7.1" / "bin"
            target.mkdir(parents=True)
            (target / "ffmpeg.exe").write_bytes(b"MZ")
            current_junc = root / "scoop" / "apps" / "ffmpeg" / "current"
            _winapi.CreateJunction(str(target.parent), str(current_junc))

            direct_junc = root / "junc-bin"
            _winapi.CreateJunction(str(target), str(direct_junc))

            cwd_dir = root / "untrusted-cwd"
            cwd_dir.mkdir()
            (cwd_dir / "ffmpeg.exe").write_bytes(b"MZ")
            cwd_junc = root / "junc-cwd"
            _winapi.CreateJunction(str(cwd_dir), str(cwd_junc))

            previous_cwd = os.getcwd()
            try:
                os.chdir(cwd_dir)
                # Legitimate Scoop-style nested junction and direct junction PATH entries succeed.
                with patch.dict(os.environ, {"PATH": str(current_junc / "bin")}):
                    self.assertEqual(
                        resolve_executable("ffmpeg"),
                        str((target / "ffmpeg.exe").resolve()),
                    )
                with patch.dict(os.environ, {"PATH": str(direct_junc)}):
                    self.assertEqual(
                        resolve_executable("ffmpeg"),
                        str((target / "ffmpeg.exe").resolve()),
                    )

                # Junction pointing into CWD must be rejected even if listed alone or ahead of trusted bin.
                with patch.dict(os.environ, {"PATH": str(cwd_junc)}):
                    self.assertIsNone(resolve_executable("ffmpeg"))
                with patch.dict(
                    os.environ, {"PATH": os.pathsep.join([str(cwd_junc), str(direct_junc)])}
                ):
                    self.assertEqual(
                        resolve_executable("ffmpeg"),
                        str((target / "ffmpeg.exe").resolve()),
                    )
            finally:
                os.chdir(previous_cwd)
                os.rmdir(cwd_junc)
                os.rmdir(direct_junc)
                os.rmdir(current_junc)

    def test_resolve_executable_posix_allows_trusted_symlinks_and_rejects_cwd_targets(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cwd_dir = root / "cwd"
            cwd_dir.mkdir()
            good_dir = root / "usr-bin"
            good_dir.mkdir()
            cellar_dir = root / "cellar-bin"
            cellar_dir.mkdir()
            exe = good_dir / "ffmpeg"
            exe.write_text("#!/bin/sh\n", encoding="utf-8")
            exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
            cellar_exe = cellar_dir / "ffmpeg-real"
            cellar_exe.write_text("#!/bin/sh\n", encoding="utf-8")
            cellar_exe.chmod(cellar_exe.stat().st_mode | stat.S_IXUSR)
            cwd_exe = cwd_dir / "ffmpeg"
            cwd_exe.write_text("#!/bin/sh\n", encoding="utf-8")
            cwd_exe.chmod(cwd_exe.stat().st_mode | stat.S_IXUSR)

            previous_cwd = os.getcwd()
            try:
                os.chdir(cwd_dir)
                path_val = os.pathsep.join(["", ".", "..", "usr-bin", str(cwd_dir), str(good_dir)])
                with patch.object(sys, "platform", "linux"), patch.dict(
                    os.environ, {"PATH": path_val}
                ), patch("os.access", return_value=True):
                    self.assertEqual(resolve_executable("ffmpeg"), str(exe.resolve()))

                # Symlinked PATH directory pointing to trusted non-CWD directory succeeds (Linux /bin, Nix).
                # Symlinked PATH directory pointing into CWD is rejected.
                # Symlinked binary preserving argv[0] (Homebrew/multi-call) succeeds when target is outside CWD,
                # and is rejected when target resolves into CWD.
                real_resolve = Path.resolve
                resolved_good_dir = good_dir.resolve()
                resolved_cwd_dir = cwd_dir.resolve()
                resolved_exe = resolved_good_dir / "ffmpeg"
                resolved_cellar_exe = cellar_exe.resolve()
                resolved_cwd_exe = cwd_exe.resolve()
                virtual_trusted_link = root / "bin-link"
                virtual_cwd_link = root / "cwd-link"

                def resolve_dir_links(path_obj: Path, *args, **kwargs) -> Path:
                    if path_obj == virtual_trusted_link:
                        return resolved_good_dir
                    if path_obj == virtual_cwd_link:
                        return resolved_cwd_dir
                    return real_resolve(path_obj, *args, **kwargs)

                with patch.object(sys, "platform", "linux"), patch.object(
                    Path, "resolve", autospec=True, side_effect=resolve_dir_links
                ), patch("os.access", return_value=True):
                    with patch.dict(os.environ, {"PATH": str(virtual_trusted_link)}):
                        self.assertEqual(resolve_executable("ffmpeg"), str(resolved_exe))
                    with patch.dict(os.environ, {"PATH": str(virtual_cwd_link)}):
                        self.assertIsNone(resolve_executable("ffmpeg"))

                def resolve_homebrew_binary(path_obj: Path, *args, **kwargs) -> Path:
                    if path_obj == resolved_exe:
                        return resolved_cellar_exe
                    return real_resolve(path_obj, *args, **kwargs)

                with patch.object(sys, "platform", "linux"), patch.dict(
                    os.environ, {"PATH": str(good_dir)}
                ), patch.object(
                    Path, "resolve", autospec=True, side_effect=resolve_homebrew_binary
                ), patch("os.access", return_value=True) as access_mock:
                    # Preserves symlinked candidate path for argv[0] dispatch, checks X_OK on target.
                    self.assertEqual(resolve_executable("ffmpeg"), str(resolved_exe))
                    access_mock.assert_called_with(resolved_cellar_exe, os.X_OK)

                def resolve_binary_into_cwd(path_obj: Path, *args, **kwargs) -> Path:
                    if path_obj == resolved_exe:
                        return resolved_cwd_exe
                    return real_resolve(path_obj, *args, **kwargs)

                with patch.object(sys, "platform", "linux"), patch.dict(
                    os.environ, {"PATH": str(good_dir)}
                ), patch.object(
                    Path, "resolve", autospec=True, side_effect=resolve_binary_into_cwd
                ), patch("os.access", return_value=True):
                    self.assertIsNone(resolve_executable("ffmpeg"))

                if sys.platform != "win32":
                    # Real POSIX symlinks (runs on Linux and macOS CI).
                    posix_trusted_link = root / "real-bin-link"
                    posix_trusted_link.symlink_to(good_dir, target_is_directory=True)
                    posix_cwd_link = root / "real-cwd-link"
                    posix_cwd_link.symlink_to(cwd_dir, target_is_directory=True)
                    homebrew_bin = root / "homebrew-bin"
                    homebrew_bin.mkdir()
                    (homebrew_bin / "ffmpeg").symlink_to(cellar_exe)
                    evil_bin = root / "evil-bin"
                    evil_bin.mkdir()
                    (evil_bin / "ffmpeg").symlink_to(cwd_exe)

                    with patch.dict(os.environ, {"PATH": str(posix_trusted_link)}):
                        self.assertEqual(resolve_executable("ffmpeg"), str(exe.resolve()))
                    with patch.dict(os.environ, {"PATH": str(posix_cwd_link)}):
                        self.assertIsNone(resolve_executable("ffmpeg"))
                    with patch.dict(os.environ, {"PATH": str(homebrew_bin)}):
                        self.assertEqual(
                            resolve_executable("ffmpeg"),
                            str(homebrew_bin.resolve() / "ffmpeg"),
                        )
                    with patch.dict(os.environ, {"PATH": str(evil_bin)}):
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
