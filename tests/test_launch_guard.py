"""drstool_core.launch_guard: the decision table and the private copy (no Qt needed)."""
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from drstool_core import launch_guard as lg, run_target as rt  # noqa: E402

T0 = 1_700_000_000.0


def session(status="signaled", seconds=10, fp="new", mode=None, wanted=None, at=T0, **kw):
    kw.setdefault("signal", 11 if status == "signaled" else None)
    kw.setdefault("exit_code", {"nonzero_exit": 1, "completed": 0}.get(status))
    return {"status": status, "started_at": at, "ended_at": at + seconds, "profile_fp": fp,
            **({"guard": {"mode": mode, "wanted_fp": wanted or fp, "base_fp": wanted or fp}} if mode else {}), **kw}


CRASH = session()
FALLBACK = session("completed", 900, fp="old", mode="known-good", wanted="new")


class Decide(unittest.TestCase):
    def check(self, history, mode, crashes=None, **kw):
        kw.setdefault("known_fp", "old")
        d = lg.decide(history, "new", **kw)
        self.assertEqual(d.mode, mode)
        if crashes is not None:
            self.assertEqual(d.crashes, crashes)

    def test_first_and_second_crash(self):
        self.check([], "profile", 0)
        self.check([CRASH], "profile", 1)
        self.check([CRASH, session("nonzero_exit")], "known-good", 2)
        self.check([CRASH, session("launch_failed", 0)], "known-good", 2)

    def test_stays_until_the_profile_changes(self):
        self.check([FALLBACK, FALLBACK, CRASH, CRASH], "known-good", 2)
        self.check([CRASH, session("completed", 20, fp="other"), CRASH], "profile", 1)
        self.assertEqual(lg.decide([CRASH, CRASH], "changed", known_fp="old").mode, "profile")

    def test_not_a_crash_at_start(self):
        for e in (session("completed", 5), session(seconds=61), session("signaled", signal=15),
                  session("nonzero_exit", exit_code=143), session(termination_requested=True),
                  session("interrupted", ended_at=None)):
            self.assertFalse(lg.is_fast_crash(e), e)
            self.check([CRASH, e, CRASH], "profile", 1)      # not in a row any more
        self.check([session("running", ended_at=None), CRASH, CRASH], "known-good")

    def test_no_usable_copy_starts_without_settings(self):
        self.check([CRASH, CRASH], "bare", known_fp="")
        self.check([CRASH, CRASH], "bare", known_fp="new")   # the copy is what crashes now
        broken = session(fp="old", mode="known-good", wanted="new")
        self.check([broken, CRASH, CRASH], "known-good")
        self.check([broken, broken, CRASH, CRASH], "bare")

    def test_try_again(self):
        self.check([CRASH, CRASH], "profile", 0, since=T0 + 60)
        self.check([session(at=T0 + 100), CRASH, CRASH], "profile", 1, since=T0 + 60)

    def test_card_state(self):
        guarded = session(mode="profile")
        self.assertFalse(lg.current([CRASH, CRASH], "new").active)       # --record alone guards nothing
        self.assertEqual(lg.current([guarded, guarded], "new", known_fp="old").mode, "known-good")
        self.assertFalse(lg.current([guarded, guarded], "changed").active)
        line = session(mode="profile", wanted="with-env")                # the launch line adds a variable
        line["guard"]["base_fp"] = "new"
        self.assertTrue(lg.current([line, line], "new").active)

    def test_good(self):
        self.assertTrue(lg.is_good(session("completed", 300)))
        self.assertFalse(lg.is_good(session("completed", 299)))
        self.assertFalse(lg.is_good(session("nonzero_exit", 900)))


class Copy(unittest.TestCase):
    def test_private_and_per_game(self):
        with tempfile.TemporaryDirectory() as td:
            kg = lg.KnownGood(Path(td) / "known-good")
            self.assertIsNone(kg.load("steam:1"))
            kg.save("steam:1", fp="f", name="P", profile={"env_vars": {"A": "1"}}, env={"B": "2"}, saved_at=T0)
            self.assertEqual(kg.load("steam:1")["profile"], {"env_vars": {"A": "1"}})
            self.assertIsNone(kg.load("steam:2"))
            f, = kg.directory.iterdir()
            self.assertEqual((stat.S_IMODE(f.stat().st_mode), stat.S_IMODE(kg.directory.stat().st_mode)), (0o600, 0o700))
            f.write_text("{")
            self.assertIsNone(kg.load("steam:1"))

    def test_live_line(self):
        self.assertTrue(rt.has_guard("PRE=1 " + rt.live_command("lutris:a b", guard=True) + " x"))
        self.assertFalse(rt.has_guard(rt.live_command("lutris:a") + " game --guard"))


if __name__ == "__main__":
    unittest.main()
