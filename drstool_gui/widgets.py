"""Small reusable widgets and style fragments: sidebar list delegate, elided labels, nav tabs,
empty states, shared QSS strings.
"""

import hashlib as _hl
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPropertyAnimation, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QFrame, QHBoxLayout, QLabel, QLayout, QListWidget, QListWidgetItem, QProgressBar,
    QPushButton,
    QSizePolicy, QStyle, QStyledItemDelegate, QVBoxLayout, QWidgetItem, QWidget,
)

from drstool_core.textmatch import hits

from .i18n import caps, tr
from .base import APP_TITLE
from .theme import _tc, animations_on, APPEARANCE, DENSITY_ROWS, LOOK, T, title_ss, tokens

if TYPE_CHECKING:
    from drstool_core.models import Setting


# ============================================================================
# Sidebar list delegate
# ----------------------------------------------------------------------------
# Draws every sidebar list (DRS settings, env vars, GPU archs, profiles) the
# same way: a quiet category header with a "N set" count, and item rows with
# a green dot + the current value previewed on the right. Replaces the old
# red "─── Cat ───" text headers and per-item foreground colors.
# ============================================================================

ROLE_KIND  = Qt.UserRole + 10   # "header" | "item" | "special"
ROLE_VALUE = Qt.UserRole + 11   # short value preview shown on the right
ROLE_SET   = Qt.UserRole + 12   # bool: item is part of the output
ROLE_COUNT = Qt.UserRole + 13   # header: how many of its items are set
ROLE_FAV = Qt.UserRole + 14     # bool: item is a favorite
ROLE_UNAVAIL = Qt.UserRole + 15  # str: why the system can't run it ("" = fine)


def draw_selection(p: QPainter, rect: QRect, radius: float) -> None:
    """Selected row of a look: a filled bar instead of a tint."""
    p.setPen(QPen(QColor(T["sel_line"]), 1))
    p.setBrush(QColor(T["sel_bg"]))
    p.drawRoundedRect(rect, radius, radius)


class SelectableSidebarList(QListWidget):
    """Selection changes open a page; a click on the current row reopens it.

    A mouse gesture that changes selection emits both Qt signals. Suppress
    only its second notification, never a later click or a keyboard action.
    """
    def mousePressEvent(self, event):
        self._mouse_selecting = True
        self._mouse_selection_changed = False
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        try:
            super().mouseReleaseEvent(event)
        finally:
            self._mouse_selecting = False
            self._mouse_selection_changed = False

    def note_selection_change(self):
        if getattr(self, "_mouse_selecting", False):
            self._mouse_selection_changed = True

    def should_reopen_clicked(self):
        return not (getattr(self, "_mouse_selecting", False)
                    and getattr(self, "_mouse_selection_changed", False))


class SidebarDelegate(QStyledItemDelegate):
    HEADER_H = 34
    ITEM_H = 30
    _palette = None
    _value_fonts: dict = {}          # point size -> (QFont, QFontMetrics) of the value chip

    def _colors(self, widget) -> tuple:
        """Tokens and accent for the list's place in the window (it never moves)."""
        if self._palette is None:
            t = tokens(widget)
            self._palette = (t, QColor(t["accent"]).getRgb()[:3])
        return self._palette

    def sizeHint(self, option, index):
        kind = index.data(ROLE_KIND)
        return QSize(0, self.HEADER_H if kind == "header" else self.ITEM_H)

    def paint(self, p: QPainter, option, index):
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = option.rect
        t, rgb = self._colors(option.widget)
        kind = index.data(ROLE_KIND) or "item"
        name = index.data(Qt.DisplayRole) or ""
        base_font = QFont(option.font)

        if kind == "header":
            f = QFont(base_font)
            f.setBold(True)
            f.setPointSizeF(max(7.0, base_font.pointSizeF() - 1.5))
            f.setLetterSpacing(QFont.AbsoluteSpacing, 1.2)
            name = caps(name)
            p.setFont(f)
            fm = QFontMetrics(f)
            text_rect = QRect(r.left() + 14, r.top() + 10, r.width() - 28, r.height() - 10)
            p.setPen(QColor(t["muted"]))
            p.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, name)
            x0 = text_rect.left() + fm.horizontalAdvance(name) + 12
            x1 = r.right() - 14
            cnt = index.data(ROLE_COUNT) or 0
            if cnt:
                badge = str(cnt)
                bw = max(18, fm.horizontalAdvance(badge) + 12)
                br = QRect(x1 - bw, text_rect.center().y() - 8, bw, 16)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(*rgb, 40))
                p.drawRoundedRect(br, 8, 8)
                p.setPen(QColor(t["accent_hi"]))
                p.drawText(br, Qt.AlignCenter, badge)
                x1 = br.left() - 8
            if x1 > x0:
                p.setPen(QPen(QColor(t["border"]), 1))
                y = text_rect.center().y() + 1
                p.drawLine(x0, y, x1, y)
            p.restore()
            return

        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        is_set = bool(index.data(ROLE_SET))
        card = r.adjusted(6, 1, -6, -1)

        if selected and LOOK:
            draw_selection(p, card, 8)
        elif selected:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(*rgb, 30))
            p.drawRoundedRect(card, 6, 6)
            p.setBrush(QColor(t["accent"]))
            p.drawRoundedRect(QRect(card.left(), card.top() + 6, 3, card.height() - 12), 1.5, 1.5)
        elif hovered:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(t["hover"]))
            p.drawRoundedRect(card, 6, 6)

        on = QColor(t["sel_text"]) if selected and LOOK else None        # text on a filled row
        if is_set:
            c = card.center().y()
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(*rgb, 55))
            p.drawEllipse(QRect(card.left() + 9, c - 5, 10, 10))
            p.setBrush(on or QColor(t["accent_hi"]))
            p.drawEllipse(QRect(card.left() + 11, c - 3, 6, 6))

        value = index.data(ROLE_VALUE) or ""
        pad_l = card.left() + 26
        avail = card.right() - 8 - pad_l
        val_w = 0
        if value:
            vsize = max(7.0, base_font.pointSizeF() - 1.5)
            cached = self._value_fonts.get(vsize)       # built once per size, not once per painted row
            if cached is None:
                vf = QFont()
                vf.setFamilies(["JetBrains Mono", "Fira Code", "DejaVu Sans Mono", "monospace"])
                vf.setStyleHint(QFont.Monospace)
                vf.setPointSizeF(vsize)
                cached = self._value_fonts[vsize] = (vf, QFontMetrics(vf))
            vf, vfm = cached
            max_val = int(avail * 0.45)
            shown = vfm.elidedText(value, Qt.ElideRight, max_val - 12)
            tw = vfm.horizontalAdvance(shown)
            val_w = tw + 12
            chip = QRect(card.right() - 6 - val_w, card.center().y() - 9, val_w, 18)
            p.setPen(Qt.NoPen)
            if is_set and on is None:
                p.setBrush(QColor(*rgb, 28))
                p.drawRoundedRect(chip, 5, 5)
            p.setFont(vf)
            p.setPen(on if on is not None else QColor(t["accent_hi"]) if is_set else QColor(t["faint"]))
            p.drawText(chip, Qt.AlignCenter, shown)

        fav = bool(index.data(ROLE_FAV))
        unavail = bool(index.data(ROLE_UNAVAIL))
        nf = QFont(base_font)
        if is_set or selected:
            nf.setWeight(QFont.DemiBold)
        if unavail:
            nf.setItalic(True)
        p.setFont(nf)
        nfm = QFontMetrics(nf)
        name_w = avail - (val_w + 10 if val_w else 0)
        if on is not None:
            color = on
        elif kind == "special":
            color = QColor(t["warn"])
        elif unavail and not is_set:
            color = QColor(t["faint"])
        elif is_set or selected:
            color = QColor(t["text"])
        else:
            color = QColor(t["text2"])
        text_x = pad_l
        if fav:
            p.setPen(QColor(_tc("#e8b84a")))
            p.drawText(QRect(pad_l, card.top(), 14, card.height()), Qt.AlignLeft | Qt.AlignVCenter, "\u2605")
            text_x += 16
            name_w -= 16
        shown_name = nfm.elidedText(name, Qt.ElideRight, max(0, name_w))
        flt = str(option.widget.property("filterText") or "") if option.widget is not None else ""
        for hit, n in hits(flt, shown_name) if flt else ():     # mark the parts of the name the filter matched
            x = text_x + nfm.horizontalAdvance(shown_name[:hit])
            w = nfm.horizontalAdvance(shown_name[hit:hit + n])
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(*rgb, 70))
            p.drawRoundedRect(QRect(x - 1, card.center().y() - 8, w + 2, 17), 3, 3)
        p.setPen(color)
        p.drawText(QRect(text_x, card.top(), max(0, name_w), card.height()),
                   Qt.AlignLeft | Qt.AlignVCenter, shown_name)
        p.restore()


SIDEBAR_LIST_QSS = f"""
QListWidget {{ background:{'transparent' if LOOK else T['bg']}; border:none; outline:none; }}
QListWidget::item {{ border:none; }}
"""


class ListEmptyHint(QWidget):
    """Centred note shown inside a list while it has no rows (filter without a match, no games
    found …) instead of a blank pane. Plain-text labels, so UXFilter translates the defaults."""

    def __init__(self, lw: QListWidget, title: str, sub: str = ""):
        super().__init__(lw.viewport())
        self._lw = lw
        self._rows = lw.count if hasattr(lw, "count") else lw.topLevelItemCount
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        glyph = QLabel("\u2315")
        glyph.setStyleSheet(f"color:{T['faint']}; font-size:22px; background:transparent;")
        self._title = QLabel()
        self._title.setStyleSheet(f"color:{T['text2']}; font-size:13px; font-weight:600; background:transparent;")
        self._sub = QLabel()
        self._sub.setStyleSheet(f"color:{T['muted']}; font-size:11px; background:transparent;")
        for lbl in (glyph, self._title, self._sub):
            lbl.setAlignment(Qt.AlignHCenter)
            lbl.setWordWrap(True)
            lay.addWidget(lbl)
        lay.addStretch(1)
        self.set_text(title, sub)
        m = lw.model()
        for sig in (m.rowsInserted, m.rowsRemoved, m.modelReset):
            sig.connect(self._on_rows)
        lw.viewport().installEventFilter(self)
        self._sync()

    def set_text(self, title: str, sub: str = ""):
        self._title.setText(title)
        self._sub.setText(sub)
        self._sub.setVisible(bool(sub))

    def refresh(self):
        """For rows changed while the list's signals were blocked."""
        self._sync()

    def _on_rows(self, *_):
        # once per inserted row: a rebuild adds more than a hundred of them
        if (self._rows() == 0) == self.isHidden():
            self._sync()

    def _sync(self, *_):
        vp = self._lw.viewport()
        self.setGeometry(16, 36, max(0, vp.width() - 32), max(0, vp.height() - 36))
        self.setVisible(self._rows() == 0)

    def eventFilter(self, obj, ev):           # noqa: N802
        if ev.type() == QEvent.Resize:
            self._sync()
        return False


def setup_sidebar_list(lw: QListWidget) -> None:
    """Shared look/behaviour for every delegate-drawn sidebar list."""
    lw.setItemDelegate(SidebarDelegate(lw))
    lw.setAlternatingRowColors(False)
    lw.setMouseTracking(True)
    lw.viewport().setAttribute(Qt.WA_Hover, True)
    lw.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    lw.setVerticalScrollMode(QListWidget.ScrollPerPixel)
    lw.setStyleSheet(SIDEBAR_LIST_QSS)
    lw.empty_hint = ListEmptyHint(lw, "Nothing matches", "Clear the filter or the chips above")


def make_header_item(text: str, count: int = 0) -> QListWidgetItem:
    item = QListWidgetItem(text)
    item.setFlags(Qt.NoItemFlags)
    item.setData(ROLE_KIND, "header")
    item.setData(ROLE_COUNT, count)
    return item


def make_list_item(text: str, key, is_set: bool = False, value: str = "",
                   kind: str = "item", fav: bool = False, unavail: str = "") -> QListWidgetItem:
    item = QListWidgetItem(text)
    item.setData(Qt.UserRole, key)
    item.setData(ROLE_KIND, kind)
    item.setData(ROLE_SET, is_set)
    item.setData(ROLE_VALUE, value)
    item.setData(ROLE_FAV, fav)
    item.setData(ROLE_UNAVAIL, unavail)
    if unavail:
        item.setToolTip(tr("Not supported here: ") + unavail)
    return item


def update_list_item(item: QListWidgetItem, header: QListWidgetItem, is_set: bool, value: str) -> None:
    was_set = item.data(ROLE_SET)
    if was_set != is_set:
        item.setData(ROLE_SET, is_set)
        header.setData(ROLE_COUNT, header.data(ROLE_COUNT) + (1 if is_set else -1))
    if item.data(ROLE_VALUE) != value:
        item.setData(ROLE_VALUE, value)


def _fmt_drs_value(setting: "Setting", raw: str) -> str:
    """Human label for a stored DRS value ('Latest', '4x', '0x3C' ...)."""
    if raw is None:
        return ""
    try:
        iv = int(raw, 16) if str(raw).lower().startswith("0x") else int(raw)
    except (TypeError, ValueError):
        return str(raw)
    for v in setting.values:
        try:
            if int(v.val, 16) == iv:
                return v.name
        except ValueError:
            pass
    for pr in setting.presets:
        try:
            if int(pr.val, 16) == iv:
                return pr.name
        except ValueError:
            pass
    if setting.type == "numeric":
        return str(iv)
    return str(raw)


# ============================================================================
# Small reusable widgets
# ============================================================================

class FitTitle(QLabel):
    """A page title on one line. The large title faces of a look get smaller before the text is cut off."""

    MIN_PX = 17

    def __init__(self, qss: str, px: int, parent=None):
        super().__init__(parent)
        self._qss, self._px, self._shown_px = qss, px, px
        self.setStyleSheet(qss)

    def minimumSizeHint(self):           # noqa: N802
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), 160), hint.height()) if LOOK else hint

    def setText(self, text: str):        # noqa: N802
        super().setText(text)
        self._fit()

    def resizeEvent(self, e):            # noqa: N802
        super().resizeEvent(e)
        self._fit()

    def _fit(self):
        if not LOOK or not self.text() or self.width() < 100:
            return
        self.ensurePolished()
        font = QFont(self.font())
        font.setPixelSize(self._px)
        need = QFontMetrics(font).horizontalAdvance(self.text()) + 4
        px = max(self.MIN_PX, min(self._px, int(self._px * self.width() / need)))
        if px != self._shown_px:
            self._shown_px = px
            self.setStyleSheet(self._qss + f"QLabel{{ font-size:{px}px; }}")


class ElidedLabel(QLabel):
    """
    QLabel that never widens the window: it elides its text to the space it
    is given and keeps the full text for tooltip / copy. Clicking it copies
    the full text (emits `copied`). Stylesheet boxes (border/padding) still
    render because painting is left to QLabel — only the shown text changes.
    """
    copied = Signal(str)

    def __init__(self, text: str = "", parent=None, elide=Qt.ElideRight):
        super().__init__(parent)
        self._full = ""
        self._elide = elide                # Qt.ElideMiddle for paths: keeps both ends readable
        self._copyable = True
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setText(text)

    def setText(self, text: str):          # noqa: N802
        self._full = text or ""
        self.setToolTip(self._full + (tr("\n\nClick to copy") if self._copyable and self._full else ""))
        self._refresh()

    def text(self) -> str:
        return self._full


    def _refresh(self):
        avail = max(20, self.width() - 22)
        shown = self.fontMetrics().elidedText(self._full, self._elide, avail)
        QLabel.setText(self, shown)

    def resizeEvent(self, e):             # noqa: N802
        super().resizeEvent(e)
        self._refresh()

    def minimumSizeHint(self):            # noqa: N802
        return QSize(40, super().minimumSizeHint().height())

    def sizeHint(self):                   # noqa: N802
        return QSize(120, super().sizeHint().height())

    def mousePressEvent(self, e):         # noqa: N802
        if self._copyable and e.button() == Qt.LeftButton and self._full:
            QApplication.clipboard().setText(self._full)
            self.copied.emit(self._full)
        super().mousePressEvent(e)


class BadgeElidedLabel(ElidedLabel):
    """ElidedLabel for header value badges: asks for its full text width but
    may shrink (eliding) when space runs out, instead of forcing the whole
    panel to be as wide as e.g. a 12-flag VKD3D_CONFIG string."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

    def setText(self, text: str):          # noqa: N802
        super().setText(text)
        self.updateGeometry()

    def sizeHint(self):                   # noqa: N802
        return QSize(self.fontMetrics().horizontalAdvance(self._full) + 26,
                     QLabel.sizeHint(self).height())


class NavTab(QPushButton):
    """Segmented top navigation: glyph + title + a small live badge."""

    def __init__(self, title: str, glyph: str = "", icon=None, parent=None):
        """`icon`: colour -> pixmap, drawn by a look in place of the glyph."""
        super().__init__(parent)
        self._icon = icon if LOOK else None
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self._compact = 0
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 12, 0)
        lay.setSpacing(7)
        self._glyph = QLabel(glyph)
        self._title = QLabel(title)
        self._badge = QLabel()
        for w in (self._glyph, self._title, self._badge):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._has_glyph = bool(glyph)
        self._glyph.setVisible(self._has_glyph)
        self._badge.setFixedHeight(17)
        lay.addWidget(self._glyph, 0, Qt.AlignVCenter)
        lay.addWidget(self._title, 0, Qt.AlignVCenter)
        lay.addWidget(self._badge, 0, Qt.AlignVCenter)
        lay.addStretch(1)
        self._badge.hide()
        self.setFixedHeight(32)
        if LOOK:
            self.setStyleSheet(f"""
QPushButton {{ background:{T['tab_bg']}; border:1px solid {T['tab_line']}; border-radius:8px; }}
QPushButton:hover {{ border-color:{T['border_hi']}; }}
QPushButton:checked {{ background:transparent; border-color:transparent; }}
""")
        else:
            self.setStyleSheet(f"""
QPushButton {{ background:transparent; border:1px solid transparent; border-radius:8px; }}
QPushButton:hover {{ background:{T['hover']}; }}
""")                                     # the checked pill is NavSegment's sliding indicator
        self.toggled.connect(self._restyle)
        self._restyle(False)
        self._fit()

    def set_badge(self, text: str):
        self._badge.setText(text)
        self._badge.setVisible(bool(text) and self._compact < 4)
        self._fit()

    def set_compact(self, level: int):
        """Narrow window, in steps. 1: titles without glyphs. 2: only the checked tab keeps its
        title, the others show glyph + badge. 3: no titles at all (the tooltip names the tab).
        4: no badges either."""
        if level != self._compact:
            self._compact = level
            self._apply_compact()

    def _apply_compact(self):
        level = self._compact
        self._glyph.setVisible(self._has_glyph and level != 1)
        self._title.setVisible(level <= 1 or (level == 2 and self.isChecked()))
        self._badge.setVisible(bool(self._badge.text()) and level < 4)
        self._fit()

    def _fit(self):
        """Labels get their final (bold) font from a stylesheet only once
        polished, so the layout's hint can be too small; size from metrics."""
        f = QFont(self.font())
        f.setPixelSize(12)
        f.setWeight(QFont.DemiBold)
        glyph, badge = (23, 19) if LOOK else (24, 31)         # with the spacing before them
        w = 26 if LOOK else 28
        if not self._title.isHidden():
            w += QFontMetrics(f).horizontalAdvance(self._title.text()) + 6
        if not self._glyph.isHidden():
            w += glyph
        if not self._badge.isHidden():
            fb = QFont(f)
            fb.setPixelSize(10)
            fb.setFamilies(["JetBrains Mono", "Fira Code", "DejaVu Sans Mono"])
            fb.setWeight(QFont.ExtraBold)
            w += badge + QFontMetrics(fb).horizontalAdvance(self._badge.text())
        self.setMinimumWidth(w)
        self.updateGeometry()

    def sizeHint(self):                   # noqa: N802
        return self.layout().sizeHint().expandedTo(QSize(self.minimumWidth(), 32))

    def minimumSizeHint(self):            # noqa: N802
        return self.sizeHint()

    def _restyle(self, checked: bool):
        if self._compact == 2:
            self._apply_compact()
        if LOOK:
            self._restyle_look(checked)
            return
        self._glyph.setStyleSheet(
            f"color:{T['accent_hi'] if checked else T['faint']}; font-size:13px; background:transparent;")
        self._title.setStyleSheet(
            f"color:{T['text'] if checked else T['muted']}; font-size:12px; font-weight:600;"
            " background:transparent;")
        self._badge.setStyleSheet(
            f"color:{'#0a0f02' if checked else T['text2']};"
            f" background:{T['accent'] if checked else T['raised']};"
            " border-radius:8px; padding:0 6px; font-size:10px; font-weight:800;"
            f" font-family:{T['mono']};")


    def _restyle_look(self, checked: bool):
        color = T["tab_on"] if checked else tokens(self)["text2"]
        if self._icon is not None:
            self._glyph.setPixmap(self._icon(color, self.devicePixelRatioF()))
        self._title.setStyleSheet(f"color:{T['tab_on'] if checked else T['text2']}; font-size:12px; font-weight:600;"
                                  " background:transparent;")
        self._badge.setStyleSheet(
            f"color:{T['badge_on'] if checked else T['text2']};"
            f" background:{T['badge_on_bg'] if checked else T['badge_bg']};"
            " border-radius: 8px; padding:0 6px; font-size:10px; font-weight:800;"
            f" font-family:{T['mono']};")


class NavSegment(QFrame):
    """The segmented container of the top NavTabs. Draws the selection pill itself and slides
    it to the newly checked tab instead of the pill jumping."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("navSeg")
        self.setStyleSheet("#navSeg { background:transparent; border:none; }" if LOOK else
                           f"#navSeg {{ background:{T['sunken']}; border:1px solid {T['border']};"
                           " border-radius:10px; }")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(4 if LOOK else 2)
        self._tabs = []
        # Top-level tabs are mutually exclusive. Without a button group a click
        # briefly leaves the previous tab checked too; _place() would then find
        # the old tab first and draw the indicator in the wrong place.
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._pill = QFrame(self)
        self._pill.setObjectName("navPill")
        self._pill.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._pill.setStyleSheet(
            f"#navPill {{ background:{T['pill_bg']}; border:1px solid {T['pill_line']}; border-radius:8px; }}" if LOOK else
            f"#navPill {{ background:{T['overlay']}; border:1px solid {T['border_hi']};"
            f" border-bottom:2px solid {T['accent']}; border-radius:8px; }}")
        self._pill.hide()
        self._anim = QPropertyAnimation(self._pill, b"geometry", self)
        self._anim.setDuration(190)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)

    def set_compact(self, level: int):
        for t in self._tabs:
            t.set_compact(level)

    def add_tab(self, tab: "NavTab"):
        self._tabs.append(tab)
        self._group.addButton(tab)
        self.layout().addWidget(tab)
        tab.toggled.connect(lambda on: on and self._place(True))
        tab.installEventFilter(self)

    def _place(self, animate: bool):
        tab = self._group.checkedButton()
        if tab is None:
            self._pill.hide()
            return
        self._pill.lower()
        target = tab.geometry()
        self._anim.stop()
        if animate and animations_on() and self._pill.isVisible() and self.isVisible():
            self._anim.setStartValue(self._pill.geometry())
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._pill.setGeometry(target)
        self._pill.show()

    def eventFilter(self, obj, ev):           # noqa: N802
        # A badge appearing or the window resizing moves the tabs: follow without animating.
        if ev.type() in (QEvent.Move, QEvent.Resize) and obj.isChecked():
            if self._anim.state() != QPropertyAnimation.Running:
                self._place(False)
            else:
                self._anim.setEndValue(obj.geometry())
        return False


class BrandMark(QWidget):
    """App logo: a green tile with a stylised frametime trace + wordmark."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._compact = False
        self.setFixedSize(150, 34)
        self.setToolTip(APP_TITLE)

    def set_compact(self, on: bool):
        if on != self._compact:
            self._compact = on
            self.setFixedSize(30 if on else 150, 34)
            self.update()

    def paintEvent(self, _e):             # noqa: N802
        from PySide6.QtGui import QLinearGradient, QPainterPath
        t = tokens(self)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        tile = QRect(0, 3, 28, 28)
        g = QLinearGradient(0, 3, 28, 31)
        first, second, ink = T["brand"] if LOOK else (_tc("#9be12a"), _tc("#4f8a00"), _tc("#0b1300"))
        g.setColorAt(0, QColor(first))
        g.setColorAt(1, QColor(second))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawRoundedRect(tile, *((14, 14) if LOOK == "titanium" else (8, 8) if LOOK else (7, 7)))
        path = QPainterPath()
        pts = [(5, 22), (9, 22), (11, 13), (14, 25), (17, 9), (20, 20), (23, 20)]
        path.moveTo(*pts[0])
        for x, y in pts[1:]:
            path.lineTo(x, y)
        pen = QPen(QColor(ink), 2.2)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        if self._compact:
            p.end()
            return
        f = QFont(self.font())
        f.setPointSizeF(12)
        f.setWeight(QFont.Bold)
        p.setFont(f)
        p.setPen(QColor(t["text"]))
        p.drawText(QRect(38, 2, 120, 18), Qt.AlignLeft | Qt.AlignVCenter, "DRSTool")
        f2 = QFont(self.font())
        f2.setPointSizeF(7.5)
        f2.setLetterSpacing(QFont.AbsoluteSpacing, 0.8)
        p.setFont(f2)
        p.setPen(QColor(t["muted"]))
        p.drawText(QRect(38, 19, 120, 14), Qt.AlignLeft | Qt.AlignVCenter, "DXVK-NVAPI · DRS")
        p.end()


class _ActionCard(QPushButton):
    """Quick-action tile of the empty state: glyph, label and its shortcut as a keycap."""

    def __init__(self, glyph: str, label: str, key: str, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumWidth(112)                 # four of them still fit the smallest window
        self.setMaximumWidth(168)
        self.setAccessibleName(label)
        self.setStyleSheet(
            # the height has to be set here: APP_QSS gives every QPushButton a min-height
            f"QPushButton{{background:{T['surface']};border:1px solid {T['border']};border-radius:10px;"
            "min-height:76px;max-height:76px;padding:0;}"
            f"QPushButton:hover{{background:{T['raised']};border-color:{T['accent_dim']};}}"
            f"QPushButton:pressed{{background:{T['hover']};}}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 10, 10)
        lay.setSpacing(4)
        top = QHBoxLayout()
        g = QLabel(glyph)
        g.setStyleSheet(f"color:{T['accent']}; font-size:16px; background:transparent;")
        k = QLabel(key)
        k.setStyleSheet(
            f"color:{T['text2']}; background:{T['raised']}; border:1px solid {T['border_hi']};"
            f" border-bottom:2px solid {T['border_hi']}; border-radius:4px; padding:0 5px;"
            f" font-family:{T['mono']}; font-size:10px;")
        top.addWidget(g)
        top.addStretch(1)
        top.addWidget(k)
        lay.addLayout(top)
        lay.addStretch(1)
        t = QLabel(label)
        t.setWordWrap(True)
        t.setStyleSheet(f"color:{T['text']}; font-size:12px; font-weight:600; background:transparent;")
        lay.addWidget(t)
        for w in (g, k, t):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)

    def sizeHint(self):                   # noqa: N802
        return QSize(168, 78)


class EmptyState(QWidget):
    """Centered placeholder: big accent-tinted glyph tile, title, hint and quick-action cards.
    A card emits `action` with its id; the main window runs it."""
    action = Signal(str)

    ACTIONS = (("palette", "\u2315", "Search everything", "Ctrl+K"),
               ("filter", "\u2261", "Filter this list", "Ctrl+F"),
               ("import", "\u21e9", "Import a launch line", "Ctrl+Shift+V"),
               ("recipes", "\u2726", "Browse recipes", "Ctrl+R"))

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.addStretch(1)
        self._glyph = QLabel()
        self._glyph.setAlignment(Qt.AlignCenter)
        self._glyph.setFixedSize(64, 64)
        self._glyph.setStyleSheet(
            f"background:{T['accent_bg']}; border:1px solid {T['accent_dim']}; border-radius:16px;"
            f" color:{T['accent_hi']}; font-size:26px;")
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self._glyph)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addSpacing(14)
        self._title = QLabel()
        self._title.setAlignment(Qt.AlignCenter)
        self._title.setStyleSheet(f"color:{T['text']}; {title_ss(17, role='sub')} background:transparent;")
        outer.addWidget(self._title)
        self._hint = QLabel()
        self._hint.setAlignment(Qt.AlignCenter)
        self._hint.setWordWrap(True)
        self._hint.setStyleSheet(f"color:{T['muted']}; font-size:12px; background:transparent;")
        outer.addWidget(self._hint)
        outer.addSpacing(22)
        cards = QHBoxLayout()
        cards.setSpacing(10)
        cards.addStretch(1)
        self._cards = {}
        self._card_group = QButtonGroup(self)
        self._card_group.idClicked.connect(self._emit_card_action)
        for index, (key, glyph, label, shortcut) in enumerate(self.ACTIONS):
            c = _ActionCard(glyph, label, shortcut)      # plain QLabel text: UXFilter translates it
            self._card_group.addButton(c, index)
            cards.addWidget(c)
            self._cards[key] = c
        cards.addStretch(1)
        outer.addLayout(cards)
        outer.addStretch(2)
        self.set_content("◆", "", "")

    def _emit_card_action(self, index: int):
        self.action.emit(self.ACTIONS[index][0])

    def set_content(self, glyph: str, title: str, hint: str):
        self._glyph.setText(glyph)
        self._title.setText(title)
        self._title.setVisible(bool(title))
        self._hint.setText(hint)

    def set_action_visible(self, key: str, on: bool):
        self._cards[key].setVisible(on)

    # Old code called setText()/text() on the QLabel placeholder.
    def setText(self, text: str):         # noqa: N802
        lines = (text or "").split("\n", 1)
        self.set_content(self._glyph.text(), lines[0], lines[1] if len(lines) > 1 else "")


class _NoScrollFilter(QObject):
    """Event filter that swallows wheel events so QComboBox/QSpinBox inside
    a QScrollArea don't change value when the user scrolls the page.
    Install with widget.installEventFilter(_NO_SCROLL_FILTER)."""

    def eventFilter(self, obj, event):          # noqa: N802
        if event.type() == QEvent.Wheel:
            # Let the scroll area (or any ancestor) handle the scroll instead
            event.ignore()
            return True
        return False


# Singleton — one instance shared across all widgets that need it.
_NO_SCROLL_FILTER = _NoScrollFilter()


def set_progress(bar: QProgressBar, value: int) -> None:
    """QProgressBar.setValue() repaints at once and waits for it, which made a fast scan spend its
    time painting. With updates off for the call, Qt draws the bar with the next frame instead."""
    if value == bar.value():
        return
    bar.setUpdatesEnabled(False)
    bar.setValue(value)
    bar.setUpdatesEnabled(True)


def _set_layout_enabled(layout, enabled: bool, skip: int = 0) -> None:
    """Enable/disable every widget in a layout tree, leaving the first `skip` items alone."""
    for i in range(layout.count()):
        if i < skip:
            continue
        it = layout.itemAt(i)
        if it is None:
            continue
        w = it.widget()
        if w is not None:
            w.setEnabled(enabled)
        elif it.layout() is not None:
            _set_layout_enabled(it.layout(), enabled)


_LAUNCHER_QSS = (f"QListWidget{{background:{T['surface']};border:1px solid {T['border']};"
                 f"border-radius:4px;color:{T['text2']};font-size:12px;}}"
                 f"QListWidget::item{{padding:3px 6px;}}"
                 f"QListWidget::item:selected{{background:rgba(118,185,0,0.18);color:{T['text']};}}")
_MONO_BOX_QSS = (f"QPlainTextEdit{{background:{T['bg']};border:1px solid {T['border_hi']};"
                 f"border-radius:4px;color:{T['text']};font-family:{T['mono']};font-size:12px;"
                 "padding:4px 6px;}")


def _pack2_table_ss() -> str:
    return (f"QTableWidget,QTreeWidget{{background:{T['surface']};border:1px solid {T['border']};"
            f"color:{T['text2']};gridline-color:{T['border']};}}"
            f"QHeaderView::section{{background:{T['raised']};color:{T['muted']};border:none;padding:4px;}}"
            f"QTreeWidget::item:selected,QTableWidget::item:selected{{background:rgba(118,185,0,0.20);"
            f"color:{T['text']};}}")


def _pack2_title(text: str, sub: str = "") -> QWidget:
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(2)
    t = QLabel(tr(text))
    t.setStyleSheet(f"color:{T['text']}; font-size:15px; font-weight:700;")
    v.addWidget(t)
    if sub:
        d = QLabel(tr(sub))
        d.setWordWrap(True)
        d.setStyleSheet(f"color:{T['muted']}; font-size:12px;")
        v.addWidget(d)
    return w


# ============================================================================
# Shared helpers for the Extra Tools and sync pages
# ============================================================================


def _table_qss() -> str:
    return (f"QTableWidget{{background:{T['surface']};border:1px solid {T['border']};color:{T['text2']};"
            f"gridline-color:{T['border']};}}QHeaderView::section{{background:{T['raised']};"
            f"color:{T['muted']};border:none;padding:4px;}}")


def _title_label(text: str) -> QLabel:
    t = QLabel(tr(text))
    t.setStyleSheet(f"color:{T['text']}; font-size:15px; font-weight:700;")
    return t


def _desc_label(text: str) -> QLabel:
    d = QLabel(text)
    d.setWordWrap(True)
    d.setStyleSheet(f"color:{T['muted']}; font-size:12px;")
    return d


_LINEEDIT_QSS = (f"QLineEdit{{background:{T['surface']};border:1px solid {T['border']};"
                 f"color:{T['text']};padding:3px 8px;border-radius:4px;min-height:26px;"
                 f"font-family:{T['mono']};}}")
_COMBO_QSS = (f"QComboBox{{background:{T['surface']};border:1px solid {T['border']};"
              f"color:{T['text']};padding:3px 8px;border-radius:4px;min-height:26px;}}"
              f"QComboBox QAbstractItemView{{background:{T['surface']};color:{T['text']};}}")


def _slugify(s: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", s.strip()).strip("-.")
    return s[:60] or "game"


def _xdg(var: str, default: str) -> Path:
    return Path(os.environ.get(var) or (Path.home() / default))


def _file_sha(path: Path) -> str:
    try:
        with path.open("rb") as f:
            return _hl.file_digest(f, "sha1").hexdigest()
    except OSError:
        return ""



class FlowLayout(QLayout):
    """A row of buttons / checkboxes that wraps onto the next line instead of overflowing.

    The window's minimum width (980 px) is smaller than several tool pages' button rows; in a
    QHBoxLayout those buttons were squeezed below their text ("ancel scar") or pushed past the
    right edge of the page. Items keep their size hint; `add_stretch()` pushes every item added
    after it to the right end of its line (the QHBoxLayout addStretch idiom).
    """

    def __init__(self, parent=None, spacing: int = 6):
        super().__init__(parent)
        self._items: list = []
        self._right_from: int | None = None
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)

    # QLayout API
    def addItem(self, item):                       # noqa: N802
        self._items.append(item)

    def insertWidget(self, index: int, w: QWidget):  # noqa: N802
        self.addChildWidget(w)
        self._items.insert(max(0, min(index, len(self._items))), QWidgetItem(w))
        if self._right_from is not None and index <= self._right_from:
            self._right_from += 1
        self.invalidate()

    def add_stretch(self):
        self._right_from = len(self._items)

    def count(self):
        return len(self._items)

    def itemAt(self, i):                           # noqa: N802
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):                           # noqa: N802
        if not 0 <= i < len(self._items):
            return None
        if self._right_from is not None and i < self._right_from:
            self._right_from -= 1
        return self._items.pop(i)

    def expandingDirections(self):                 # noqa: N802
        return Qt.Orientations(0)

    def hasHeightForWidth(self):                   # noqa: N802
        return True

    def heightForWidth(self, width):               # noqa: N802
        return self._place(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect):                   # noqa: N802
        super().setGeometry(rect)
        self._place(rect, apply=True)

    def sizeHint(self):                            # noqa: N802
        vis = [it.sizeHint() for it in self._items if not it.isEmpty()]
        m = self.contentsMargins()
        w = sum(s.width() for s in vis) + self.spacing() * max(0, len(vis) - 1)
        h = max((s.height() for s in vis), default=0)
        return QSize(w + m.left() + m.right(), h + m.top() + m.bottom())

    def minimumSize(self):                         # noqa: N802
        size = QSize()
        for it in self._items:
            if not it.isEmpty():
                size = size.expandedTo(it.minimumSize().expandedTo(it.sizeHint()))
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _place(self, rect, apply: bool) -> int:
        m = self.contentsMargins()
        r = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        sp = self.spacing()
        lines, line, line_w = [], [], 0
        for idx, it in enumerate(self._items):
            if it.isEmpty():
                continue
            w = it.sizeHint().width()
            if line and line_w + sp + w > r.width():
                lines.append(line)
                line, line_w = [], 0
            line_w += (sp if line else 0) + w
            line.append((idx, it))
        if line:
            lines.append(line)
        y = r.y()
        for ln in lines:
            h = max(it.sizeHint().height() for _, it in ln)
            if apply:
                left = [it for i, it in ln if self._right_from is None or i < self._right_from]
                right = [it for i, it in ln if self._right_from is not None and i >= self._right_from]
                x = r.x()
                for it in left:
                    sh = it.sizeHint()
                    it.setGeometry(QRect(x, y + (h - sh.height()) // 2, sh.width(), sh.height()))
                    x += sh.width() + sp
                x = r.right() + 1
                for it in reversed(right):
                    sh = it.sizeHint()
                    x -= sh.width()
                    it.setGeometry(QRect(x, y + (h - sh.height()) // 2, sh.width(), sh.height()))
                    x -= sp
            y += h + sp
        return y - sp - r.y() + m.top() + m.bottom() if lines else m.top() + m.bottom()

# Row density (Appearance dialog). The classes above are already defined here.
SidebarDelegate.ITEM_H, SidebarDelegate.HEADER_H = DENSITY_ROWS[APPEARANCE["density"]][:2]
