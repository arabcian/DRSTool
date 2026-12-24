"""drstool_core.launch_check on a made-up /proc (no Qt needed)."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from drstool_core import launch_check as lc  # noqa: E402
from test_live_process import fake_process  # noqa: E402

WANT = {"DXVK_HUD": "fps", "DXVK_NVAPI_DRS_SETTINGS": "0x1=0x2"}
NVAPI = ["/p/lib/dxvk-nvapi/nvapi64.dll"]


class Base(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.proc = Path(td.name) / "proc"
        self.proc.mkdir()
        self.now, self.events = 0.0, {}

    def add(self, pid, name="Game.exe", env=None, **kw):
        return fake_process(self.proc, pid, [name], env, **kw)

    def sleep(self, seconds):
        self.now += seconds
        for at in sorted(t for t in self.events if t <= self.now):
            self.events.pop(at)()

    def watch(self, key="steam:42", want=WANT, **kw):
        return lc.watch(key, want, proc=str(self.proc), clock=lambda: self.now, sleep=self.sleep, **kw)


class Watch(Base):
    def test_everything_arrived(self):
        self.events[20] = lambda: self.add(7, env={**WANT, "SteamAppId": "42"}, maps=NVAPI)
        c = self.watch()
        self.assertEqual((c.status, c.pid, c.missing, c.changed, c.no_nvapi), ("ok", 7, [], [], False))
        self.assertEqual(len(c.reached), 2)

    def test_changed_and_missing(self):
        self.add(7, env={"DXVK_HUD": "full", "SteamAppId": "42"})
        c = self.watch()
        self.assertEqual((c.status, c.changed, c.missing), ("problem", ["DXVK_HUD"], ["DXVK_NVAPI_DRS_SETTINGS"]))
        self.assertNotIn("full", str(c.summary()))

    def test_not_found_is_not_a_missing_setting(self):
        self.add(7, env={"SteamAppId": "43"})
        c = self.watch()
        self.assertEqual((c.status, c.reason, c.missing), ("unverified", "not-found", []))
        self.assertTrue(180 <= self.now < 190)

    def test_unreadable(self):
        shutil.rmtree(self.add(7, "/games/g/game", exe="/games/g/game") / "maps", ignore_errors=True)
        (self.proc / "7/environ").unlink()
        c = self.watch(folders=[Path("/games/g")])
        self.assertEqual((c.status, c.reason, c.missing), ("unverified", "unreadable", []))

    def test_waits_for_the_game_behind_its_launcher(self):
        env = {**WANT, "SteamAppId": "42"}
        self.add(5, "/usr/bin/python3", {"SteamAppId": "42"}, exe="/usr/bin/python3", pages=90000)
        self.events[10] = lambda: self.add(6, "Z:\\g\\Launcher.exe", {"SteamAppId": "42"}, pages=100)
        self.events[13] = lambda: self.add(7, "Z:\\g\\Game.exe", env, pages=9000)
        self.assertEqual(self.watch().pid, 7)

    def test_a_game_that_closed_at_once_is_still_compared(self):
        self.add(7, env={"SteamAppId": "42"})
        self.events[2] = lambda: shutil.rmtree(self.proc / "7")
        c = self.watch()
        self.assertEqual((c.status, c.components), ("problem", None))

    def test_running_before_play_and_cancel(self):
        self.add(7, env={"SteamAppId": "42"})
        self.assertEqual(self.watch(ignore=lc.pids(str(self.proc))).reason, "not-found")
        self.assertEqual(self.watch(cancelled=lambda: True).reason, "cancelled")

    def test_no_nvapi_is_a_hint_only(self):
        self.add(7, env={**WANT, "SteamAppId": "42"})
        c = self.watch()
        self.assertEqual((c.status, c.no_nvapi), ("ok", True))


class Matching(Base):
    def rank(self, key, env, argv=("Game.exe",), exe="/x", **kw):
        return lc.match_rank(key, env, argv, exe, **kw)

    def test_order_and_contradictions(self):
        pfx = Path("/tmp/pfx-a")
        self.assertEqual(self.rank("lutris:g", {"DRSTOOL_GAME_KEY": "lutris:g"}), 5)
        self.assertEqual(self.rank("lutris:g", {"DRSTOOL_GAME_KEY": "lutris:h", "WINEPREFIX": str(pfx)}, prefix=pfx), 0)
        self.assertEqual(self.rank("steam:42", {"SteamAppId": "0", "SteamGameId": "42"}), 4)
        self.assertEqual(self.rank("heroic:Abc", {"HEROIC_APP_NAME": "Abc"}), 3)
        self.assertEqual(self.rank("heroic:Abc", {"HEROIC_APP_NAME": "Xyz"}), 0)
        self.assertEqual(self.rank("lutris:g", {"WINEPREFIX": f"{pfx}/"}, prefix=pfx), 2)
        self.assertEqual(self.rank("steam:42", {"STEAM_COMPAT_DATA_PATH": "/c"}, prefix=Path("/c/pfx")), 2)
        self.assertEqual(self.rank("custom:/g", {}, ["Z:\\g\\a.exe"], folders=[Path("/g")]), 1)
        self.assertEqual(self.rank("custom:/g", {}, ["Z:\\g2\\a.exe"], folders=[Path("/g")]), 0)

    def test_two_games_in_one_prefix(self):
        env = {"WINEPREFIX": "/tmp/shared"}
        self.add(1, "Z:\\games\\a\\a.exe", env, pages=10)
        self.add(2, "Z:\\games\\b\\b.exe", env, pages=9999)
        found = lc.find_process("lutris:a", prefix=Path("/tmp/shared"), folders=[Path("/games/a")], proc=str(self.proc))
        self.assertEqual(found.pid, 1)

    def test_values_a_launcher_extends_or_expands(self):
        want = {"WINEDLLOVERRIDES": "dxgi=n,b", "DXVK_STATE_CACHE_PATH": "$HOME/c", "EMPTY": ""}
        got = {"WINEDLLOVERRIDES": "steam.exe=b;dxgi=n,b", "DXVK_STATE_CACHE_PATH": "/home/u/c"}
        self.assertEqual(lc.compare(want, got).status, "ok")
        self.assertEqual(lc.compare(want, {**got, "WINEDLLOVERRIDES": "dxgi=b"}).changed, ["WINEDLLOVERRIDES"])


if __name__ == "__main__":
    unittest.main()
