"""The live line end to end: command line, launcher pages, link state."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _home  # noqa: E402,F401

try:
    from PySide6.QtWidgets import QApplication
    from drstool_core import run_target as rt
    from drstool_gui.game_card import link_status
    from drstool_gui.launchers import HeroicBackend, LEntry, SteamBackend
except ImportError as ex:
    raise unittest.SkipTest(f"PySide6 not available: {ex}")

ROOT = Path(__file__).resolve().parents[1]
APP = QApplication.instance() or QApplication([])
SHOW = [sys.executable, "-c", "import os; print({k: os.environ.get(k) for k in ('DXVK_HUD', 'DRSTOOL_GAME_KEY')})"]


class CommandLine(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.home = Path(td.name)
        self.conf = self.home / ".config" / "drstool"
        self.conf.mkdir(parents=True)
        self.profiles({"Old name": {"env_vars": {"DXVK_HUD": "fps"}}})
        self.links("Old name")

    def profiles(self, data):
        (self.conf / "profiles.json").write_text(json.dumps(data))

    def links(self, profile):
        (self.conf / "game_links.json").write_text(json.dumps(
            {"version": 1, "games": {k: {"profile": profile} for k in ("steam:42", "lutris:g-1")}}))

    def run_cli(self, *argv, **env):
        base = {k: v for k, v in os.environ.items() if not k.startswith(("XDG_", "Steam", "HEROIC", "DRSTOOL"))}
        base["PATH"] = str(self.home) + ":" + base["PATH"]
        tool = self.home / "notify-send"                    # what the desktop would show
        tool.write_text(f'#!/bin/sh\necho "$@" >> {self.home}/notes\n')
        tool.chmod(0o755)
        return subprocess.run([sys.executable, str(ROOT / "DRSTool.py"), *argv], capture_output=True, text=True,
                              env={**base, "HOME": str(self.home), "LANG": "C", **env}, timeout=60)

    def test_same_line_after_a_rename(self):
        for name in ("Old name", "New name"):
            self.profiles({name: {"env_vars": {"DXVK_HUD": "fps"}}})
            self.links(name)
            r = self.run_cli("--run", "@game", "--", *SHOW, SteamAppId="42")
            self.assertEqual((r.returncode, r.stdout.strip()),
                             (0, "{'DXVK_HUD': 'fps', 'DRSTOOL_GAME_KEY': 'steam:42'}"), r.stderr)
        r = self.run_cli("--run", "@game", "--game-key", "lutris:g-1", "--env", "DXVK_HUD=full", "--", *SHOW)
        self.assertIn("'full'", r.stdout)

    def test_unlinked_game_starts_with_a_notice(self):
        r = self.run_cli("--run", "@game", "--", *SHOW, SteamAppId="5")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "{'DXVK_HUD': None, 'DRSTOOL_GAME_KEY': 'steam:5'}"))
        self.assertIn("steam:5", r.stderr)
        for _ in range(100):
            if (self.home / "notes").exists():
                break
            import time
            time.sleep(0.02)
        self.assertIn("steam:5", (self.home / "notes").read_text())

    def test_strict_missing_and_named_profiles(self):
        r = self.run_cli("--run", "@game", "--strict", "--", *SHOW, SteamAppId="5")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.links("Deleted")
        self.assertEqual(self.run_cli("--run", "@game", "--", *SHOW, SteamAppId="42").returncode, 0)
        self.assertEqual(self.run_cli("--run", "Nope", "--", *SHOW).returncode, 2)
        self.profiles({"@game": {"env_vars": {"DXVK_HUD": "mine"}}})
        self.assertIn("mine", self.run_cli("--run", "@game", "--", *SHOW).stdout)

    def test_record_finds_the_profile_too(self):
        r = self.run_cli("--run", "@game", "--record", "--", *SHOW, SteamAppId="42")
        self.assertIn("'DXVK_HUD': 'fps'", r.stdout, r.stderr)
        entry, = (json.loads(p.read_text()) for p in (self.home / ".local/state/drstool/sessions").glob("*.json"))
        self.assertEqual((entry["profile"], entry["game_key"]), ("Old name", "steam:42"))


class Launchers(unittest.TestCase):
    def test_heroic_live_line_clears_the_static_settings_and_back(self):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(rt.shutil, "which", return_value="/usr/bin/drstool"):
            f = Path(td) / "Abc.json"
            f.write_text(json.dumps({"Abc": {"enviromentOptions": [{"key": "MINE", "value": "1"}],
                                             "wrapperOptions": [{"exe": "gamemoderun", "args": ""}]}}))
            be, e = HeroicBackend(), LEntry("Abc", "Abc", f)
            static = {"env": {"DXVK_HUD": "fps", "NOT_IN_CATALOG": "x"}, "gs_on": True, "gs_flags": {}, "gs_cmd": "gamescope --"}
            node = lambda: json.loads(f.read_text())["Abc"]  # noqa: E731
            be.apply(e, static, {})
            live = rt.live_payload(rt.live_command())
            be.apply(e, live, {"written_env": static["env"]})
            self.assertEqual(node()["enviromentOptions"], [{"key": "MINE", "value": "1"}])
            self.assertEqual(node()["wrapperOptions"], [{"exe": "drstool", "args": "--run @game --"},
                                                        {"exe": "gamemoderun", "args": ""}])
            self.assertTrue(rt.has_live_command(be.current(e)))
            be.apply(e, static, {})
            self.assertEqual([w["exe"] for w in node()["wrapperOptions"]], ["gamescope", "gamemoderun"])

    def test_steam_line(self):
        with mock.patch.object(rt.shutil, "which", return_value="/usr/bin/drstool"):
            line = SteamBackend().proposed(LEntry("42", "G"), rt.live_payload(rt.live_command()), {})
        self.assertEqual(line, "drstool --run @game -- %command%")

    def test_status(self):
        live = {"profile": "P", "fp": "old", "applied_at": 1, "target": {"mode": "live"}}
        self.assertEqual(link_status(live, {"P": {}})[0], "live")
        self.assertEqual(link_status(live, {})[0], "missing")
        self.assertEqual(link_status(dict(live, profile=None), {})[0], "noprofile")


class Pages(unittest.TestCase):
    """The pages inside the real window."""
    @classmethod
    def setUpClass(cls):
        from drstool_gui.main_window import MainWindow
        cls.w = MainWindow()
        cls.sm = cls.w.settings_manager

    def test_steam_page_writes_and_links_the_live_line(self):
        from drstool_gui.links import LINKS
        from drstool_gui.steam_utils import vdf_get_launch_options
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(rt.shutil, "which", return_value="/usr/bin/drstool"):
            f = Path(td) / "userdata/1/config/localconfig.vdf"
            f.parent.mkdir(parents=True)
            f.write_text('"UserLocalConfigStore"{"Software"{"Valve"{"Steam"{"apps"{"42"{}}}}}}')
            page = self.w.sync_page("Steam")
            target = {"kind": "steam", "key": "42", "path": str(f), "title": "G  [42]", "mode": "live"}
            with mock.patch.object(page.backend, "busy", return_value=""):
                self.sm._current_profile = None
                self.assertFalse(page.apply_target(target)[0])
                self.sm.save_profile("Live P", {"DXVK_HUD": "fps"})
                ok, msg = page.apply_target(target)
            self.assertTrue(ok, msg)
            self.assertEqual(vdf_get_launch_options(f.read_text(), "42"), "drstool --run @game -- %command%")
            ln = LINKS.get("steam:42")
            self.assertEqual((ln["profile"], ln["target"]["mode"]), ("Live P", "live"))

    def test_lutris_page_shows_and_writes_the_live_line(self):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(rt.shutil, "which", return_value="/usr/bin/drstool"):
            f = Path(td) / "game-1.yml"
            f.write_text("game:\n  exe: a.exe\ngame_slug: game\nsystem:\n  env:\n    MINE: '1'\n")
            self.sm.save_profile("Live L", {"DXVK_HUD": "fps"})
            page = self.w.sync_page("Lutris")
            target = {"kind": "lutris", "key": "game-1", "path": str(f)}
            ok, msg = page.apply_target(dict(target, mode="live"))
            self.assertTrue(ok, msg)
            self.assertIn("prefix_command: drstool --run @game --game-key lutris:game-1 --", f.read_text())
            page._on_game_selected(page._game_combo.currentIndex())
            self.assertTrue(page._live.isChecked())
            ok, msg = page.apply_target(target)                  # back to the settings themselves
            self.assertTrue(ok, msg)
            self.assertNotIn("drstool", f.read_text())


class MovedProgram(unittest.TestCase):
    def test_a_line_that_starts_a_missing_file_is_a_problem(self):
        from drstool_gui.game_card import link_status
        link = {"profile": "P", "applied_at": 1.0, "target": {"mode": "live", "program": "/gone/DRSTool.AppImage"}}
        code, why = link_status(link, {"P": {}})
        self.assertEqual(code, "moved")
        self.assertIn("/gone/DRSTool.AppImage", why)
        link["target"]["program"] = sys.executable
        self.assertEqual(link_status(link, {"P": {}})[0], "live")


if __name__ == "__main__":
    unittest.main()
