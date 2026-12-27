"""What a look (theme.LOOKS) paints itself: the window's backdrop, the page's display, the big value
read-out and the ProtonDB gauge. Everything here is static and drawn from a cached pixmap, so it costs
nothing while the program is idle. The dark and light themes use none of it."""

from typing import Optional

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient,
)
from PySide6.QtWidgets import QScrollArea, QSizePolicy, QWidget

from .theme import LOOK, look_tint, T

HORIZON_R = 1400                       # radius of the lit edge, in logical pixels at 1600 px window width
# Height of the arc's top for a page, as a share of the window: in the empty part of that page.
HORIZON_HIGH, HORIZON_MID, HORIZON_LOW = 0.066, 0.60, 0.835


class Backdrop(QWidget):
    """The window's central widget. Bars, side list and page lie on it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._level = HORIZON_MID
        self._cache: Optional[QPixmap] = None
        self._key = None

    def set_level(self, level: float):
        if LOOK == "horizon" and level != self._level:
            self._level = level
            self.update()

    def paintEvent(self, ev):              # noqa: N802
        if not LOOK:
            return
        # Smooth light without detail: half the resolution looks the same and needs a quarter of the memory.
        key = (self.size(), self._level)
        if key != self._key:
            self._key = key
            pm = QPixmap(max(1, self.width() // 2), max(1, self.height() // 2))
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing)
            p.scale(pm.width() / max(1, self.width()), pm.height() / max(1, self.height()))
            (self._horizon if LOOK == "horizon" else self._metal)(p)
            p.end()
            self._cache = pm
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setClipRect(ev.rect())
        p.drawPixmap(self.rect(), self._cache)
        p.end()

    def _horizon(self, p: QPainter):
        w, h = self.width(), self.height()
        level = self._level
        if level == HORIZON_HIGH and w < 1300:   # the arc would run through the page's title
            level = HORIZON_LOW
        p.fillRect(self.rect(), QColor(T["bg"]))
        edge = HORIZON_R * max(1.0, w / 1600)
        outer = edge * 1.215
        x = w * (0.81 if level == HORIZON_HIGH else 0.61)
        middle, inner = QPointF(x, h * level + edge), edge - 130
        # Only the lit ring gets the gradient's colour steps, or the light shows bands.
        g = QRadialGradient(middle, outer, middle, inner)
        for at, color in ((inner, "#02040a"), (edge - 70, "#04102b"), (edge - 22, "#0d3a8c"), (edge, "#3f8cff"),
                          (edge + 18, "#1a55c0"), (edge + 70, "#0c2e74"), (edge + 150, "#07183f"), (outer, T["bg"])):
            g.setColorAt((at - inner) / (outer - inner), QColor(color if at == outer else look_tint(color)))
        if level == HORIZON_LOW:       # pages with a lot of text: only a glow above the output bar
            p.setOpacity(0.55)
        p.fillRect(self.rect(), g)
        p.setBrush(Qt.NoBrush)
        for width, color, alpha in ((13, "#58a0ff", 48), (8, "#78b7ff", 80), (4.5, "#bedcff", 125), (2, "#f6faff", 180)):
            color = QColor(look_tint(color))
            color.setAlpha(alpha)
            p.setPen(QPen(color, width))
            p.drawEllipse(middle, edge, edge)

    def _metal(self, p: QPainter):
        g = QLinearGradient(0, 0, 0, self.height())
        for stop, color in ((0, "#dadedf"), (0.45, "#b9bdc0"), (1, "#aeb3b6")):
            g.setColorAt(stop, QColor(color))
        p.fillRect(self.rect(), g)


class Stage(QWidget):
    """The pane on the right. On "titanium" a black display let into the metal, with its dot grid."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._dots: Optional[QBrush] = None

    def paintEvent(self, ev):              # noqa: N802
        if LOOK != "titanium":
            return
        if self._dots is None:
            ratio = self.devicePixelRatioF()
            pm = QPixmap(round(9 * ratio), round(9 * ratio))
            pm.setDevicePixelRatio(ratio)
            pm.fill(QColor(T["bg"]))
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#20241c"))
            p.drawEllipse(QPointF(4.5, 4.5), 1, 1)
            p.end()
            self._dots = QBrush(pm)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setClipRect(ev.rect())
        p.setPen(QPen(QColor("#000000"), 1))
        p.setBrush(self._dots)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -1.5), 13, 13)
        p.setPen(QPen(QColor(255, 255, 255, 150), 1))                # light on the lower lip of the cut-out
        p.drawLine(QPointF(13, self.height() - 0.5), QPointF(self.width() - 13, self.height() - 0.5))
        p.end()


class Readout(QWidget):
    """The value of the open setting in dot-matrix digits, in the free space below its controls."""
    MIN_H = 150

    def __init__(self, area: QScrollArea):
        super().__init__(area.viewport())
        self._area, self._value = area, ""
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        # A resize or layout request arrives before the controls are laid out: measure them afterwards.
        self._later = QTimer(self, singleShot=True, interval=0)
        self._later.timeout.connect(self._place)
        area.viewport().installEventFilter(self)
        area.widget().installEventFilter(self)
        self.hide()

    def set_value(self, value: str):
        self._value = value
        self.update()
        self._later.start()

    def _place(self):
        layout = self._area.widget().layout()
        layout.activate()
        # From the layout, not the child widgets: those of the page before may still wait for their deletion.
        items = (layout.itemAt(i) for i in range(layout.count()))
        bottom = max((i.geometry().bottom() for i in items if i.spacerItem() is None), default=0)
        port = self._area.viewport()
        top = bottom + 24
        free = port.height() - top
        self.setGeometry(0, top, port.width(), max(0, free))
        self.setVisible(bool(self._value) and free >= self.MIN_H)

    def eventFilter(self, _obj, ev):       # noqa: N802
        if ev.type() in (QEvent.Resize, QEvent.LayoutRequest):
            self._later.start()
        return False

    def paintEvent(self, _ev):             # noqa: N802
        text = self._value
        f = QFont(T["title_font"])
        f.setPixelSize(100)
        wide = QFontMetricsF(f).horizontalAdvance(text) / 100
        if not wide:
            return
        f.setPixelSize(int(min(self.width() * 0.9 / wide, self.height() * 0.8, 190)))
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(f)
        p.setPen(QColor(T["accent"]))
        p.drawText(self.rect(), Qt.AlignCenter, text)
        p.end()


def attach_readout(area: QScrollArea) -> Optional[Readout]:
    return Readout(area) if LOOK == "titanium" else None


class TierGauge(QWidget):
    """ProtonDB tier as a gauge: five steps from borked to platinum."""
    TIERS = ("borked", "bronze", "silver", "gold", "platinum")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._step, self._color = 0, ""
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setFixedSize(QSize(112, 48) if LOOK == "titanium" else QSize(72, 72))

    def set_tier(self, tier: str, color: str = ""):
        """An unknown tier ("" or "native") hides the gauge."""
        self._step = self.TIERS.index(tier) + 1 if tier in self.TIERS else 0
        self._color = color
        self.setVisible(bool(self._step))
        self.update()

    def paintEvent(self, _ev):             # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if LOOK == "titanium":
            p.setPen(Qt.NoPen)
            for step in range(5):
                for x in range(2):
                    for y in range(6):
                        on = step < self._step and y <= step + 1
                        p.setBrush(QColor(T["accent"] if on else T["border"]))
                        p.drawEllipse(QPointF(4 + step * 24 + x * 8, 44 - y * 8), 2.7, 2.7)
        else:
            ring = QRectF(5, 5, 62, 62)
            p.setPen(QPen(QColor(255, 255, 255, 28), 7))
            p.drawEllipse(ring)
            p.setPen(QPen(QColor(self._color or T["accent"]), 7, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(ring, 90 * 16, -int(360 * 16 * self._step / 5))
            f = QFont(self.font())
            f.setPixelSize(15)
            f.setWeight(QFont.Bold)
            p.setFont(f)
            p.setPen(QColor(T["text"]))
            p.drawText(self.rect(), Qt.AlignCenter, f"{self._step} / 5")
        p.end()


# Line icons on a 24 x 24 grid: polylines, then circles (x, y, r).
_ICONS = {
    "drs": (((4, 7), (7, 7)), ((11, 7), (20, 7)), ((4, 12), (13, 12)), ((17, 12), (20, 12)), ((4, 17), (5, 17)),
            ((9, 17), (20, 17)), (9, 7, 2), (15, 12, 2), (7, 17, 2)),
    "arch": (((7, 7), (17, 7), (17, 17), (7, 17), (7, 7)), *(((x, a), (x, b)) for x in (10, 14) for a, b in ((3, 7), (17, 21))),
             *(((a, y), (b, y)) for y in (10, 14) for a, b in ((3, 7), (17, 21)))),
    "env": (((5, 7), (9, 12), (5, 17)), ((12, 17), (19, 17))),
    "games": (((8, 5), (19, 12), (8, 19), (8, 5)),),
    "profiles": (((12, 4), (20, 8), (12, 12), (4, 8), (12, 4)), ((4, 12), (12, 16), (20, 12)), ((4, 16), (12, 20), (20, 16))),
    "tools": (((14, 14), (20, 20)), ((9.5, 9.5), (4, 4)), ((4, 4), (4, 7), (7, 4), (4, 4)), ((18, 4), (4.5, 17.5), (6.5, 19.5), (20, 6), (18, 4))),
    "crash": (((12, 4), (21, 20), (3, 20), (12, 4)), ((12, 10), (12, 15)), ((12, 17.5), (12, 17.6))),
}


def icon_pixmap(name: str, color: str, size: int, ratio: float) -> QPixmap:
    pm = QPixmap(round(size * ratio), round(size * ratio))
    pm.setDevicePixelRatio(ratio)
    pm.fill(Qt.transparent)
    path = QPainterPath()
    for shape in _ICONS[name]:
        if isinstance(shape[0], tuple):
            path.moveTo(*shape[0])
            for point in shape[1:]:
                path.lineTo(*point)
        else:
            path.addEllipse(QPointF(shape[0], shape[1]), shape[2], shape[2])
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 24, size / 24)
    p.setPen(QPen(QColor(color), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawPath(path)
    p.end()
    return pm
