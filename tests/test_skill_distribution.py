import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from legends_sa3.skill_distribution import bundled_skill_path, install_bundled_skill, validate_skill

ROOT = Path(__file__).resolve().parents[1]


class SkillDistributionTests(unittest.TestCase):
    def assert_portable_skill(self, skill_root: Path):
        markdown_link = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
        for markdown_path in skill_root.rglob("*.md"):
            text = markdown_path.read_text(encoding="utf-8")
            lowered = text.lower()
            self.assertNotIn("e:\\empire", lowered)
            self.assertNotIn("c:\\users\\", lowered)
            self.assertNotIn("[[", text)
            for target in markdown_link.findall(text):
                if "://" in target or target.startswith("#") or target.startswith("mailto:"):
                    continue
                resolved = (markdown_path.parent / target.split("#", 1)[0]).resolve()
                self.assertTrue(resolved.is_file(), f"{markdown_path}: {target}")
                self.assertIn(skill_root.resolve(), resolved.parents)

    def test_python_package_bundle_validates(self):
        self.assertEqual(validate_skill(bundled_skill_path()), [])

    def test_python_package_bundle_installs_only_to_explicit_target(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "agent-skills"
            installed = install_bundled_skill(target)

            self.assertEqual(installed, target.resolve() / "legends-stable-audio-3")
            self.assertEqual(validate_skill(installed), [])
            self.assert_portable_skill(installed)
            with self.assertRaises(FileExistsError):
                install_bundled_skill(target)

    def test_repo_registers_no_module_skill(self):
        # Router-native reset: the repo must not register
        # legends-stable-audio-3 as its own skill. Only the pinned
        # cto-legends router copy may live under skills/.
        self.assertFalse((ROOT / "skills" / "legends-stable-audio-3").exists())
        self.assertFalse((ROOT / "SKILL.md").is_file())
        self.assertFalse((ROOT / "skill-package.json").is_file())
        for mirror in (ROOT / ".agents" / "skills", ROOT / ".claude" / "skills"):
            self.assertFalse(mirror.is_dir() and any(mirror.iterdir()))
        vendored = ROOT / "skills" / "cto-legends" / "SKILL.md"
        self.assertTrue(vendored.is_file())
        all_skills = [
            p.relative_to(ROOT).as_posix()
            for p in ROOT.rglob("SKILL.md")
            if not any(part in {".git", ".venv", "build", "dist"} for part in p.parts)
        ]
        self.assertEqual(all_skills, ["skills/cto-legends/SKILL.md"])

    def test_install_bundled_skill_rejects_symlink_target_and_destination(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "skills"
            target.mkdir()
            with patch(
                "legends_sa3.hosted._is_symlink_or_junction",
                side_effect=lambda p: Path(p).name == "skills",
            ):
                with self.assertRaisesRegex(ValueError, "symlinked or junctioned"):
                    install_bundled_skill(target)

            with patch(
                "legends_sa3.hosted._is_symlink_or_junction",
                side_effect=lambda p: Path(p).name == "legends-stable-audio-3",
            ):
                with self.assertRaisesRegex(ValueError, "symlinked or junctioned"):
                    install_bundled_skill(target)

    @unittest.skipUnless(sys.platform == "win32", "Windows NTFS junction skill install guard test")
    def test_install_bundled_skill_rejects_windows_ntfs_junction_target_and_destination(self):
        import _winapi

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            victim = root / "victim"
            victim.mkdir()
            junc_target = root / "junc-target"
            _winapi.CreateJunction(str(victim), str(junc_target))
            try:
                with self.assertRaisesRegex(ValueError, "symlinked or junctioned"):
                    install_bundled_skill(junc_target)
                self.assertEqual(list(victim.iterdir()), [])
            finally:
                os.rmdir(junc_target)

            parent = root / "skills"
            parent.mkdir()
            junc_dest = parent / "legends-stable-audio-3"
            _winapi.CreateJunction(str(victim), str(junc_dest))
            try:
                with self.assertRaisesRegex(ValueError, "symlinked or junctioned"):
                    install_bundled_skill(parent)
                self.assertEqual(list(victim.iterdir()), [])
            finally:
                os.rmdir(junc_dest)


if __name__ == "__main__":
    unittest.main()
