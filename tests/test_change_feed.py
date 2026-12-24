"""What counts as a change since the last look (drstool_core.change_feed)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from drstool_core import change_feed as cf, dll_ops
from drstool_core.game_scan import GameEntry
from drstool_core.update_check import Update


def runner(value, key="steam:1", name="Game"):
    return cf.Fact(f"runner:{key}:last", cf.RUNNER, name, value, {"game": key})


class CompareTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.feed = cf.ChangeFeed(self.dir / "last_seen.json")

    def open(self):
        return [(c.id, c.old, c.new) for c in self.feed.changes()]

    def test_first_run_only_records_the_starting_point(self):
        self.feed.compare({cf.RUNNER: [runner("9")], cf.BEHIND: [cf.Fact("behind:steam:1", cf.BEHIND, "Game", "fp")]})
        self.assertEqual(self.open(), [])
        self.assertTrue(self.feed.path.exists())
        # a source that reports for the first time later gets its own starting point
        self.feed.compare({cf.DRIVER: [cf.Fact("driver", cf.DRIVER, "NVIDIA", "610.10")]})
        self.assertEqual(self.open(), [])

    def test_change_stays_until_seen_and_keeps_its_time(self):
        self.feed.compare({cf.RUNNER: [runner("9")]}, now=1)
        self.feed.compare({cf.RUNNER: [runner("10")]}, now=2)
        self.feed.compare({cf.RUNNER: [runner("10")]}, now=3)
        change, = self.feed.changes()
        self.assertEqual((change.old, change.new, change.noticed), ("9", "10", 2))
        self.feed.seen([change])
        self.feed.compare({cf.RUNNER: [runner("10")]}, now=4)
        self.assertEqual(self.open(), [])

    def test_seen_does_not_swallow_a_newer_change(self):
        self.feed.compare({cf.RUNNER: [runner("9")]})
        self.feed.compare({cf.RUNNER: [runner("10")]})
        shown = self.feed.changes()
        self.feed.compare({cf.RUNNER: [runner("11")]})
        self.feed.seen(shown)
        self.assertEqual(self.open(), [("runner:steam:1:last", "9", "11")])

    def test_undone_change_disappears(self):
        for value in ("9", "10", "9"):
            self.feed.compare({cf.RUNNER: [runner(value)]})
        self.assertEqual(self.open(), [])

    def test_unknown_and_missing_games_are_not_changes(self):
        self.feed.compare({cf.RUNNER: [runner("9"), runner("9", "steam:2")]})
        self.feed.compare({cf.RUNNER: [runner("")]})
        self.feed.compare({cf.RUNNER: []})
        self.assertEqual(self.open(), [])
        self.feed.compare({cf.RUNNER: [runner("10", "steam:2"), runner("9", "steam:3")]})     # back, and a new game
        self.assertEqual(self.open(), [("runner:steam:2:last", "9", "10")])

    def test_condition_ends_and_can_come_back(self):
        behind = cf.Fact("behind:steam:1", cf.BEHIND, "Game", "fp1")
        self.feed.compare({cf.BEHIND: []})
        self.feed.compare({cf.BEHIND: [behind]})
        self.assertEqual(len(self.open()), 1)
        self.feed.seen(self.feed.changes())
        self.feed.compare({cf.BEHIND: [behind]})
        self.assertEqual(self.open(), [])
        self.feed.compare({cf.BEHIND: []})
        self.feed.compare({cf.BEHIND: [behind]})
        self.assertEqual(len(self.open()), 1)
        self.feed.compare({cf.STALE: []})                       # another source says nothing about this one
        self.assertEqual(len(self.open()), 1)

    def test_hidden_kind(self):
        self.feed.compare({cf.RUNNER: [runner("9")]})
        self.feed.compare({cf.RUNNER: [runner("10")]})
        self.feed.hide(cf.RUNNER)
        self.assertEqual((self.open(), self.feed.hidden()), ([], [cf.RUNNER]))
        self.feed.hide(cf.RUNNER, False)
        self.assertEqual(len(self.open()), 1)

    def test_damaged_state_starts_over_and_newer_state_is_left_alone(self):
        for text in ("{", "[]", '{"open": {"x": 3, "y": {"kind": "?"}}, "seen": []}'):
            self.feed.path.write_text(text)
            self.assertEqual(self.feed.changes(), [])
            self.feed.compare({cf.RUNNER: [runner("9")]})
            self.assertEqual(self.open(), [])
        self.feed.path.write_text('{"schema": 99}')
        with self.assertRaises(cf.NewerState):
            self.feed.compare({cf.RUNNER: [runner("9")]})
        self.assertEqual(self.feed.path.read_text(), '{"schema": 99}')


class SourceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_driver_without_nvidia_is_unknown(self):
        self.assertEqual(cf.driver_facts("", {})[0].value, "")

    def test_driver_notes_follow_the_profiles(self):
        plain = cf.driver_facts("575.10", {})[0].data["notes"]
        used = cf.driver_facts("575.10", {"P": {"env_vars": {"__NV_DISABLE_EXPLICIT_SYNC": "1"}}, "bad": None})[0]
        self.assertTrue(set(used.data["notes"]) - set(plain))

    def test_runner_facts(self):
        pfx = self.dir / "compatdata/42/pfx"
        pfx.mkdir(parents=True)
        (pfx.parent / "version").write_text("GE-Proton10-1\n")
        games = [GameEntry("Steam", "steam:42", "Cool", prefix=pfx, prefix_manager="Proton"),
                 GameEntry("Steam", "steam:43", "Native"),
                 GameEntry("Lutris", "lutris:gone", "No config")]
        facts = cf.runner_facts(games, self.dir)
        self.assertEqual([(f.id, f.value) for f in facts], [("runner:steam:42:last", "GE-Proton10-1")])

    def dll(self, content):
        target = self.dir / "game/nvngx_dlss.dll"
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(content)
        return target

    def journal(self, stamp, target, old, new, state="applied"):
        d = self.dir / "backups/steam-42" / stamp
        d.mkdir(parents=True)
        (d / "manifest.json").write_text(json.dumps({"game_key": "steam:42", "game": "Cool", "entries": [
            {"target": str(target), "old_sha256": old, "new_sha256": new, "state": state}]}))

    def test_replaced_dll(self):
        target = self.dll(b"original")
        original = dll_ops.sha256(target)
        self.dll(b"ours")
        ours = dll_ops.sha256(target)
        self.journal("20260101-000000", target, original, ours)
        self.journal("20260102-000000", self.dir / "game/never.dll", "a", "b", "rolled-back")
        (self.dir / "backups/steam-42/broken").mkdir()
        (self.dir / "backups/steam-42/broken/manifest.json").write_text('{"entries": [1]}')
        hashes, root = {}, self.dir / "backups"
        self.assertEqual(cf.dll_facts(hashes, root), [])
        self.assertEqual(hashes[str(target)][2], ours)
        self.dll(b"original")                                   # restored
        self.assertEqual(cf.dll_facts(hashes, root), [])
        self.dll(b"a newer one of the game")
        fact, = cf.dll_facts(hashes, root)
        self.assertEqual((fact.subject, fact.value, fact.data["file"]), ("Cool", dll_ops.sha256(target), str(target)))
        with mock.patch.object(cf.tx, "sha256", side_effect=AssertionError("read again")):
            self.assertEqual(len(cf.dll_facts(hashes, root)), 1)
        target.unlink()                                         # not mounted, uninstalled: unknown
        self.assertEqual([f.value for f in cf.dll_facts(hashes, root)], [""])

    def test_behind_stale_and_updates(self):
        links = {"steam:1": {"name": "A", "profile": "P", "fp": "old", "applied_at": 1.0},
                 "steam:2": {"name": "B", "profile": "P", "fp": "now", "applied_at": 1.0},
                 "steam:3": {"name": "C", "profile": "P", "fp": "old", "applied_at": 1.0, "target": {"mode": "live"}},
                 "steam:4": {"name": "D", "profile": "gone", "fp": "old", "applied_at": 1.0},
                 "steam:5": {"name": "E", "profile": "P", "fp": ""}}
        self.assertEqual([f.id for f in cf.behind_facts(links, {"P": "now"})], ["behind:steam:1"])
        stale = cf.stale_facts({"P": {"env_vars": {"PROTON_VKD3D_HEAP": "1"}}, "Q": {"env_vars": {}}, "R": None})
        self.assertEqual([(f.id, f.value) for f in stale], [("stale:P", "old-vkd3d-heap")])
        self.assertEqual(cf.update_facts([Update("tool:X", "X", "2", "1", page="Tool Manager")])[0].value, "2")


if __name__ == "__main__":
    unittest.main()
