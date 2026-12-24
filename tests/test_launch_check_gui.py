"""The check after Play inside the real window."""
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _home  # noqa: E402,F401

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from drstool_core import launch_check
    from drstool_core.game_scan import GameEntry
    from drstool_gui import launch_verify, live_process, main_games
    from drstool_gui.links import LINKS, profile_fp
    from drstool_gui.main_window import MainWindow
    from drstool_gui.theme import APPEARANCE
except ImportError as ex:
    raise unittest.SkipTest(f"PySide6 not available: {ex}")

APP = QApplication.instance() or QApplication([])
GAME = GameEntry("Steam", "steam:42", "Cool Game")


class AfterPlay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.w = MainWindow()
        cls.sm = cls.w.settings_manager
        cls.sm.save_profile("Played", {"DXVK_HUD": "fps"})
        cls.fp = profile_fp(cls.sm.get_profile("Played"))

    def setUp(self):
        self.link(self.fp)
        for target, value in (("start_detached", True), ("play_argv", ["true"]), ("desktop_notify", None)):
            p = mock.patch.object(main_games, target, return_value=value)
            setattr(self, target, p.start())
            self.addCleanup(p.stop)
        p = mock.patch.object(main_games, "toast")
        self.toast = p.start()
        self.addCleanup(p.stop)

    def link(self, fp):
        LINKS.assign("steam:42", None)
        LINKS.record("steam:42", name="Cool Game", launcher="Steam", target={"kind": "steam", "key": "42"},
                     profile="Played", fp=fp)

    def play(self, check, wait=0.0):
        def watch(_key, expected, **_kw):
            self.expected = expected
            time.sleep(wait)
            return check
        with mock.patch.object(launch_check, "watch", side_effect=watch) as m:
            t0 = time.monotonic()
            self.w._start_game(GAME)
            self.blocked = time.monotonic() - t0
            while self.w._launch_checker is not None if hasattr(self.w, "_launch_checker") else False:
                APP.processEvents()
                time.sleep(0.01)
        return m.called

    def messages(self):
        return [c.args[0] for c in self.toast.call_args_list if "Starting" not in c.args[0]]

    def test_ok_problem_and_unverified(self):
        self.assertTrue(self.play(launch_check.Check("ok", pid=5, reached=["DXVK_HUD"]), wait=0.5))
        self.assertLess(self.blocked, 0.4)               # the window did not wait for the check
        self.assertEqual(self.expected, {"DXVK_HUD": "fps"})
        self.assertIn("Reached the game", launch_verify.card_line(LINKS.get("steam:42")))
        self.play(launch_check.Check("problem", pid=5, missing=["DXVK_HUD"]))
        self.assertIn("DXVK_HUD", launch_verify.card_line(LINKS.get("steam:42")))
        self.assertEqual(self.toast.call_args.args[3][0], "Show")
        self.play(launch_check.Check("unverified", "not-found"))
        self.assertEqual(len(self.messages()), 3)        # one message for each start
        self.assertIn("could not be verified", self.messages()[-1])
        self.assertNotIn("did not reach", self.messages()[-1])

    def test_not_checked(self):
        ok = launch_check.Check("ok")
        with mock.patch.dict(APPEARANCE, launch_check=False):
            self.assertFalse(self.play(ok))
        LINKS.set_field("steam:42", "ac", "EasyAntiCheat")
        self.assertFalse(self.play(ok))
        with mock.patch.dict(APPEARANCE, launch_check_ac=True):
            self.assertTrue(self.play(ok))
        LINKS.set_field("steam:42", "ac", "")
        with mock.patch.object(launch_verify.game_scan, "find_dlls", return_value=mock.Mock(anti_cheat=["BattlEye"])):
            self.assertFalse(self.play(ok))              # found only now, before anything was read
        self.link("older")                               # "Play without them": the saved profile is no yardstick
        self.assertFalse(self.play(ok))

    def test_live_page_shows_the_process_with_the_written_profile(self):
        procs = [(9, 500.0, "Other.exe", "Other.exe"), (5, 10.0, "game", "/g/game")]
        with mock.patch.object(live_process, "list_game_procs", lambda only: procs[:1] if only else procs), \
                mock.patch.object(live_process, "read_proc_environ", return_value={"DXVK_HUD": "x"}), \
                mock.patch.object(live_process, "read_proc_modules", return_value=[]):
            self.w._show_live_process(5, "Played")
            page = self.w._extra_tools.live
            self.assertEqual(page._plist.currentItem().data(Qt.UserRole), 5)
            self.assertEqual((page._env.item(0, 0).text(), page._env.item(0, 2).text()), ("DXVK_HUD", "fps"))
            self.assertIn("Played", page._sum.text())
            self.w._show_live_process(77, "Played")
            self.assertIn("77", page._sum.text())
            self.assertEqual(page._env.rowCount(), 0)

    def test_worker_finds_a_real_process(self):
        import subprocess
        worker = launch_verify.make_worker(GAME, LINKS.get("steam:42"), self.sm.get_profile("Played"), self.fp)
        # A shell that waits for input, under a game's name. (A copied `sleep` is no use: where coreutils
        # is one program for all commands, it ends at once under another name.)
        p = subprocess.Popen(["/games/cool/game", "-c", "read x"], executable="/bin/sh", stdin=subprocess.PIPE,
                             env={"SteamAppId": "42", "DXVK_HUD": "fps"})
        try:
            got = []
            worker.done.connect(got.append, Qt.DirectConnection)
            with mock.patch.object(launch_check.watch, "__kwdefaults__",
                                   {**launch_check.watch.__kwdefaults__, "interval": 0.1, "dll_wait": 0.1, "timeout": 10.0}):
                worker.start()
                self.assertTrue(worker.wait(20000))
            self.assertIsNone(p.poll(), "the stand-in for the game ended early")
        finally:
            p.kill()
            p.communicate()
        self.assertEqual((got[0].status, got[0].pid), ("ok", p.pid))


if __name__ == "__main__":
    unittest.main()
