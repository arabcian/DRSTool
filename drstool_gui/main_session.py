"""Persist/restore the selected profile, navigation and filter state, and the unsaved edits."""
from PySide6.QtCore import Qt, QTimer
from drstool_core import draft
from . import base as _base
from .app_dialogs import _qbool
from .i18n import tr
from .state import canon_flat, empty_state, state_as_profile, state_from_profile
from .theme import APPEARANCE
from .toasts import toast
import logging
_log = logging.getLogger(__name__)

class SessionMixin:
    def _save_session(self):
        qs = self._qsettings
        qs.setValue("session/profile", self.settings_manager.get_current_profile() or "")
        qs.setValue("session/chip_set", self._chip_set.isChecked())
        qs.setValue("session/chip_fav", self._chip_fav.isChecked())
        tab = self._sidebar_stack.currentIndex()
        key = ""
        if tab == self.TAB_DRS and self._settings_list.currentItem():
            key = str(self._settings_list.currentItem().data(Qt.UserRole) or "")
        elif tab == self.TAB_ENV and self._env_widget.currentItem():
            key = str(self._env_widget.currentItem().data(Qt.UserRole) or "")
        qs.setValue("session/key", key)
        card = self._built_game_card
        if card is not None and card.game is not None:         # else the Games tab was never open: keep the old one
            qs.setValue("session/game", card.game.key)
        qs.setValue("session/key_tab", tab)
        tabs = self._extra_tools._tabs
        qs.setValue("session/tool", tabs.tabText(tabs.currentIndex()).replace(" \u26a0", ""))
        qs.setValue("session/sync", self._sync_tabs.tabText(self._sync_tabs.currentIndex()))
    def _restore_session(self):
        if _base._CLI_MODE or not APPEARANCE["restore"]:
            return
        qs = self._qsettings
        try:
            name = str(qs.value("session/profile", "") or "")
            if name:
                self.load_profile_by_name(name, confirm_unsaved=False)
            if _qbool(qs.value("session/chip_set", False)):
                self._chip_set.setChecked(True)
            if _qbool(qs.value("session/chip_fav", False)):
                self._chip_fav.setChecked(True)
            self._games_list.want_key = str(qs.value("session/game", "") or "")
            tab = self._sidebar_stack.currentIndex()
            key = str(qs.value("session/key", "") or "")
            if key and int(qs.value("session/key_tab", -1)) == tab:
                if tab == self.TAB_DRS:
                    self._select_item(self._settings_list, key)
                elif tab == self.TAB_ENV:
                    self._select_item(self._env_widget, key)
            if tab == self.TAB_TOOLS:
                tool = str(qs.value("session/tool", "") or "")
                if tool:
                    self._extra_tools.show_tab(tool)
            elif tab == self.TAB_PROFILES:
                sync = str(qs.value("session/sync", "") or "")
                for i in range(self._sync_tabs.count()):
                    if self._sync_tabs.tabText(i) == sync:
                        self._sync_tabs.setCurrentIndex(i)
                        break
        except Exception:
            _log.debug("ignored error", exc_info=True)

    # ── unsaved edits (drstool_core.draft) ──
    def _write_draft(self):
        """Keep what no profile holds: the edits of the loaded one, or everything without one."""
        self._draft_timer.stop()
        if _base._CLI_MODE or not APPEARANCE["restore"]:
            return
        name, cur = self.settings_manager.get_current_profile(), self.capture_state()
        if self._dirty if name else any(cur.values()):
            draft.save(name, cur, self.paused.dump())
        else:
            draft.clear()

    def _restore_draft(self):
        if _base._CLI_MODE or not APPEARANCE["restore"]:
            return
        d = draft.load()
        if d is None:
            return
        try:
            raw = d["state"]
            st = state_from_profile({"settings": raw.get("settings"), "arch": raw.get("arch"),
                                     "env_vars": raw.get("env"), "gamescope_enabled": raw.get("gs_on"),
                                     "gamescope_flags": raw.get("gs_flags")})
            name = d.get("profile")
            if name not in self.settings_manager.get_profiles():
                name = None
            if name != self.settings_manager.get_current_profile():
                if name:
                    self.load_profile_by_name(name, confirm_unsaved=False)
                else:
                    self.settings_manager.reset_everything()
            if canon_flat(state_as_profile(st, True)) == canon_flat(state_as_profile(self.capture_state(), True)):
                return
            self.paused.load(d.get("paused") or [])
            self.apply_state(st, tr("Unsaved edits of the last session"))
        except Exception:                            # a damaged draft must not stop the program
            _log.exception("unsaved edits not restored")
            return
        QTimer.singleShot(900, self._announce_draft)

    def _announce_draft(self):
        name = self.settings_manager.get_current_profile()
        if self._timeline.undo_label() != tr("Unsaved edits of the last session"):
            return                                   # something else was loaded meanwhile
        text = (tr("Your unsaved edits to “{name}” from the last session are back").format(name=name) if name else
                tr("Your unsaved settings from the last session are back"))
        toast(text, "info", 12000, (tr("Discard"), self._discard_draft))

    def _discard_draft(self):
        self.paused.clear()
        saved = self._saved_state()
        self.apply_state(saved or empty_state(), tr("Unsaved edits discarded"))
