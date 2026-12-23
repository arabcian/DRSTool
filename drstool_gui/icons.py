"""One line-icon set for the whole window, drawn with QPainter.

The glyphs used to be Unicode symbols, so their shape, weight and even their presence depended on
the fonts installed. These are vector outlines on a 24 px grid; no image files or QtSvg needed.
"""

import hashlib
import logging
import re
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap

from .base import user_cache_dir
from .theme import T

_log = logging.getLogger(__name__)

# SVG-like outlines, absolute commands only: M/L/H/V/C/Z, plus O cx cy r (circle) and
# R x y w h r (rounded rectangle).
ICONS = {
    "sliders": "M4 7 H11 M17 7 H20 O14 7 3 M4 17 H7 M13 17 H20 O10 17 3",
    "chip": "R6 6 12 12 2 R10 10 4 4 0.5 M9 3 V6 M15 3 V6 M9 18 V21 M15 18 V21 M3 9 H6 M3 15 H6 M18 9 H21 M18 15 H21",
    "terminal": "R3 4 18 16 2 M7 9 L10 12 L7 15 M13 15 H17",
    "gamepad": "R2.5 7 19 11 5.5 M7 10.5 V14.5 M5 12.5 H9 O15.5 14 0.6 O18 11 0.6",
    "bookmark": "M6 4 H18 V20 L12 15.5 L6 20 Z",
    "tools": "M14.5 6.5 C15.5 4 18 3 20 3.5 L17 6.5 L17.5 8 L19 8.5 L21 5.5 C21.5 8 20 10.5 17.5 11 "
             "C16.5 11.2 15.5 11 15 10.8 L7.5 19 C6.5 20 5 20 4.2 19.2 C3.4 18.4 3.5 17 4.5 16 "
             "L13.2 9 C13 8.2 14.1 7.5 14.5 6.5 Z",
    "pulse": "M3 12 H7 L10 4 L14 20 L17 12 H21",
    "search": "O10.5 10.5 6.5 M15.5 15.5 L20.5 20.5",
    "undo": "M8 5 L4 9 L8 13 M4 9 H14.5 C18 9 20 11.2 20 14 C20 16.8 18 19 14.5 19 H10",
    "redo": "M16 5 L20 9 L16 13 M20 9 H9.5 C6 9 4 11.2 4 14 C4 16.8 6 19 9.5 19 H14",
    "recipes": "M12 3 L13.8 9.2 L20 11 L13.8 12.8 L12 19 L10.2 12.8 L4 11 L10.2 9.2 Z M19 16.5 V20.5 M17 18.5 H21",
    "menu": "M4 7 H20 M4 12 H20 M4 17 H20",
    "check": "M5 12.5 L10 17.5 L19 7",
    "check-circle": "O12 12 9 M8 12.3 L11 15.2 L16 9.3",
    "alert": "M12 4 L21 19.5 H3 Z M12 10 V14 M12 16.7 V16.9",
    "error": "O12 12 9 M9 9 L15 15 M15 9 L9 15",
    "info": "O12 12 9 M12 11 V16.5 M12 7.6 V7.8",
    "close": "M6 6 L18 18 M18 6 L6 18",
    "refresh": "M20 5 V10 H15 M19.5 10 C18.3 6.8 15.4 5 12 5 C8 5 5 8 5 12 C5 16 8 19 12 19 C15 19 17.6 17.3 18.6 14.6",
    "import": "M12 4 V15 M7.5 10.5 L12 15 L16.5 10.5 M4 16 V20 H20 V16",
    "download": "M12 4 V16 M7 11 L12 16 L17 11 M5 20 H19",
    "package": "M12 3 L20 7.3 V16.7 L12 21 L4 16.7 V7.3 Z M4 7.3 L12 11.7 L20 7.3 M12 11.7 V21",
    "timer": "O12 13.5 7.5 M12 9.5 V13.5 L14.8 15.3 M9.5 3 H14.5",
    "gauge": "M5.2 18.5 C2.6 15 2.8 10.2 5.8 7.3 C9.2 4 14.8 4 18.2 7.3 C21.2 10.2 21.4 15 18.8 18.5 M12 14 L16 9.5 O12 14 0.8",
    "monitor": "R3 4 18 12 2 M8.5 20 H15.5 M12 16 V20",
    "report": "M6 3 H14.5 L19 7.5 V21 H6 Z M14 3 V8 H19 M9 13 H16 M9 17 H14",
    "restore": "M4 5 V10 H9 M4.5 10 C5.7 6.8 8.6 5 12 5 C16 5 19 8 19 12 C19 16 16 19 12 19 C9 19 6.4 17.3 5.4 14.6 "
               "M12 9 V12.5 L14.5 14",
    "eye": "M2.5 12 C5 7.5 8.3 5.5 12 5.5 C15.7 5.5 19 7.5 21.5 12 C19 16.5 15.7 18.5 12 18.5 C8.3 18.5 5 16.5 2.5 12 Z O12 12 3",
    "lines": "M4 6 H20 M4 10 H15 M4 14 H20 M4 18 H12",
    "wave": "M4 4 V20 H20 M7 15 L10 10 L13 13 L16.5 6.5 L20 11",
    "database": "M4 6 C4 2.8 20 2.8 20 6 C20 9.2 4 9.2 4 6 Z M4 6 V18 C4 21.2 20 21.2 20 18 V6 M4 12 C4 15.2 20 15.2 20 12",
    "layout": "R3 4 18 16 2 M3 9 H21 M9 9 V20",
    "contrast": "O12 12 8.5 M12 3.5 V20.5 M12 7 H18.8 M12 12 H20.5 M12 17 H18.8",
    "book": "M4 5 H9.5 C11 5 12 6 12 7.5 V20 C12 18.8 11 18 9.5 18 H4 Z M20 5 H14.5 C13 5 12 6 12 7.5 V20 C12 18.8 13 18 14.5 18 H20 Z",
    "users": "O9 8 3.5 M2.5 20 C2.5 16 5.3 14 9 14 C12.7 14 15.5 16 15.5 20 M15.5 4.8 C17.5 5.2 18.7 6.4 18.7 8 "
             "C18.7 9.6 17.5 10.9 15.5 11.3 M17.8 14.6 C20.2 15.4 21.5 17.2 21.5 20",
    "compare": "M4 8 H19 M15.5 4.5 L19 8 L15.5 11.5 M20 16 H5 M8.5 12.5 L5 16 L8.5 19.5",
    "filter": "M4 5 H20 L14 12.5 V19 L10 17 V12.5 Z",
    "play": "M8 5 L18.5 12 L8 19 Z",
    "dot": "O12 12 2.5",
    "chevron-down": "M6 9.5 L12 15.5 L18 9.5",
    "chevron-up": "M6 14.5 L12 8.5 L18 14.5",
    "chevron-right": "M9.5 6 L15.5 12 L9.5 18",
}

_TOKEN = re.compile(r"[MLHVCZOR]|-?\d+(?:\.\d+)?")


@lru_cache(maxsize=None)
def _path(name: str) -> QPainterPath:
    p = QPainterPath()
    toks = _TOKEN.findall(ICONS[name])
    need = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "Z": 0, "O": 3, "R": 5}
    i, cmd = 0, "M"
    while i < len(toks):
        if toks[i].isalpha():
            cmd = toks[i]
            i += 1
        a = [float(x) for x in toks[i:i + need[cmd]]]
        i += need[cmd]
        pos = p.currentPosition()
        if cmd == "M":
            p.moveTo(*a)
        elif cmd == "L":
            p.lineTo(*a)
        elif cmd == "H":
            p.lineTo(a[0], pos.y())
        elif cmd == "V":
            p.lineTo(pos.x(), a[0])
        elif cmd == "C":
            p.cubicTo(*a)
        elif cmd == "Z":
            p.closeSubpath()
        elif cmd == "O":
            p.addEllipse(QPointF(a[0], a[1]), a[2], a[2])
        elif cmd == "R":
            p.addRoundedRect(QRectF(*a[:4]), a[4], a[4])
    return p


def paint_icon(p: QPainter, name: str, rect, color, width: float = 1.7) -> None:
    """Draw an icon into rect; for delegates and other paint code."""
    r = QRectF(rect)
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.translate(r.topLeft())
    p.scale(r.width() / 24.0, r.height() / 24.0)
    pen = QPen(QColor(color), width)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawPath(_path(name))
    p.restore()


@lru_cache(maxsize=256)
def pixmap(name: str, color: str, size: int = 16, dpr: float = 2.0, pad: int = 0) -> QPixmap:
    pm = QPixmap(round((size + pad) * dpr), round(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    paint_icon(p, name, QRectF(0, 0, size, size), color)
    p.end()
    return pm


@lru_cache(maxsize=256)
def icon(name: str, color: str = "", size: int = 16, pad: int = 0) -> QIcon:
    ic = QIcon()
    for dpr in (1.0, 2.0, 3.0):
        ic.addPixmap(pixmap(name, color or T["text2"], size, dpr, pad))
        ic.addPixmap(pixmap(name, T["faint"], size, dpr, pad), QIcon.Disabled)
    return ic


def set_icon(button, name: str, color: str = "", size: int = 16) -> None:
    pad = 3 if button.text() else 0           # Qt leaves only 4 px between icon and text
    button.setIcon(icon(name, color, size, pad))
    button.setIconSize(QSize(size + pad, size))


# ----------------------------------------------------------------------------
# Indicator images for the stylesheet
# ----------------------------------------------------------------------------
# A styled QCheckBox / QComboBox / QSpinBox loses its native tick and arrows, and QSS can only take
# them back from image files. They are drawn once per colour set into the cache folder.

def _write(path: Path, name: str, color: str, size: int, width: float) -> None:
    for dpr, suffix in ((1, ""), (2, "@2x"), (3, "@3x")):
        target = path.with_name(f"{path.name}{suffix}.png")
        if target.is_file():
            continue
        img = QImage(size * dpr, size * dpr, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        p = QPainter(img)
        paint_icon(p, name, QRectF(0, 0, size * dpr, size * dpr), color, width)
        p.end()
        tmp = target.with_name("." + target.name)
        if img.save(str(tmp), "PNG"):
            tmp.replace(target)


def indicator_qss() -> str:
    """Tick and arrow rules. Empty when the cache folder cannot be written: the controls then
    show their state by colour alone."""
    specs = {"check": ("check", T["on_accent"], 14, 3.0), "check-off": ("check", T["faint"], 14, 3.0),
             "down": ("chevron-down", T["muted"], 12, 2.4), "up": ("chevron-up", T["muted"], 12, 2.4),
             "down-off": ("chevron-down", T["faint"], 12, 2.4), "up-off": ("chevron-up", T["faint"], 12, 2.4)}
    key = hashlib.sha1(repr((specs, [ICONS[s[0]] for s in specs.values()])).encode()).hexdigest()[:10]
    folder = user_cache_dir() / "ui" / key
    url = {}
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for fn, (name, color, size, width) in specs.items():
            _write(folder / fn, name, color, size, width)
            if not (folder / f"{fn}.png").is_file():
                return ""
            url[fn] = '"' + str(folder / f"{fn}.png").replace("\\", "/").replace('"', '\\"') + '"'
    except OSError:
        _log.debug("indicator images not written", exc_info=True)
        return ""
    return f"""
QCheckBox::indicator:checked, QListView::indicator:checked, QTreeView::indicator:checked,
QTableView::indicator:checked, QGroupBox::indicator:checked {{ image:url({url['check']}); }}
QCheckBox::indicator:checked:disabled {{ image:url({url['check-off']}); }}
QComboBox::down-arrow {{ image:url({url['down']}); width:12px; height:12px; }}
QComboBox::down-arrow:disabled {{ image:url({url['down-off']}); }}
QAbstractSpinBox::up-arrow {{ image:url({url['up']}); width:10px; height:10px; }}
QAbstractSpinBox::down-arrow {{ image:url({url['down']}); width:10px; height:10px; }}
QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::up-arrow:off {{ image:url({url['up-off']}); }}
QAbstractSpinBox::down-arrow:disabled, QAbstractSpinBox::down-arrow:off {{ image:url({url['down-off']}); }}
"""
