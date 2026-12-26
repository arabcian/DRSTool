"""Active settings (overview, pause, remove), the profile switcher and the space-saving toggles."""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _home  # noqa: E402,F401 - keep the test run away from the real config

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox
except ImportError as exc:
    raise unittest.SkipTest("PySide6 not installed") from exc

from drstool_gui.active_settings import active_items, ActiveSettingsDialog, with_item, without_item  # noqa: E402
from drstool_gui.i18n import caps  # noqa: E402
from drstool_gui.main_window import MainWindow  # noqa: E402

APP = QApplication.instance() or QApplication([])
DRS = "0x10E41DF3"


class ActiveSettingsTests(unittest.TestCase):
    def setUp(self):
        self.win = MainWindow()
        self.addCleanup(self.win.deleteLater)
        self.state = {"settings": {}, "arch": "AD100", "env": {"DXVK_HUD": "fps", "PROTON_LOG": "1"},
                      "gs_on": True, "gs_flags": {"-W": "2560"}}
        self.win.settings_manager.set_setting(DRS, "0x1")
        self.state["settings"] = dict(self.win.settings_manager.get_settings_list())
        self.win.apply_state(self.state)
        self.state = self.win.capture_state()

    def dialog(self):
        d = ActiveSettingsDialog(self.win)
        self.addCleanup(d.deleteLater)
        return d

    def row(self, d, key):
        return next(li for li in d._items() if li.data(0, Qt.UserRole)[1] == key)

    def test_taking_an_entry_out_and_back_gives_the_same_state(self):
        items = active_items(self.state)
        self.assertEqual({sec for sec, _k in items}, {"Arch", "DRS", "Env", "Gamescope"})
        for item, value in items.items():
            out = without_item(self.state, item)
            self.assertNotIn(item, active_items(out))
            self.assertEqual(with_item(out, item, value), self.state, item)

    def test_pause_keeps_the_value_until_resumed(self):
        d = self.dialog()
        self.row(d, "DXVK_HUD").setCheckState(0, Qt.Unchecked)
        APP.processEvents()
        self.assertNotIn("DXVK_HUD", self.win.capture_state()["env"])
        self.assertNotIn("DXVK_HUD", self.win._output_bar.build_launch_string())
        self.assertEqual(self.row(d, "DXVK_HUD").text(1), "fps")       # still listed, unticked
        self.assertIn("1", self.win._output_bar._summary.text())
        self.row(d, "DXVK_HUD").setCheckState(0, Qt.Checked)
        APP.processEvents()
        self.assertEqual(self.win.capture_state(), self.state)
        self.assertFalse(self.win.paused.pending(self.state))

    def test_resume_all_and_undo(self):
        d = self.dialog()
        for key in ("DXVK_HUD", "GPU arch", "enabled"):
            self.row(d, key).setCheckState(0, Qt.Unchecked)
            APP.processEvents()
        self.assertEqual(len(self.win.paused.pending(self.win.capture_state())), 3)
        self.win.undo()                                                # gamescope is back on by itself
        self.assertEqual(len(self.win.paused.pending(self.win.capture_state())), 2)
        d._resume.click()
        self.assertEqual(self.win.capture_state(), self.state)

    def test_remove_and_filter(self):
        d = self.dialog()
        d._filter.setText("proton")
        self.assertEqual([li.text(0) for li in d._items() if not li.isHidden()], ["PROTON_LOG"])
        self.row(d, "PROTON_LOG").setSelected(True)
        d._remove.click()
        self.assertNotIn("PROTON_LOG", self.win.capture_state()["env"])
        self.assertFalse(self.win.paused)

    def test_loading_a_profile_forgets_paused_entries(self):
        self.win.settings_manager.save_profile("Pause load", {})
        d = self.dialog()
        self.row(d, "DXVK_HUD").setCheckState(0, Qt.Unchecked)
        APP.processEvents()
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Discard):   # pausing left unsaved edits
            self.assertTrue(self.win.load_profile_by_name("Pause load"))
        self.assertFalse(self.win.paused)

    def test_profile_menu_loads_the_picked_profile(self):
        sm = self.win.settings_manager
        for name, env in (("Menu A", {"DXVK_HUD": "a"}), ("Menu B & C", {"DXVK_HUD": "b"})):
            sm.save_profile(name, env)
        self.win.load_profile_by_name("Menu A")

        menu = self.win._build_profile_menu()
        self.addCleanup(menu.deleteLater)
        acts = {a.text(): a for a in menu.actions()}
        self.assertTrue(acts["Menu A"].isChecked())
        acts["Menu B && C"].trigger()
        self.assertEqual(sm.get_current_profile(), "Menu B & C")
        self.assertEqual(self.win.capture_state()["env"]["DXVK_HUD"], "b")


class RoomForThePageTests(unittest.TestCase):
    def setUp(self):
        self.win = MainWindow()
        self.addCleanup(self.win.deleteLater)
        self.win.resize(1440, 900)
        self.win.show()
        self.addCleanup(self.win.hide)
        APP.processEvents()

    def test_launch_string_folds(self):
        bar = self.win._output_bar
        bar.set_folded(False)
        self.assertTrue(bar._gamescope_value.isHidden())               # gamescope is off
        tall = bar.sizeHint().height()
        bar._fold_btn.click()
        self.assertTrue(bar._console.isHidden())
        self.assertLess(bar.sizeHint().height(), tall - 40)
        bar._fold_btn.click()
        self.assertFalse(bar._console.isHidden())

    def test_side_list_hides_and_the_filter_shortcut_brings_it_back(self):
        self.win._list_act.toggle()
        self.assertTrue(self.win._sidebar.isHidden())
        self.win._focus_search()
        self.assertFalse(self.win._sidebar.isHidden())

    def test_buttons_on_the_right_shrink_before_the_tabs_lose_their_titles(self):
        w = self.win
        for width in range(1900, 979, -40):
            w.resize(width, 800)
            APP.processEvents()
            if any(t._title.isHidden() for t in w._nav_tabs):
                self.assertTrue(w._nav_short, width)
                break
        else:
            self.fail("titles never hidden")
        self.assertTrue(w._lint_btn.toolTip() and w._log_btn.accessibleName())


class CapsTests(unittest.TestCase):
    def test_turkish_dotted_i(self):
        with mock.patch("drstool_gui.i18n.current_language", return_value="tr"):
            caps.cache_clear()
            self.assertEqual(caps("Ortam Değişkenleri ı"), "ORTAM DEĞİŞKENLERİ I")
        caps.cache_clear()
        self.assertEqual(caps("Linter"), "LINTER")


if __name__ == "__main__":
    unittest.main()
