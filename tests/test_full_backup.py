"""Full backup: round trip, damaged files, merge / replace, and the profile folder."""
import hashlib
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from drstool_core import full_backup as fb, profile_mirror as pm, profile_store

SETTINGS = {"favorites/env": ["DXVK_HUD"], "favorites/game": ["custom:{home}/Games/x", "steam:42"],
            "appearance/theme": "light", "appearance/scale": 110, "appearance/animations": False,
            "window/geometry": b"x", "updates/mode": "weekly"}


class Machine:
    """A home folder with its own XDG folders and settings."""

    def __init__(self, root: Path):
        self.home, self.settings = root, {}
        self.conf = root / ".config/drstool"
        root.mkdir(parents=True)

    def __enter__(self):
        self._patch = mock.patch.dict(os.environ, {"HOME": str(self.home), "XDG_CONFIG_HOME": "", "XDG_STATE_HOME": ""})
        self._patch.start()
        return self

    def __exit__(self, *_exc):
        self._patch.stop()

    def put(self, name, content):
        path = self.conf / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content if isinstance(content, str) else json.dumps(content))

    def fill(self):
        h = str(self.home)
        self.put("profiles.json", {"Base": {"settings": {"0x1": "0x2"}, "env_vars": {
            "DXVK_CONFIG_FILE": f"{h}/.config/drstool/dxvk/a.conf", "TEXT": "about ~ 5"}, "notes": "in " + h},
            "Layer": {"base": "Base", "env_vars": {"LD_PRELOAD": "/x.so"}}})
        self.put("game_links.json", {"version": 1, "games": {
            "steam:42": {"name": "Cool", "launcher": "Steam", "profile": "Base", "fp": "f", "applied_at": 5.0,
                         "target": {"path": f"{h}/secret.vdf"}, "perf": [1]},
            f"custom:{h}/Games/x": {"name": "X", "launcher": "Custom", "profile": "Layer"},
            "steam:43": {"name": "No profile", "frametime": f"{h}/a.csv"}}})
        self.put("user_catalog.json", {"version": 1, "env_vars": [{"name": "MY_VAR", "desc": "d"}], "tm_tools": []})
        self.put("recipes.json", {"version": 1, "recipes": [
            {"title": "R", "ops": [{"kind": "env", "key": "A", "value": f"{h}/a"}, {"kind": "env_unset", "key": "B"}]}]})
        self.put("dxvk/a.conf", f"# made in {h}\ndxvk.logPath = {h}/logs\n")
        self.put("flm.conf", "FLM_TARGET=60\n")
        self.settings = {k: [x.format(home=h) for x in v] if isinstance(v, list) else v for k, v in SETTINGS.items()}
        return self

    def restore(self, data, modes=None, **kw):
        todo = fb.plan(data, modes or dict.fromkeys(fb.SECTIONS, fb.REPLACE), self.settings, **kw)
        return todo, fb.apply(todo, self.settings, self.save)

    def save(self, values):
        for key, value in values.items():
            self.settings.pop(key, None)
            if value is not None:
                self.settings[key] = value

    def tree(self):
        return {str(p.relative_to(self.home)): p.read_bytes() for p in sorted(self.home.rglob("*")) if p.is_file()}


class BackupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(os.path.realpath(tmp.name))
        self.a, self.b = Machine(self.dir / "home/ann"), Machine(self.dir / "home/bob")
        self.zip = self.dir / "a.zip"

    def backup(self):
        with self.a.fill() as m:
            fb.write(self.zip, fb.collect(m.settings))
        return fb.read(self.zip)

    def members(self, path):
        with zipfile.ZipFile(path) as z:
            return {n: z.read(n) for n in z.namelist() if n != "manifest.json"}

    def test_round_trip_into_an_empty_home(self):
        data = self.backup()
        self.assertEqual(set(data), set(fb.SECTIONS))
        with self.b as m:
            m.restore(data)
            second = self.dir / "b.zip"
            fb.write(second, fb.collect(m.settings))
            profile = profile_store.parse((m.conf / "profiles.json").read_bytes()).profiles["Base"]
            self.assertEqual(profile["env_vars"]["DXVK_CONFIG_FILE"], f"{m.home}/.config/drstool/dxvk/a.conf")
            self.assertIn(f"dxvk.logPath = {m.home}/logs", (m.conf / "dxvk/a.conf").read_text())
            links = json.loads((m.conf / "game_links.json").read_text())["games"]
            self.assertEqual(links["steam:42"], {"profile": "Base", "fp": "", "name": "Cool", "launcher": "Steam"})
            self.assertIn(f"custom:{m.home}/Games/x", links)
            self.assertIn(f"custom:{m.home}/Games/x", m.settings["favorites/game"])
            self.assertNotIn("updates/mode", m.settings)
        self.assertEqual(self.members(self.zip), self.members(second))
        self.assertEqual(second.stat().st_mode & 0o777, 0o600)

    def test_nothing_of_the_machine_is_in_the_file(self):
        self.backup()
        blob = b"".join(self.members(self.zip).values())
        for text in (b"ann", b"secret", b"applied_at", b"geometry", b"weekly", b"No profile"):
            self.assertNotIn(text, blob)

    def rewrite(self, change):
        """The backup with other members and a manifest that fits them."""
        members = self.members(self.zip)
        extra = change(members) or {}
        manifest = {"format": fb.FORMAT, "schema": 1, "files": {n: hashlib.sha256(b).hexdigest() for n, b in members.items()}}
        manifest.update(extra)
        bad = self.dir / "bad.zip"
        with zipfile.ZipFile(bad, "w") as z:
            for name, content in {"manifest.json": json.dumps(manifest), **members}.items():
                z.writestr(name, content)
        return bad

    def test_bad_files_are_rejected_and_nothing_changes(self):
        self.backup()
        raw = self.zip.read_bytes()
        cases = {"empty": b"", "text": b"no zip", "cut": raw[:len(raw) // 2]}
        for name in ("../../evil.conf", "/etc/evil.conf", "dxvk/../../evil.conf", "dxvk/a/b.conf", "dxvk/.x.conf", "other.txt"):
            cases[name] = self.rewrite(lambda m, n=name: m.update({n: b"x"})).read_bytes()
        cases["checksum"] = self.rewrite(lambda m: {"files": dict.fromkeys(m, "0" * 64)}).read_bytes()
        cases["missing member"] = self.rewrite(lambda m: {"files": {**dict.fromkeys(m, "0"), "flm2": "0"}}).read_bytes()
        cases["newer"] = self.rewrite(lambda m: {"schema": 2}).read_bytes()
        cases["foreign"] = self.rewrite(lambda m: {"format": "x"}).read_bytes()
        cases["profiles no object"] = self.rewrite(lambda m: m.update({"profiles.json": b"[]"})).read_bytes()
        cases["newer profiles"] = self.rewrite(
            lambda m: m.update({"profiles.json": b'{"$drstool": {"schema": 99}}'})).read_bytes()
        cases["links"] = self.rewrite(lambda m: m.update({"game_links.json": b'{"games": {"a": 1}}'})).read_bytes()
        with self.b.fill() as m:
            before = m.tree()
            for label, content in cases.items():
                bad = self.dir / "case.zip"
                bad.write_bytes(content)
                with self.subTest(label), self.assertRaises(fb.BackupError):
                    fb.read(bad)
            self.assertEqual(m.tree(), before)

    def test_a_flipped_byte_never_changes_what_is_read(self):
        data, raw = self.backup(), self.zip.read_bytes()
        bad, rejected = self.dir / "flipped.zip", 0
        for at in range(0, len(raw), 7):
            bad.write_bytes(raw[:at] + bytes([raw[at] ^ 0xFF]) + raw[at + 1:])
            try:
                self.assertEqual(fb.read(bad), data)           # a time stamp in a zip header
            except fb.BackupError:
                rejected += 1
        self.assertGreater(rejected, len(raw) // 7 // 2)

    def test_merge_keeps_what_is_here(self):
        data = self.backup()
        with self.b as m:
            m.put("profiles.json", {"Base": {"env_vars": {"MINE": "1"}}, "Own": {}})
            m.put("game_links.json", {"version": 1, "games": {"steam:42": {"profile": "Own", "fp": "z", "applied_at": 1.0}}})
            m.put("recipes.json", {"version": 1, "recipes": [{"title": "Mine", "ops": []}]})
            m.put("flm.conf", "mine")
            m.settings = {"favorites/env": ["OTHER"], "appearance/theme": "dark"}
            todo, _folder = m.restore(data, dict.fromkeys(fb.SECTIONS, fb.MERGE))
            profiles = profile_store.parse((m.conf / "profiles.json").read_bytes()).profiles
            self.assertEqual(profiles, {"Base": {"env_vars": {"MINE": "1"}}, "Own": {}})
            self.assertEqual(todo.held_back, ["Layer"])               # its base is another profile here
            links = json.loads((m.conf / "game_links.json").read_text())["games"]
            self.assertEqual(links["steam:42"], {"profile": "Own", "fp": "z", "applied_at": 1.0})
            self.assertEqual([r["title"] for r in json.loads((m.conf / "recipes.json").read_text())["recipes"]], ["Mine", "R"])
            self.assertEqual((m.conf / "flm.conf").read_text(), "mine")
            self.assertEqual((m.settings["favorites/env"], m.settings["appearance/theme"], m.settings["appearance/scale"]),
                             (["OTHER", "DXVK_HUD"], "dark", "110"))
            again = fb.plan(data, dict.fromkeys(fb.SECTIONS, fb.MERGE), m.settings)
            self.assertFalse(again)

    def test_replace_skip_and_the_way_back(self):
        data = self.backup()
        with self.b as m:
            m.put("profiles.json", {"Own": {}})
            m.put("game_links.json", {"version": 1, "games": {
                "steam:9": {"profile": "Own", "name": "N", "perf": [1], "target": {}}, "steam:8": {"profile": "Own"}}})
            m.put("dxvk/own.conf", "x")
            old = m.tree()
            todo, folder = m.restore(data, {"profiles": fb.REPLACE, "links": fb.REPLACE, "dxvk": fb.REPLACE, "flm": fb.SKIP})
            self.assertEqual((todo.counts["profiles"].added, todo.counts["profiles"].removed), (2, 1))
            links = json.loads((m.conf / "game_links.json").read_text())["games"]
            self.assertEqual(links["steam:9"], {"name": "N", "perf": [1]})
            self.assertNotIn("steam:8", links)
            self.assertFalse((m.conf / "flm.conf").exists())
            self.assertEqual((m.conf / "dxvk/own.conf").read_text(), "x")
            m.restore(fb.read(folder / "before.zip"), {"profiles": fb.REPLACE})
            self.assertEqual(list(profile_store.parse((m.conf / "profiles.json").read_bytes()).profiles), ["Own"])
            self.assertEqual((folder / "files").is_dir() and old[".config/drstool/profiles.json"] in
                             [p.read_bytes() for p in (folder / "files").iterdir()], True)

    def test_flagged_variables(self):
        data = self.backup()
        self.assertEqual(fb.flagged(data), {"Base": ["DXVK_CONFIG_FILE"], "Layer": ["LD_PRELOAD"]})
        with self.b as m:
            m.restore(data, {"profiles": fb.REPLACE}, keep_flagged=False)
            profiles = profile_store.parse((m.conf / "profiles.json").read_bytes()).profiles
            self.assertEqual((list(profiles["Base"]["env_vars"]), profiles["Layer"]["env_vars"]), (["TEXT"], {}))

    def test_damaged_files_here(self):
        data = self.backup()
        with self.b as m:
            m.put("profiles.json", "{")
            with self.assertRaises(fb.BackupError):
                fb.collect({})
            with self.assertRaises(fb.BackupError):
                fb.plan(data, {"profiles": fb.MERGE}, {})
            _todo, folder = m.restore(data, {"profiles": fb.REPLACE})
            self.assertEqual([p.read_bytes() for p in (folder / "files").iterdir()], [b"{"])

    def test_file_changed_after_the_plan(self):
        data = self.backup()
        with self.b as m:
            m.put("profiles.json", {"Own": {}})
            todo = fb.plan(data, dict.fromkeys(fb.SECTIONS, fb.REPLACE), {})
            m.put("profiles.json", {"Newer": {}})
            with self.assertRaises(RuntimeError):
                fb.apply(todo, {}, self.fail)
            self.assertEqual(json.loads((m.conf / "profiles.json").read_text()), {"Newer": {}})
            self.assertFalse((m.conf / "flm.conf").exists())

    def test_interrupted_restore_is_rolled_back(self):
        data = self.backup()
        with self.b as m:
            m.put("profiles.json", {"Own": {}})
            before = (m.conf / "profiles.json").read_bytes()
            _todo, folder = m.restore(data)
            journal = json.loads((folder / "transaction.json").read_text())
            journal["state"] = "prepared"
            journal["entries"][-1]["state"] = "prepared"
            (folder / "transaction.json").write_text(json.dumps(journal))
            done, = fb.recover()
            self.assertEqual(done["notes"], [])
            self.assertEqual((m.conf / "profiles.json").read_bytes(), before)
            self.assertEqual(fb.recover(), [])


class MirrorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(os.path.realpath(tmp.name))
        (self.dir / "m").mkdir()
        self.one, self.two = (pm.Mirror(self.dir / "m", self.dir / f"{n}.json", Path(f"/home/{n}")) for n in ("ann", "bob"))
        self.profiles = {"A": {"env_vars": {"P": "/home/ann/x"}}, "B/ç": {"env_vars": {}}}

    def names(self):
        return sorted(p.name.rsplit("-", 1)[0] for p in (self.dir / "m").glob("*.json"))

    def test_two_machines(self):
        self.assertFalse(self.one.save(self.profiles))
        self.assertEqual(self.names(), ["A", "B"])
        found = self.two.incoming({})
        self.assertEqual(found.changed["A"], {"env_vars": {"P": "/home/bob/x"}})
        self.assertTrue(self.two.save({"C": {}}))                     # nothing written before it is settled
        self.assertEqual(self.names(), ["A", "B"])
        bob = pm.take({"C": {}}, found)
        self.assertFalse(self.two.save(bob))
        self.assertEqual(self.names(), ["A", "B", "C"])
        found = self.one.incoming(self.profiles)
        self.assertEqual((list(found.changed), found.removed), (["C"], []))
        self.assertFalse(self.one.save(pm.take(self.profiles, found)))
        del bob["A"]
        self.assertFalse(self.two.save(bob))
        self.assertEqual(self.one.incoming({**self.profiles, "C": {}}).removed, ["A"])

    def test_own_changes_foreign_files_and_overwrite(self):
        (self.dir / "m/README-12345678.json").write_text("{}")
        (self.dir / "m/notes.txt").write_text("x")
        self.one.save(self.profiles)
        self.assertFalse(self.one.save({"A": {"env_vars": {"P": "2"}}}))
        self.assertEqual(self.names(), ["A", "README"])
        path = self.dir / "m" / pm.file_name("A")
        path.write_text("<<<<<<< HEAD\n")
        found = self.one.save({"A": {}})
        self.assertEqual(found.broken, [path.name])
        self.assertFalse(self.one.save({"A": {}}, overwrite=True))
        self.assertFalse(self.one.incoming({"A": {}}))

    def test_missing_and_emptied_folder_delete_no_profile(self):
        self.one.save(self.profiles)
        for p in (self.dir / "m").glob("*.json"):
            p.unlink()
        self.assertFalse(self.one.incoming(self.profiles))
        self.assertFalse(self.one.save(self.profiles))
        self.assertEqual(self.names(), ["A", "B"])
        with self.assertRaises(pm.MirrorError):
            pm.Mirror(self.dir / "gone", self.dir / "s.json").save(self.profiles)


if __name__ == "__main__":
    unittest.main()
