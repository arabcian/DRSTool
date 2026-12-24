"""The effect badge in the editors and on the Active settings page."""
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _home  # noqa: E402,F401

try:
    from PySide6.QtWidgets import QApplication, QDialog
    from drstool_gui import dialogs, effect_badge as eb
    from drstool_gui.active_settings import ActiveSettingsDialog
    from drstool_gui.catalog_data import ALL_ENV_VARS
    from drstool_gui.lookup import _SETTING_BY_ID
    from drstool_gui.main_window import MainWindow
    from drstool_gui.state import empty_state
except ImportError as ex:
    if "PySide6" not in str(ex):
        raise
    raise unittest.SkipTest(f"PySide6 not available: {ex}")

APP = QApplication.instance() or QApplication([])


class Badge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.w = MainWindow()

    def setUp(self):
        # A probe that an earlier test started may have found that this machine has no NVIDIA driver.
        for name in ("drs_unavailable", "env_unavailable"):
            self.enterContext(mock.patch.object(eb, name, return_value=""))

    def state(self, env=None, settings=None):
        self.w.apply_state({**empty_state(), "env": dict(env or {}), "settings": dict(settings or {})})

    def test_env_editor(self):
        self.state({"FLM_MODE": "auto", "PROTON_NO_XIM": "1"})
        ed = self.w._env_editor
        self.w._open_env_var("FLM_MODE")
        self.assertFalse(ed._effect.isHidden())
        self.assertIn("No effect", ed._effect.text())
        self.assertIn("No effect", ed._effect.accessibleName())
        self.assertIn("ENABLE_LAYER_cpu_flip_meter", ed._effect.accessibleDescription())
        self.w.set_env_var("ENABLE_LAYER_cpu_flip_meter", "1")          # another setting changes the result
        self.w._on_state_settled()
        self.assertIn("No known obstacle", ed._effect.text())
        self.w._open_env_var("PROTON_NO_XIM")                           # no rule: no badge
        self.assertTrue(ed._effect.isHidden())
        self.w._open_env_var("FLM_CSV")                                 # not set: no badge
        self.assertTrue(ed._effect.isHidden())

    def test_drs_editor(self):
        key = next(iter(_SETTING_BY_ID))
        self.state({"PROTON_DISABLE_NVAPI": "1"}, {key: "0x1"})
        self.w._open_setting(key)
        self.assertIn("Overridden", self.w._setting_editor._effect.text())
        self.w.set_env_var("PROTON_DISABLE_NVAPI", "")
        self.w._on_state_settled()
        self.assertNotIn("Overridden", self.w._setting_editor._effect.text())

    def test_add_goes_through_the_plan_preview(self):
        self.state({"FLM_MODE": "auto"})
        effect = eb.effect_of("Env", "FLM_MODE", self.w.capture_state())
        dlg = eb.EffectDialog("FLM_MODE", effect)
        dlg._pick(*effect.missing[0])
        self.assertEqual(dlg.add, {"ENABLE_LAYER_cpu_flip_meter": "1"})

        def pick(d):
            d.add = {"ENABLE_LAYER_cpu_flip_meter": "1"}
            return QDialog.Accepted

        def apply(d):
            d.result_state = {**d._cur, "env": {**d._cur["env"], d._ops[0]["key"]: d._ops[0]["value"]}}
            return answer
        for answer, changed in ((QDialog.Rejected, False), (QDialog.Accepted, True)):
            with mock.patch.object(eb.EffectDialog, "exec", pick), mock.patch.object(dialogs.PlanDialog, "exec", apply):
                self.assertEqual(eb.open_effect(self.w, "Env", "FLM_MODE", effect), changed)
            self.assertEqual("ENABLE_LAYER_cpu_flip_meter" in self.w.capture_state()["env"], changed)

    def test_active_settings_page(self):
        self.state({"FLM_MODE": "auto", "PROTON_NO_XIM": "1"})
        dlg = ActiveSettingsDialog(self.w)
        self.addCleanup(dlg.deleteLater)
        rows = {li.text(0): li for li in dlg._items()}
        self.assertIn("No effect", rows["FLM_MODE"].text(2))
        self.assertEqual(rows["PROTON_NO_XIM"].text(2), "")
        rows["FLM_MODE"].setSelected(True)
        self.assertTrue(dlg._why.isEnabled())
        with mock.patch("drstool_gui.active_settings.open_effect", return_value=False) as m:
            dlg._why.click()
        self.assertEqual(m.call_args.args[1:3], ("Env", "FLM_MODE"))

    def test_hundred_settings_stay_quick(self):
        env = {v.name: "1" for v in ALL_ENV_VARS[:100]}
        self.state(env)
        self.w._open_env_var(next(iter(env)))
        st = self.w.capture_state()
        t0 = time.perf_counter()
        for _ in range(20):
            self.w._refresh_effects(st)
        self.assertLess((time.perf_counter() - t0) / 20, 0.02)
        # One key press only restarts the timer; the badge is worked out once typing pauses.
        with mock.patch.object(eb, "effect_of") as m:
            self.w._env_editor._on_text_changed("x")
        m.assert_not_called()


if __name__ == "__main__":
    unittest.main()
