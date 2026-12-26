"""The open page always shows what is stored: after loading a profile, jumping to an entry, typing nonsense."""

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
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QApplication, QLineEdit, QSpinBox
except ImportError as exc:
    raise unittest.SkipTest("PySide6 not installed") from exc

from drstool_gui.app_dialogs import AppearanceDialog  # noqa: E402
from drstool_gui.main_window import GPU_ARCHS, MainWindow  # noqa: E402

APP = QApplication.instance() or QApplication([])
FRAMES, METHOD = "0x208E55E3", "0x10D773D2"          # a number; options of which two share one value


class EditorRefresh(unittest.TestCase):
    def setUp(self):
        self.win = MainWindow()
        self.addCleanup(self.win.deleteLater)
        self.sm = self.win.settings_manager

    def profile(self, name, **env):
        self.win.apply_state(dict(self.win.capture_state(), env=env), "edit")
        self.assertTrue(self.win._profiles_widget.save_as(name))
        self.addCleanup(self.sm.delete_profile, name)

    def test_loading_a_profile_keeps_the_open_page_with_its_values(self):
        w = self.win
        self.sm.set_setting(FRAMES, "0x2")
        self.profile("A", DXVK_HUD="fps")
        w.navigate_to({"kind": "env", "key": "DXVK_HUD"})
        w._env_editor._set_value("memory")
        w.load_profile_by_name("A", confirm_unsaved=False)
        self.assertEqual(w._right_stack.currentIndex(), w.PAGE_ENV)
        self.assertEqual(w._env_editor._value_label._full, "= fps")
        w.navigate_to({"kind": "drs", "key": FRAMES})
        self.sm.set_setting(FRAMES, "0x9")
        w.load_profile_by_name("A", confirm_unsaved=False)
        self.assertEqual(w._right_stack.currentIndex(), w.PAGE_SETTING)
        self.assertEqual(w._setting_editor._value_label.text(), "= 0x2")
        self.assertEqual(w._setting_editor._control_widget.findChildren(QSpinBox)[-1].value(), 2)

    def test_jumping_to_the_selected_entry_opens_it(self):
        w = self.win
        w.navigate_to({"kind": "env", "key": "DXVK_HUD"})
        w._right_stack.setCurrentIndex(w.PAGE_EMPTY)
        w.navigate_to({"kind": "env", "key": "DXVK_HUD"})
        self.assertEqual(w._right_stack.currentIndex(), w.PAGE_ENV)

    def test_gpu_page_follows_a_change_made_elsewhere(self):
        w = self.win
        w._switch_tab(w.TAB_ARCH)
        w._switch_tab(w.TAB_DRS)
        self.sm.set_arch(GPU_ARCHS[0])
        w._switch_tab(w.TAB_ARCH)
        self.assertEqual(w._right_stack.currentIndex(), w.PAGE_ARCH)
        w._switch_tab(w.TAB_DRS)
        self.sm.set_arch(None)
        w._switch_tab(w.TAB_ARCH)
        self.assertEqual(w._right_stack.currentIndex(), w.PAGE_EMPTY)

    def test_invalid_number_is_not_shown_as_the_value(self):
        w = self.win
        w.navigate_to({"kind": "env", "key": "FLM_TARGET_FPS"})
        editor = w._env_editor
        editor._set_value("60")
        editor._control_widget.findChildren(QLineEdit)[-1].setText("60x")
        editor.commit_pending_edit()
        self.assertEqual(w._env_widget.get_value("FLM_TARGET_FPS"), "60")
        self.assertEqual(editor._value_label._full, "= 60")

    def test_two_names_of_one_value_share_a_button(self):
        w = self.win
        w.navigate_to({"kind": "drs", "key": METHOD})
        buttons = w._setting_editor._enum_group.buttons()
        values = [b.property("value") for b in buttons]
        self.assertEqual(len(values), len(set(values)))
        self.assertIn("Supersample 2x V / Supersample 1.5x1.5", [b.text() for b in buttons])

    def test_one_click_value_follows_the_number(self):
        w = self.win
        setting = next(s for s in w.all_settings if s.type == "numeric" and s.presets)
        w.navigate_to({"kind": "drs", "key": setting.id})
        editor = w._setting_editor
        value, button = editor._preset_btns[0]
        button.click()
        value, button = editor._preset_btns[0]
        self.assertTrue(button.isChecked())
        spin = editor._control_widget.findChildren(QSpinBox)[-1]
        with mock.patch.object(QApplication, "focusWidget", return_value=spin):
            spin.setValue(value + 1 if value < setting.max else value - 1)
        self.assertFalse(button.isChecked())

    def test_colour_picker_adds_one_own_colour(self):
        dialog = AppearanceDialog(self.win)
        combo = dialog._accent
        ready = combo.count()
        for name in ("#112233", "#aabbcc"):
            with mock.patch("drstool_gui.app_dialogs.QColorDialog.getColor", return_value=QColor(name)):
                dialog._pick_accent(combo)
            self.assertEqual((combo.currentData(), combo.count()), (name, ready + 1))
        with mock.patch("drstool_gui.app_dialogs.QColorDialog.getColor", return_value=QColor()):    # cancelled
            dialog._pick_accent(combo)
        self.assertEqual(combo.currentData(), "#aabbcc")
        dialog._reset()
        self.assertEqual(combo.currentData(), "green")


if __name__ == "__main__":
    unittest.main()
