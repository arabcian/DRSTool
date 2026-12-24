"""The "What changed?" page: counter, rows, fix buttons, seen and hidden kinds."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _home  # noqa: E402,F401 - fake HOME before drstool_gui is loaded

from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from drstool_core import change_feed as cf  # noqa: E402
from drstool_core.game_scan import GameEntry, ScanResult  # noqa: E402
from drstool_gui import changes  # noqa: E402
from drstool_gui.main_window import MainWindow  # noqa: E402

app = QApplication.instance() or QApplication([])


class ChangesPageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pfx = Path(tmp.name) / "compatdata/42/pfx"
        self.pfx.mkdir(parents=True)
        patch = mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp.name + "/state", "XDG_DATA_HOME": tmp.name + "/data"})
        patch.start()
        self.addCleanup(patch.stop)
        self.window = MainWindow()
        self.addCleanup(self.window.deleteLater)
        self.watcher = self.window._changes

    def compare(self, build, driver="610.10"):
        (self.pfx.parent / "version").write_text(build)
        game = GameEntry("Steam", "steam:42", "Cool", prefix=self.pfx, prefix_manager="Proton")
        with mock.patch.object(changes.game_scan, "scan_all", return_value=ScanResult([game])), \
                mock.patch.object(changes.driver_advisor, "installed_driver", return_value=driver):
            self.watcher._full = True
            self.watcher._run()
            self.assertTrue(self.watcher._thread.wait(20000))
        app.processEvents()

    def button(self, name):
        page = self.window._changes_page.findChild(changes.ChangesPage)
        return next(b for b in page.findChildren(QPushButton) if b.accessibleName().startswith(name) or b.text() == name)

    def test_counter_rows_fix_seen_and_hide(self):
        self.compare("GE-Proton9-1")
        self.assertTrue(self.window._changes_btn.isHidden())
        self.compare("GE-Proton10-1", driver="615.20")
        self.assertFalse(self.window._changes_btn.isHidden())
        self.assertIn("2", self.window._changes_btn.text())
        self.window.open_changes()
        self.assertEqual(self.window._right_stack.currentIndex(), self.window.PAGE_CHANGES)
        with mock.patch.object(self.window, "navigate_to") as go:
            self.button("Open game").click()
            self.button("Open Cache").click()
        self.assertEqual([c.args[0]["key"] for c in go.call_args_list], ["steam:42", "Cache"])
        self.watcher.hide(cf.DRIVER)
        self.assertIn("1", self.window._changes_btn.text())
        self.button("Got it: Cool").click()
        self.assertTrue(self.window._changes_btn.isHidden())
        self.watcher.hide(cf.DRIVER, False)
        self.assertEqual([c.kind for c in self.watcher.changes()], [cf.DRIVER])
        self.button("Seen all").click()
        self.assertEqual(self.watcher.changes(), [])

    def test_scan_does_not_take_the_page_away(self):
        self.window.open_changes()
        self.window._open_game(GameEntry("Steam", "steam:42", "Cool"))
        self.assertEqual(self.window._right_stack.currentIndex(), self.window.PAGE_CHANGES)
        self.window._on_game_clicked(None)
        self.assertEqual(self.window._right_stack.currentIndex(), self.window.PAGE_GAMES)

    def test_every_kind_has_a_text_a_button_and_a_fix(self):
        with mock.patch.object(self.window, "navigate_to") as go, \
                mock.patch.object(self.window, "load_profile_for_game", return_value=False) as load, \
                mock.patch.object(self.window, "write_profile_to_games") as write, \
                mock.patch.object(changes.QDesktopServices, "openUrl") as url, \
                mock.patch.object(changes.LINKS, "get", return_value={"target": {"kind": "steam"}}):
            for kind in cf.KINDS:
                c = cf.Change("x", kind, "S", "1", "2", 0.0, {"profile": "P", "game": "steam:1"})
                self.assertTrue(all(changes.describe(c)) or kind in (cf.STALE,), kind)
                self.assertTrue(changes._FIX_TEXT[kind] and changes.kind_name(kind))
                self.watcher.fix(c)
        self.assertEqual((go.call_count, load.call_count, write.call_count, url.call_count), (3, 1, 1, 1))


if __name__ == "__main__":
    unittest.main()
