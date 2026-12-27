"""The four themes. A theme is read at import, so each one is started in its own process."""
import json
import os
import subprocess
import sys
import textwrap
import unittest
from concurrent.futures import ThreadPoolExecutor

import _home
from drstool_gui.theme import horizon_palette, _luminance, _hex_rgb, ACCENT_PRESETS
import colorsys
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROBE = textwrap.dedent("""
    import json, sys, tempfile, os
    sys.path.insert(0, sys.argv[2])
    from PySide6.QtCore import QSettings
    from PySide6.QtGui import QFontInfo, QFont
    from PySide6.QtWidgets import QApplication
    from drstool_gui.base import APP_ID
    q = QSettings(APP_ID, APP_ID)
    q.setValue("appearance/theme", sys.argv[1]); q.setValue("appearance/language", "en")
    q.setValue("appearance/look_accent", sys.argv[3])
    if sys.argv[3].startswith("#"):
        q.setValue("appearance/accent", sys.argv[3])
    q.sync()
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
    readout = w._setting_editor._readout
    if readout is not None:                     # the big value follows every way of changing the setting
        from PySide6.QtTest import QTest
        w.resize(1500, 950); w._switch_tab(0)
        shown = out["readout"] = []
        def look_at():
            QTest.qWait(20)
            shown.append([readout._value, readout.isVisible()])
        w._open_setting("0x00CE2691"); look_at()                         # options, nothing set
        for value in ("0xfffffff6", "0x0"):
            next(b for b in w._setting_editor._enum_group.buttons() if b.property("value") == value).click(); look_at()
        w._open_setting("0x208E55E3")                                    # a number, typed while it has the focus
        from PySide6.QtWidgets import QSpinBox
        spin = next(b for b in w._setting_editor._control_widget.findChildren(QSpinBox) if b.value() != 7)
        w.activateWindow(); spin.setFocus(); spin.setValue(7); look_at()
        w.settings_manager.remove_setting("0x208E55E3"); look_at()
    app.setFont(QFont("Some Desktop Font"))     # a desktop's platform theme sets its own after the start
    app.processEvents()
    out["font_after"] = w._setting_editor._desc_label.font().family()
    if theme.LOOK:
        names = {theme.T["font"].split(",")[0].strip("'\\" "), theme.T["title_font"]}
        out["fonts"] = {n: QFontInfo(QFont(n)).family() for n in names}
    d = AppearanceDialog(w)
    out["listed"] = [c.currentData() for c in (d._accent, d._look_accent)]
    out["accent_rows"] = [c.isVisibleTo(d) for c in (d._accent, d._look_accent)]
    if theme.LOOK == "horizon":
        icon = d._look_accent.itemIcon(d._look_accent.currentIndex())
        out["swatch"] = icon.pixmap(14, 14).toImage().pixelColor(7, 7).name()
    d._look_accent.setCurrentIndex(d._look_accent.findData("pink")); d._save(False)
    out["saved_accent"] = [QSettings(APP_ID, APP_ID).value(f"appearance/{k}") for k in ("accent", "look_accent")]
    t = theme.T
    out["accent"], out["own"] = t["accent"], theme.LOOKS.get(theme.LOOK, {}).get("accent")
    if theme.LOOK == "horizon":
        out["own"] = theme.horizon_palette(out["own"])["accent"]
    zone = theme._ZONE or t
    out["contrast"] = {}
    for name, a, b in (("button", t["on_accent"], t["accent"]), ("frame button", theme._ZONE and zone["on_accent"], "#0a0c0b"),
                       ("text", t["text"], t["surface"]), ("muted", t["muted"], t["surface"]),
                       ("selection", t.get("sel_text"), t.get("sel_bg")), ("title", t.get("title"), t["bg"])):
        if a and b and (theme.LOOK or name == "button"):
            x, y = sorted(theme._luminance(theme._hex_rgb(c)) + 0.05 for c in (a, b))
            out["contrast"][name] = y / x
    x, y = sorted(theme._luminance(theme._hex_rgb(t[k])) + 0.05 for k in ("accent", "surface"))
    out["accent_text"] = y / x
    out["green_left"] = theme._map_hex("#93d81f")       # a green literal of the dark theme
    if theme._ZONE:                     # the frame finds each colour by its value
        keys = theme.T["zone"]
        out["same_neon"] = max(abs(a - b) * 255 for a, b in zip(
            theme._hex_rgb(t["accent"]), theme._hex_rgb(zone["on_accent"])))
        out["distinct"] = len({t[k] for k in keys}) == len(keys)
    w._restart_now = lambda: None
    w.set_theme("titanium" if sys.argv[1] != "titanium" else "dark")
    q.sync()
    out["saved"] = QSettings(APP_ID, APP_ID).value("appearance/theme")
    print("RESULT" + json.dumps(out), flush=True)
    os._exit(0)
""")


def probe(theme: str, accent: str = "") -> dict:
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", HOME=str(_home.HOME / f"theme-{theme}-{accent.strip('#')}"))
    os.makedirs(env["HOME"], exist_ok=True)
    run = subprocess.run([sys.executable, "-c", PROBE, theme, ROOT, accent], env=env, capture_output=True, text=True, timeout=120)
    lines = [ln for ln in run.stdout.splitlines() if ln.startswith("RESULT")]
    if not lines:
        raise AssertionError(run.stderr[-3000:])
    return json.loads(lines[0][6:])


class Themes(unittest.TestCase):
    def test_horizon_palette_roles_and_extreme_inputs(self):
        def contrast(a, b):
            x, y = sorted(_luminance(_hex_rgb(c)) + 0.05 for c in (a, b))
            return y / x

        # Presets, grayscale, pastels, dark/bright and fully saturated hues.
        colors = list(ACCENT_PRESETS.values()) + ["#000000", "#ffffff", "#808080", "#f4c2a1",
                  "#300008", "#ffff00", "#0000ff", "#ff00ff", "#00ff00", "#00ffff"]
        colors += ["#%02x%02x%02x" % tuple(round(c * 255) for c in colorsys.hsv_to_rgb(h / 36, s, v))
                   for h in range(36) for s in (.15, .5, 1) for v in (.1, .5, 1)]
        for color in colors:
            with self.subTest(color=color):
                t = horizon_palette(color)
                for surface in ("sunken", "bg", "surface", "raised", "overlay", "hover"):
                    for role in ("text", "text2", "muted", "faint", "accent", "accent_hi"):
                        self.assertGreaterEqual(contrast(t[role], t[surface]), 4.5, (role, surface))
                for role in ("accent", "accent_hi", "btn_pressed", "badge_on_bg", "pill_bg"):
                    self.assertGreaterEqual(contrast(t["on_accent"], t[role]), 4.5, role)
                for role in ("accent_dim", "sel_line", "tile_hot_line"):
                    self.assertGreaterEqual(contrast(t[role], t["hover"]), 3, role)
                for fg, bg in (("badge_on", "badge_on_bg"), ("tab_on", "pill_bg"), ("sel_text", "sel_bg")):
                    self.assertGreaterEqual(contrast(t[fg], t[bg]), 4.5)
                for stop in re.findall(r"#[0-9a-f]{6}", t["btn_primary"]):
                    self.assertGreaterEqual(contrast(t["on_accent"], stop), 4.5)
                for stop in re.findall(r"#[0-9a-f]{6}", t["tile_hot"]):
                    self.assertGreaterEqual(contrast(t["muted"], stop), 4.5)
                for role, maximum in (("accent", .54), ("accent_hi", .46), ("surface", .27), ("raised", .29)):
                    hue, _, sat = colorsys.rgb_to_hls(*_hex_rgb(t[role]))
                    self.assertLessEqual(sat, maximum, role)
                    if color in ("#000000", "#ffffff", "#808080"):
                        self.assertEqual(sat, 0)
                self.assertEqual((t["warn"], t["danger"], t["info"]), ("#ffd37a", "#ff9a94", "#6fb2ff"))

    def test_looks(self):
        for theme in ("horizon", "titanium"):
            with self.subTest(theme):
                got = probe(theme)
                self.assertEqual((got["theme"], got["look"]), (theme, theme))
                for asked, used in got["fonts"].items():
                    self.assertEqual(asked, used)               # the bundled fonts are found
                self.assertIn(got["font_after"], got["fonts"])
                if theme == "titanium":
                    self.assertEqual(got["readout"], [["", False], ["0xfffffff6", True], ["0x0", True], ["0x7", True], ["", False]])
                self.assertTrue(got["title_fits"])
                self.assertEqual(got["accent"], got["own"])     # nothing chosen: the look's own colour
                self.assertEqual(got["accent_rows"], [False, True])
                if theme == "horizon":
                    self.assertEqual(got["swatch"], got["accent"])
                self.assertEqual(got["saved_accent"], ["green", "pink"])
                self.assertEqual(got["width"], 1024)            # no page widens a small window
                self.assertEqual(got["nav"] != got["page"], theme == "titanium")   # light frame, dark page
                self.assertEqual(got["saved"], "dark" if theme == "titanium" else "titanium")

    def test_looks_in_every_accent_colour(self):
        runs = [(look, a) for look in ("horizon", "titanium")
                for a in ("green", "blue", "cyan", "violet", "orange", "red", "pink")]
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda run: probe(*run), runs))
        for run, got in zip(runs, results):
            with self.subTest(run):
                self.assertNotEqual(got["accent"], got["own"])
                if run[0] == "horizon":
                    self.assertEqual(got["swatch"], got["accent"])
                self.assertTrue(got.get("distinct", True))
                self.assertLess(got.get("same_neon", 0), 8)     # frame and page show one colour
                for name, ratio in got["contrast"].items():
                    self.assertGreaterEqual(ratio, 4.5, name)

    def test_any_colour_can_be_the_accent(self):
        runs = [(theme, a) for theme in ("dark", "light", "horizon", "titanium")
                for a in ("#000000", "#ffffff", "#808080", "#300008", "#ffff00", "#0000ff", "#f4c2a1")]
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda run: probe(*run), runs))
        for run, got in zip(runs, results):
            with self.subTest(run):
                self.assertEqual(got["listed"], [run[1]] * 2)
                if run[0] == "horizon":
                    self.assertEqual(got["swatch"], got["accent"])
                self.assertTrue(got.get("distinct", True))
                self.assertLess(got.get("same_neon", 0), 8)
                self.assertGreaterEqual(got["accent_text"], 3)
                for name, ratio in got["contrast"].items():
                    self.assertGreaterEqual(ratio, 4.5, name)
                if run[1] in ("#000000", "#ffffff", "#808080"):         # a grey does not turn red
                    for color in (got["accent"], got["green_left"]):
                        parts = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
                        self.assertLess(max(parts) - min(parts), 20, color)
        exact = dict(zip(runs, results))
        self.assertEqual(exact["dark", "#f4c2a1"]["accent"], "#f4c2a1")     # readable as it is: not touched
        self.assertEqual(exact["titanium", "#f4c2a1"]["accent"], "#f4c2a1")

    def test_broken_colour_falls_back(self):
        self.assertEqual(probe("dark", "#12")["listed"], ["green", ""])

    def test_plain_themes_stay_plain(self):
        for theme in ("dark", "light"):
            with self.subTest(theme):
                got = probe(theme)
                self.assertEqual(got["theme"], theme)
                self.assertFalse(got["look"])
                self.assertEqual(got["nav"], got["page"])
                self.assertEqual(got["accent_rows"], [True, False])

    def test_unknown_theme_falls_back_to_dark(self):
        self.assertEqual(probe("no-such-theme")["theme"], "dark")


if __name__ == "__main__":
    unittest.main()
