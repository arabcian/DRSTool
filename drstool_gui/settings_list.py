"""DRS settings list (sidebar)."""

from typing import Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QListWidget, QListWidgetItem

from drstool_core.i18n import translate
from drstool_core.models import Setting

from .favorites import FAVS
from .i18n import current_language
from .perf_trace import GuiPerfTimer
from .sysinfo import drs_unavailable
from .widgets import (
    _fmt_drs_value, make_header_item, make_list_item, setup_sidebar_list, update_list_item,
)


# ============================================================================
# Settings List - RED Categories, GREEN Active Settings
# ============================================================================

class SettingsListWidget(QListWidget):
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

    def populate(self, settings: List[Setting], current_state: Dict[str, str], filter_text: str = ""):
        perf = GuiPerfTimer("SettingsList.populate")
        # Block selection signals for the rebuild (see EnvVarsWidget.populate).
        self.blockSignals(True)
        self._visible.clear()
        self.clear()
        self.setProperty("filterText", filter_text)      # SidebarDelegate marks the match
        self._by_id = {s.id: s for s in settings}
        self._displayed_state = current_state.copy()
        filter_lower = filter_text.lower()
        language = current_language()

        categories: Dict[str, List[Setting]] = {}
        for s in settings:
            if filter_text and not (
                filter_lower in s.name.lower() or
                (language == "tr" and filter_lower in translate(s.name, language).lower()) or
                filter_lower in s.id.lower() or
                filter_lower in s.cat.lower() or
                filter_lower in s.desc.lower() or
                (language == "tr" and filter_lower in translate(s.detailed_desc or s.desc, language).lower()) or
                (s.id in current_state
                 and filter_lower in _fmt_drs_value(s, current_state[s.id]).lower())
            ):
                continue
            if self.only_set and s.id not in current_state:
                continue
            if self.only_fav and not FAVS.is_fav("drs", s.id):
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
        self.blockSignals(False)
        perf.report(count=self.count())

    def refresh_colors(self, current_state: Dict[str, str]):
        """Update only visible rows whose configured value changed."""
        previous = self._displayed_state
        for sid in current_state.keys() | previous.keys():
            cur = current_state.get(sid)
            if cur == previous.get(sid):
                continue
            row = self._visible.get(sid)
            if row:
                item, header = row
                value = _fmt_drs_value(self._by_id[sid], cur) if cur is not None else ""
                update_list_item(item, header, cur is not None, value)
        self._displayed_state = current_state.copy()

    def _on_item_clicked(self, item: QListWidgetItem):
        setting_id = item.data(Qt.UserRole)
        if setting_id:
            self.setting_selected.emit(setting_id)

    def _on_current_item_changed(self, current: Optional[QListWidgetItem], previous: Optional[QListWidgetItem]):
        if current is None:
            return
        setting_id = current.data(Qt.UserRole)
        if setting_id:
            self.setting_selected.emit(setting_id)
