import importlib.util
import io
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_script(name: str):
    path = ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


class ReleaseChecksTests(unittest.TestCase):
    def test_release_tree_passes(self):
        result = subprocess.run(
            [sys.executable, "scripts/release_checks.py"],
            cwd=ROOT,
            text=True,
            capture_output=True,
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("release checks: ok", result.stdout)

    def test_check_release_flags_crlf_line_endings(self):
        check_release = _load_script("check_release")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "pyproject.toml").write_bytes(b'version = "0.2.0"\n')
            (root / "src" / "legends_sa3").mkdir(parents=True)
            (root / "src" / "legends_sa3" / "__init__.py").write_bytes(b'__version__ = "0.2.0"\n')
            (root / "CITATION.cff").write_bytes(b'version: "0.2.0"\n')
            (root / "CHANGELOG.md").write_bytes(b"## 0.2.0\n")
            (root / "routes.json").write_bytes(b'{"version": "0.2.0"}\n')
            (root / "crlf_sample.md").write_bytes(b"# Hello\r\nWorld\r\n")

            issues = check_release.check(root)
            self.assertTrue(
                any("CR/CRLF line ending" in item and "crlf_sample.md" in item for item in issues),
                issues,
            )

    def test_validate_archive_enforces_required_files_and_lf_only(self):
        release_checks = _load_script("release_checks")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            wheel_path = root / "legends_stable_audio_3-0.2.0-py3-none-any.whl"
            with zipfile.ZipFile(wheel_path, "w") as whl:
                whl.writestr("legends_stable_audio_3-0.2.0.dist-info/licenses/LICENSE", b"Apache\n")
                whl.writestr("legends_stable_audio_3-0.2.0.dist-info/licenses/NOTICE", b"Notice\n")
                whl.writestr(
                    "legends_stable_audio_3-0.2.0.dist-info/licenses/THIRD_PARTY_NOTICES.md",
                    b"# Notices\n",
                )
                whl.writestr(
                    "legends_sa3/_bundled_skill/legends-stable-audio-3/RECIPE.md",
                    b"---\r\nname: test\r\n---\r\n",
                )
            wheel_errors = release_checks.validate_archive(wheel_path)
            self.assertTrue(
                any("CR/CRLF" in err and "RECIPE.md" in err for err in wheel_errors),
                wheel_errors,
            )
            self.assertTrue(
                any("references/production.md" in err for err in wheel_errors),
                wheel_errors,
            )

            sdist_path = root / "legends_stable_audio_3-0.2.0.tar.gz"
            with tarfile.open(sdist_path, "w:gz") as tar:
                for member_name, payload in (
                    ("pkg-0.2.0/LICENSE", b"Apache\n"),
                    ("pkg-0.2.0/NOTICE", b"Notice\n"),
                    ("pkg-0.2.0/THIRD_PARTY_NOTICES.md", b"# Notices\n"),
                ):
                    info = tarfile.TarInfo(member_name)
                    info.size = len(payload)
                    tar.addfile(info, io.BytesIO(payload))
            sdist_errors = release_checks.validate_archive(sdist_path)
            self.assertTrue(any("/routes.json" in err for err in sdist_errors), sdist_errors)
            self.assertTrue(any("/.legends-router-pin" in err for err in sdist_errors), sdist_errors)
            self.assertTrue(any("references/production.md" in err for err in sdist_errors), sdist_errors)


if __name__ == "__main__":
    unittest.main()
