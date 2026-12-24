"""Reading, planning and writing a Lutris game config without Qt."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from drstool_core import catalog, lutris_config as lc

FLAGS = catalog.gamescope_flags()
TABLE = lc.flag_lookup(FLAGS)


class SplitTests(unittest.TestCase):
    def test_settings_survive_a_round_trip_through_the_file(self):
        flags = {"--output-width": "2560", "--output-height": "1440", "--framerate-limit": "120",
                 "--hdr-enabled": "", "--filter": "nearest", "--rt": ""}
        env = {"DXVK_HUD": "fps", "DXVK_NVAPI_DRS_SETTINGS": "0x1=0x2", "DXVK_NVAPI_GPU_ARCH": "AD100"}
        system, variables, warnings = lc.split_settings(
            env, gamescope=True, flags=flags, mangohud=True,
            tune=lc.GameTune(-7, "heavy", True), flag_defs=FLAGS)
        self.assertEqual(warnings, [])
        text, *_ = lc.merge("game:\n  exe: a.exe\n", system, variables)
        found = lc.read_config(text, TABLE)
        self.assertTrue(found.gamescope)
        self.assertEqual(found.flags, {**flags, lc.MANGOHUD_KEY: lc.MANGOHUD_PREFIX})
        self.assertEqual(found.env, {"DXVK_HUD": "fps"})
        self.assertEqual((found.drs, found.arch), ("0x1=0x2", "AD100"))
        self.assertEqual(found.tune, lc.GameTune(-7, "heavy", True))
        self.assertEqual(found.gamescope_notes + found.tune_notes, [])

    def test_half_a_resolution_is_reported_and_not_written(self):
        for size in ({"--output-width": "2560"}, {"--output-width": "0", "--output-height": "1440"}):
            system, _env, warnings = lc.split_settings({}, gamescope=True, flags=size, flag_defs=FLAGS)
            self.assertNotIn("gamescope_output_res", system)
            self.assertEqual(len(warnings), 1)

    def test_switched_off_gamescope_is_written_as_off(self):
        self.assertEqual(lc.split_settings({})[0], {"gamescope": False})

    def test_unreadable_values_become_notes(self):
        found = lc.read_config("system:\n  gamescope_output_res: wide\n  gamescope_flags: --no-such-flag\n"
                               f"  prefix_command: {lc.LGTUNE_WRAPPER} RUN x --\n", TABLE)
        self.assertEqual((len(found.gamescope_notes), len(found.tune_notes)), (2, 1))
        for text in ("", "- a list\n", "system: text\n", "system:\n  env: text\n"):
            self.assertEqual(lc.read_config(text, TABLE).env, {})

    def test_unknown_names_with_our_prefix_are_only_reported(self):
        text = "system:\n  env:\n    DXVK_TYPO: '1'\n    DXVK_HUD: fps\n    HOME_MADE: '1'\n"
        self.assertEqual(lc.unrecognised_env(text, {"DXVK_HUD"}), {"DXVK_TYPO"})


class WriteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.file = self.home / "game-1.yml"
        self.original = "# mine\nsystem:\n  env:\n    DXVK_HUD: fps\n    MINE: keep\n"
        self.file.write_text(self.original)
        patch = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.home / "state")})
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, env):
        return lc.write(lc.plan(self.file, self.file.read_text(), {}, env))

    def env(self):
        return (yaml.safe_load(self.file.read_text())["system"].get("env")) or {}

    def test_only_values_we_wrote_are_removed_again(self):
        _target, backup, error = self.write({"DXVK_HUD": "fps", "PROTON_LOG": "1"})
        self.assertIsNone(error)
        self.assertEqual(backup.read_text(), self.original)
        self.assertIn("# mine", self.file.read_text())
        self.write({})
        # DXVK_HUD had the same value before DRSTool: it stays the user's.
        self.assertEqual(self.env(), {"DXVK_HUD": "fps", "MINE": "keep"})

    def test_a_file_changed_after_planning_is_left_alone(self):
        todo = lc.plan(self.file, self.original, {}, {"PROTON_LOG": "1"})
        self.file.write_text("system: {}\n")
        with self.assertRaises(lc.ConfigChanged):
            lc.write(todo)
        self.assertEqual(self.file.read_text(), "system: {}\n")
        self.assertEqual(list(self.home.glob("*.bak")), [])

    def test_a_failed_ownership_record_is_returned_not_raised(self):
        with mock.patch.object(lc, "save_owned", side_effect=OSError("full")):
            self.assertIsInstance(self.write({"PROTON_LOG": "1"})[2], OSError)
        self.assertEqual(self.env()["PROTON_LOG"], "1")

    def test_symlinked_config_stays_a_link(self):
        link = self.home / "link.yml"
        link.symlink_to(self.file)
        lc.write(lc.plan(link, self.original, {}, {"PROTON_LOG": "1"}))
        self.assertTrue(link.is_symlink())
        self.assertEqual(self.env()["PROTON_LOG"], "1")

    def test_old_backups_are_pruned(self):
        for i in range(lc.BACKUP_KEEP + 5):
            (self.home / f"game-1.yml.2020010{i:03d}.bak").write_text("x")
        self.write({"PROTON_LOG": "1"})
        self.assertEqual(len(list(self.home.glob("*.bak"))), lc.BACKUP_KEEP)


if __name__ == "__main__":
    unittest.main()
