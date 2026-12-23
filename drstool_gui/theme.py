"""Colour tokens, appearance (theme / accent / density / scale), the app-wide stylesheet and
button/pill styles.
"""

import logging
import colorsys
import re
from typing import Dict

from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from .base import APP_ID

_log = logging.getLogger(__name__)


# ============================================================================
# Theme — one token set for the whole app
# ----------------------------------------------------------------------------
# These tokens + APP_QSS style every standard control. Pages only add a local
# stylesheet for a role (primary button, monospace output, page title …) and take
# it from the constants at the end of this module or in widgets.py, never from a
# colour literal of their own.
# ============================================================================

T = {
    # Neutral graphite: sunken < bg < surface < raised < overlay. The accent is kept for
    # what is set, selected or the one primary action of a page.
    "sunken":    "#0c0d0f",
    "bg":        "#111214",
    "surface":   "#17181b",
    "raised":    "#1e2024",
    "overlay":   "#212327",
    "hover":     "#24262b",
    "border":    "#26282d",
    "border_hi": "#33363d",
    "scroll":    "#3f434b",
    "text":      "#edeef0",
    "text2":     "#b9bdc5",
    "muted":     "#8a8f99",
    "faint":     "#5d626c",
    "accent":    "#76b900",
    "accent_hi": "#8fd016",
    "accent_dim":"#4a7300",
    "accent_bg": "rgba(118,185,0,0.12)",
    "on_accent": "#0b1000",
    "warn":      "#dfa53f",
    "danger":    "#e8645b",
    "info":      "#6aa9f0",
    "ok":        "#8fd016",          # accent as text: readable on every surface
    "mono":      "'JetBrains Mono','Fira Code','DejaVu Sans Mono',monospace",
}


# ============================================================================
# Appearance: theme / accent / density / UI scale
# ----------------------------------------------------------------------------
# Read once at import time, BEFORE any stylesheet is built (every QSS constant
# below embeds T[...]), so changing it from the Appearance dialog needs a
# restart. Colour literals that are hard-coded inside stylesheets are mapped
# onto the chosen theme / accent by _restyle_qss(). With the defaults (dark +
# green) nothing is patched and the look is unchanged.
# ============================================================================

ACCENT_PRESETS = {
    "green": "#76b900", "blue": "#3d8bff", "cyan": "#1fb5c9", "violet": "#9b72f0",
    "orange": "#f08a24", "red": "#e5484d", "pink": "#e05297",
}
# density -> (list item height, list header height, Extra Tools navigation item height)
DENSITY_ROWS = {"compact": (26, 30, 28), "default": (30, 36, 34), "spacious": (36, 42, 40)}


def _load_appearance() -> dict:
    ap = {"theme": "dark", "accent": "green", "density": "default", "scale": 100, "restore": True,
          "animations": True}
    try:
        qs = QSettings(APP_ID, APP_ID)
        for k in ("theme", "accent", "density"):
            v = qs.value(f"appearance/{k}")
            if v:
                ap[k] = str(v)
        try:
            v = qs.value("appearance/scale")
            if v not in (None, ""):
                ap["scale"] = int(v)
        except (TypeError, ValueError):
            pass
        v = qs.value("appearance/restore_session")
        if v not in (None, ""):
            ap["restore"] = str(v).lower() not in ("false", "0", "no")
        v = qs.value("appearance/animations")
        if v not in (None, ""):
            ap["animations"] = str(v).lower() not in ("false", "0", "no")
    except Exception:
        _log.debug("ignored error", exc_info=True)
    if ap["theme"] not in ("dark", "light"):
        ap["theme"] = "dark"
    if ap["accent"] not in ACCENT_PRESETS:
        ap["accent"] = "green"
    if ap["density"] not in DENSITY_ROWS:
        ap["density"] = "default"
    ap["scale"] = max(70, min(200, ap["scale"]))
    return ap


APPEARANCE = _load_appearance()


def animations_on() -> bool:
    """Appearance > Animations. Read live: the dialog flips it without a restart."""
    return bool(APPEARANCE["animations"])


_LIGHT = APPEARANCE["theme"] == "light"
_ACC = ACCENT_PRESETS[APPEARANCE["accent"]]
_NEEDS_RESTYLE = _LIGHT or APPEARANCE["accent"] != "green"
ACCENT_RGB = (118, 185, 0)


def _hex_rgb(h: str):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def _rgb_hex(r: float, g: float, b: float) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, round(c * 255))) for c in (r, g, b))


if _LIGHT:
    T.update({
        "sunken": "#ffffff", "bg": "#f7f7f8", "surface": "#ffffff", "raised": "#f1f2f4",
        "overlay": "#ffffff", "hover": "#e9ebee", "border": "#e0e2e6", "border_hi": "#cbced5",
        "scroll": "#b4b8c1",
        "text": "#17191d", "text2": "#40454e", "muted": "#666c77", "faint": "#9ba0aa",
        "warn": "#9a5b06", "danger": "#c2362d", "info": "#2462b8",
    })
_ACC_H = colorsys.rgb_to_hls(*_hex_rgb(_ACC))[0]
if _NEEDS_RESTYLE:
    _h, _s, _v = colorsys.rgb_to_hsv(*_hex_rgb(_ACC))
    if _LIGHT:
        _acc_rgb = colorsys.hsv_to_rgb(_h, _s, _v * 0.84)
        T["accent"] = _rgb_hex(*_acc_rgb)
        T["accent_hi"] = _rgb_hex(*colorsys.hsv_to_rgb(_h, _s, _v * 0.68))
        T["accent_dim"] = _rgb_hex(*colorsys.hsv_to_rgb(_h, _s * 0.45, min(1.0, _v * 1.1)))
    else:
        _acc_rgb = _hex_rgb(_ACC)
        T["accent"] = _ACC
        T["accent_hi"] = _rgb_hex(*colorsys.hsv_to_rgb(_h, _s * 0.9, min(1.0, _v * 1.15)))
        T["accent_dim"] = _rgb_hex(*colorsys.hsv_to_rgb(_h, _s, _v * 0.55))
    ACCENT_RGB = tuple(round(c * 255) for c in _acc_rgb)
    T["accent_bg"] = "rgba(%d,%d,%d,%s)" % (*ACCENT_RGB, "0.12" if _LIGHT else "0.10")



def _luma(h: str) -> float:
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in _hex_rgb(h)]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


# Accent as text, and text on an accent-filled button: near-black, or white from about 4:1 up.
if _NEEDS_RESTYLE:
    T["ok"] = T["accent_hi"]
    T["on_accent"] = "#0b1000" if _luma(T["accent"]) > 0.22 else "#ffffff"

# Colours that are already themed (T values) must not be mapped a second time.
_THEMED_HEX = {v.lower() for v in T.values() if isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v)}
_HEX6_RE = re.compile(r"#[0-9a-fA-F]{6}\b")
_ACC_RGBA_RE = re.compile(r"rgba\(\s*118\s*,\s*185\s*,\s*0\s*,")
_hex_cache: Dict[str, str] = {}


def _map_hex(h: str) -> str:
    """Map a hard-coded dark-theme / NVIDIA-green literal onto the active appearance."""
    key = h.lower()
    if not _NEEDS_RESTYLE or key in _THEMED_HEX:
        return h
    got = _hex_cache.get(key)
    if got is not None:
        return got
    if key == "#76b900":
        out = T["accent"]
    else:
        hh, ll, ss = colorsys.rgb_to_hls(*_hex_rgb(key))
        if 0.16 <= hh <= 0.31 and ss >= 0.3 and APPEARANCE["accent"] != "green":
            hh = _ACC_H                                   # green family -> chosen accent hue
        if _LIGHT:
            if ss >= 0.5 and 0.45 <= ll <= 0.8:
                ll *= 0.78                                # saturated bright text/accents: darker on white
            else:
                ll = 1.0 - ll                             # dark surfaces <-> light surfaces
        out = _rgb_hex(*colorsys.hls_to_rgb(hh, ll, ss))
    _hex_cache[key] = out
    return out


def _restyle_qss(qss):
    if not qss or not _NEEDS_RESTYLE or not isinstance(qss, str):
        return qss
    qss = _HEX6_RE.sub(lambda m: _map_hex(m.group(0)), qss)
    return _ACC_RGBA_RE.sub("rgba(%d,%d,%d," % ACCENT_RGB, qss)


def _tc(h: str) -> str:
    """For QColor("#rrggbb") literals in paint code."""
    return _map_hex(h)


if _NEEDS_RESTYLE:
    _qw_set_ss, _qa_set_ss = QWidget.setStyleSheet, QApplication.setStyleSheet
    QWidget.setStyleSheet = lambda self, s: _qw_set_ss(self, _restyle_qss(s))
    QApplication.setStyleSheet = lambda self, s: _qa_set_ss(self, _restyle_qss(s))


APP_QSS = f"""
* {{ outline:0; }}
QWidget {{ color:{T['text2']}; selection-background-color:rgba(118,185,0,0.30); selection-color:{T['text']}; }}
QToolTip {{
    background:{T['overlay']}; color:{T['text']};
    border:1px solid {T['border_hi']}; padding:6px 8px;
}}
QScrollArea {{ border:none; background:transparent; }}
QScrollArea > QWidget > QWidget {{ background:transparent; }}
QScrollBar:vertical {{ background:transparent; width:10px; margin:0; }}
QScrollBar::handle:vertical {{ background:{T['border_hi']}; border-radius:3px; min-height:32px; margin:2px; }}
QScrollBar::handle:vertical:hover {{ background:{T['scroll']}; }}
QScrollBar:horizontal {{ background:transparent; height:10px; margin:0; }}
QScrollBar::handle:horizontal {{ background:{T['border_hi']}; border-radius:3px; min-width:32px; margin:2px; }}
QScrollBar::handle:horizontal:hover {{ background:{T['scroll']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width:0; height:0; border:none; background:none; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background:none; }}
QMenu {{
    background:{T['overlay']}; color:{T['text']};
    border:1px solid {T['border_hi']}; padding:4px;
}}
QMenu::item {{ padding:6px 20px 6px 12px; border-radius:4px; }}
QMenu::item:selected {{ background:{T['hover']}; color:{T['text']}; }}
QMenu::item:disabled {{ color:{T['faint']}; }}
QMenu::separator {{ height:1px; background:{T['border_hi']}; margin:4px 8px; }}
QMessageBox, QDialog {{ background:{T['bg']}; }}
QMessageBox QLabel {{ color:{T['text']}; }}
QPushButton {{
    background:{T['raised']}; border:1px solid {T['border_hi']}; border-radius:6px;
    color:{T['text']}; padding:4px 12px; min-height:20px; font-size:12px; font-weight:500;
}}
QPushButton:hover {{ background:{T['hover']}; }}
QPushButton:pressed {{ background:{T['surface']}; }}
QPushButton:focus {{ border-color:{T['accent_dim']}; }}
QPushButton:checked {{ background:{T['accent_bg']}; border-color:{T['accent']}; }}
QPushButton:disabled {{ color:{T['faint']}; border-color:{T['border']}; background:transparent; }}
QLineEdit, QPlainTextEdit, QTextEdit, QAbstractSpinBox {{
    background:{T['sunken']}; border:1px solid {T['border_hi']}; border-radius:6px;
    color:{T['text']}; padding:4px 8px; font-size:12px;
}}
QLineEdit, QAbstractSpinBox {{ min-height:20px; }}
QLineEdit:hover, QAbstractSpinBox:hover {{ border-color:{T['scroll']}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QAbstractSpinBox:focus {{ border-color:{T['accent']}; }}
QLineEdit:disabled, QAbstractSpinBox:disabled {{ color:{T['faint']}; border-color:{T['border']}; background:transparent; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ border:none; background:transparent; width:18px; }}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background:{T['hover']}; }}
QComboBox {{
    background:{T['raised']}; border:1px solid {T['border_hi']}; border-radius:6px;
    color:{T['text']}; padding:4px 10px; min-height:20px; font-size:12px;
}}
QComboBox:hover {{ background:{T['hover']}; }}
QComboBox:focus, QComboBox:on {{ border-color:{T['accent']}; }}
QComboBox:disabled {{ color:{T['faint']}; border-color:{T['border']}; background:transparent; }}
QComboBox::drop-down {{ border:none; width:24px; }}
QComboBox QAbstractItemView {{
    background:{T['overlay']}; color:{T['text']}; border:1px solid {T['border_hi']};
    selection-background-color:{T['hover']}; selection-color:{T['text']}; padding:4px;
}}
QCheckBox, QRadioButton {{ color:{T['text2']}; spacing:8px; font-size:12px; }}
QCheckBox:hover, QRadioButton:hover {{ color:{T['text']}; }}
QCheckBox:disabled, QRadioButton:disabled {{ color:{T['faint']}; }}
QCheckBox::indicator, QListView::indicator, QTreeView::indicator, QTableView::indicator {{
    width:14px; height:14px; border:1px solid {T['scroll']}; border-radius:4px; background:{T['sunken']};
}}
QCheckBox::indicator:hover, QListView::indicator:hover, QTreeView::indicator:hover {{ border-color:{T['accent']}; }}
QCheckBox::indicator:checked, QListView::indicator:checked, QTreeView::indicator:checked,
QTableView::indicator:checked {{ background:{T['accent']}; border-color:{T['accent']}; }}
QCheckBox::indicator:disabled {{ background:transparent; border-color:{T['border_hi']}; }}
QGroupBox {{
    background:{T['surface']}; border:1px solid {T['border']}; border-radius:8px;
    margin-top:26px; padding:12px; color:{T['text']}; font-size:13px; font-weight:600;
}}
QGroupBox::title {{ subcontrol-origin:margin; left:0; padding:4px 0; color:{T['text']}; }}
QTabWidget::pane {{ border:none; border-top:1px solid {T['border']}; top:-1px; padding-top:12px; }}
QTabBar {{ qproperty-drawBase:0; }}
QTabBar::tab {{
    background:transparent; color:{T['muted']}; border:none; font-size:12px; font-weight:500;
    border-bottom:2px solid transparent; padding:7px 2px; margin-right:20px;
}}
QTabBar::tab:hover {{ color:{T['text']}; }}
QTabBar::tab:selected {{ color:{T['text']}; border-bottom:2px solid {T['accent']}; }}
QListWidget, QTableWidget, QTreeWidget, QTableView, QTreeView {{
    background:{T['surface']}; alternate-background-color:{T['raised']}; font-size:12px;
    border:1px solid {T['border']}; border-radius:8px; gridline-color:{T['border']}; color:{T['text2']};
}}
QListWidget::item {{ padding:5px 8px; }}
QTableWidget::item, QTreeWidget::item {{ padding:4px 6px; }}
QListWidget::item:selected, QTableWidget::item:selected, QTreeWidget::item:selected {{
    background:{T['hover']}; color:{T['text']};
}}
QHeaderView {{ background:transparent; border:none; }}
QHeaderView::section {{
    background:{T['surface']}; color:{T['muted']}; border:none; border-bottom:1px solid {T['border']};
    padding:6px 8px; font-size:11px; font-weight:500; text-align:left;
}}
QTableCornerButton::section {{ background:{T['surface']}; border:none; }}
QProgressBar {{ background:{T['raised']}; border:none; border-radius:3px; }}
QProgressBar::chunk {{ background:{T['accent']}; border-radius:3px; }}
QStatusBar QLabel {{ color:{T['muted']}; }}
"""


# Reusable button looks. Local stylesheets beat APP_QSS, so widgets that need
# a specific role (primary / ghost / danger) set one of these explicitly.
def btn_ss(kind: str = "default", size: str = "md") -> str:
    pad = {"sm": "3px 10px", "md": "4px 12px", "lg": "6px 18px"}[size]
    base = f"border-radius:6px; padding:{pad}; font-weight:500; font-size:12px;"
    no_menu = "QToolButton::menu-indicator{image:none;width:0;}"
    if kind == "primary":
        return (f"QPushButton,QToolButton{{background:{T['accent']};border:1px solid {T['accent']};"
                f"color:{T['on_accent']};{base}font-weight:600;}}"
                f"QPushButton:hover,QToolButton:hover{{background:{T['accent_hi']};border-color:{T['accent_hi']};}}"
                f"QPushButton:disabled,QToolButton:disabled{{background:{T['raised']};color:{T['faint']};"
                f"border-color:{T['border']};}}" + no_menu)
    if kind == "danger":
        return (f"QPushButton,QToolButton{{background:transparent;border:1px solid {T['border_hi']};"
                f"color:{T['danger']};{base}}}"
                f"QPushButton:hover,QToolButton:hover{{background:{T['hover']};border-color:{T['danger']};}}"
                f"QPushButton:disabled{{color:{T['faint']};border-color:{T['border']};}}")
    if kind == "warn":
        return (f"QPushButton,QToolButton{{background:transparent;border:1px solid {T['warn']};"
                f"color:{T['warn']};{base}}}"
                f"QPushButton:hover,QToolButton:hover{{background:{T['hover']};}}"
                f"QPushButton:disabled{{color:{T['faint']};border-color:{T['border']};}}")
    if kind == "ghost":
        return (f"QPushButton,QToolButton{{background:transparent;border:1px solid transparent;"
                f"color:{T['text2']};{base}}}"
                f"QPushButton:hover,QToolButton:hover{{background:{T['hover']};color:{T['text']};}}"
                f"QPushButton:focus,QToolButton:focus{{border-color:{T['border_hi']};}}"
                f"QPushButton:checked,QToolButton:checked{{background:{T['hover']};color:{T['text']};}}"
                f"QPushButton:disabled,QToolButton:disabled{{color:{T['faint']};}}" + no_menu)
    return (f"QPushButton,QToolButton{{background:{T['raised']};border:1px solid {T['border_hi']};"
            f"color:{T['text']};{base}}}"
            f"QPushButton:hover,QToolButton:hover{{background:{T['hover']};}}"
            f"QPushButton:focus,QToolButton:focus{{border-color:{T['accent_dim']};}}"
            f"QPushButton:checked,QToolButton:checked{{background:{T['accent_bg']};border-color:{T['accent']};}}"
            f"QPushButton:disabled,QToolButton:disabled{{color:{T['faint']};border-color:{T['border']};"
            f"background:transparent;}}" + no_menu)


# Text roles
TITLE_SS = f"color:{T['text']}; font-size:18px; font-weight:600; background:transparent;"
HEADING_SS = f"color:{T['text']}; font-size:13px; font-weight:600; background:transparent;"
BODY_SS = f"color:{T['text2']}; font-size:13px; background:transparent;"
LABEL_SS = f"color:{T['text2']}; font-size:12px; background:transparent;"
HINT_SS = f"color:{T['muted']}; font-size:12px; background:transparent;"
PATH_SS = f"color:{T['text2']}; font-size:12px; font-family:{T['mono']}; background:transparent;"


def state_ss(ok: bool) -> str:
    """found / not found, installed / missing."""
    return f"color:{T['ok'] if ok else T['danger']}; font-size:12px; font-weight:500;"


def caption(text: str, color: str = "") -> QLabel:
    """Small section caption ("Value", "Launch string" ...). Written as given: uppercasing it
    here turned the Turkish i into I."""
    lbl = QLabel(text)
    lbl.setStyleSheet(f"color:{color or T['muted']}; font-size:12px; font-weight:500; background:transparent;")
    return lbl


def apply_theme(app: "QApplication") -> None:
    """Palette + app-wide QSS + UI font. Called once from main()."""
    from PySide6.QtGui import QFontDatabase
    fams = set(QFontDatabase.families())
    for fam in ("Inter", "Inter Variable", "IBM Plex Sans", "Noto Sans", "Cantarell"):
        if fam in fams:
            f = QFont(fam)
            f.setPointSizeF(10)
            f.setHintingPreference(QFont.PreferNoHinting)
            app.setFont(f)
            break
    pal = QPalette()
    pal.setColor(QPalette.Window, QColor(T["bg"]))
    pal.setColor(QPalette.WindowText, QColor(T["text2"]))
    pal.setColor(QPalette.Base, QColor(T["surface"]))
    pal.setColor(QPalette.AlternateBase, QColor(T["raised"]))
    pal.setColor(QPalette.Text, QColor(T["text"]))
    pal.setColor(QPalette.Button, QColor(T["raised"]))
    pal.setColor(QPalette.ButtonText, QColor(T["text2"]))
    pal.setColor(QPalette.Highlight, QColor(T["accent"]))
    pal.setColor(QPalette.HighlightedText, QColor(T["on_accent"]))
    pal.setColor(QPalette.ToolTipBase, QColor(T["overlay"]))
    pal.setColor(QPalette.ToolTipText, QColor(T["text"]))
    pal.setColor(QPalette.PlaceholderText, QColor(T["faint"]))
    pal.setColor(QPalette.Link, QColor(T["accent"]))
    app.setPalette(pal)
    from .icons import indicator_qss            # icons.py imports the tokens from here
    app.setStyleSheet(APP_QSS + indicator_qss())
