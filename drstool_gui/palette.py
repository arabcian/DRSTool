"""Ctrl+K command palette."""

from typing import List, Optional

from PySide6.QtCore import QEvent, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QStyledItemDelegate, QVBoxLayout,
)

from .i18n import tr
from .favorites import FAVS
from .icons import icon, paint_icon
from .theme import HINT_SS, T
from .widgets import SIDEBAR_LIST_QSS, SidebarDelegate


_KIND_ICON = {"drs": "sliders", "env": "terminal", "arch": "chip", "tool": "tools", "gamescope": "monitor",
              "recipe": "recipes", "profile": "bookmark", "game": "gamepad", "sync": "bookmark", "action": "play"}


class _PaletteDelegate(QStyledItemDelegate):
    """One result per line: icon, title, where it lives, and the current value on the right."""

    def sizeHint(self, _option, _index):          # noqa: N802
        return QSize(0, 32)

    def paint(self, p: QPainter, option, index):
        it = index.data(Qt.UserRole)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = SidebarDelegate.paint_row(p, option)
        paint_icon(p, it.get("_icon", "dot"), QRect(r.left() + 10, r.center().y() - 7, 15, 15), T["muted"], 1.9)
        fm = QFontMetrics(option.font)
        p.setFont(option.font)
        x, right = r.left() + 36, r.right() - 12
        value = fm.elidedText(it.get("value") or "", Qt.ElideRight, 180)
        if value:
            w = fm.horizontalAdvance(value)
            p.setPen(QColor(T["ok"]))
            p.drawText(QRect(right - w, r.top(), w + 2, r.height()), Qt.AlignVCenter, value)
            right -= w + 16
        title = fm.elidedText(it["title"], Qt.ElideRight, int((right - x) * 0.6))
        p.setPen(QColor(T["muted"] if it.get("unavail") else T["text"]))
        p.drawText(QRect(x, r.top(), right - x, r.height()), Qt.AlignVCenter, title)
        x += fm.horizontalAdvance(title) + 12
        p.setPen(QColor(T["muted"]))
        p.drawText(QRect(x, r.top(), max(0, right - x), r.height()), Qt.AlignVCenter,
                   fm.elidedText(it.get("sub", ""), Qt.ElideRight, max(0, right - x)))
        p.restore()


class CommandPalette(QDialog):
    """Ctrl+K: search every DRS setting / env var / GPU arch / tool page."""

    def __init__(self, items: List[dict], parent=None, recent: Optional[List[str]] = None):
        super().__init__(parent)
        self._recent = {k: i for i, k in enumerate(recent or [])}
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setModal(True)
        self.setStyleSheet(f"QDialog{{background:{T['surface']};border:1px solid {T['border_hi']};}}")
        self.resize(720, 480)
        self._items = items
        self.chosen: Optional[dict] = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 10)
        lay.setSpacing(8)
        self._edit = QLineEdit()
        self._edit.setPlaceholderText(tr("Search settings, variables, GPU generations, tools…"))
        self._edit.addAction(icon("search", T["muted"]), QLineEdit.LeadingPosition)
        self._edit.setStyleSheet("QLineEdit{font-size:14px;padding:7px 8px;}")
        self._edit.textChanged.connect(self._refill)
        self._edit.installEventFilter(self)
        lay.addWidget(self._edit)
        row = QHBoxLayout()
        self._only_set = QCheckBox(tr("Only set"))
        self._only_fav = QCheckBox(tr("Favorites"))
        for c in (self._only_set, self._only_fav):
            c.toggled.connect(lambda _c: self._refill())
            row.addWidget(c)
        row.addStretch(1)
        self._count = QLabel("")
        self._count.setStyleSheet(HINT_SS)
        row.addWidget(self._count)
        lay.addLayout(row)
        self._list = QListWidget()
        self._list.setItemDelegate(_PaletteDelegate(self._list))
        self._list.setMouseTracking(True)
        self._list.viewport().setAttribute(Qt.WA_Hover, True)
        self._list.setStyleSheet(SIDEBAR_LIST_QSS)
        self._list.itemActivated.connect(self._accept_item)
        self._list.itemDoubleClicked.connect(self._accept_item)
        lay.addWidget(self._list, 1)
        keys = QLabel(tr("Enter: open   ·   Ctrl+D: favorite   ·   Esc: close"))
        keys.setStyleSheet(HINT_SS)
        lay.addWidget(keys)
        self._refill()
        self._edit.setFocus()

    @staticmethod
    def _score(q: List[str], it: dict) -> int:
        name = it["title"].lower()
        hay = f'{name} {it.get("key", "").lower()} {it.get("sub", "").lower()} {it.get("desc", "").lower()}'
        s = 0
        for tok in q:
            if tok in name:
                s += 100 - min(60, name.index(tok)) + (30 if name.startswith(tok) else 0)
            elif tok in hay:
                s += 25
            else:
                # subsequence fallback on the name
                i = 0
                for ch in name:
                    if i < len(tok) and ch == tok[i]:
                        i += 1
                if i == len(tok) and len(tok) >= 3:
                    s += 8
                else:
                    return -1
        return s

    def _refill(self):
        q = self._edit.text().lower().split()
        scored = []
        for it in self._items:
            if self._only_set.isChecked() and not it.get("is_set"):
                continue
            if self._only_fav.isChecked() and not it.get("fav"):
                continue
            sc = self._score(q, it) if q else (50 if it.get("fav") else 10 if it.get("is_set") else 0)
            if sc < 0:
                continue
            _rr = self._recent.get(f'{it["kind"]}|{it["key"]}')
            if _rr is not None and not q:
                sc = 300 - _rr                   # last picks float to the top of the empty palette
            if it.get("fav"):
                sc += 15
            if it.get("is_set"):
                sc += 10
            scored.append((-sc, it["title"].lower(), it))
        scored.sort(key=lambda x: (x[0], x[1]))
        self._list.clear()
        for _s, _n, it in scored[:300]:
            recent = not q and f'{it["kind"]}|{it["key"]}' in self._recent
            it["_icon"] = "undo" if recent else "bookmark" if it.get("fav") else _KIND_ICON.get(it["kind"], "dot")
            li = QListWidgetItem(it["title"])
            li.setData(Qt.UserRole, it)
            if it.get("unavail"):
                li.setToolTip(it["unavail"])
            self._list.addItem(li)
        self._count.setText(tr('{value_1} of {value_2}').format(value_1=min(len(scored), 300),
                               value_2=len(self._items)))
        if self._list.count():
            self._list.setCurrentRow(0)

    def _accept_item(self, li):
        self.chosen = li.data(Qt.UserRole)
        self.accept()

    def eventFilter(self, obj, ev):           # noqa: N802
        if obj is self._edit and ev.type() == QEvent.KeyPress:
            k = ev.key()
            if k in (Qt.Key_Down, Qt.Key_Up):
                r = self._list.currentRow() + (1 if k == Qt.Key_Down else -1)
                self._list.setCurrentRow(max(0, min(self._list.count() - 1, r)))
                return True
            if k in (Qt.Key_Return, Qt.Key_Enter):
                if self._list.currentItem():
                    self._accept_item(self._list.currentItem())
                return True
            if k == Qt.Key_D and ev.modifiers() & Qt.ControlModifier:
                self._toggle_fav()
                return True
        return super().eventFilter(obj, ev)

    def _toggle_fav(self):
        li = self._list.currentItem()
        if not li:
            return
        it = li.data(Qt.UserRole)
        if it.get("fav_kind") and it.get("fav_key"):
            it["fav"] = FAVS.toggle(it["fav_kind"], it["fav_key"])
            row = self._list.currentRow()
            self._refill()
            self._list.setCurrentRow(min(row, self._list.count() - 1))
