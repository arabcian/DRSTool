"""Safe launch end to end: command line, launcher pages, game card."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _home  # noqa: E402,F401

try:
    from PySide6.QtWidgets import QApplication
    from drstool_core import launch_guard as lg, run_target as rt
    from drstool_core.game_scan import GameEntry
    from drstool_gui import cli
    from drstool_gui.launchers import SteamBackend, vdf_get_launch_options
    from drstool_gui.links import LINKS, profile_fp
    from drstool_gui.main_window import MainWindow
except ImportError as ex:
    if "PySide6" not in str(ex):
        raise
    raise unittest.SkipTest(f"PySide6 not available: {ex}")

ROOT = Path(__file__).resolve().parents[1]
APP = QApplication.instance() or QApplication([])
# Prints what it got; crashes with the bad setting only.
GAME = [sys.executable, "-c", "import os; v = os.environ.get('DXVK_HUD'); print(v, os.environ.get('DRSTOOL_GUARD'), flush=True); "
                              "v == 'bad' and os.kill(os.getpid(), 11)"]


class CommandLine(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.home = Path(td.name)
        self.conf = self.home / ".config" / "drstool"
        self.conf.mkdir(parents=True)
        self.profile("bad")
        (self.conf / "game_links.json").write_text(json.dumps({"version": 1, "games": {"steam:42": {"profile": "P"}}}))
        self.copies = lg.KnownGood(self.home / ".local/state/drstool/known-good")

    def profile(self, hud):
        (self.conf / "profiles.json").write_text(json.dumps({"P": {"env_vars": {"DXVK_HUD": hud}}}))

    def start(self, *options, **env):
        base = {k: v for k, v in os.environ.items() if not k.startswith(("XDG_", "Steam", "HEROIC", "DRSTOOL"))}
        r = subprocess.run([sys.executable, str(ROOT / "DRSTool.py"), "--run", "@game", "--guard", *options, "--", *GAME],
                           capture_output=True, text=True, timeout=60,
                           env={**base, "HOME": str(self.home), "LANG": "C", "SteamAppId": "42", **env})
        self.err = r.stderr
        return r.stdout.strip(), r.returncode

    def test_falls_back_to_the_working_copy_until_the_profile_changes(self):
        self.copies.save("steam:42", fp="x", name="Old P", profile={"env_vars": {"DXVK_HUD": "good"}}, env={}, saved_at=1.0)
        self.assertEqual([self.start(), self.start()], [("bad None", 139)] * 2)
        self.assertEqual([self.start(), self.start()], [("good known-good", 0)] * 2)
        self.assertIn("Safe launch", self.err)
        self.assertEqual(self.start(DRSTOOL_NO_GUARD="1")[0], "bad None")
        self.profile("fps")
        self.assertEqual(self.start(), ("fps None", 0))

    def test_without_a_copy_the_game_starts_without_settings(self):
        self.start("--env", "DXVK_HUD=bad"), self.start("--env", "DXVK_HUD=bad")
        self.assertEqual(self.start("--env", "DXVK_HUD=bad"), ("None bare", 0))
        self.assertEqual(self.start("--env", "DXVK_HUD=fps"), ("fps None", 0))     # another line, another count

    def test_unknown_game_starts_normally(self):
        self.assertEqual(self.start(SteamAppId=""), ("None None", 0))              # nothing linked, nothing to guard


class InProcess(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.w = MainWindow()
        cls.sm = cls.w.settings_manager
        cls.sm.save_profile("Guarded", {"DXVK_HUD": "bad"})

    def run_guarded(self, code):
        prof = self.sm.get_profile("Guarded")
        return cli._guarded_run(prof, prof, {}, "Guarded", "steam:77", [sys.executable, "-c", code], self.fail)

    def test_a_long_normal_session_becomes_the_copy(self):
        with mock.patch.object(lg, "GOOD_SECONDS", 0.0):
            self.assertEqual(self.run_guarded("pass"), 0)
        copy = lg.KnownGood().load("steam:77")
        self.assertEqual((copy["name"], copy["fp"]), ("Guarded", profile_fp(self.sm.get_profile("Guarded"))))
        entry = lg.sessions_path()
        self.assertNotIn("bad", "".join(p.read_text() for p in entry.glob("*.json")))      # no values in the record

    def test_card(self):
        card = self.w._game_card
        LINKS.record("steam:78", name="G", launcher="Steam", profile="Guarded", fp="", target={"kind": "steam", "key": "78"})
        fp = profile_fp(self.sm.get_profile("Guarded"))
        crash = {"status": "signaled", "signal": 11, "started_at": time.time() - 100, "ended_at": time.time() - 90, "profile_fp": fp,
                 "guard": {"mode": "profile", "wanted_fp": fp, "base_fp": fp}}
        card.game = GameEntry("Steam", "steam:78", "G")
        self.addCleanup(setattr, card, "game", None)
        card._info = {"sessions": [crash]}
        card._render_guard()
        self.assertTrue(card._guard_label.isHidden())
        card._info = {"sessions": [crash, crash]}
        card._render_guard()
        self.assertFalse(card._guard_lab.isHidden())
        self.assertIn("no DRSTool settings", card._guard_label.text())
        lg.KnownGood().save("steam:78", fp="x", name="Was fine", profile={"env_vars": {"DXVK_HUD": "ok"}}, env={}, saved_at=1.0)
        card._render_guard()
        self.assertIn("Was fine", card._guard_label.text())
        with mock.patch("drstool_gui.game_card_guard.ChangesDialog") as dlg:
            card._show_guard_diff()
        self.assertEqual(dlg.call_args.args[1]["env_vars"], {"DXVK_HUD": "ok"})
        with mock.patch.object(card, "_win", return_value=self.w):
            card._guard_to_lab()
        self.assertEqual(self.w._sidebar_stack.currentIndex(), self.w.TAB_CRASH)
        self.assertEqual(self.sm.get_current_profile(), "Guarded")
        card._guard_try_again()
        self.assertTrue(card._guard_label.isHidden())

    def test_pages_write_and_keep_the_option(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(rt.shutil, "which", return_value="/usr/bin/drstool"):
            f = Path(td) / "userdata/1/config/localconfig.vdf"
            f.parent.mkdir(parents=True)
            f.write_text('"UserLocalConfigStore"{"Software"{"Valve"{"Steam"{"apps"{"42"{}}}}}}')
            self.w.load_profile_by_name("Guarded")
            page = self.w.sync_page("Steam")
            target = {"kind": "steam", "key": "42", "path": str(f), "title": "G", "mode": "live", "guard": True}
            with mock.patch.object(SteamBackend, "busy", return_value=""):
                ok, msg = page.apply_target(target)
            self.assertTrue(ok, msg)
            self.assertEqual(vdf_get_launch_options(f.read_text(), "42"), "drstool --run @game --guard -- %command%")
            self.assertTrue(LINKS.get("steam:42")["target"]["guard"])
            y = Path(td) / "game-1.yml"
            y.write_text("game:\n  exe: a.exe\ngame_slug: game\nsystem: {}\n")
            lutris = self.w.sync_page("Lutris")
            ok, msg = lutris.apply_target({"kind": "lutris", "key": "game-1", "path": str(y), "mode": "live", "guard": True})
            self.assertTrue(ok, msg)
            self.assertIn("drstool --run @game --guard --game-key lutris:game-1 --", y.read_text())
            lutris._on_game_selected(lutris._game_combo.currentIndex())
            self.assertTrue(lutris._live.guard.isChecked())


if __name__ == "__main__":
    unittest.main()
