"""OptiScaler through Proton: build support, what rules it out, profile changes. No Qt required."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from drstool_core import game_scan, optiscaler as op  # noqa: E402

FACTS = {"build": "GE", "proton": True, "supported": True, "name": ""}


class OptiScalerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.tools = self.home / ".local/share/Steam/compatibilitytools.d"
        (self.home / ".local/share/Steam/steamapps").mkdir(parents=True)
        self.folder = self.home / "game"
        self.folder.mkdir()
        self.game = game_scan.GameEntry("Steam", "steam:1", "G", [self.folder])
        self.game.prefix = self.home / "pfx"

    def build(self, name, proton="", fix=None):
        path = self.tools / name
        (path / "protonfixes").mkdir(parents=True)
        (path / "proton").write_text(proton)
        (path / "compatibilitytool.vdf").write_text(f'"compatibilitytools" {{ "compat_tools" {{ "{name}" {{ }} }} }}')
        if fix is not None:
            (path / "protonfixes" / "upscalers.py").write_text(fix)

    def look(self, name):
        return op.look(self.game, {"configured": name}, self.home)

    def test_support_is_read_from_the_build(self):
        self.build("InScript", "x PROTON_USE_OPTISCALER x")
        self.build("InFixes", "x", "get('PROTON_USE_OPTISCALER')")
        self.build("Old", "x", "x")
        self.assertEqual([self.look(n)["supported"] for n in ("InScript", "InFixes", "Old", "Missing", "Steam default")],
                         [True, True, False, None, None])

    def test_the_last_used_build_counts_when_steam_decides(self):
        self.build("GE", "PROTON_USE_OPTISCALER")
        facts = op.look(self.game, {"configured": "Steam default", "last_used": "GE"}, self.home)
        self.assertEqual((facts["build"], facts["supported"]), ("GE", True))

    def test_games_without_proton(self):
        self.game.prefix = None
        status = op.check(self.look(""), {})
        self.assertEqual((status.reasons, status.blocked), ([op.NOT_PROTON], True))

    def test_anti_cheat_and_a_manual_copy_rule_it_out(self):
        for kw, reason in (({"anti_cheat": ["EasyAntiCheat"]}, op.ANTI_CHEAT), ({"installed": [("/g", "")]}, op.INSTALLED)):
            status = op.check(FACTS, {}, **kw)
            self.assertEqual((status.reasons, status.blocked), ([reason], True))
            self.assertEqual(op.changes(status, True, {}), [])

    def test_doubts_are_shown_but_do_not_block(self):
        for facts, env, kw, reason in (({**FACTS, "supported": None}, {}, {}, op.BUILD_UNKNOWN),
                                       ({**FACTS, "supported": False}, {}, {}, op.NOT_MENTIONED),
                                       (FACTS, {}, {"scan_complete": False}, op.SCAN_INCOMPLETE),
                                       (FACTS, {"PROTON_STREAMLINE_UPGRADE": "1"}, {}, op.STREAMLINE)):
            status = op.check(facts, env, **kw)
            self.assertEqual((status.reasons, status.blocked), ([reason], False))

    def test_another_name_when_the_game_has_its_own_dxgi(self):
        exe = self.folder / "Game/Binaries/Win64"
        exe.mkdir(parents=True)
        (self.folder / "redist").mkdir()
        (self.folder / "redist/dxgi.dll").touch()               # no program next to it
        (exe / "Game.exe").touch()
        self.assertEqual(self.look("")["name"], "")
        (exe / "DXGI.dll").touch()
        self.assertEqual(self.look("")["name"], "d3d12.dll")
        status = op.check(self.look(""), {})
        self.assertEqual({o["key"]: o["value"] for o in op.changes(status, True, {})}, {op.USE: "1", op.NAME: "d3d12.dll"})
        self.assertEqual(op.check(self.look(""), {op.NAME: "dbghelp.dll"}).name, "")       # the user's choice stays

    def test_off_removes_only_what_is_set(self):
        env = {op.USE: "1", "A": "1"}
        status = op.check(FACTS, env, anti_cheat=["x"])         # set by hand: off is always possible
        self.assertTrue(status.enabled)
        self.assertEqual([o["key"] for o in op.changes(status, False, env)], [op.USE])


if __name__ == "__main__":
    unittest.main()
