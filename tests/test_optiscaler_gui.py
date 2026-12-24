"""OptiScaler dialog of the game card."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _home  # noqa: E402,F401
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton, QWidget  # noqa: E402

from drstool_core import optiscaler  # noqa: E402
from drstool_gui import game_card_optiscaler as ui  # noqa: E402
from drstool_gui.game_card_advisor import AdvisorMixin  # noqa: E402

app = QApplication.instance() or QApplication([])


class OptiScalerDialogTests(unittest.TestCase):
    def show(self, env=None, dlls=None, awacy=None, press=False):
        """-> (text, is the change button enabled, card)"""
        card = type("Card", (ui.OptiScalerMixin, AdvisorMixin, QWidget), {})()
        self.addCleanup(card.deleteLater)
        card.game = mock.Mock()
        card.game.name = "<b>G</b>"
        card.sm = mock.Mock()
        card.sm.get_profiles.return_value = {} if env is None else {"P": {"env_vars": env}}
        card.link = lambda: {"profile": "P"}
        card._info = {"dlls": dlls or {}, "pdb": {"awacy": awacy},
                      "optiscaler": {"build": "GE", "proton": True, "supported": True, "name": ""}}
        seen = []

        def use(dialog):
            button = dialog.findChild(QPushButton, "change")
            seen.append((dialog.findChild(QLabel).text(), button.isEnabled()))
            if press:
                button.click()

        def apply(dialog):
            dialog.result_state = dialog._result()
            return QDialog.Accepted
        with mock.patch.object(ui.QDialog, "exec", use), mock.patch("drstool_gui.dialogs.PlanDialog.exec", apply), \
                mock.patch.object(ui, "toast"):
            card._open_optiscaler()
        return *seen[0], card

    def test_on_and_off(self):
        text, enabled, card = self.show({"A": "1"}, press=True)
        self.assertTrue(enabled)
        self.assertIn(optiscaler.SOURCE, text)
        card.sm.set_env.assert_called_once_with("P", {"A": "1", optiscaler.USE: "1"})
        _text, _enabled, card = self.show({"A": "1", optiscaler.USE: "1"}, press=True)
        card.sm.set_env.assert_called_once_with("P", {"A": "1"})

    def test_anti_cheat_leaves_no_way_to_turn_it_on(self):
        for kw in ({"dlls": {"anti_cheat": ["BattlEye"]}}, {"awacy": {"status": "Running", "anticheats": ["BattlEye"]}}):
            text, enabled, card = self.show({}, press=True, **kw)
            self.assertIn("BattlEye", text)
            self.assertFalse(enabled)
            card.sm.set_env.assert_not_called()

    def test_no_linked_profile(self):
        self.assertFalse(self.show()[1])


if __name__ == "__main__":
    unittest.main()
