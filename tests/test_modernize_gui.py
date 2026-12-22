"""--with, --modernize, --driver-check, --whats-new, their lint rules and the "New" chip."""
import contextlib
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _home  # noqa: E402,F401 - fake HOME before drstool_gui (and with it QSettings) is loaded

from PySide6.QtWidgets import QApplication  # noqa: E402

from drstool_gui import cli  # noqa: E402
from drstool_gui.catalog_data import NEW_ENV_VARS  # noqa: E402
from drstool_gui.env_widgets import EnvVarsWidget  # noqa: E402
from drstool_gui.lint import lint_config  # noqa: E402
from drstool_gui.settings_manager import SettingsManager  # noqa: E402
from drstool_gui.state import overlay_profile  # noqa: E402
from drstool_gui.sysinfo import SysInfo  # noqa: E402

APP = QApplication.instance() or QApplication([])


def manager(profiles):
    sm = SettingsManager(read_only=True)
    sm._profiles = json.loads(json.dumps(profiles))
    sm._save_profiles = lambda: True
    return sm


class CliTests(unittest.TestCase):
    def run_cli(self, argv, sm):
        out, errs = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "SettingsManager", return_value=sm), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(errs), \
                self.assertRaises(SystemExit) as stop:
            cli.cli_exec(argv)
        return stop.exception.code, out.getvalue(), errs.getvalue()

    def test_run_with_layers(self):
        sm = manager({"Base": {"env_vars": {"A": "1", "B": "1"}, "settings": {"0x10E41E04": "0x1"}},
                      "Extra": {"env_vars": {"B": "2"}}, "Last": {"env_vars": {"C": "3"}}})
        with mock.patch.object(cli.os, "execvpe", side_effect=SystemExit(0)) as run:
            self.run_cli(["--run", "Base", "--with", "Extra", "--env", "D=4", "--with", "Last", "--", "game", "-x"], sm)
        cmd, env = run.call_args[0][1:]
        self.assertEqual(cmd, ["game", "-x"])
        self.assertEqual([env[k] for k in "ABCD"], ["1", "2", "3", "4"])
        self.assertIn("0x10E41E04=0x1", env["DXVK_NVAPI_DRS_SETTINGS"])
        self.assertEqual(self.run_cli(["--run", "Base", "--with", "Nope", "--", "game"], sm)[0], 2)

    def test_modernize_shows_then_writes(self):
        sm = manager({"P": {"env_vars": {"DXVK_FRAME_RATE": "60"}, "notes": "keep"}, "Ok": {"env_vars": {"X": "1"}}})
        code, out, _ = self.run_cli(["--modernize"], sm)
        data = json.loads(out)
        self.assertEqual((code, data["applied"], list(data["profiles"])), (0, False, ["P"]))
        self.assertEqual(sm._profiles["P"]["env_vars"], {"DXVK_FRAME_RATE": "60"})
        self.assertTrue(json.loads(self.run_cli(["--modernize", "P", "--apply"], sm)[1])["applied"])
        self.assertEqual(sm._profiles["P"]["env_vars"], {"DXVK_CONFIG": "dxvk.maxFrameRate = 60"})
        self.assertEqual(sm._profiles["P"]["notes"], "keep")

    def test_modernize_keeps_what_a_layered_profile_results_in(self):
        sm = manager({"Child": {"base": "Base", "env_vars": {"DXVK_FRAME_RATE": "60"}},
                      "Base": {"env_vars": {"DXVK_CONFIG": "dxgi.syncInterval = 0", "VKD3D_CONFIG": "descriptor_heap"}}})
        self.run_cli(["--modernize", "--apply"], sm)
        self.assertEqual(sm.get_profiles()["Child"]["env_vars"],
                         {"DXVK_CONFIG": "dxgi.syncInterval = 0; dxvk.maxFrameRate = 60"})
        self.assertEqual(sm._profiles["Child"]["base"], "Base")
        self.assertEqual(sm.get_profiles()["Base"]["env_vars"], {"DXVK_CONFIG": "dxgi.syncInterval = 0"})

    def test_driver_check(self):
        sm = manager({"P": {"env_vars": {"NVPRESENT_ENABLE_SMOOTH_MOTION": "1"}}, "Q": {"env_vars": {}}})
        code, out, _ = self.run_cli(["--driver-check", "--driver-version", "610.43.02"], sm)
        data = json.loads(out)
        self.assertEqual((code, list(data["profiles"])), (0, ["P"]))
        self.assertIn("ac-shadows", [n["id"] for n in data["general"]])
        self.assertEqual(self.run_cli(["--driver-check", "--driver-version", "nope"], sm)[0], 2)

    def test_whats_new(self):
        code, out, _ = self.run_cli(["--whats-new"], manager({}))
        self.assertEqual((code, set(json.loads(out)[0]["env"])), (0, set(NEW_ENV_VARS)))


class LintAndListTests(unittest.TestCase):
    def test_overlay_keeps_gamescope_of_the_base(self):
        base = {"gamescope_enabled": True, "gamescope_flags": {"-W": "2560"}}
        out = overlay_profile(base, {"env_vars": {"A": "1"}, "gamescope_flags": {"-W": "1920"}})
        self.assertEqual((out["gamescope_enabled"], out["gamescope_flags"]),
                         (True, overlay_profile(base, {})["gamescope_flags"]))

    def test_lint_offers_the_replacement_and_driver_notes(self):
        issues = {i.code: i for i in lint_config({"DXVK_FRAME_RATE": "60", "NVPRESENT_ENABLE_SMOOTH_MOTION": "1"},
                                                 {}, "", False, {}, False, SysInfo(nv_driver="610.43.02"))}
        self.assertIn(("env_set", "DXVK_CONFIG", "dxvk.maxFrameRate = 60"), issues["old-frame-rate"].fixes)
        self.assertIn(("env_unset", "DXVK_FRAME_RATE"), issues["old-frame-rate"].fixes)
        self.assertEqual(issues["driver-smooth-motion-hang"].involved, ["NVPRESENT_ENABLE_SMOOTH_MOTION"])

    def test_new_chip_lists_only_new_variables(self):
        w = EnvVarsWidget(manager({}))
        w.only_new = True
        w.populate()
        self.assertEqual(set(w._visible), set(NEW_ENV_VARS))


if __name__ == "__main__":
    unittest.main()
