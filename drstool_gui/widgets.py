"""Small reusable widgets and style fragments: sidebar list delegate, elided labels, nav tabs,
empty states, shared QSS strings.
"""

import hashlib as _hl
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPropertyAnimation, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QFrame, QHBoxLayout, QLabel, QLayout, QListWidget, QListWidgetItem, QPushButton,
    QSizePolicy, QStyle, QStyledItemDelegate, QVBoxLayout, QWidgetItem, QWidget,
)

from .i18n import tr
from .base import APP_TITLE
from .icons import ICONS, paint_icon, pixmap
from .theme import (
    ACCENT_RGB, animations_on, APPEARANCE, BODY_SS, btn_ss, DENSITY_ROWS, HEADING_SS, HINT_SS,
    LABEL_SS, T, TITLE_SS,
)

if TYPE_CHECKING:
    from drstool_core.models import Setting


# ============================================================================
# Sidebar list delegate
# ----------------------------------------------------------------------------
# Draws every sidebar list (DRS settings, env vars, GPU archs, profiles) the
# same way: a quiet category header with the number of set items, and item rows
# with an accent dot + the current value on the right when they are set.
# ============================================================================

ROLE_KIND  = Qt.UserRole + 10   # "header" | "item" | "special"
ROLE_VALUE = Qt.UserRole + 11   # short value preview shown on the right
ROLE_SET   = Qt.UserRole + 12   # bool: item is part of the output
ROLE_COUNT = Qt.UserRole + 13   # header: how many of its items are set
ROLE_FAV = Qt.UserRole + 14     # bool: item is a favorite
ROLE_UNAVAIL = Qt.UserRole + 15  # str: why the system can't run it ("" = fine)


class SidebarDelegate(QStyledItemDelegate):
    HEADER_H = 36
    ITEM_H = 30

    def sizeHint(self, option, index):
        kind = index.data(ROLE_KIND)
        return QSize(0, self.HEADER_H if kind == "header" else self.ITEM_H)

    @staticmethod
    def paint_row(p: QPainter, option) -> QRect:
        """Selected / hovered background of one row; returns the rounded card's rect."""
        card = option.rect.adjusted(6, 1, -6, -1)
        selected = bool(option.state & QStyle.State_Selected)
        if selected or option.state & QStyle.State_MouseOver:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T["hover"] if selected else T["raised"]))
            p.drawRoundedRect(card, 6, 6)
        return card

    def paint_header(self, p: QPainter, option, index) -> None:
        r = option.rect
        f = QFont(option.font)
        f.setWeight(QFont.DemiBold)
        f.setPointSizeF(max(8.0, f.pointSizeF() - 0.5))
        p.setFont(f)
        text = QRect(r.left() + 14, r.top() + 10, r.width() - 28, r.height() - 12)
        p.setPen(QColor(T["muted"]))
        p.drawText(text, Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(f).elidedText(index.data(Qt.DisplayRole) or "", Qt.ElideRight, text.width() - 30))
        cnt = index.data(ROLE_COUNT) or 0
        if cnt:
            p.setPen(QColor(T["ok"]))
            p.drawText(text, Qt.AlignRight | Qt.AlignVCenter, str(cnt))

    def paint(self, p: QPainter, option, index):
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        kind = index.data(ROLE_KIND) or "item"
        if kind == "header":
            self.paint_header(p, option, index)
            p.restore()
            return
        name = index.data(Qt.DisplayRole) or ""
        base_font = QFont(option.font)
        selected = bool(option.state & QStyle.State_Selected)
        is_set = bool(index.data(ROLE_SET))
        card = self.paint_row(p, option)

        if is_set:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T["accent"]))
            p.drawEllipse(QRect(card.left() + 9, card.center().y() - 2, 6, 6))

        value = index.data(ROLE_VALUE) or ""
        pad_l = card.left() + 24
        avail = card.right() - 10 - pad_l
        val_w = 0
        if value:
            vf = QFont(base_font)
            vf.setPointSizeF(max(7.5, base_font.pointSizeF() - 0.5))
            vfm = QFontMetrics(vf)
            shown = vfm.elidedText(value, Qt.ElideRight, int(avail * 0.45))
            val_w = vfm.horizontalAdvance(shown)
            p.setFont(vf)
            p.setPen(QColor(T["ok"] if is_set else T["muted"]))
            p.drawText(QRect(card.right() - 10 - val_w, card.top(), val_w + 1, card.height()),
                       Qt.AlignLeft | Qt.AlignVCenter, shown)

        fav = bool(index.data(ROLE_FAV))
        unavail = bool(index.data(ROLE_UNAVAIL))
        nf = QFont(base_font)
        if unavail:
            nf.setItalic(True)
        p.setFont(nf)
        nfm = QFontMetrics(nf)
        name_w = avail - (val_w + 12 if val_w else 0)
        if unavail and not is_set:
            color = QColor(T["faint"])
        elif is_set or selected or kind == "special":
            color = QColor(T["text"])
        else:
            color = QColor(T["text2"])
        text_x = pad_l
        if fav:
            p.setPen(QColor(T["warn"]))
            p.drawText(QRect(pad_l, card.top(), 14, card.height()), Qt.AlignLeft | Qt.AlignVCenter, "\u2605")
            text_x += 16
            name_w -= 16
        shown_name = nfm.elidedText(name, Qt.ElideRight, max(0, name_w))
        flt = str(option.widget.property("filterText") or "") if option.widget is not None else ""
        hit = shown_name.casefold().find(flt.casefold()) if flt else -1
        if hit >= 0:                       # mark the part of the name the filter matched
            x = text_x + nfm.horizontalAdvance(shown_name[:hit])
            w = nfm.horizontalAdvance(shown_name[hit:hit + len(flt)])
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(*ACCENT_RGB, 70))
            p.drawRoundedRect(QRect(x - 1, card.center().y() - 8, w + 2, 17), 3, 3)
        p.setPen(color)
        p.drawText(QRect(text_x, card.top(), max(0, name_w), card.height()),
                   Qt.AlignLeft | Qt.AlignVCenter, shown_name)
        p.restore()


SIDEBAR_LIST_QSS = """
QListWidget { background:transparent; border:none; border-radius:0; }
QListWidget::item { border:none; padding:0; }
"""


class ListEmptyHint(QWidget):
    """Centred note shown inside a list while it has no rows (filter without a match, no games
    found …) instead of a blank pane. Plain-text labels, so UXFilter translates the defaults."""

    def __init__(self, lw: QListWidget, title: str, sub: str = ""):
        super().__init__(lw.viewport())
        self._lw = lw
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        glyph = QLabel()
        glyph.setPixmap(pixmap("search", T["faint"], 22))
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

    def _on_rows(self, *_):
        # once per inserted row: a rebuild adds more than a hundred of them
        if (self._lw.count() == 0) == self.isHidden():
            self._sync()

    def _sync(self, *_):
        vp = self._lw.viewport()
        self.setGeometry(16, 36, max(0, vp.width() - 32), max(0, vp.height() - 36))
        self.setVisible(self._lw.count() == 0)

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
    """One entry of the main navigation: icon, title and a small live count.

    Compact (narrow window): icon only. The tooltip names the tab and a dot stands for the count."""

    def __init__(self, title: str, icon: str = "", parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self._compact = False
        self._icon = icon if icon in ICONS else "dot"
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 10, 0)
        lay.setSpacing(10)
        self._glyph = QLabel()
        self._glyph.setFixedSize(18, 18)
        self._title = QLabel(title)
        self._badge = QLabel()
        for w in (self._glyph, self._title, self._badge):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
        lay.addWidget(self._glyph, 0, Qt.AlignVCenter)
        lay.addWidget(self._title, 1, Qt.AlignVCenter)
        lay.addWidget(self._badge, 0, Qt.AlignVCenter)
        self._badge.hide()
        self._badge.setStyleSheet(f"color:{T['muted']}; font-size:11px; background:transparent;")
        self.setFixedHeight(34)
        # the checked background is NavRail's sliding marker
        self.setStyleSheet(f"""
QPushButton {{ background:transparent; border:1px solid transparent; border-radius:6px; padding:0;
    min-height:32px; max-height:32px; }}
QPushButton:hover:!checked {{ background:{T['raised']}; }}
QPushButton:focus {{ border-color:{T['border_hi']}; }}
""")
        self.toggled.connect(self._restyle)
        self._restyle(False)

    def set_badge(self, text: str):
        self._badge.setText(text)
        self._badge.setVisible(bool(text) and not self._compact)
        self.update()

    def set_compact(self, on: bool):
        self._compact = on
        self._title.setVisible(not on)
        self._badge.setVisible(bool(self._badge.text()) and not on)

    def _restyle(self, checked: bool):
        self._glyph.setPixmap(pixmap(self._icon, T["accent"] if checked else T["muted"], 18))
        self._title.setStyleSheet(
            f"color:{T['text'] if checked else T['text2']}; font-size:13px; font-weight:{600 if checked else 400};"
            " background:transparent;")

    def paintEvent(self, e):              # noqa: N802
        super().paintEvent(e)
        if self._compact and self._badge.text():
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T["accent"]))
            p.drawEllipse(QRect(self.width() - 13, 7, 5, 5))
            p.end()


class NavRail(QFrame):
    """The main navigation down the left edge. Draws the selection marker itself and slides it to
    the newly checked tab instead of the marker jumping."""
    WIDTH, COMPACT_WIDTH = 212, 58

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("navRail")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(f"#navRail {{ background:{T['bg']}; border-right:1px solid {T['border']}; }}")
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(8, 10, 8, 10)
        self._lay.setSpacing(2)
        self._lay.addStretch(1)
        self._tabs = []
        self._compact = False
        # Top-level tabs are mutually exclusive. Without a button group a click
        # briefly leaves the previous tab checked too; _place() would then find
        # the old tab first and draw the indicator in the wrong place.
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._pill = QFrame(self)
        self._pill.setObjectName("navPill")
        self._pill.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._pill.setStyleSheet(f"#navPill {{ background:{T['hover']}; border-radius:6px; }}")
        self._pill.hide()
        self._anim = QPropertyAnimation(self._pill, b"geometry", self)
        self._anim.setDuration(160)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.setFixedWidth(self.WIDTH)

    def set_compact(self, on: bool):
        if on == self._compact:
            return
        self._compact = on
        for t in self._tabs:
            t.set_compact(on)
        self.setFixedWidth(self.COMPACT_WIDTH if on else self.WIDTH)

    def add_tab(self, tab: "NavTab", gap: int = 0):
        """gap: extra space above the tab, to set a group apart."""
        at = self._lay.count() - 1                    # before the stretch
        if gap:
            self._lay.insertSpacing(at, gap)
            at += 1
        self._tabs.append(tab)
        self._group.addButton(tab)
        self._lay.insertWidget(at, tab)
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
        # The rail changing width moves the tabs: follow without animating.
        if ev.type() in (QEvent.Move, QEvent.Resize) and obj.isChecked():
            if self._anim.state() != QPropertyAnimation.Running:
                self._place(False)
            else:
                self._anim.setEndValue(obj.geometry())
        return False


class BrandMark(QWidget):
    """App logo: an accent tile with a stylised frametime trace + the name."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._compact = False
        self.setFixedSize(130, 26)
        self.setToolTip(APP_TITLE)

    def set_compact(self, on: bool):
        if on != self._compact:
            self._compact = on
            self.setFixedSize(26 if on else 130, 26)
            self.update()

    def paintEvent(self, _e):             # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T["accent"]))
        p.drawRoundedRect(QRect(0, 0, 26, 26), 6, 6)
        paint_icon(p, "pulse", QRect(4, 4, 18, 18), T["on_accent"], 2.4)
        if not self._compact:
            f = QFont(self.font())
            f.setPointSizeF(11)
            f.setWeight(QFont.DemiBold)
            p.setFont(f)
            p.setPen(QColor(T["text"]))
            p.drawText(QRect(36, 0, 94, 26), Qt.AlignLeft | Qt.AlignVCenter, "DRSTool")
        p.end()


class SearchButton(QPushButton):
    """Opens the command palette; looks like the search field it leads to."""

    def __init__(self, text: str, key: str, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(text)
        self.setToolTip(f"{text}  ({key})")
        self.setFixedHeight(30)
        self.setMinimumWidth(110)
        self.setMaximumWidth(380)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setStyleSheet(
            f"QPushButton{{background:{T['sunken']};border:1px solid {T['border_hi']};border-radius:6px;padding:0;}}"
            f"QPushButton:hover,QPushButton:focus{{border-color:{T['scroll']};}}")
        self._text, self._key = text, key

    def sizeHint(self):                   # noqa: N802
        return QSize(380, 30)

    def paintEvent(self, e):              # noqa: N802
        super().paintEvent(e)
        p = QPainter(self)
        r = self.rect()
        paint_icon(p, "search", QRect(9, r.center().y() - 7, 15, 15), T["muted"], 2.0)
        f = QFont(self.font())
        f.setPixelSize(12)
        p.setFont(f)
        fm = QFontMetrics(f)
        p.setPen(QColor(T["muted"]))
        kw = fm.horizontalAdvance(self._key) if r.width() > 200 else 0
        if kw:
            p.drawText(r.adjusted(0, 0, -10, 0), Qt.AlignRight | Qt.AlignVCenter, self._key)
        p.drawText(r.adjusted(32, 0, -16 - kw, 0), Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(self._text, Qt.ElideRight, r.width() - 48 - kw))
        p.end()


class _ActionRow(QPushButton):
    """Quick action of the empty state: icon, label and its shortcut on one line."""

    def __init__(self, icon: str, label: str, key: str, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedWidth(340)
        self.setAccessibleName(label)
        self.setStyleSheet(
            # the height has to be set here: APP_QSS gives every QPushButton a min-height
            "QPushButton{background:transparent;border:1px solid transparent;border-radius:6px;"
            "min-height:34px;max-height:34px;padding:0;}"
            f"QPushButton:hover,QPushButton:focus{{background:{T['raised']};}}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 10, 0)
        lay.setSpacing(12)
        g = QLabel()
        g.setPixmap(pixmap(icon, T["muted"], 16))
        t = QLabel(label)
        t.setStyleSheet(f"color:{T['text']}; font-size:13px; background:transparent;")
        k = QLabel(key)
        k.setStyleSheet(HINT_SS)
        lay.addWidget(g)
        lay.addWidget(t, 1)
        lay.addWidget(k)
        for w in (g, k, t):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)


class EmptyState(QWidget):
    """Centered placeholder: title, hint and quick actions.
    An action emits `action` with its id; the main window runs it."""
    action = Signal(str)

    ACTIONS = (("palette", "search", "Search everything", "Ctrl+K"),
               ("filter", "filter", "Filter this list", "Ctrl+F"),
               ("import", "import", "Import a launch line", "Ctrl+Shift+V"),
               ("recipes", "recipes", "Browse recipes", "Ctrl+R"))

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setSpacing(0)
        outer.addStretch(2)
        self._glyph = QLabel()
        self._glyph.setAlignment(Qt.AlignCenter)
        outer.addWidget(self._glyph)
        outer.addSpacing(16)
        self._title = QLabel()
        self._title.setAlignment(Qt.AlignCenter)
        self._title.setStyleSheet(TITLE_SS)
        outer.addWidget(self._title)
        outer.addSpacing(6)
        self._hint = QLabel()
        self._hint.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self._hint.setWordWrap(True)
        self._hint.setMaximumWidth(520)
        self._hint.setMinimumWidth(300)
        self._hint.setStyleSheet(BODY_SS)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self._hint, 4)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addSpacing(20)
        self._cards = {}
        self._card_group = QButtonGroup(self)
        self._card_group.idClicked.connect(self._emit_card_action)
        for index, (key, icon, label, shortcut) in enumerate(self.ACTIONS):
            c = _ActionRow(icon, tr(label), shortcut)
            self._card_group.addButton(c, index)
            outer.addWidget(c, 0, Qt.AlignHCenter)
            self._cards[key] = c
        outer.addStretch(3)

    def _emit_card_action(self, index: int):
        self.action.emit(self.ACTIONS[index][0])

    def set_content(self, icon: str, title: str, hint: str):
        self._glyph.setPixmap(pixmap(icon if icon in ICONS else "dot", T["faint"], 36))
        self._title.setText(title)
        self._title.setVisible(bool(title))
        self._hint.setText(hint)

    def set_action_visible(self, key: str, on: bool):
        self._cards[key].setVisible(on)


class Notice(QFrame):
    """One-line message on a page: icon + text + optional buttons on the right."""
    _ICON = {"info": ("info", "muted"), "ok": ("check-circle", "ok"), "warn": ("alert", "warn"),
             "error": ("error", "danger")}

    def __init__(self, kind: str = "info", text: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("notice")
        self.setStyleSheet(f"#notice{{background:{T['surface']};border:1px solid {T['border_hi']};"
                           "border-radius:8px;}")
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(12, 8, 8, 8)
        self._lay.setSpacing(10)
        self._icon = QLabel()
        self.label = QLabel()
        self.label.setWordWrap(True)
        self.label.setStyleSheet(LABEL_SS)
        self.label.setMinimumHeight(24)
        self._lay.addWidget(self._icon)
        self._lay.addWidget(self.label, 1)
        self.set_notice(kind, text)

    def set_notice(self, kind: str, text: str):
        name, color = self._ICON[kind]
        self._icon.setPixmap(pixmap(name, T[color], 16))
        self.label.setText(text)

    def add_button(self, text: str, slot, kind: str = "ghost") -> QPushButton:
        b = QPushButton(text)
        b.setCursor(Qt.PointingHandCursor)
        b.setStyleSheet(btn_ss(kind, "sm"))
        b.clicked.connect(slot)
        self._lay.addWidget(b)
        return b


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


# Lists, tables, inputs and combos take their look from APP_QSS. Only these need more:
_MONO_BOX_QSS = (f"QPlainTextEdit{{background:{T['sunken']};border:1px solid {T['border']};"
                 f"border-radius:8px;color:{T['text2']};font-family:{T['mono']};font-size:12px;"
                 "padding:8px 10px;}")
_LINEEDIT_QSS = f"QLineEdit{{font-family:{T['mono']};}}"


# ============================================================================
# Shared helpers for the Extra Tools and sync pages
# ============================================================================

def _title_label(text: str) -> QLabel:
    t = QLabel(tr(text))
    t.setStyleSheet(TITLE_SS)
    return t


def _heading_label(text: str) -> QLabel:
    t = QLabel(tr(text))
    t.setStyleSheet(HEADING_SS)
    return t


def _desc_label(text: str) -> QLabel:
    d = QLabel(text)
    d.setWordWrap(True)
    d.setStyleSheet(HINT_SS)
    return d


def _pack2_title(text: str, sub: str = "") -> QWidget:
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(4)
    v.addWidget(_title_label(text))
    if sub:
        v.addWidget(_desc_label(tr(sub)))
    return w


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
