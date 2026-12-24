"""Recipe format, conditions, the user's file and share codes. No Qt required."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from drstool_core import recipes as rc, share_code  # noqa: E402


def env(key, value="1", **extra):
    return {"kind": "env", "key": key, "value": value, **extra}


class BuiltinTests(unittest.TestCase):
    def test_the_bundled_file_is_read_whole(self):
        raw = rc.catalog.recipes()
        found = rc.builtin()
        self.assertEqual(len(found), 13)
        self.assertEqual(len({r.rid for r in found}), 13)
        for r, d in zip(found, raw):
            self.assertEqual(r.notes, [], r.rid)
            self.assertEqual((r.ops, r.when), (d["ops"], d.get("when", {})))


class ConditionTests(unittest.TestCase):
    def test_unknown_is_not_a_no(self):
        for name, value in (("min_gpu", "TU100"), ("vulkan_ext", "VK_X"), ("wayland", True), ("two_gpus", True),
                            ("ntsync", True), ("driver_min", 500), ("driver_max", 500)):
            self.assertIsNone(rc.holds(name, value, rc.Facts()), name)

    def test_values(self):
        facts = rc.Facts(gpu="AD100", driver=595, has_ext=lambda n: n == "VK_A", session="KDE Wayland", gpus=1, ntsync=False)
        expected = {("min_gpu", "AD100"): True, ("min_gpu", "GB200"): False, ("vulkan_ext", "VK_A"): True,
                    ("vulkan_ext", "VK_B"): False, ("wayland", True): True, ("two_gpus", True): False,
                    ("ntsync", True): False, ("driver_min", 595): True, ("driver_max", 594): False}
        for (name, value), result in expected.items():
            self.assertIs(rc.holds(name, value, facts), result, name)
        self.assertIs(rc.holds("min_gpu", "TU100", rc.Facts(no_nvidia=True)), False)

    def test_an_operation_with_a_condition_needs_it_to_be_known(self):
        recipe = rc.parse({"title": "t", "ops": [env("A"), env("B", **{"if": {"driver_max": 594}})]})
        for driver, keys in ((None, ["A"]), (590, ["A", "B"]), (595, ["A"])):
            self.assertEqual([o["key"] for o in rc.operations(recipe, rc.Facts(driver=driver))], keys)


class ParseTests(unittest.TestCase):
    def test_damaged_input_never_raises(self):
        for raw in (None, [], "x", {}, {"title": 3}, {"title": "  "}):
            self.assertIsNone(rc.parse(raw))
        r = rc.parse({"title": "t\x00\n", "tags": "x", "when": [1], "gs_replace": 1, "ops": [
            1, {}, {"kind": []}, {"kind": "shell", "key": "x"}, env("A B"), env("C", None), env("D", ["x"]),
            {"kind": "gs_flag", "key": "--nope", "value": "1"}, {"kind": "arch", "key": "x", "value": "ZZ"}, env("OK", 1)]})
        self.assertEqual((r.title, r.tags, r.when, r.gs_replace), ("t", [], {}, False))
        self.assertEqual(r.ops, [env("OK")])
        self.assertGreaterEqual(len(r.notes), 7)

    def test_an_unknown_condition_leaves_the_operation_out(self):
        r = rc.parse({"title": "t", "when": {"kernel": 6, "min_gpu": "ZZ"},
                      "ops": [env("A", **{"if": {"moon": True}}), env("B")]})
        self.assertEqual(r.ops, [env("B")])
        self.assertEqual(r.when, {})
        self.assertTrue(any(n.startswith("A: left out") for n in r.notes))

    def test_the_last_operation_on_a_target_wins(self):
        r = rc.parse({"title": "t", "ops": [env("A"), {"kind": "env_unset", "key": "A"}, env("B", "1"), env("B", "2")]})
        self.assertEqual(r.ops, [{"kind": "env_unset", "key": "A"}, env("B", "2")])


class UserFileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "drstool" / "recipes.json"
        self.store = rc.UserRecipes(self.path)

    def titles(self):
        return [r.title for r in self.store.load()]

    def recipe(self, title, **kw):
        return rc.Recipe(title, ops=[env("A")], **kw)

    def test_version_1_file(self):
        self.path.parent.mkdir()
        old = {"title": "Old", "summary": "s", "ops": [env("A"), {"kind": "env_unset", "key": "B", "value": None}]}
        self.path.write_text(json.dumps({"version": 1, "recipes": [old]}))
        [r] = self.store.load()
        self.assertEqual((r.rid, r.summary, r.when), ("user:Old", "s", {}))
        self.assertEqual(r.ops, [env("A"), {"kind": "env_unset", "key": "B"}])
        self.store.save(self.recipe("New", when={"ntsync": True}))
        self.assertEqual(self.titles(), ["Old", "New"])
        doc = json.loads(self.path.read_text())
        self.assertEqual((doc["version"], doc["recipes"][0]), (2, old))

    def test_save_rename_delete(self):
        for title in ("a", "b", "c"):
            self.store.save(self.recipe(title))
        self.store.save(self.recipe("B2", tags=["x"]), replaces="b")
        self.assertEqual(self.titles(), ["a", "B2", "c"])
        self.store.save(self.recipe("a"), replaces="c")         # the user agreed to replace "a"
        self.assertEqual(self.titles(), ["a", "B2"])
        self.store.delete("a")
        self.assertEqual(self.titles(), ["B2"])

    def test_a_file_that_cannot_be_read_is_not_written_over(self):
        self.path.parent.mkdir()
        for text in ("{broken", "[]", '{"recipes": 3}', '{"version": 3, "recipes": []}'):
            self.path.write_text(text)
            for action in (self.store.load, lambda: self.store.save(self.recipe("x")), lambda: self.store.delete("x")):
                with self.assertRaises(rc.RecipeFileError):
                    action()
            self.assertEqual(self.path.read_text(), text)


class ShareTests(unittest.TestCase):
    HOME = "/home/alice"

    def full(self):
        return rc.Recipe("Çok iyi", tags=["x"], summary="s", details="a <b> c", when={"min_gpu": "TU100", "driver_min": 580},
                         gs_replace=True, ops=[
                             env("DXVK_CONFIG_FILE", "/home/alice/dxvk.conf"), env("A", **{"if": {"ntsync": True}}),
                             {"kind": "env_unset", "key": "B"}, {"kind": "drs", "key": "0x10E41DF3", "value": "0xffffff"},
                             {"kind": "gs_on", "key": "enabled", "value": "on"},
                             {"kind": "gs_flag", "key": "--output-width", "value": "2560"}])

    def test_code_and_file_carry_everything_but_the_home_folder(self):
        for text in (rc.encode(self.full(), self.HOME), rc.to_file(self.full(), self.HOME)):
            self.assertNotIn("alice", text)
            shared = rc.decode(text if text.startswith("{") else f"try this:\n{share_code.wrap(text)}\nthanks!", "/home/bob")
            want = self.full()
            want.ops[0]["value"] = "/home/bob/dxvk.conf"
            self.assertEqual(rc.to_dict(shared.recipe), rc.to_dict(want))
            self.assertEqual(list(shared.flagged), ["DXVK_CONFIG_FILE"])
            self.assertNotIn("DXVK_CONFIG_FILE", [o["key"] for o in shared.without_flagged().ops])

    def test_same_review_as_a_profile_code(self):
        values = {"LD_PRELOAD": "/x.so", "A": "$(id)", "B": "1", "PROTONPATH": "/p"}
        recipe = rc.decode(rc.encode(rc.Recipe("t", ops=[env(k, v) for k, v in values.items()])))
        profile = share_code.decode(share_code.encode("t", {"env_vars": values}))
        self.assertEqual(recipe.flagged, profile.flagged)

    def test_the_two_kinds_of_code_are_not_mixed_up(self):
        recipe, profile = rc.encode(self.full()), share_code.encode("t", {"env_vars": {"A": "1"}})
        self.assertFalse(share_code.looks_like_code(recipe))
        self.assertFalse(rc.looks_like_code(profile))
        for decode, text in ((rc.decode, profile), (share_code.decode, recipe)):
            with self.assertRaises(share_code.ShareCodeError):
                decode(text)

    def test_bad_input(self):
        good = rc.encode(self.full())
        pack = lambda doc: share_code.pack(doc, rc.PREFIX)  # noqa: E731
        for text in ("", "hello", "{}", "[" * 100000, good[:40], rc.PREFIX, pack({"v": 2, "recipe": {}}), pack({"v": True}),
                     pack({"v": 1}), pack({"v": 1, "recipe": {"title": "t"}}), pack({"v": 1, "recipe": {"title": "t" * 10**6}}),
                     json.dumps({"drstool": "recipe", "v": "1", "recipe": {}})):
            with self.assertRaises(share_code.ShareCodeError):
                rc.decode(text)
        with self.assertRaises(share_code.ShareCodeError):
            rc.encode(rc.Recipe("empty"))


if __name__ == "__main__":
    unittest.main()
