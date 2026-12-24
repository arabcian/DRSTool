"""Search, starting games and the draft file (no Qt)."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _home  # noqa: E402,F401 - keep the test run away from the real config

from drstool_core import draft, game_launch  # noqa: E402
from drstool_core.game_scan import GameEntry  # noqa: E402
from drstool_core.textmatch import fold, hits, matches, words  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class TextMatchTests(unittest.TestCase):
    def test_any_word_order_case_and_accents(self):
        self.assertTrue(matches(words("golge ONBELLEK"), "Önbellek ve Gölge"))
        self.assertTrue(matches(words("istemci"), "İSTEMCİ"))
        self.assertTrue(matches(words("ısı"), "ISI"))
        self.assertTrue(matches(words("dlss preset"), "Preset", "DLSS_SR"))
        self.assertFalse(matches(words("dlss frame"), "DLSS preset"))
        self.assertTrue(matches([], ""))

    def test_folded_text_keeps_every_position(self):
        for text in ("İstanbul Işık", "ﬁle ß Ǆ ½", "日本語 é e\u0301"):
            self.assertEqual(len(fold(text)), len(text), text)
        self.assertEqual(hits("isik ist", "İstanbul Işık"), [(9, 4), (0, 3)])


class PlayTests(unittest.TestCase):
    def argv(self, game, found, flatpak=False):
        with mock.patch.object(game_launch.shutil, "which", side_effect=lambda p: f"/bin/{p}" if p in found else None), \
                mock.patch.object(game_launch, "_has_flatpak", return_value=flatpak):
            return game_launch.play_argv(game)

    def test_each_launcher_gets_its_own_address(self):
        steam = GameEntry("Steam", "steam:620", "Portal 2")
        lutris = GameEntry("Lutris", "lutris:3", "X", launch_id="x-game")
        heroic = GameEntry("Heroic", "heroic:abc", "Y", launch_id="legendary/abc")
        self.assertEqual(self.argv(steam, {"steam"}), ["/bin/steam", "steam://rungameid/620"])
        self.assertEqual(self.argv(lutris, {"lutris"}), ["/bin/lutris", "lutris:rungame/x-game"])
        self.assertEqual(self.argv(heroic, {"heroic"}), ["/bin/heroic", "--no-gui", "heroic://launch/legendary/abc"])
        for other in (GameEntry("Bottles", "bottles:b", "B"), GameEntry("Custom", "custom:/x", "C"),
                      GameEntry("Lutris", "lutris:4", "no slug")):
            self.assertEqual(self.argv(other, {"steam", "lutris"}), [])

    def test_native_flatpak_and_desktop_handler(self):
        app = "com.valvesoftware.Steam"
        steam = GameEntry("Steam", "steam:620", "P")
        inside = GameEntry("Steam", "steam:620", "P", folders=[Path(f"/home/u/.var/app/{app}/data/Steam/x")])
        self.assertEqual(self.argv(steam, {"flatpak"}, True)[:3], ["/bin/flatpak", "run", app])
        self.assertEqual(self.argv(inside, {"flatpak", "steam"}, True)[:3], ["/bin/flatpak", "run", app])
        self.assertEqual(self.argv(steam, {"flatpak", "steam"}, True)[0], "/bin/steam")
        self.assertEqual(self.argv(steam, {"xdg-open"}), ["/bin/xdg-open", "steam://rungameid/620"])


class DraftTests(unittest.TestCase):
    STATE = {"settings": {}, "arch": None, "env": {"A": "ş"}, "gs_on": False, "gs_flags": {}}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp.name}), mock.patch.object(draft, "ENABLED", True)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(draft.release)

    def test_round_trip_and_clear(self):
        self.assertIsNone(draft.load())
        draft.save("P", self.STATE, [["Env", "B", "1"]])
        d = draft.load()
        self.assertEqual((d["profile"], d["state"], d["paused"]), ("P", self.STATE, [["Env", "B", "1"]]))
        self.assertEqual(draft.path().stat().st_mode & 0o777, 0o600)
        draft.clear()
        self.assertIsNone(draft.load())

    def test_damaged_file_is_ignored(self):
        draft.save(None, self.STATE, [])
        for junk in ("", "[]", '{"state": 1}', "{"):
            draft.path().write_text(junk)
            self.assertIsNone(draft.load(), junk)

    def test_second_window_leaves_the_first_ones_draft_alone(self):
        draft.save("P", self.STATE, [])
        code = "from drstool_core import draft; print(draft.load()); draft.save('Q', {}, []); draft.clear()"
        run = lambda: subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)  # noqa: E731
        self.assertEqual(run().stdout.strip(), "None")
        self.assertEqual(draft.load()["profile"], "P")
        draft.release()
        self.assertIn("'P'", run().stdout)              # after this window has closed it is theirs


if __name__ == "__main__":
    unittest.main()
