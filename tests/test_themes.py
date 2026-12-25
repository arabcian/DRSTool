"""The four themes. A theme is read at import, so each one is started in its own process."""
import json
import os
import subprocess
import sys
import textwrap
import unittest

import _home

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROBE = textwrap.dedent("""
    import json, sys, tempfile, os
    sys.path.insert(0, sys.argv[2])
    from PySide6.QtCore import QSettings
    from PySide6.QtGui import QFontInfo, QFont
    from PySide6.QtWidgets import QApplication
    from drstool_gui.base import APP_ID
    q = QSettings(APP_ID, APP_ID)
    q.setValue("appearance/theme", sys.argv[1]); q.setValue("appearance/language", "en"); q.sync()
    app = QApplication([])
    from drstool_gui import theme
    theme.apply_theme(app)
    from drstool_gui.app_dialogs import AppearanceDialog
    from drstool_gui.main_window import MainWindow
    w = MainWindow(); w.resize(1024, 700); w.show(); app.processEvents()
    out = {"theme": theme.APPEARANCE["theme"], "look": theme.LOOK, "bg": theme.T["bg"]}
    s = max(w.all_settings, key=lambda s: len(s.name))
    w._open_setting(s.id)
    for page in range(w._right_stack.count()):
        w._right_stack.setCurrentIndex(page); app.processEvents(); w.grab()
    out["width"] = w.width()
    out["nav"] = theme.tokens(w._nav_tabs[0])["text"]
    out["page"] = theme.tokens(w._setting_editor)["text"]
    label = w._setting_editor._name_label
    label.setFixedWidth(300); label.setText("Tex Filter Quality and Bias"); app.processEvents()
    out["title_fits"] = label.fontMetrics().horizontalAdvance(label.text()) <= 302
    if theme.LOOK:
        names = {theme.T["font"].split(",")[0].strip("'\\" "), theme.T["title_font"]}
        out["fonts"] = {n: QFontInfo(QFont(n)).family() for n in names}
    d = AppearanceDialog(w)
    out["accent_enabled"] = d._accent.isEnabled()
    w._restart_now = lambda: None
    w.set_theme("titanium" if sys.argv[1] != "titanium" else "dark")
    q.sync()
    out["saved"] = QSettings(APP_ID, APP_ID).value("appearance/theme")
    print("RESULT" + json.dumps(out), flush=True)
    os._exit(0)
""")


def probe(theme: str) -> dict:
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", HOME=str(_home.HOME / f"theme-{theme}"))
    os.makedirs(env["HOME"], exist_ok=True)
    run = subprocess.run([sys.executable, "-c", PROBE, theme, ROOT], env=env, capture_output=True, text=True, timeout=120)
    lines = [ln for ln in run.stdout.splitlines() if ln.startswith("RESULT")]
    if not lines:
        raise AssertionError(run.stderr[-3000:])
    return json.loads(lines[0][6:])


class Themes(unittest.TestCase):
    def test_looks(self):
        for theme in ("horizon", "titanium"):
            with self.subTest(theme):
                got = probe(theme)
                self.assertEqual((got["theme"], got["look"]), (theme, theme))
                for asked, used in got["fonts"].items():
                    self.assertEqual(asked, used)               # the bundled fonts are found
                self.assertTrue(got["title_fits"])
                self.assertFalse(got["accent_enabled"])         # a look has its own accent
                self.assertEqual(got["width"], 1024)            # no page widens a small window
                self.assertEqual(got["nav"] != got["page"], theme == "titanium")   # light frame, dark page
                self.assertEqual(got["saved"], "dark" if theme == "titanium" else "titanium")

    def test_plain_themes_stay_plain(self):
        for theme in ("dark", "light"):
            with self.subTest(theme):
                got = probe(theme)
                self.assertEqual(got["theme"], theme)
                self.assertFalse(got["look"])
                self.assertEqual(got["nav"], got["page"])
                self.assertTrue(got["accent_enabled"])

    def test_unknown_theme_falls_back_to_dark(self):
        self.assertEqual(probe("no-such-theme")["theme"], "dark")


if __name__ == "__main__":
    unittest.main()
