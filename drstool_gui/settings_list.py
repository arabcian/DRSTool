"""DRS settings list (sidebar)."""

from typing import Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QListWidget, QListWidgetItem

from drstool_core.i18n import translate
from drstool_core.models import Setting
from drstool_core.textmatch import matches, words

from .favorites import FAVS
from .i18n import current_language
from .perf_trace import GuiPerfTimer
from .sysinfo import drs_unavailable
from .widgets import (
    SelectableSidebarList, _fmt_drs_value, make_header_item, make_list_item, setup_sidebar_list, update_list_item,
)


# ============================================================================
# Settings List - RED Categories, GREEN Active Settings
# ============================================================================

class SettingsListWidget(SelectableSidebarList):
    setting_selected = Signal(str)

    def __init__(self):
        super().__init__()
        self.setSelectionMode(QListWidget.SingleSelection)
        self.itemClicked.connect(self._on_item_clicked)
        # currentItemChanged also fires on keyboard Up/Down navigation, so
        # arrowing through the list opens each setting like a click does.
        # Headers have Qt.NoItemFlags, so keyboard navigation skips them.
        self.currentItemChanged.connect(self._on_current_item_changed)
        setup_sidebar_list(self)
        self._by_id: Dict[str, Setting] = {}
        self._visible: Dict[str, tuple[QListWidgetItem, QListWidgetItem]] = {}
        self._displayed_state: Dict[str, str] = {}
        self.only_set = False
        self.only_fav = False

    def _filter_signature(self, text):
        return text, self.only_set, self.only_fav, current_language()

    def filter_is_current(self, text):
        return getattr(self, "_populated_filter", None) == self._filter_signature(text)

    def _matches_setting(self, s, state, query, language):
        return ((not query or matches(
                    query, s.name, translate(s.name, language), s.id, s.cat, translate(s.cat, language), s.desc,
                    translate(s.detailed_desc or s.desc, language),
                    _fmt_drs_value(s, state[s.id]) if s.id in state else ""))
                and (not self.only_set or s.id in state)
                and (not self.only_fav or FAVS.is_fav("drs", s.id)))

    def populate(self, settings: List[Setting], current_state: Dict[str, str], filter_text: str = ""):
        perf = GuiPerfTimer("SettingsList.populate")
        same_filter = self.property("filterText") == filter_text
        scroll = self.verticalScrollBar().value()
        current = self.currentItem()
        current_id = current.data(Qt.UserRole) if current else None
        self._populated_filter = self._filter_signature(filter_text)
        # Block selection signals for the rebuild (see EnvVarsWidget.populate).
        self.blockSignals(True)
        self._visible.clear()
        self.clear()
        self.setProperty("filterText", filter_text)      # SidebarDelegate marks the match
        self._by_id = {s.id: s for s in settings}
        self._displayed_state = current_state.copy()
        query = words(filter_text)
        language = current_language()

        categories: Dict[str, List[Setting]] = {}
        for s in settings:
            if not self._matches_setting(s, current_state, query, language):
                continue
            categories.setdefault(s.cat, []).append(s)

        for cat, items in categories.items():
            n_set = sum(1 for s in items if s.id in current_state)
            header = make_header_item(translate(cat, language), n_set)
            self.addItem(header)
            for s in items:
                cur = current_state.get(s.id)
                item = make_list_item(
                    translate(s.name, language), s.id, is_set=cur is not None,
                    value=_fmt_drs_value(s, cur) if cur is not None else "",
                    fav=FAVS.is_fav("drs", s.id), unavail=drs_unavailable(s))
                self.addItem(item)
                self._visible[s.id] = item, header
        if current_id in self._visible:
            self.setCurrentItem(self._visible[current_id][0])
        self.blockSignals(False)
        if same_filter:
            self.verticalScrollBar().setValue(scroll)
        perf.report(count=self.count())

    def refresh_colors(self, current_state: Dict[str, str]) -> bool:
        """Update only visible rows whose configured value changed."""
        previous = self._displayed_state
        query = words(self.property("filterText") or "")
        language = current_language()
        membership_changed = False
        for sid in current_state.keys() | previous.keys():
            cur = current_state.get(sid)
            if cur == previous.get(sid):
                continue
            row = self._visible.get(sid)
            setting = self._by_id.get(sid)
            if setting and self._matches_setting(setting, current_state, query, language) != (row is not None):
                membership_changed = True
            elif row:
                item, header = row
                value = _fmt_drs_value(self._by_id[sid], cur) if cur is not None else ""
                update_list_item(item, header, cur is not None, value)
        self._displayed_state = current_state.copy()
        return membership_changed

    def _on_item_clicked(self, item: QListWidgetItem):
        if not self.should_reopen_clicked():
            return
        setting_id = item.data(Qt.UserRole)
        if setting_id:
            self.setting_selected.emit(setting_id)

    def _on_current_item_changed(self, current: Optional[QListWidgetItem], previous: Optional[QListWidgetItem]):
        if current is None:
            return
        setting_id = current.data(Qt.UserRole)
        if setting_id:
            self.note_selection_change()
            self.setting_selected.emit(setting_id)
