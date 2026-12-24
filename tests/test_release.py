"""Version number, release tag check and the workflow that uses them (no Qt needed)."""
import importlib.util
import sys
import tomllib
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from drstool_core import version  # noqa: E402

_spec = importlib.util.spec_from_file_location("release_check", ROOT / "scripts" / "release_check.py")
rc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rc)


class ReleaseTests(unittest.TestCase):
    def test_pyproject_takes_the_version_from_the_code(self):
        data = tomllib.loads((ROOT / "pyproject.toml").read_text())
        self.assertNotIn("version", data["project"])
        self.assertEqual(data["tool"]["setuptools"]["dynamic"]["version"], {"attr": "drstool_core.version.VERSION"})

    def test_this_version_could_be_released(self):
        self.assertTrue(rc.check("v" + version.VERSION, version.VERSION, (ROOT / "CHANGELOG.md").read_text()))

    def test_wrong_tags_stop_the_release(self):
        log = "## 2026.12.24\ntext\n"
        for tag, ver in (("v2026.12.25", "2026.12.24"), ("2026.12.24", "2026.12.24"), ("v2026.01.02", "2026.01.02"),
                         ("v2026.12.24-rc1", "2026.12.24-rc1"), ("v2026.12.24.1", "2026.12.24.1")):
            with self.assertRaises(ValueError, msg=tag):
                rc.check(tag, ver, log)

    def test_notes_are_one_version_long(self):
        log = "# C\n\n## 2026.12.24.1 (fix)\n\nsecond\n\n## 2026.12.24\n\nfirst\n### Sub\nx\n"
        self.assertEqual(rc.notes(log, "2026.12.24.1"), "second")
        self.assertEqual(rc.notes(log, "2026.12.24"), "first\n### Sub\nx")
        self.assertEqual(rc.notes(log, "2026.12.2"), "")

    def test_commit_only_in_a_checkout(self):
        version.git_commit.cache_clear()
        self.addCleanup(version.git_commit.cache_clear)
        with mock.patch.object(version.subprocess, "run", side_effect=OSError):
            self.assertEqual(version.version_text(), version.VERSION)


if __name__ == "__main__":
    unittest.main()
