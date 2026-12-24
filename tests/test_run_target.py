"""`drstool --run @game`: which game, which profile (no Qt needed)."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from drstool_core import lutris_config, run_target as rt  # noqa: E402
from drstool_core.game_links import LinkStore, is_live  # noqa: E402

LINKS = {"steam:42": {"profile": "A"}, "lutris:x": {"profile": "Gone"}, "heroic:Abc": {"profile": "B"}, "steam:7": {}}
PROFILES = {"A": {}, "B": {}}


class FindTests(unittest.TestCase):
    def find(self, explicit="", **env):
        t = rt.find(LINKS, PROFILES, explicit=explicit, env=env)
        return t.key, t.profile, t.problem

    def test_order(self):
        self.assertEqual(self.find("heroic:Abc", SteamAppId="42"), ("heroic:Abc", "B", ""))
        self.assertEqual(self.find(SteamAppId="42", HEROIC_APP_NAME="Abc"), ("steam:42", "A", ""))
        self.assertEqual(self.find(HEROIC_APP_NAME="Abc"), ("heroic:Abc", "B", ""))

    def test_the_linked_one_of_several_ids(self):
        self.assertEqual(self.find(SteamAppId="7", HEROIC_APP_NAME="Abc"), ("heroic:Abc", "B", ""))

    def test_problems(self):
        self.assertEqual(self.find(), ("", None, "no-game"))
        self.assertEqual(self.find(SteamAppId="0", SteamGameId="heroic-Abc"), ("", None, "no-game"))
        self.assertEqual(self.find(SteamAppId="7"), ("steam:7", None, "not-linked"))
        self.assertEqual(self.find("lutris:x"), ("lutris:x", None, "missing"))


class LineTests(unittest.TestCase):
    def line(self, where, *a, **kw):
        with mock.patch.object(rt.shutil, "which", return_value=where):
            return rt.live_command(*a, **kw)

    def test_line_is_recognised_again(self):
        for line in (self.line("/usr/bin/drstool"), self.line("/home/me/.local/bin/drstool", "lutris:game-1"),
                     self.line("/home/my games/drstool", "heroic:a b", guard=True)):
            self.assertTrue(rt.is_live_command(line), line)
            self.assertTrue(rt.has_live_command(line + " %command%"), line)
        self.assertEqual(self.line("/usr/bin/drstool"), "drstool --run @game --")
        for other in ("drstool --run Mine --", "mydrstool --run @game --", "x drstool --run @game --", ""):
            self.assertFalse(rt.is_live_command(other), other)

    def test_where_it_cannot_work(self):
        with mock.patch.object(rt.shutil, "which", return_value="/usr/bin/drstool"):
            self.assertEqual(rt.live_unavailable("/home/me/.var/app/com.valvesoftware.Steam/x"), "sandbox")
            self.assertEqual(rt.live_unavailable("/home/me/.local/share/Steam/x"), "")
        with mock.patch.object(rt.shutil, "which", return_value=None):
            self.assertEqual(rt.live_unavailable("/home/me"), "not-installed")


class LutrisTests(unittest.TestCase):
    def test_live_line_replaces_what_was_written_and_can_be_taken_back(self):
        text = "system:\n  env:\n    MINE: '1'\n"
        static = lutris_config.split_settings({"DXVK_HUD": "fps"}, gamescope=True, mangohud=True)
        written = lutris_config.merge(text, *static[:2])[0]
        owned = {"system": static[0], "env": static[1]}
        live = lutris_config.split_settings({}, live="drstool --run @game --game-key lutris:x --")
        out = lutris_config.merge(written, *live[:2], owned)[0]
        self.assertIn("prefix_command: drstool --run @game --game-key lutris:x --", out)
        self.assertNotIn("DXVK_HUD", out)
        self.assertIn("MINE", out)
        self.assertIn("mangohud --dlsym", lutris_config.merge(out, *static[:2])[0])

    def test_live_line_behind_game_tune(self):
        tune = lutris_config.GameTune(-5, "fast")
        system = lutris_config.split_settings({}, tune=tune, live="drstool --run @game --game-key lutris:x --")[0]
        self.assertTrue(system["prefix_command"].endswith(" -- drstool --run @game --game-key lutris:x --"))
        self.assertTrue(lutris_config._is_our_prefix(system["prefix_command"]))
        self.assertFalse(lutris_config._is_our_prefix(tune.prefix() + " other"))


class LinkTests(unittest.TestCase):
    def test_live_game_is_never_outdated_and_keeps_its_line_when_unlinked(self):
        with tempfile.TemporaryDirectory() as td:
            s = LinkStore(Path(td) / "l.json")
            for key, mode in (("steam:1", {"mode": "live"}), ("steam:2", {})):
                s.record(key, name="G", launcher="Steam", profile="P", fp="old", target={"kind": "steam", **mode})
            self.assertEqual(s.outdated("P", "new"), ["steam:2"])
            for key in ("steam:1", "steam:2"):
                s.assign(key, None)
            self.assertTrue(is_live(s.get("steam:1")))
            self.assertEqual(s.get("steam:2"), {})


if __name__ == "__main__":
    unittest.main()
