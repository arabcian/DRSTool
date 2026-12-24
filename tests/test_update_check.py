"""The update check: comparing, remembering, and staying silent. No Qt, no network."""
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from drstool_core import update_check as uc


def component(cid="tool:GE", latest="2", installed=("1",), newer=uc.newer_number, fail=None):
    def fetch():
        if fail:
            raise fail
        return uc.Release(latest) if latest else None
    return uc.Component(cid, cid, list(installed), fetch, newer, "Tool Manager")


class CompareTests(unittest.TestCase):
    def test_numbers(self):
        for latest, installed, newer in (
                ("v2.7.1", ["2.7"], True), ("2.7", ["2.7.0"], False), ("310.10.0", ["310.9.0", "310.5"], True),
                ("310.5", ["310.9"], False), ("2026.12.24.1", ["2026.12.24"], True), ("nightly", ["1"], False),
                ("2", ["?"], False), ("2", [], False)):
            self.assertEqual(uc.newer_number(latest, installed), newer, (latest, installed))

    def test_build_names(self):
        self.assertTrue(uc.not_installed("GE-Proton10-2", ["GE-Proton10-1"]))
        self.assertFalse(uc.not_installed("GE-Proton10-1", ["GE-Proton9-1", "GE-Proton10-1"]))


class AppReleaseTests(unittest.TestCase):
    def test_no_release_yet_is_silent(self):
        error = urllib.error.HTTPError("u", 404, "Not Found", {}, None)
        with mock.patch.object(uc.net, "open_url", side_effect=error):
            result = uc.check([uc.app_component("2026.12.24")])
        self.assertEqual((result.updates, result.failed), ([], []))

    def test_newer_release(self):
        reply = {"tag_name": "v2027.1.5", "html_url": "https://github.com/arabcian/DRSTool/releases/tag/v2027.1.5"}
        with mock.patch.object(uc.net, "open_url", return_value=io.BytesIO(json.dumps(reply).encode())):
            update, = uc.check([uc.app_component("2026.12.24")]).updates
        self.assertEqual((update.version, update.installed, update.url), ("2027.1.5", "2026.12.24", reply["html_url"]))


class StoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = uc.UpdateStore(Path(tmp.name) / "updates.json")

    def test_only_the_weekly_mode_is_ever_due(self):
        for mode in (uc.OFF, uc.MANUAL, "", "junk"):
            self.assertFalse(self.store.due(mode, 1e9))
        self.assertTrue(self.store.due(uc.WEEKLY, 1e9))
        self.store.save(uc.Result(asked=1), 1e9)
        self.assertFalse(self.store.due(uc.WEEKLY, 1e9 + uc.WEEK - 1))
        self.assertTrue(self.store.due(uc.WEEKLY, 1e9 + uc.WEEK))
        self.assertTrue(self.store.due(uc.WEEKLY, 1e9 - 10))                 # the clock was set back

    def test_offline_check_keeps_the_last_result_and_waits_a_day(self):
        self.store.save(uc.check([component()]), 1e9)
        later = 1e9 + 2 * uc.WEEK
        result = uc.check([component(fail=RuntimeError("API rate limit reached"))])
        self.assertEqual(len(result.failed), 1)
        self.store.save(result, later)
        self.assertEqual(len(self.store.pending()), 1)
        self.assertFalse(self.store.due(uc.WEEKLY, later + 60))
        self.assertTrue(self.store.due(uc.WEEKLY, later + uc.RETRY))

    def test_one_broken_source_does_not_hide_the_others(self):
        result = uc.check([component("a", fail=OSError("no route")), component("b"), component("c", latest=None)])
        self.assertEqual(([u.id for u in result.updates], len(result.failed), result.asked), (["b"], 1, 3))

    def test_a_version_is_announced_once(self):
        self.store.save(uc.check([component()]))
        self.assertEqual([u.version for u in self.store.announce()], ["2"])
        self.store.save(uc.check([component()]))
        self.assertEqual(self.store.announce(), [])
        self.assertEqual(len(self.store.pending()), 1)
        self.store.save(uc.check([component(latest="3")]))
        self.assertEqual([u.version for u in self.store.announce()], ["3"])

    def test_skipped_version_is_gone_but_the_next_one_comes(self):
        self.store.save(uc.check([component()]))
        self.store.skip(self.store.pending()[0])
        self.assertEqual((self.store.pending(), self.store.announce()), ([], []))
        self.store.save(uc.check([component(latest="3")]))
        self.assertEqual(len(self.store.pending()), 1)

    def test_installing_it_settles_it(self):
        self.store.save(uc.check([component(), component("other")]))
        self.store.installed({"tool:GE": "2", "other": "1.5"})
        self.assertEqual([u.id for u in self.store.pending()], ["other"])

    def test_own_update_disappears_after_updating(self):
        own = uc.Update(uc.APP_ID, "DRSTool", uc.VERSION, "2026.1.1")
        self.store.save(uc.Result([own], 1))
        self.assertEqual(self.store.pending(), [])

    def test_damaged_file(self):
        for text in ("{", "[]", '{"found": [1, {"x": 2}], "skipped": 3}'):
            self.store.path.write_text(text)
            self.assertEqual(self.store.pending(), [])
        self.store.save(uc.check([component()]))
        self.assertEqual(len(self.store.pending()), 1)

    def test_cancel_stops_before_the_next_source(self):
        self.assertEqual(uc.check([component()], lambda: True).asked, 0)


if __name__ == "__main__":
    unittest.main()
