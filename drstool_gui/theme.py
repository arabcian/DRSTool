"""Colour tokens, appearance (theme / accent / density / scale), the app-wide stylesheet and
button/pill styles.
"""

import logging
import colorsys
import re
from pathlib import Path
from typing import Dict

from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from .base import APP_ID
from .i18n import caps

_log = logging.getLogger(__name__)


# Shared style for the scrollable control area added to SettingEditorWidget
# and EnvVarEditorWidget (see _build_scrollable_control_area below). Matches
# the dark scrollbar look already used by the sidebar list widgets.
SCROLLABLE_CONTROL_QSS = """
QScrollArea{ border:none; background:transparent; }
QScrollArea > QWidget > QWidget{ background:transparent; }
QScrollBar:vertical{
    background:#0c0e12;
    width:5px;
}
QScrollBar::handle:vertical{
    background:#1d222c;
    border-radius:3px;
}
QScrollBar::handle:vertical:hover{
    background:#5a6070;
}
QScrollBar::add-line:vertical,
QScrollBar::sub-line:vertical{
    height:0px;
}
QScrollBar::add-page:vertical,
QScrollBar::sub-page:vertical{
    background:none;
}
"""


# ============================================================================
# Theme — one token set for the whole app
# ----------------------------------------------------------------------------
# Most widgets still carry their own local stylesheets (they predate this);
# these tokens + APP_QSS cover everything those sheets never styled
# (horizontal scrollbars, tooltips, menus, message boxes, combo popups) so
# no default-Fusion light chrome leaks into the dark UI anymore.
# ============================================================================

T = {
    # Layered graphite: sunken < bg < surface < raised < overlay
    "sunken":    "#08090c",
    "bg":        "#0c0e12",
    "surface":   "#12151b",
    "raised":    "#181c24",
    "overlay":   "#1f2430",
    "hover":     "#1c212b",
    "border":    "#1d222c",
    "border_hi": "#2a313d",
    "text":      "#eceff4",
    "text2":     "#b3bac7",
    "muted":     "#717a8b",
    "faint":     "#4a5262",
    "accent":    "#76b900",
    "accent_hi": "#93d81e",
    "accent_dim":"#3f6200",
    "accent_bg": "rgba(118,185,0,0.10)",
    "warn":      "#e3a73f",
    "danger":    "#ea5a50",
    "info":      "#5aa7ff",
    "mono":      "'JetBrains Mono','Fira Code','DejaVu Sans Mono',monospace",
    "radius":    "7px",
    "on_accent": "#0a0f02",       # text and ticks on an accent-coloured area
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

# Looks: themes with their own surfaces, accent, fonts and backdrop (backdrop.py paints that).
# "zone" is a second set of colours for the frame around the page: the window's bars and side
# list are marked with set_frame_zone(), and everything inside them is mapped onto it.
# A colour in "zone" may be a gradient when the token is only used as a background.
LOOKS = {
    "horizon": {
        # The default hue and non-colour metadata. horizon_palette builds the
        # actual colours for this look (including when no override is chosen).
        "accent": "#4a98ff", "warn": "#ffd37a", "danger": "#ff9a94", "info": "#6fb2ff",
        "tab_bg": "transparent", "tab_line": "transparent",
        "font": "DRSTool Horizon", "title_font": "DRSTool Display",
        "title_px": 32, "radii": {4: 6, 5: 7, 6: 9, 7: 11, 8: 12, 9: 14, 10: 16},
    },
    "titanium": {
        "sunken": "#0c0e0a", "bg": "#090b07", "surface": "#10130d", "raised": "#1f231b", "overlay": "#191d15",
        "hover": "#23281d", "border": "#262b21", "border_hi": "#3a4033", "text": "#f1f4ea", "text2": "#b9bfb0",
        "muted": "#8d9485", "faint": "#6b7262", "accent": "#d4ff3a", "accent_hi": "#dcff60",
        "accent_dim": "#7c9524", "warn": "#ffcf6b", "danger": "#ff8d7a", "info": "#c3d7df",
        "on_accent": "#0a0c08",
        "btn_bg": "#1f231a", "btn_primary": "#d4ff39",
        "frame_bg": "transparent", "frame_line": "transparent", "status_bg": "#aeb3b6",
        "tab_bg": "qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #f4f6f6, stop:1 #cfd3d5)", "tab_line": "#868c91",
        "pill_bg": "#0a0c09", "pill_line": "#0a0c09", "tab_on": "#d4ff3b",
        "badge_bg": "transparent", "badge_on_bg": "transparent", "badge_on": "#d4ff3b",
        "sel_bg": "#0a0c09", "sel_line": "#0a0c09", "sel_text": "#d4ff3b",
        "tile_hot": "#10130d", "tile_hot_line": "#d4ff3a",
        "brand": ("#0a0c09", "#0a0c09", "#d4ff3b"), "font": "DRSTool Titanium", "title_font": "DRSTool Dot",
        "title": "#d4ff3a", "title_px": 38, "radii": {},
        "zone": {
            "sunken": "#eceeef", "bg": "#c4c8ca", "surface": "#d9dcde", "raised": "#e4e7e8", "overlay": "#f3f5f5",
            "hover": "#b3b8bb", "border": "#a4aaad", "border_hi": "#868c90", "text": "#15181a", "text2": "#33383b",
            "muted": "#454b4f", "faint": "#6a7074", "accent": "#0a0c0a", "accent_hi": "#2c3326",
            "accent_dim": "#4c5256", "warn": "#7a4700", "danger": "#a02211", "info": "#1f4a66",
            "on_accent": "#d4ff3b", "btn_primary": "#0a0c0b",
            "btn_bg": "qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #f4f6f6, stop:1 #cfd3d5)",
        },
    },
}
THEMES = ("dark", "light", *LOOKS)

ACCENT_PRESETS = {
    "green": "#76b900", "blue": "#3d8bff", "cyan": "#1fb5c9", "violet": "#9b72f0",
    "orange": "#f08a24", "red": "#e5484d", "pink": "#e05297",
}
_CUSTOM_ACCENT_RE = re.compile(r"#[0-9a-f]{6}")          # any other colour, as picked in Appearance


def accent_hex(name: str) -> str:
    """The colour behind a stored accent: a preset's name or "#rrggbb"; "" if it is neither."""
    return ACCENT_PRESETS.get(name) or (name if _CUSTOM_ACCENT_RE.fullmatch(name) else "")


# density -> (list item height, list header height, Extra Tools navigation item height)
DENSITY_ROWS = {"compact": (25, 30, 42), "default": (30, 34, 50), "spacious": (36, 40, 58)}


def _load_appearance() -> dict:
    ap = {"theme": "dark", "accent": "green", "look_accent": "", "density": "default", "scale": 100, "restore": True,
          "animations": True, "review_save": False, "launch_check": True, "launch_check_ac": False}
    try:
        qs = QSettings(APP_ID, APP_ID)
        for k in ("theme", "accent", "look_accent", "density"):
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
        for k in ("review_save", "launch_check", "launch_check_ac"):
            v = qs.value(f"appearance/{k}")
            if v not in (None, ""):
                ap[k] = str(v).lower() not in ("false", "0", "no")
    except Exception:
        _log.debug("ignored error", exc_info=True)
    if ap["theme"] not in THEMES:
        ap["theme"] = "dark"
    if not accent_hex(ap["accent"]):
        ap["accent"] = "green"
    if not accent_hex(ap["look_accent"]):
        ap["look_accent"] = ""                       # the look's own colour
    if ap["density"] not in DENSITY_ROWS:
        ap["density"] = "default"
    ap["scale"] = max(70, min(200, ap["scale"]))
    return ap


APPEARANCE = _load_appearance()


def animations_on() -> bool:
    """Appearance > Animations. Read live: the dialog flips it without a restart."""
    return bool(APPEARANCE["animations"])


_LIGHT = APPEARANCE["theme"] == "light"
LOOK = APPEARANCE["theme"] if APPEARANCE["theme"] in LOOKS else ""
_BASE = dict(T)                                  # the dark tokens: literals in stylesheets are these colours
_LOOK_ACCENT = accent_hex(APPEARANCE["look_accent"]) if LOOK else ""
_ACC = LOOKS[LOOK]["accent"] if LOOK else accent_hex(APPEARANCE["accent"])
_CUSTOM = (_LOOK_ACCENT if LOOK else _ACC) not in ("", *ACCENT_PRESETS.values())
_NEEDS_RESTYLE = bool(LOOK) or _LIGHT or APPEARANCE["accent"] != "green"
ACCENT_RGB = (118, 185, 0)


def _hex_rgb(h: str):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def _rgb_hex(r: float, g: float, b: float) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, round(c * 255))) for c in (r, g, b))


def _luminance(rgb) -> float:
    """Relative luminance (WCAG): two colours with the same one contrast equally with a third."""
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _with_luminance(hue: float, sat: float, want: float):
    lo, hi = 0.0, 1.0
    for _ in range(24):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if _luminance(colorsys.hls_to_rgb(hue, mid, sat)) < want else (lo, mid)
    return colorsys.hls_to_rgb(hue, hi, sat)


def _readable_accent(color: str, low: float, high: float) -> str:
    """A picked colour, made lighter or darker only as far as text in it and on it needs."""
    hue, _light, sat = colorsys.rgb_to_hls(*_hex_rgb(color))
    lum = _luminance(_hex_rgb(color))
    return color if low <= lum <= high else _rgb_hex(*_with_luminance(hue, sat, max(low, min(high, lum))))


def _paleness(color: str) -> float:
    """How much colour a picked accent leaves in what takes its hue: 0 for a grey, 1 for a clear colour."""
    return min(1.0, colorsys.rgb_to_hsv(*_hex_rgb(color))[1] / 0.5) if _CUSTOM else 1.0


def _horizon_tone(color: str, luminance: float, saturation: float) -> str:
    """One hue, bounded chroma and an explicit relative-luminance target.

    Surface colours get much less chroma than controls. A neutral input stays
    neutral, and pastel inputs keep their softness instead of becoming neon.
    """
    hue, _light, _sat = colorsys.rgb_to_hls(*_hex_rgb(color))
    strength = min(1.0, colorsys.rgb_to_hsv(*_hex_rgb(color))[1] / 0.55)
    return _rgb_hex(*_with_luminance(hue, saturation * strength, luminance))


def horizon_palette(color: str) -> dict:
    """Horizon colour roles, shared by the UI, colour picker and painted backdrop.

    Luminance targets leave headroom for 4.5:1 text and 3:1 active outlines
    on the darkest and lightest panel surfaces, including hover/selection.
    """
    def tone(lum, sat):
        return _horizon_tone(color, lum, sat)

    def gradient(a, b, diagonal=False):
        return f"qlineargradient(x1:0,y1:0,x2:{int(diagonal)},y2:1, stop:0 {a}, stop:1 {b})"

    # The picked brightness is respected within a comfortable, readable band.
    lum = max(0.38, min(0.44, _luminance(_hex_rgb(color))))
    accent = tone(lum, 0.52)
    hi = tone(lum + 0.12, 0.44)
    pressed = tone(lum - 0.06, 0.52)
    ink = tone(0.008, 0.20)
    text = "#e9edf2"
    bg = tone(0.006, 0.20)
    surface = tone(0.014, 0.24)
    raised = tone(0.024, 0.26)
    overlay = tone(0.031, 0.24)
    selection = tone(0.052, 0.37)
    frame = tone(0.011, 0.24)
    rgb = tuple(round(c * 255) for c in _hex_rgb(frame))
    return {
        **LOOKS["horizon"],
        "sunken": tone(0.004, 0.18), "bg": bg, "surface": surface,
        "raised": raised, "overlay": overlay, "hover": tone(0.037, 0.28),
        "border": tone(0.042, 0.24), "border_hi": tone(0.075, 0.27),
        "text": text, "text2": "#c3cbd6", "muted": "#a5afbd", "faint": "#98a4b3",
        "accent": accent, "accent_hi": hi, "accent_dim": tone(0.23, 0.43),
        "on_accent": ink, "btn_bg": raised,
        "btn_primary": gradient(accent, pressed), "btn_pressed": pressed,
        "frame_bg": "rgba(%d,%d,%d,0.97)" % rgb,
        "frame_line": tone(0.055, 0.26), "status_bg": bg,
        "pill_bg": tone(0.66, 0.23), "pill_line": tone(0.66, 0.23),
        "tab_on": ink, "badge_bg": raised, "badge_on_bg": accent, "badge_on": ink,
        "sel_bg": selection, "sel_line": tone(0.29, 0.48), "sel_text": text,
        "tile_hot": gradient(tone(0.052, 0.36), tone(0.025, 0.27), True),
        "tile_hot_line": tone(0.29, 0.48),
        "brand": (hi, pressed, ink), "title": text,
    }


def look_tint(color: str) -> str:
    """Tint painted Horizon glow (not already-themed tokens).

    Its broad light is restrained independently of the readable UI accents.
    Titanium keeps its existing neon-only behaviour.
    """
    if LOOK == "horizon":
        lum = _luminance(_hex_rgb(color))
        return _horizon_tone(_LOOK_ACCENT or LOOKS["horizon"]["accent"],
                             lum * 0.70, 0.36)
    if not _LOOK_ACCENT:
        return color
    hue, light, sat = colorsys.rgb_to_hls(*_hex_rgb(color))
    new_hue, _l, own_sat = colorsys.rgb_to_hls(*_hex_rgb(_LOOK_ACCENT))
    if sat < 0.5:
        return color
    if _CUSTOM:
        neon = _hex_rgb(_readable_accent(_LOOK_ACCENT, 0.32, 1.0))
    else:
        neon = _with_luminance(new_hue, 1.0, max(0.32, _luminance(_hex_rgb(_LOOK_ACCENT)) * 1.2))
    value, pale = max(_hex_rgb(color)), max(0.0, 0.72 - (max(_hex_rgb(color)) - min(_hex_rgb(color))))
    return _rgb_hex(*(c * value + (1 - c) * pale * 1.5 * (value > 0.9) for c in neon))


def _tint_look(look: dict) -> dict:
    """The look's tokens in the chosen accent colour. Tokens that differ in the original still differ
    (by one step of blue if need be), because the frame zone tells them apart by their value."""
    done: Dict[str, str] = {}

    def one(m):
        old = m.group(0).lower()
        if old not in done:
            new = look_tint(old)
            step = 1 if int(new[5:], 16) < 128 else -1
            while new in done.values():
                new = f"{new[:5]}{int(new[5:], 16) + step:02x}"
            done[old] = new
        return done[old]

    def rgba(m):
        rgb = look_tint("#%02x%02x%02x" % tuple(int(c) for c in m.groups()))
        return "rgba(%d,%d,%d," % tuple(int(rgb[i:i + 2], 16) for i in (1, 3, 5))

    def walk(value, key=""):
        if key in ("warn", "danger", "info"):             # these have a meaning
            return value
        if isinstance(value, dict):
            return {k: walk(v, k) for k, v in value.items()}
        if isinstance(value, tuple):
            return tuple(walk(v) for v in value)
        if isinstance(value, str):
            return re.sub(r"rgba\((\d+),(\d+),(\d+),", rgba, re.sub(r"#[0-9a-fA-F]{6}\b", one, value))
        return value

    for key in ("warn", "danger", "info"):
        done[look[key]] = look[key]
    return walk(look)


if _LIGHT:
    T.update({
        "sunken": "#e8ebf0", "bg": "#f3f5f8", "surface": "#ffffff", "raised": "#eef1f5",
        "overlay": "#ffffff", "hover": "#e5e9ef", "border": "#d6dbe4", "border_hi": "#bcc4d1",
        "text": "#141a23", "text2": "#394252", "muted": "#667085", "faint": "#98a2b3",
        "warn": "#b4690e", "danger": "#c93a31", "info": "#2563c9",
    })
if LOOK:
    if LOOK == "horizon":
        T.update(horizon_palette(_LOOK_ACCENT or LOOKS[LOOK]["accent"]))
    else:
        T.update(_tint_look(LOOKS[LOOK]) if _LOOK_ACCENT else LOOKS[LOOK])
    _ACC = T["accent"]
elif _CUSTOM:
    _ACC = _readable_accent(_ACC, 0.2, 0.28 if _LIGHT else 1.0)
_ACC_H = colorsys.rgb_to_hls(*_hex_rgb(_ACC))[0]
_ACC_S = _paleness(_ACC)
if LOOK:
    ACCENT_RGB = tuple(round(c * 255) for c in _hex_rgb(_ACC))
    T["accent_bg"] = "rgba(%d,%d,%d,0.10)" % ACCENT_RGB
elif _NEEDS_RESTYLE:
    _h, _s, _v = colorsys.rgb_to_hsv(*_hex_rgb(_ACC))
    if _LIGHT:
        _acc_rgb = _hex_rgb(_ACC) if _CUSTOM else colorsys.hsv_to_rgb(_h, _s, _v * 0.84)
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
T.setdefault("btn_bg", T["raised"])
T.setdefault("btn_primary", T["accent"])

# Colours that are already themed (T values) must not be mapped a second time.
_HEX6_RE = re.compile(r"#[0-9a-fA-F]{6}\b")
_THEMED_HEX = {v.lower() for v in T.values() if isinstance(v, str) and _HEX6_RE.fullmatch(v)}
if LOOK:
    _THEMED_HEX = {h.lower() for v in T.values() if isinstance(v, str) for h in _HEX6_RE.findall(v)}
_ACC_RGBA_RE = re.compile(r"rgba\(\s*118\s*,\s*185\s*,\s*0\s*,")
_RADIUS_RE = re.compile(r"border-radius:(\d+)px")
_hex_cache: Dict[str, str] = {}


_BASE_NAMES = {v: k for k, v in _BASE.items() if v.startswith("#")}
_GREYS = ("sunken", "bg", "surface", "raised", "overlay", "border_hi", "faint", "muted", "text2", "text")


def _look_hex(key: str) -> str:
    """A dark-theme literal in the colours of the active look."""
    if key in _BASE_NAMES:
        return T[_BASE_NAMES[key]]
    hue, light, sat = colorsys.rgb_to_hls(*_hex_rgb(key))
    if 0.16 <= hue <= 0.31 and sat >= 0.3:                # green family: the accent's hue
        if LOOK == "horizon":
            # Old NVIDIA greens use the same tonal roles rather than raw HSL
            # hue substitution, which made them neon or practically invisible.
            lum = _luminance(_hex_rgb(key))
            if light < 0.055:
                return T["on_accent"]
            if lum < 0.075:
                return T["sel_bg"]
            if lum < 0.24:
                return T["accent_dim"]
            if lum < 0.52:
                return T["accent"]
            return T["accent_hi"]
        return T["on_accent"] if light < 0.05 else _rgb_hex(*colorsys.hls_to_rgb(_ACC_H, light, sat * _ACC_S))
    if sat < 0.35:                                        # a grey: the token that is about as bright
        return T[min(_GREYS, key=lambda n: abs(colorsys.rgb_to_hls(*_hex_rgb(_BASE[n]))[1] - light))]
    return key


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
    elif LOOK:
        out = _look_hex(key)
    else:
        hh, ll, ss = colorsys.rgb_to_hls(*_hex_rgb(key))
        if 0.16 <= hh <= 0.31 and ss >= 0.3 and APPEARANCE["accent"] != "green":
            hh, ss = _ACC_H, ss * _ACC_S                  # green family -> chosen accent hue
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
    if LOOK:
        # with a blank, so that a sheet that is read back and set again is not rounded twice
        qss = _RADIUS_RE.sub(lambda m: f"border-radius: {T['radii'].get(int(m.group(1)), m.group(1))}px", qss)
    return _ACC_RGBA_RE.sub("rgba(%d,%d,%d," % ACCENT_RGB, qss)


def _tc(h: str) -> str:
    """For QColor("#rrggbb") literals in paint code."""
    return _map_hex(h)


# ── the frame zone of a look ────────────────────────────────────────────────
_ZONE = {**T, **T["zone"]} if T.get("zone") else None
_ZONE_HEX = {T[k].lower(): v for k, v in T["zone"].items()} if _ZONE else {}
_ZONE_RGBA = ("rgba(%d,%d,%d," % ACCENT_RGB,
              "rgba(%d,%d,%d," % tuple(round(c * 255) for c in _hex_rgb(_ZONE["accent"]))) if _ZONE else ("", "")


def _zone_qss(qss: str) -> str:
    qss = _HEX6_RE.sub(lambda m: _ZONE_HEX.get(m.group(0).lower(), m.group(0)), qss)
    return qss.replace(*_ZONE_RGBA)


def _in_frame(w) -> bool:
    while w is not None:
        zone = getattr(w, "_zone", None)
        if zone is not None:
            return zone == "frame"
        w = w.parentWidget()
    return False


def tokens(w) -> dict:
    """The colours for paint code of `w`: T, or the frame's own set."""
    return _ZONE if _ZONE and _in_frame(w) else T


def set_page_zone(w) -> None:
    """An island in the frame that keeps the page's colours. Before set_frame_zone() of its parent."""
    w._zone = "page"


def set_frame_zone(w) -> None:
    """`w` and everything in it belong to the frame around the page. Call it when `w` is built."""
    if not _ZONE:
        return
    w._zone = "frame"
    from .indicators import indicator_qss
    own = w.styleSheet()
    for child in w.findChildren(QWidget):
        qss = child.styleSheet()
        if qss and _in_frame(child):
            _qw_set_ss(child, _zone_qss(qss))
    _qw_set_ss(w, _zone_qss(_restyle_qss(APP_QSS) + own) + indicator_qss(_ZONE))


if _NEEDS_RESTYLE:
    _qw_set_ss, _qa_set_ss = QWidget.setStyleSheet, QApplication.setStyleSheet

    def _set_widget_ss(self, qss):
        qss = _restyle_qss(qss)
        _qw_set_ss(self, _zone_qss(qss) if _ZONE and qss and _in_frame(self) else qss)

    QWidget.setStyleSheet = _set_widget_ss
    QApplication.setStyleSheet = lambda self, s: _qa_set_ss(self, _restyle_qss(s))


APP_QSS = f"""
* {{ outline:0; }}
QWidget {{ {f"font-family:'{T['font']}';" if LOOK else ''} color:{T['text2']}; selection-background-color:rgba(118,185,0,0.30); selection-color:{T['text']}; }}
QToolTip {{
    background:{T['overlay']}; color:{T['text']};
    border:1px solid {T['border_hi']}; padding:7px 9px; border-radius:6px;
}}
QScrollBar:vertical {{ background:transparent; width:10px; margin:2px; }}
QScrollBar::handle:vertical {{ background:{T['border_hi']}; border-radius:3px; min-height:32px; margin:0 2px; }}
QScrollBar::handle:vertical:hover {{ background:#3c4555; margin:0 1px; }}
QScrollBar:horizontal {{ background:transparent; height:10px; margin:2px; }}
QScrollBar::handle:horizontal {{ background:{T['border_hi']}; border-radius:3px; min-width:32px; margin:2px 0; }}
QScrollBar::handle:horizontal:hover {{ background:#3c4555; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width:0; height:0; border:none; background:none; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background:none; }}
QMenu {{
    background:{T['overlay']}; color:{T['text']};
    border:1px solid {T['border_hi']}; padding:5px; border-radius:8px;
}}
QMenu::item {{ padding:7px 22px 7px 14px; border-radius:5px; }}
QMenu::item:selected {{ background:rgba(118,185,0,0.16); color:{T['text']}; }}
QMenu::item:disabled {{ color:{T['faint']}; }}
QMenu::separator {{ height:1px; background:{T['border_hi']}; margin:5px 8px; }}
QScrollArea {{ border:none; background:transparent; }}
QScrollArea > QWidget > QWidget {{ background:transparent; }}
QMessageBox, QDialog {{ background:{T['surface']}; }}
QMessageBox QLabel {{ color:{T['text']}; }}
QPushButton {{
    background:{T['btn_bg']}; border:1px solid {T['border_hi']}; border-radius:6px;
    color:{T['text']}; padding:5px 14px; min-height:20px;
}}
QPushButton:hover {{ background:{T['overlay']}; border-color:{T['accent_dim']}; }}
QPushButton:pressed {{ background:{T['hover']}; }}
QPushButton:checked {{ background:{T['accent_bg']}; border-color:{T['accent']}; color:{T['accent_hi']}; }}
QPushButton:disabled {{ color:{T['faint']}; border-color:{T['border']}; background:{T['surface']}; }}
QPushButton:default {{ border-color:{T['accent_dim']}; }}
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox {{
    background:{T['sunken']}; border:1px solid {T['border_hi']}; border-radius:6px;
    color:{T['text']}; padding:4px 8px;
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color:{T['accent']};
}}
QLineEdit:disabled, QSpinBox:disabled {{ color:{T['faint']}; }}
QComboBox {{
    background:{T['raised']}; border:1px solid {T['border_hi']}; border-radius:6px;
    color:{T['text']}; padding:4px 10px; min-height:22px;
}}
QComboBox:hover {{ border-color:{T['accent_dim']}; }}
QComboBox:on {{ border-color:{T['accent']}; }}
QComboBox QAbstractItemView {{
    background:{T['overlay']}; color:{T['text']}; border:1px solid {T['border_hi']};
    selection-background-color:rgba(118,185,0,0.18); selection-color:{T['text']}; padding:4px;
}}
QCheckBox, QRadioButton {{ color:{T['text2']}; spacing:8px; }}
QCheckBox::indicator, QListView::indicator, QTreeView::indicator, QTableView::indicator {{
    width:15px; height:15px; border:1px solid {T['faint']}; border-radius:4px; background:{T['sunken']};
}}
QCheckBox::indicator:hover, QListView::indicator:hover, QTreeView::indicator:hover {{ border-color:{T['accent']}; }}
QCheckBox::indicator:checked, QListView::indicator:checked, QTreeView::indicator:checked,
QTableView::indicator:checked {{ background:{T['accent']}; border-color:{T['accent']}; }}
QCheckBox::indicator:disabled {{ background:{T['surface']}; border-color:{T['border']}; }}
QGroupBox {{
    background:{T['surface']}; border:1px solid {T['border']}; border-radius:10px;
    margin-top:14px; padding:14px 10px 10px 10px; color:{T['text2']}; font-weight:600;
}}
QGroupBox::title {{
    subcontrol-origin:margin; left:12px; padding:0 6px;
    color:{T['muted']}; font-size:11px; letter-spacing:1px; text-transform:uppercase;
}}
QTabWidget::pane {{ border:none; border-top:1px solid {T['border']}; top:-1px; }}
QTabBar {{ qproperty-drawBase:0; }}
QTabBar::tab {{
    background:transparent; color:{T['muted']}; border:none;
    border-bottom:2px solid transparent; padding:7px 14px; font-weight:600;
}}
QTabBar::tab:hover {{ color:{T['text']}; }}
QTabBar::tab:selected {{ color:{T['text']}; border-bottom:2px solid {T['accent']}; }}
QTableWidget, QTreeWidget, QTableView, QTreeView {{
    background:{T['surface']}; alternate-background-color:{T['raised']};
    border:1px solid {T['border']}; border-radius:8px; gridline-color:{T['border']}; color:{T['text2']};
}}
QTreeWidget::item {{ padding:4px 2px; }}
QHeaderView::section {{
    background:{T['raised']}; color:{T['muted']}; border:none; border-bottom:1px solid {T['border']};
    padding:6px 8px; font-weight:600;
}}
QProgressBar {{ background:{T['sunken']}; border:none; border-radius:3px; }}
QProgressBar::chunk {{ background:{T['accent']}; border-radius:3px; }}
QStatusBar QLabel {{ color:{T['muted']}; }}
"""


# Shared text roles, so pages do not each invent a size and a grey.
def title_ss(px: int, weight: int = 700, role: str = "") -> str:
    """Font of a page title. A look has its own title face and size; `role` "sub" is a step smaller."""
    if not LOOK:
        return f"font-size:{px}px; font-weight:{weight};"
    size = T["title_px"] * (0.72 if role == "sub" else 1)
    return f"font-family:'{T['title_font']}'; font-size:{size:.0f}px; font-weight:400; color:{T['title']};"


TITLE_SS = f"color:{T['text']}; {title_ss(17, role='sub')} background:transparent;"
LABEL_SS = f"color:{T['text2']}; font-size:12px; background:transparent;"
HINT_SS = f"color:{T['muted']}; font-size:12px; background:transparent;"
PATH_SS = f"color:{T['text2']}; font-size:12px; font-family:{T['mono']}; background:transparent;"


def state_ss(ok: bool) -> str:
    """found / not found, installed / missing."""
    return f"color:{T['accent_hi'] if ok else T['danger']}; font-size:12px; font-weight:700;"


# Reusable button looks. Local stylesheets beat APP_QSS, so widgets that need
# a specific role (primary / ghost / danger) set one of these explicitly.
def btn_ss(kind: str = "default", size: str = "md") -> str:
    pad = {"sm": "3px 10px", "md": "5px 14px", "lg": "7px 20px"}[size]
    base = (f"border-radius:6px; padding:{pad}; font-weight:600; font-size:12px;")
    if kind == "primary":
        return (f"QPushButton,QToolButton{{background:{T['btn_primary']};border:1px solid {T['accent']};"
                f"color:{T['on_accent'] if LOOK == 'horizon' else '#0a0f02'};{base}}}"
                f"QPushButton:hover,QToolButton:hover{{background:{T['accent_hi']};border-color:{T['accent_hi']};}}"
                f"QPushButton:pressed,QToolButton:pressed{{background:{T.get('btn_pressed', '#68a300')};}}"
                f"QPushButton:disabled,QToolButton:disabled{{background:{T['raised']};color:{T['faint']};"
                f"border-color:{T['border']};}}"
                "QToolButton::menu-button{border-left:1px solid rgba(0,0,0,0.22);width:18px;}")
    if kind == "danger":
        return (f"QPushButton,QToolButton{{background:transparent;border:1px solid {T['border_hi']};"
                f"color:{T['danger']};{base}}}"
                f"QPushButton:hover,QToolButton:hover{{background:rgba(234,90,80,0.10);border-color:{T['danger']};}}"
                f"QPushButton:disabled{{color:{T['faint']};border-color:{T['border']};}}")
    if kind == "ghost":
        return (f"QPushButton,QToolButton{{background:transparent;border:1px solid transparent;"
                f"color:{T['text2']};{base}}}"
                f"QPushButton:hover,QToolButton:hover{{background:{T['hover']};color:{T['text']};}}"
                f"QPushButton:checked,QToolButton:checked{{background:{T['accent_bg']};color:{T['accent_hi']};}}"
                f"QPushButton:disabled,QToolButton:disabled{{color:{T['faint']};}}"
                f"QToolButton::menu-button{{width:14px;{'border:none;' if LOOK else ''}}}")
    return (f"QPushButton,QToolButton{{background:{T['btn_bg']};border:1px solid {T['border_hi']};"
            f"color:{T['text']};{base}}}"
            f"QPushButton:hover,QToolButton:hover{{background:{T['overlay']};border-color:{T['accent_dim']};}}"
            f"QPushButton:checked,QToolButton:checked{{background:{T['accent_bg']};border-color:{T['accent']};"
            f"color:{T['accent_hi']};}}"
            f"QPushButton:disabled,QToolButton:disabled{{color:{T['faint']};border-color:{T['border']};"
            f"background:{T['surface']};}}"
            "QToolButton::menu-button{width:16px;border-left:1px solid #2a313d;}")


def caption(text: str, color: str = "") -> QLabel:
    """Small uppercase section caption ("VALUE", "LAUNCH STRING" ...)."""
    lbl = QLabel(caps(text))
    lbl.setStyleSheet(f"color:{color or T['muted']}; font-size:10px; font-weight:700;"
                      " letter-spacing:1.4px; background:transparent;")
    return lbl


def pill_ss(col: str) -> str:
    """Rounded, tinted status pill (logging / lint state)."""
    c = QColor(col)
    rgb = f"{c.red()},{c.green()},{c.blue()}"
    return (f"QPushButton {{ color:{col}; background:rgba({rgb},0.10); border:1px solid rgba({rgb},0.45);"
            " border-radius:14px; padding:0 12px; font-size:11px; font-weight:700; }"
            f"QPushButton:hover {{ background:rgba({rgb},0.20); border-color:{col}; }}")


def apply_theme(app: "QApplication") -> None:
    """Palette + app-wide QSS + UI font. Called once from main()."""
    from PySide6.QtGui import QFontDatabase
    if LOOK:
        for path in sorted((Path(__file__).resolve().parent / "fonts").glob("*.ttf")):
            QFontDatabase.addApplicationFont(str(path))
    fams = set(QFontDatabase.families())
    for fam in (T.get("font", "Inter"), "Inter", "Inter Variable", "IBM Plex Sans", "Noto Sans", "Cantarell"):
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
    pal.setColor(QPalette.HighlightedText, QColor(T["on_accent"]) if LOOK == "horizon" else QColor(0, 0, 0))
    pal.setColor(QPalette.ToolTipBase, QColor(T["overlay"]))
    pal.setColor(QPalette.ToolTipText, QColor(T["text"]))
    pal.setColor(QPalette.PlaceholderText, QColor(T["faint"]))
    pal.setColor(QPalette.Link, QColor(T["accent"]))
    app.setPalette(pal)
    from .indicators import indicator_qss      # it takes the tokens from here
    app.setStyleSheet(APP_QSS + indicator_qss(T))
