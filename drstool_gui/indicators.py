"""Tick and arrow images for check boxes, combo boxes and spin boxes.

A stylesheet that colours these controls also removes the tick, so "checked" was a plain square,
and the arrows were left to the platform style. Qt style sheets only take image files, so they are
drawn once into the cache folder.
"""

import hashlib
import logging

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF

from .base import user_cache_dir
from .theme import T

_log = logging.getLogger(__name__)

_SHAPES = {"check": ((5.5, 12.5), (10, 17), (18.5, 7.5)), "down": ((6, 9.5), (12, 15.5), (18, 9.5)),
           "up": ((6, 14.5), (12, 8.5), (18, 14.5))}


def _write(path, shape: str, color: str, width: float):
    for scale, suffix in ((1, ""), (2, "@2x"), (3, "@3x")):
        size = 14 * scale
        img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(size / 24, size / 24)
        p.setPen(QPen(QColor(color), width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline(QPolygonF([QPointF(*pt) for pt in _SHAPES[shape]]))
        p.end()
        target = path.with_name(f"{path.name}{suffix}.png")
        if not target.is_file() and not img.save(str(target)):
            raise OSError(f"cannot write {target}")


def indicator_qss(t: dict = T) -> str:
    """Empty when the cache folder cannot be written: the controls keep their plain look."""
    specs = {"check": ("check", t["on_accent"], 3.4), "check-off": ("check", t["faint"], 3.4),
             "down": ("down", t["muted"], 2.6), "down-off": ("down", t["faint"], 2.6),
             "up": ("up", t["muted"], 2.6), "up-off": ("up", t["faint"], 2.6)}
    folder = user_cache_dir() / "ui" / hashlib.sha1(repr((specs, _SHAPES)).encode()).hexdigest()[:10]
    url = {}
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for name, spec in specs.items():
            _write(folder / name, *spec)
            url[name] = '"' + str(folder / f"{name}.png").replace("\\", "/").replace('"', '\\"') + '"'
    except OSError:
        _log.debug("indicator images not written", exc_info=True)
        return ""
    return f"""
QCheckBox::indicator:checked, QTreeView::indicator:checked, QListView::indicator:checked,
QTableView::indicator:checked {{ image:url({url['check']}); }}
QCheckBox::indicator:checked:disabled {{ image:url({url['check-off']}); }}
QComboBox::drop-down {{ border:none; width:22px; }}
QComboBox::down-arrow {{ image:url({url['down']}); width:12px; height:12px; }}
QComboBox::down-arrow:disabled {{ image:url({url['down-off']}); }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ border:none; background:transparent; width:18px; }}
QAbstractSpinBox::up-arrow {{ image:url({url['up']}); width:10px; height:10px; }}
QAbstractSpinBox::down-arrow {{ image:url({url['down']}); width:10px; height:10px; }}
QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::up-arrow:off {{ image:url({url['up-off']}); }}
QAbstractSpinBox::down-arrow:disabled, QAbstractSpinBox::down-arrow:off {{ image:url({url['down-off']}); }}
"""
