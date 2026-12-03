"""Game card and profile ↔ game write flow of MainWindow."""

import logging
from typing import List, Optional

from PySide6.QtWidgets import (
    QDialog, QMessageBox,
)

from .i18n import tr
from .game_card import LinkedGamesDialog
from .links import game_key_for_target, LINKS, plain_title, profile_fp, state_fp
from .toasts import toast

_log = logging.getLogger(__name__)


class GameLinksMixin:
    # ===== Games: game card and profile ↔ game links =====
    def _open_game(self, game):
        self._game_card.set_game(game)
        if self._sidebar_stack.currentIndex() == self.TAB_GAMES:
            self._right_stack.setCurrentIndex(self.PAGE_GAMES)

    def _on_game_written(self, target: dict):
        """A sync tab wrote the editor to a game: remember which profile it was."""
        key = game_key_for_target(target)
        if not key:
            return
        LINKS.record(key, name=plain_title(target.get("title", "")),
                     launcher=str(target.get("kind", "")).capitalize(), target=target,
                     profile=self.settings_manager.get_current_profile(), fp=state_fp(self.capture_state()))

    def _apply_target(self, target: dict) -> tuple:
        w = {"lutris": self._lutris_sync_widget, "steam": self._steam_sync,
             "heroic": self._heroic_sync, "bottles": self._bottles_sync}.get(target.get("kind"))
        if w is None:
            return False, f"no sync tab for “{target.get('kind')}”"
        return w.apply_target(target)

    def _confirm_load_for_write(self, profile: str) -> bool:
        """Writing a profile writes the editor, so the saved profile has to be in it."""
        if self.settings_manager.get_current_profile() == profile and not self._dirty:
            return True
        msg = f"“{profile}” is loaded into the editor first; that is what gets written."
        if self._dirty:
            msg += ("\n\nThe editor has unsaved changes"
                    f" to “{self.settings_manager.get_current_profile()}”. They are replaced "
                    "(Ctrl+Z brings them back).")
        if QMessageBox.question(self, tr("Load profile"), msg, QMessageBox.Ok | QMessageBox.Cancel,
                                QMessageBox.Ok) != QMessageBox.Ok:
            return False
        return self.load_profile_by_name(profile)

    def _editor_matches(self, profile: str) -> bool:
        return self.settings_manager.get_current_profile() == profile and not self._dirty

    def _ask_write_source(self, profile: str, items: List[tuple]) -> Optional[str]:
        """The editor holds something other than the game's linked profile: which one is written?
        -> "editor" | "profile" | None (cancel)."""
        cur = self.settings_manager.get_current_profile()
        what = (f"“{cur}”" + (tr(" (with unsaved changes)") if self._dirty else "")) if cur else tr("the current settings")
        names = "\n".join(f"  • {n}" for _k, n, _t in items)
        box = QMessageBox(QMessageBox.Question, tr("Write to game"),
                          tr('The editor holds {value_1}, but the game is linked to “{value_2}”.\n\nWrite to:\n{value_3}\n\nA timestamped backup of each file is kept. ').format(value_1=what,
                             value_2=profile,
                             value_3=names) + (
                              tr('Writing the editor links the game to “{value_1}” instead.').format(value_1=cur) if cur else
                              tr('Writing the editor unlinks “{value_1}” from the game.').format(value_1=profile)), parent=self)
        b_editor = box.addButton(tr("Write the editor as it is"), QMessageBox.AcceptRole)
        b_prof = box.addButton(tr('Load “{value_1}” and write it').format(value_1=profile), QMessageBox.ActionRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(b_editor)
        box.exec()
        clicked = box.clickedButton()
        return "editor" if clicked is b_editor else "profile" if clicked is b_prof else None

    def write_profile_to_games(self, profile: Optional[str], items: List[tuple], confirm: bool = True,
                               ask_source: bool = False) -> list:
        """Write a saved profile (None = the editor as it is) to [(game key, name, target)].
        With ask_source, a profile that is not what the editor holds right now can be swapped for
        the editor (Games tab: whatever is loaded stays what gets written).
        -> [(name, ok, message)]"""
        if not items:
            return []
        if profile and profile not in self.settings_manager.get_profiles():
            QMessageBox.warning(self, tr("Write to game"), tr('Profile “{value_1}” does not exist any more.').format(value_1=profile))
            return []
        loaded = False                               # the editor already holds `profile`
        if profile and ask_source and not self._editor_matches(profile):
            choice = self._ask_write_source(profile, items)
            if choice is None:
                return []
            confirm = False                          # that dialog was the confirmation
            if choice == "editor":
                profile = None
            elif not self._confirm_load_for_write(profile):
                return []
            else:
                loaded = True
        if profile:
            if confirm:
                names = "\n".join(f"  • {n}" for _k, n, _t in items)
                if QMessageBox.question(
                        self, tr("Write to game"),
                        tr('Write “{value_1}” to:\n\n{value_2}\n\nA timestamped backup of each file is kept.').format(value_1=profile,
                           value_2=names),
                        QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) != QMessageBox.Yes:
                    return []
            if not loaded and not self._confirm_load_for_write(profile):
                return []
        elif confirm and QMessageBox.question(
                self, tr("Write to game"),
                tr("No profile is linked — write the editor's current configuration to:\n\n")
                + "\n".join(f"  • {n}" for _k, n, _t in items) + tr("\n\nA timestamped backup is kept."),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) != QMessageBox.Yes:
            return []
        results = []
        for _key, name, target in items:
            ok, msg = self._apply_target(target)
            results.append((name, ok, msg))
        bad = [r for r in results if not r[1]]
        what = f"“{profile}”" if profile else tr("the editor")
        if not bad:
            toast(tr('Wrote {value_1} to {value_2} game(s)').format(value_1=what,
                     value_2=len(results)), "ok", 6000)
        else:
            QMessageBox.warning(
                self, tr("Write to game"),
                tr('Wrote {value_1} to {value_2} of {value_3} game(s).\n\n').format(value_1=what,
                   value_2=len(results) - len(bad),
                   value_3=len(results))
                + "\n".join(f"{'✔' if ok else '✖'} {n}: {m}" for n, ok, m in results))
        return results

    def load_profile_for_game(self, name: str):
        if self._dirty and QMessageBox.question(
                self, tr("Load profile"),
                tr("Load “{value_1}”? The editor's unsaved changes are replaced (Ctrl+Z brings them back).").format(value_1=name),
                QMessageBox.Ok | QMessageBox.Cancel, QMessageBox.Ok) != QMessageBox.Ok:
            return
        if self.load_profile_by_name(name):
            toast(tr('Loaded “{value_1}” into the editor').format(value_1=name), "ok")

    def open_linked_games(self, name: str):
        """List the games that use a profile and update the chosen ones."""
        profiles = self.settings_manager.get_profiles()
        if name not in profiles:
            return
        dlg = LinkedGamesDialog(name, profiles, self)
        if dlg.exec() == QDialog.Accepted and dlg.chosen:
            self.write_profile_to_games(name, dlg.chosen, confirm=False)

    def _suggest_linked_update(self, name: str):
        for child in self.settings_manager.children_of(name):   # a saved base changes its layers too
            self._suggest_linked_update_one(child)
        self._suggest_linked_update_one(name)

    def _suggest_linked_update_one(self, name: str):
        prof = self.settings_manager.get_profile(name)
        if not isinstance(prof, dict):
            return
        keys = [k for k in LINKS.outdated(name, profile_fp(prof)) if LINKS.get(k).get("target")]
        if keys:
            n = len(keys)
            toast(tr('{value_1} game{value_2} use “{value_3}” with an older version of it').format(value_1=n,
                     value_2='s' if n != 1 else '',
                     value_3=name),
                  "info", 15000, (f"Update {n} game{'s' if n != 1 else ''}…", lambda: self.open_linked_games(name)))
