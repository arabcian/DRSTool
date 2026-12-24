"""SettingsManager on profiles.json files of every format."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _home  # noqa: E402,F401

try:
    from drstool_core import profile_store as ps
    from drstool_gui.profile_io import parse_profile_import
    from drstool_gui.settings_manager import SettingsManager
except ImportError as ex:
    raise unittest.SkipTest(f"PySide6 not available: {ex}")

DATA = Path(__file__).resolve().parent / "data" / "profiles"


class SettingsManagerFormats(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": td.name})
        env.start()
        self.addCleanup(env.stop)
        self.file = SettingsManager._profiles_path()
        self.file.parent.mkdir(parents=True)

    def use(self, name):
        shutil.copy(DATA / f"{name}.json", self.file)
        return self.file.read_bytes()

    def test_v1_is_upgraded_by_the_first_save_and_kept_as_a_copy(self):
        old = self.use("v1")
        sm = SettingsManager()
        self.assertEqual(self.file.read_bytes(), old)       # opening DRSTool writes nothing
        self.assertTrue(sm.set_meta("Base", "note", []))
        self.assertEqual(ps.parse(self.file.read_bytes()).schema, ps.SCHEMA)
        self.assertEqual((self.file.parent / "profiles.v1.json").read_bytes(), old)
        text = self.file.read_bytes()
        again = SettingsManager()
        self.assertEqual(list(again.get_profiles()), ["Base", "Layer"])
        self.assertTrue(again._save_profiles())
        self.assertEqual(self.file.read_bytes(), text)

    def test_newer_file_is_read_only(self):
        raw = self.use("future")
        sm = SettingsManager()
        self.assertIn("99", sm.startup_notice)
        self.assertEqual(list(sm.get_profiles()), ["Base", "Layer"])
        errors = []
        sm.profile_save_error.connect(errors.append)
        self.assertFalse(sm.save_profile("New"))
        self.assertFalse(sm.import_profiles({"X": {}}))
        self.assertEqual(list(sm.get_profiles()), ["Base", "Layer"])
        self.assertEqual(len(errors), 2)
        self.assertEqual(self.file.read_bytes(), raw)

    def test_a_newer_file_appearing_while_running(self):
        self.use("v2")
        sm = SettingsManager()
        raw = self.use("future")
        self.assertIn("99", sm.reload_from_disk(merge=True))
        self.assertFalse(sm.save_profile("New"))
        self.assertEqual(self.file.read_bytes(), raw)
        self.use("v2")                                       # and back again
        sm.reload_from_disk(merge=False)
        self.assertTrue(sm.save_profile("New"))

    def test_corrupt_file_is_moved_aside(self):
        raw = self.use("corrupt")
        sm = SettingsManager()
        self.assertEqual(sm.get_profiles(), {})
        self.assertEqual([p.read_bytes() for p in self.file.parent.glob("profiles.json.corrupt-*")], [raw])

    def test_reserved_name_is_refused(self):
        self.use("v2")
        sm = SettingsManager()
        self.assertFalse(sm.save_profile(ps.RESERVED))
        self.assertNotIn(ps.RESERVED, sm.get_profiles())

    def test_import_of_a_whole_file_skips_the_reserved_key(self):
        self.assertEqual(set(parse_profile_import((DATA / "v2.json").read_text())), {"Base", "Layer"})
        self.assertEqual(set(json.loads((DATA / "v2.json").read_text())), {ps.RESERVED, "Base", "Layer"})


if __name__ == "__main__":
    unittest.main()
