"""Second performance pass: scan caches that hold a whole library, versions kept across starts,
pages built on first use, the kernel log read off the GUI thread."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _home  # noqa: E402,F401 - keep the test run away from the real config

from drstool_core import game_info, game_scan  # noqa: E402
from drstool_core.version_cache import VersionCache  # noqa: E402

try:
    from PySide6.QtWidgets import QApplication, QProgressBar
except ImportError:
    QApplication = None


class LibraryScanCacheTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.games = []
        for n in range(100):
            folder = Path(tmp.name) / f"g{n}"
            folder.mkdir()
            self.games.append(game_scan.GameEntry("Custom", f"deep:{n}", str(n), [folder]))
        for clear in (game_scan.clear_dll_scan_cache, game_info.clear_game_files_cache):
            clear()
            self.addCleanup(clear)

    def test_second_scan_of_a_large_library_walks_nothing(self):
        for scan in (game_scan.find_dlls, game_info.game_files):
            for g in self.games:
                scan(g)
            with mock.patch.object(game_scan.os, "walk", side_effect=AssertionError("walked again")):
                for g in self.games:
                    scan(g)

    def test_folder_stamps_are_capped_over_all_games(self):
        with mock.patch.object(game_scan, "_CACHED_DIRS_LIMIT", 10):
            for g in self.games:
                game_scan.find_dlls(g)
            self.assertEqual(len(game_scan._DLL_CACHE), 10)
            self.assertEqual({k[1] for k in game_scan._DLL_CACHE}, {f"deep:{n}" for n in range(90, 100)})


class VersionCacheTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dll = Path(tmp.name) / "d3d11.dll"
        self.dll.write_bytes(b"one")
        self.store = Path(tmp.name) / "cache" / "versions.json"

    def stored(self, age_s=60):
        """A cache whose file was read `age_s` after it was last changed."""
        c = VersionCache("r1")
        st = self.dll.stat()
        with mock.patch.object(time, "time_ns", return_value=st.st_ctime_ns + age_s * 10**9):
            c.put(self.dll, "dxvk", st, "v2.7")
        c.save(self.store)
        return c

    def reopened(self, rules="r1"):
        c = VersionCache(rules)
        c.load(self.store)
        return c.get(self.dll, "dxvk", self.dll.stat())

    def test_kept_across_starts_until_the_file_changes(self):
        self.stored()
        self.assertEqual(self.reopened(), (True, "v2.7"))
        st = self.dll.stat()
        self.dll.write_bytes(b"two")                       # same size, old mtime put back
        os.utime(self.dll, ns=(st.st_atime_ns, st.st_mtime_ns))
        if self.dll.stat().st_ctime_ns != st.st_ctime_ns:
            self.assertEqual(self.reopened(), (False, None))
        self.dll.write_bytes(b"three")
        self.assertEqual(self.reopened(), (False, None))

    def test_other_rules_or_a_damaged_file_are_ignored(self):
        self.stored()
        self.assertEqual(self.reopened("r2"), (False, None))
        for bad in ("{broken", "[]", json.dumps({"format": 1, "rules": "r1", "files": [["x"]]})):
            self.store.write_text(bad)
            self.assertEqual(self.reopened(), (False, None), bad)

    def test_a_file_changed_just_now_is_not_written_to_disk(self):
        c = self.stored(age_s=0)
        self.assertEqual(c.get(self.dll, "dxvk", self.dll.stat()), (True, "v2.7"))     # fine in this run
        self.assertFalse(self.store.exists())

    def test_unwritable_store_is_not_an_error(self):
        self.store.parent.write_text("a file where the folder should be")
        self.stored()


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def window(self):
        from drstool_gui.main_window import MainWindow
        win = MainWindow()
        self.addCleanup(win.deleteLater)
        return win

    def test_heavy_pages_wait_for_their_first_use(self):
        win = self.window()
        self.assertIsNone(win._built_game_card)
        self.assertFalse(win._extra_tools.is_built("_flm_install"))
        self.assertLessEqual({"Steam", "Heroic", "Bottles"}, set(win._sync_lazy))
        win.show()
        self.addCleanup(win.hide)
        win._switch_tab(win.TAB_TOOLS)
        self.assertTrue(win._extra_tools.is_built("_flm_install"))
        card = win._game_card
        self.assertIs(card, win._game_card)
        self.assertTrue(win._right_stack.widget(win.PAGE_GAMES).isAncestorOf(card))

    def test_a_write_to_a_launcher_tab_built_late_is_still_linked(self):
        win = self.window()
        with mock.patch.object(type(win), "_on_game_written", autospec=True) as written:
            win.sync_page("Heroic").applied.emit({"kind": "heroic", "key": "x"})
        self.assertEqual(written.call_count, 1)

    def test_progress_bar_is_not_painted_inside_the_call(self):
        from drstool_gui.widgets import set_progress
        painted = []

        class Bar(QProgressBar):
            def paintEvent(self, ev):          # noqa: N802
                painted.append(self.value())
                super().paintEvent(ev)
        bar = Bar()
        bar.setRange(0, 1000)
        bar.resize(300, 20)
        bar.show()
        self.addCleanup(bar.deleteLater)
        self.app.processEvents()
        painted.clear()
        for v in range(0, 1000, 10):
            set_progress(bar, v)
        self.assertEqual(painted, [])
        self.app.processEvents()
        self.assertEqual((bar.value(), painted[-1]), (990, 990))

    def test_following_a_log_refills_the_rule_table_only_for_new_matches(self):
        from drstool_gui.logs import LogViewerWidget
        w = LogViewerWidget()
        self.addCleanup(w.deleteLater)
        w._ingest(["err: VK_ERROR_DEVICE_LOST"])
        w._render()
        rows = w._rules.rowCount()
        self.assertGreater(rows, 0)
        with mock.patch.object(w, "_fill_rules", wraps=w._fill_rules) as fill:
            w._ingest(["plain line"])
            w._render_summary()
            self.assertEqual(fill.call_count, 0)
            w._ingest(["err: VK_ERROR_DEVICE_LOST"])
            w._render_summary()
            self.assertEqual(fill.call_count, 1)
        self.assertEqual(w._rules.item(0, 1).text(), "2")

    def test_crash_search_reads_the_kernel_log_off_the_gui_thread(self):
        from drstool_gui import crash_lab
        win = crash_lab.QWidget()
        win.state = {"settings": {}, "arch": None, "env": {"A": "1", "B": "1"}, "gs_on": False, "gs_flags": {}}
        win.capture_state = lambda: win.state
        win.apply_state = lambda st, label=None: setattr(win, "state", st)
        w = crash_lab.CrashSearchWidget(win)
        self.addCleanup(win.deleteLater)
        self.addCleanup(w._clear)
        clock, gate, threads = [1000.0], threading.Event(), []
        w.now, w.confirm = lambda: clock[0], lambda *_a: True

        def collect(start, end):
            threads.append(threading.current_thread())
            gate.wait(5)
            return {"status": "ok", "events": [{"xid": 31, "message": "Xid 31"}]}
        w.collect = collect
        w.start()
        clock[0] += 100
        w._bad.click()
        self.assertEqual(w._search.tests_done, 0)              # the click returned, the read still runs
        self.assertFalse(w._bad.isEnabled())
        clock[0] += 7                                          # reading does not count as play time
        gate.set()
        end = time.monotonic() + 5
        while w._search.tests_done == 0 and time.monotonic() < end:
            self.app.processEvents()
        self.assertEqual((w._search.tests_done, w._elapsed, w._xids), (1, [100.0], [[31]]))
        self.assertTrue(w._bad.isEnabled())
        self.assertIsNot(threads[0], threading.main_thread())


if __name__ == "__main__":
    unittest.main()
