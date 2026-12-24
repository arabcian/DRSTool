"""Everything that is part of the launch string, on one page: jump to it, pause it or remove it.

A paused entry leaves the launch string but keeps its value, so trying a game without one setting
does not mean writing the value down first.
"""

from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout,
)

from drstool_core.textmatch import matches, words

from .effect_badge import color, driver_notes, effect_of, label, open_effect
from .i18n import tr
from .lookup import drs_lookup, env_def
from .state import _change_name, _change_value, copy_state
from .theme import HINT_SS, T
from .tool_ui import _tool_btn
from .widgets import _pack2_title, ListEmptyHint

Item = Tuple[str, str]                  # (section, key), section as in diff_profiles()
SECTIONS = ("Arch", "DRS", "Env", "Gamescope")
_ROLE = Qt.UserRole


def active_items(st: dict) -> Dict[Item, str]:
    """Every entry of the launch string that can be switched off on its own."""
    out: Dict[Item, str] = {}
    if st["arch"]:
        out[("Arch", "GPU arch")] = st["arch"]
    out.update({("DRS", k): v for k, v in st["settings"].items()})
    out.update({("Env", k): v for k, v in st["env"].items()})
    if st["gs_on"]:
        out[("Gamescope", "enabled")] = ""
        out.update({("Gamescope", k): v for k, v in st["gs_flags"].items()})
    return out


def without_item(st: dict, item: Item) -> dict:
    out = copy_state(st)
    sec, key = item
    if sec == "Arch":
        out["arch"] = None
    elif sec == "DRS":
        out["settings"].pop(key, None)
    elif sec == "Env":
        out["env"].pop(key, None)
    elif key == "enabled":
        out["gs_on"] = False            # its flags stay in the builder, as with the checkbox there
    else:
        out["gs_flags"].pop(key, None)
    return out


def with_item(st: dict, item: Item, value: str) -> dict:
    out = copy_state(st)
    sec, key = item
    if sec == "Arch":
        out["arch"] = value
    elif sec == "DRS":
        out["settings"][key] = value
    elif sec == "Env":
        out["env"][key] = value
    elif key == "enabled":
        out["gs_on"] = True
    else:
        out["gs_flags"][key] = value
    return out


def set_paused(win, item: Item, on: bool, name: str):
    """Pause or resume one entry of the main window's launch string, as one undo step."""
    st = win.capture_state()
    if on:
        value = active_items(st).get(item)
        if value is not None:
            win.paused.pause(item, value)
            win.apply_state(without_item(st, item), tr("Paused: {name}").format(name=name))
    else:
        value = win.paused.drop(item)
        if value is not None:
            win.apply_state(with_item(st, item, value), tr("Resumed: {name}").format(name=name))


class PausedItems:
    """Entries switched off for now, with their values. Lives as long as the loaded profile."""

    def __init__(self):
        self._items: Dict[Item, str] = {}

    def pause(self, item: Item, value: str):
        self._items[item] = value

    def drop(self, item: Item) -> Optional[str]:
        return self._items.pop(item, None)

    def get(self, item: Item) -> Optional[str]:
        return self._items.get(item)

    def dump(self) -> List[list]:
        return [[*k, v] for k, v in self._items.items()]

    def load(self, rows):
        self._items = {(str(s), str(k)): str(v) for s, k, v in rows if s in SECTIONS}

    def __bool__(self):
        return bool(self._items)

    def clear(self):
        self._items.clear()

    def pending(self, st: dict) -> Dict[Item, str]:
        """Without the ones that are back in the launch string (undo, or set again by hand)."""
        on = active_items(st)
        return {k: v for k, v in self._items.items() if k not in on}


class ActiveSettingsDialog(QDialog):
    """`win` is the main window: capture_state / apply_state / paused / navigate_to."""

    def __init__(self, win, parent=None):
        super().__init__(parent or win)
        self._win = win
        self.setWindowTitle(tr("Active settings"))
        self.resize(820, 560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        lay.addWidget(_pack2_title(
            tr("Active settings"),
            tr("Everything in the launch string. Untick an entry to pause it: the value is kept until you tick it "
               "again, load another profile or close DRSTool. Double-click opens its page.")))
        self._filter = QLineEdit()
        self._filter.setPlaceholderText(tr("Filter by name or value…"))
        self._filter.setClearButtonEnabled(True)
        self._filter.textChanged.connect(self._apply_filter)
        lay.addWidget(self._filter)

        self._tree = QTreeWidget()
        self._tree.setHeaderLabels([tr("Setting"), tr("Value"), tr("Effect")])
        self._tree.setRootIsDecorated(False)
        self._tree.setIndentation(14)
        self._tree.setUniformRowHeights(True)
        self._tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self._tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self._tree.header().setSectionResizeMode(1, QHeaderView.Stretch)
        self._tree.header().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self._tree.header().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._tree.itemChanged.connect(self._on_changed)
        self._tree.itemActivated.connect(lambda it, c: c != 2 and self._open(it))
        self._tree.itemClicked.connect(lambda it, c: c == 2 and self._explain(it))
        self._tree.itemSelectionChanged.connect(self._sync_buttons)
        lay.addWidget(self._tree, 1)

        self._note = QLabel()
        self._note.setWordWrap(True)
        self._note.setStyleSheet(HINT_SS)
        lay.addWidget(self._note)
        row = QHBoxLayout()
        self._resume = _tool_btn(tr("Resume all"))
        self._resume.clicked.connect(self._resume_all)
        self._why = _tool_btn(tr("Why this effect?"))
        self._why.setToolTip(tr("Reasons and sources for the selected entry (or click its effect)"))
        self._why.clicked.connect(lambda: self._explain(self._tree.selectedItems()[0]))
        self._remove = _tool_btn(tr("Remove selected"), fg=T["danger"])
        self._remove.clicked.connect(self._remove_selected)
        close = _tool_btn(tr("Close"))
        close.clicked.connect(self.accept)
        for b in (self._resume, self._why, self._remove):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(close)
        lay.addLayout(row)
        for b in (self._resume, self._why, self._remove, close):
            b.setAutoDefault(False)              # Enter opens the selected row
        self._empty = ListEmptyHint(self._tree, tr("The launch string is empty"),
                                    tr("Pick a setting, load a profile or apply a recipe."))
        self._rebuild()

    # ── content ─────────────────────────────────────────────────────────
    def _rows(self) -> List[Tuple[Item, str, bool]]:
        st = self._win.capture_state()
        rows = [(k, v, True) for k, v in active_items(st).items()]
        rows += [(k, v, False) for k, v in self._win.paused.pending(st).items()]
        return sorted(rows, key=lambda r: (SECTIONS.index(r[0][0]), r[0][1] != "enabled", _change_name(*r[0]).casefold()))

    def _rebuild(self):
        rows = self._rows()
        st = self._win.capture_state()
        notes = driver_notes(st)
        self._effects = {r[0]: effect_of(*r[0], st, notes) for r in rows if r[2]}
        with QSignalBlocker(self._tree):
            self._tree.clear()
            for sec in SECTIONS:
                mine = [r for r in rows if r[0][0] == sec]
                if not mine:
                    continue
                head = QTreeWidgetItem([{"Arch": tr("GPU arch"), "DRS": tr("DRS Settings"),
                                         "Env": tr("Environment"), "Gamescope": "Gamescope"}[sec]
                                        + f"  ({len(mine)})"])
                head.setFlags(Qt.ItemIsEnabled)
                head.setForeground(0, QColor(T["muted"]))
                self._tree.addTopLevelItem(head)
                for item, value, on in mine:
                    name = _change_name(*item)
                    li = QTreeWidgetItem([tr(name) if sec == "DRS" else name, _change_value(*item, value)])
                    li.setData(0, _ROLE, item)
                    li.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
                    li.setCheckState(0, Qt.Checked if on else Qt.Unchecked)
                    li.setToolTip(1, value)
                    d = drs_lookup(item[1]) if sec == "DRS" else env_def(item[1]) if sec == "Env" else None
                    if d is not None and d.desc:
                        li.setToolTip(0, tr(d.desc))
                    for c in (0, 1):
                        li.setForeground(c, QColor(T["faint"] if not on else T["accent_hi"] if c else T["text"]))
                    effect = self._effects.get(item)
                    if effect is not None:
                        li.setText(2, label(effect))
                        li.setForeground(2, QColor(color(effect)))
                        li.setToolTip(2, "\n".join(effect.reasons))
                    head.addChild(li)
            self._tree.expandAll()
        off = sum(1 for r in rows if not r[2])
        self._note.setText(tr("{count} paused. Paused entries are not in the launch string, and saving the profile now "
                              "leaves them out.").format(count=off) if off else "")
        self._note.setVisible(bool(off))
        self._resume.setEnabled(bool(off))
        self._empty.refresh()
        self._apply_filter()
        self._sync_buttons()

    def _items(self):
        for i in range(self._tree.topLevelItemCount()):
            head = self._tree.topLevelItem(i)
            for j in range(head.childCount()):
                yield head.child(j)

    def _apply_filter(self, *_):
        query = words(self._filter.text())
        for li in self._items():
            li.setHidden(not matches(query, li.text(0), li.data(0, _ROLE)[1], li.text(1), li.text(2)))
        for i in range(self._tree.topLevelItemCount()):
            head = self._tree.topLevelItem(i)
            head.setHidden(all(head.child(j).isHidden() for j in range(head.childCount())))

    def _sync_buttons(self):
        picked = self._tree.selectedItems()
        self._remove.setEnabled(bool(picked))
        self._why.setEnabled(len(picked) == 1 and self._effects.get(tuple(picked[0].data(0, _ROLE) or ())) is not None)

    # ── actions ─────────────────────────────────────────────────────────
    def _on_changed(self, li: QTreeWidgetItem, _col: int):
        item = li.data(0, _ROLE)
        if item is None:
            return
        set_paused(self._win, tuple(item), li.checkState(0) != Qt.Checked, li.text(0))
        QTimer.singleShot(0, self._rebuild)      # not from inside the item's own signal

    def _explain(self, li: QTreeWidgetItem):
        item = tuple(li.data(0, _ROLE) or ())
        effect = self._effects.get(item)
        if effect is not None and open_effect(self._win, *item, effect):
            self._rebuild()

    def _resume_all(self):
        st = self._win.capture_state()
        for item, value in self._win.paused.pending(st).items():
            st = with_item(st, item, value)
        self._win.paused.clear()
        self._win.apply_state(st, tr("Resumed everything"))
        self._rebuild()

    def _remove_selected(self):
        picked = [tuple(li.data(0, _ROLE)) for li in self._tree.selectedItems()]
        st = self._win.capture_state()
        for item in picked:
            self._win.paused.drop(item)
            st = without_item(st, item)
        self._win.apply_state(st, tr("Removed {count} setting(s)").format(count=len(picked)))
        self._rebuild()

    def _open(self, li: QTreeWidgetItem):
        item = li.data(0, _ROLE)
        if item is None:
            return
        sec, key = item
        self.accept()
        st_arch = self._win.capture_state()["arch"]
        self._win.navigate_to({"Arch": dict(kind="arch", key=st_arch), "DRS": dict(kind="drs", key=key),
                               "Env": dict(kind="env", key=key)}.get(sec, dict(kind="gamescope", key="gamescope")))
