"""What can be done with one entry of the DRS / Environment lists without opening it: copy, pause,
remove, go back to the saved value. Plus the filter box's keys."""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QMenu

from .active_settings import active_items, set_paused, with_item, without_item
from .i18n import tr
from .lookup import drs_lookup
from .state import _change_value
from .toasts import toast

_SECTION = {"drs": "DRS", "env": "Env"}


class ItemActionsMixin:
    # ===== Right-click menu and Delete =====
    def _item_menu(self, m: QMenu, kind: str, key: str):
        item = (_SECTION[kind], key)
        value = active_items(self.capture_state()).get(item)
        paused = self.paused.get(item) if value is None else None
        name = self._item_name(item)

        def copy(text):
            return lambda _c=False: (QApplication.clipboard().setText(text),
                                     toast(tr("Copied: {text}").format(text=text[:80]), "ok", 2500))
        if name != key:
            m.addAction(tr("Copy name")).triggered.connect(copy(name))
        m.addAction(tr("Copy {text}").format(text=key)).triggered.connect(copy(key))
        if value is not None:
            pair = f"{key}={value}"
            shown = pair if len(pair) <= 48 else pair[:47] + "…"
            m.addAction(tr("Copy {text}").format(text=shown)).triggered.connect(copy(pair))
        m.addSeparator()
        if value is None and paused is not None:
            m.addAction(tr("Resume")).triggered.connect(lambda: set_paused(self, item, False, name))
            return
        a = m.addAction(tr("Pause (keep the value, leave it out)"))
        a.setEnabled(value is not None)
        a.triggered.connect(lambda: set_paused(self, item, True, name))
        a = m.addAction(tr("Remove from the launch string") + "\t" + tr("Del"))
        a.setEnabled(value is not None)
        a.triggered.connect(lambda: self.remove_item(item))

    def _item_name(self, item) -> str:
        s = drs_lookup(item[1]) if item[0] == "DRS" else None
        return tr(s.name) if s else item[1]

    def remove_item(self, item):
        st = self.capture_state()
        if item not in active_items(st):
            return
        text = tr("Removed: {name}").format(name=self._item_name(item))
        self.apply_state(without_item(st, item), text)
        toast(text, "ok", 6000, (tr("Undo"), self.undo))

    def _remove_current(self):
        tab = self._sidebar_stack.currentIndex()
        kind, lw = {self.TAB_DRS: ("drs", self._settings_list), self.TAB_ENV: ("env", self._env_widget)}[tab]
        it = lw.currentItem()
        if it is not None and it.data(Qt.UserRole):
            self.remove_item((_SECTION[kind], it.data(Qt.UserRole)))

    # ===== "Saved: …" next to the value =====
    def _update_saved_hint(self, cur=None):
        """Offer the profile's own value where the open entry differs from it."""
        tab = self._sidebar_stack.currentIndex()
        if tab == self.TAB_DRS and self._setting_editor._current_setting is not None:
            btn, item = self._setting_editor._saved_btn, ("DRS", self._setting_editor._current_setting.id)
        elif tab == self.TAB_ENV and self._env_editor._current_name:
            btn, item = self._env_editor._saved_btn, ("Env", self._env_editor._current_name)
        else:
            return
        saved = self._saved_state() if self._dirty else None
        if saved is None:
            btn.hide()
            return
        was = active_items(saved).get(item)
        now = active_items(cur or self.capture_state()).get(item)
        if was == now:
            btn.hide()
            return
        text = tr("not set") if was is None else _change_value(*item, was)
        btn.setText("↺ " + tr("Saved: {value}").format(value=text if len(text) <= 28 else text[:27] + "…"))
        btn.setToolTip(tr("Go back to the value in the saved profile") + ("" if was is None else f"\n{was}"))
        btn.setProperty("item", item)
        btn.show()

    def _restore_saved_item(self, btn):
        item, saved = btn.property("item"), self._saved_state()
        if not item or saved is None:
            return
        item = tuple(item)
        was = active_items(saved).get(item)
        st = self.capture_state()
        self.apply_state(without_item(st, item) if was is None else with_item(st, item, was),
                         tr("Back to the saved value: {name}").format(name=self._item_name(item)))

    # ===== Filter box: Enter opens the first match, Down goes into the list =====
    def _filter_key(self, ev) -> bool:
        if ev.type() != QEvent.KeyPress or ev.key() not in (Qt.Key_Down, Qt.Key_Return, Qt.Key_Enter):
            return False
        lw = {self.TAB_DRS: self._settings_list, self.TAB_ENV: self._env_widget,
              self.TAB_GAMES: self._games_list.list}.get(self._sidebar_stack.currentIndex())
        if lw is None:
            return False
        if self._filter_timer.isActive():            # Enter right after the last letter
            self._filter_timer.stop()
            self._filter(self._search.text())
        rows = [i for i in range(lw.count()) if lw.item(i).flags() & Qt.ItemIsSelectable]
        if not rows:
            return True
        lw.setFocus()
        if lw.currentRow() not in rows:
            lw.setCurrentRow(rows[0])
        elif self._search.text() or ev.key() != Qt.Key_Down:
            lw.itemClicked.emit(lw.currentItem())    # already current: show its page all the same
        lw.scrollToItem(lw.currentItem())
        return True
