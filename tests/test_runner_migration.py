"""Moving games between Proton / Wine builds: plan, all-or-nothing write, undo and crash recovery."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from drstool_core import file_transactions as tx, game_scan, runner_migration as rm

CONFIG = '''"InstallConfigStore"
{
\t"Software"
\t{
\t\t"Valve"
\t\t{
\t\t\t"Steam"
\t\t\t{
\t\t\t\t"CompatToolMapping"
\t\t\t\t{
\t\t\t\t\t"0"
\t\t\t\t\t{
\t\t\t\t\t\t"name"\t\t"proton_9"
\t\t\t\t\t}
\t\t\t\t\t"42"
\t\t\t\t\t{
\t\t\t\t\t\t"name"\t\t"GE-Old"
\t\t\t\t\t\t"config"\t\t""
\t\t\t\t\t\t"priority"\t\t"250"
\t\t\t\t\t}
\t\t\t\t\t"43"
\t\t\t\t\t{
\t\t\t\t\t\t"name"\t\t"GE-Old"
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t}
\t}
}
'''


def game(launcher, key, name):
    return game_scan.GameEntry(launcher, f"{launcher.lower()}:{key}", name, [])


class MigrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = home = Path(os.path.realpath(tmp.name))
        env = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(home / "state"),
                                           "XDG_DATA_HOME": str(home / ".local/share")})
        env.start()
        self.addCleanup(env.stop)
        self.steam = home / ".local/share/Steam"
        self.vdf = self.write(self.steam / "config/config.vdf", CONFIG)
        (self.steam / "steamapps").mkdir()
        self.lutris = self.write(home / ".local/share/lutris/games/doom-1.yml",
                                 "# keep me\ngame: {exe: a.exe}\nwine:\n  version: GE-Old   # mine\n  dxvk: true\n")
        self.heroic = self.write(home / ".config/heroic/GamesConfig/abc.json", json.dumps({"abc": {
            "winePrefix": "/p", "wineVersion": {"bin": "/x/GE-Old/bin/wine", "name": "Wine - GE-Old", "type": "wine",
                                                "lib": "/x/GE-Old/lib64", "wineserver": "/x/GE-Old/bin/wineserver"}}}))
        self.bottle = self.write(home / ".local/share/bottles/bottles/My/bottle.yml",
                                 "Name: My\nRunner: 'GE-Old'\nDXVK: dxvk-2\n")
        self.files = [self.vdf, self.lutris, self.heroic, self.bottle]
        self.games = [game("Steam", "42", "Alpha"), game("Steam", "43", "Beta"), game("Lutris", "doom-1", "Doom"),
                      game("Heroic", "abc", "Hero"), game("Bottles", "My", "My")]
        self.tool = self.write(self.steam / "compatibilitytools.d/GE-New/proton", "").parent
        self.write(self.tool / "compatibilitytool.vdf", '"compatibilitytools" { "compat_tools" { "GE-New-int" { } } }')
        self.write(home / ".local/share/bottles/runners/GE-New/bin/wine", "")

    @staticmethod
    def write(path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def plan(self, **kw):
        return rm.plan(self.games, ["GE-Old"], "GE-New", home=self.home, **kw)

    def before(self):
        return [f.read_bytes() for f in self.files]

    def test_every_launcher_moves_and_undo_restores_every_byte(self):
        before = self.before()
        todo = self.plan()
        self.assertEqual(self.before(), before)
        self.assertEqual((len(todo.ready), todo.blocked, len(todo.files)), (5, [], 4))
        self.assertIn('+\t\t\t\t\t\t"name"\t\t"GE-New-int"', todo.diff())
        folder = rm.apply(todo)
        self.assertEqual(self.vdf.read_text(), CONFIG.replace("GE-Old", "GE-New-int"))
        self.assertEqual(self.lutris.read_text(), "# keep me\ngame: {exe: a.exe}\nwine:\n"
                                                  "  version: GE-New   # mine\n  dxvk: true\n")
        self.assertEqual(yaml.safe_load(self.bottle.read_text())["Runner"], "GE-New")
        node = json.loads(self.heroic.read_text())["abc"]
        self.assertEqual(node, {"winePrefix": "/p", "wineVersion": {
            "bin": str(self.tool / "proton"), "name": "Proton - GE-New", "type": "proton"}})
        self.assertEqual(rm.last_migration(), folder)
        self.assertEqual(self.plan().items, [])
        self.assertEqual(rm.undo(folder), 4)
        self.assertEqual(self.before(), before)
        self.assertIsNone(rm.last_migration())
        with self.assertRaises(ValueError):
            rm.undo(folder)

    def test_launcher_without_the_target_is_blocked(self):
        (self.home / ".local/share/bottles/runners/GE-New/bin/wine").unlink()
        todo = self.plan()
        self.assertEqual([i.key for i in todo.blocked], ["bottles:My"])
        self.assertNotIn(self.bottle, todo.files)
        self.assertEqual(rm.plan(self.games, ["GE-Old"], "Nowhere", home=self.home).files, {})

    def test_only_selected_games_move(self):
        todo = self.plan(keys=["steam:43"])
        self.assertEqual([i.key for i in todo.items], ["steam:43"])
        new = todo.files[self.vdf][1].decode()
        self.assertEqual((new.count("GE-Old"), new.count("GE-New-int")), (1, 1))

    def test_steam_default_is_listed_too(self):
        todo = rm.plan(self.games, ["proton_9"], "GE-New", home=self.home)
        self.assertEqual([i.key for i in todo.ready], ["steam:0"])

    def test_similar_names_and_the_same_build_do_not_match(self):
        self.assertEqual(rm.plan(self.games, ["GE-Ol"], "GE-New", home=self.home).items, [])
        with self.assertRaises(ValueError):
            rm.plan(self.games, ["GE-New"], "GE-New", home=self.home)

    def test_one_failing_file_changes_none(self):
        before, todo, copy = self.before(), self.plan(), tx.atomic_copy

        def fail(src, dst):
            if dst == self.heroic:
                raise OSError("disk full")
            copy(src, dst)
        with mock.patch.object(tx, "atomic_copy", fail), self.assertRaises(OSError):
            rm.apply(todo)
        self.assertEqual(self.before(), before)

    def test_a_file_edited_after_the_plan_stops_the_move(self):
        todo = self.plan()
        self.lutris.write_text("wine: {version: other}\n")
        before = self.before()
        with self.assertRaises(RuntimeError):
            rm.apply(todo)
        self.assertEqual(self.before(), before)

    def test_undo_changes_nothing_when_one_file_was_edited(self):
        folder = rm.apply(self.plan())
        self.bottle.write_text("Runner: other\n")
        before = self.before()
        with self.assertRaises(RuntimeError):
            rm.undo(folder)
        self.assertEqual(self.before(), before)

    def interrupt(self, after):
        """A process that dies for real after replacing `after` files."""
        script = f"""
import os, sys
from pathlib import Path
from drstool_core import file_transactions as tx, game_scan, runner_migration as rm
copy, seen = tx.atomic_copy, []
def stop(src, dst):
    if len(seen) == {after}:
        os._exit(9)
    seen.append(dst)
    copy(src, dst)
tx.atomic_copy = stop
games = [game_scan.GameEntry(*g, []) for g in {[(g.launcher, g.key, g.name) for g in self.games]!r}]
rm.apply(rm.plan(games, ["GE-Old"], "GE-New", home=Path({str(self.home)!r})))
"""
        root = Path(__file__).resolve().parents[1]
        done = subprocess.run([sys.executable, "-c", script], cwd=root, env={**os.environ, "PYTHONPATH": str(root)})
        self.assertEqual(done.returncode, 9)

    def test_interrupted_move_is_rolled_back_at_the_next_start(self):
        before = self.before()
        self.interrupt(after=2)
        self.assertNotEqual(self.before(), before)
        self.assertEqual(rm.recover(steam_running=lambda: True), [])          # Steam would overwrite config.vdf
        self.assertNotEqual(self.before(), before)
        result, = rm.recover()
        self.assertEqual((result["restored"], result["notes"]), (2, []))
        self.assertEqual(self.before(), before)
        self.assertEqual(rm.recover(), [])

    def test_finished_move_with_a_missing_final_note_is_kept(self):
        folder = rm.apply(self.plan())
        after = self.before()
        rm._set_state(folder, "prepared")
        self.assertEqual(rm.recover(), [])
        self.assertEqual(self.before(), after)
        self.assertEqual(rm.last_migration(), folder)

    def test_wine_target_in_heroic_has_its_libraries(self):
        wine = self.home / ".config/heroic/tools/wine/W-1"
        self.write(wine / "bin/wine", "")
        self.write(wine / "bin/wineserver", "")
        (wine / "lib64").mkdir()
        todo = rm.plan(self.games, ["GE-Old"], "W-1", home=self.home, keys=["heroic:abc"])
        version = json.loads(todo.files[self.heroic][1])["abc"]["wineVersion"]
        self.assertEqual(version, {"bin": str(wine / "bin/wine"), "name": "Wine - W-1", "type": "wine",
                                   "lib": str(wine / "lib64"), "lib32": "", "wineserver": str(wine / "bin/wineserver")})

    def test_names_of_a_build_include_the_internal_name(self):
        self.assertEqual(rm.names_of("GE-New", self.home), ["GE-New", "GE-New-int"])
        self.assertEqual(rm.names_of("Gone", self.home), ["Gone"])


if __name__ == "__main__":
    unittest.main()
