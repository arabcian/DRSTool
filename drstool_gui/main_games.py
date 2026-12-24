"""Game card and profile ↔ game write flow of MainWindow."""

import logging
import time
from typing import List, Optional

from PySide6.QtWidgets import (
    QDialog, QMessageBox, QVBoxLayout,
)

from drstool_core.game_links import is_live
from drstool_core.game_launch import game_uri, launcher_argv, play_argv

from .changes import ChangesPage
from .favorites import FAVS
from .i18n import tr
from .game_card import default_target, link_status, LinkedGamesDialog
from .launch_verify import make_worker, result_text
from .links import game_key_for_target, LINKS, plain_title, profile_fp, state_fp
from .steam_process import CLOSED, free_steam, start_detached
from .tasks import TASKS
from .toasts import desktop_notify, toast

_log = logging.getLogger(__name__)


class GameLinksMixin:
    # ===== Games: game card and profile ↔ game links =====
    def _open_game(self, game):
        self._game_card.set_game(game)
        # A scan that ends selects a game by itself; that must not take the "What changed?" page away.
        if self._sidebar_stack.currentIndex() == self.TAB_GAMES and (
                self._right_stack.currentIndex() != self.PAGE_CHANGES or self._games_list.list.hasFocus()):
            self._right_stack.setCurrentIndex(self.PAGE_GAMES)

    def _on_game_clicked(self, _item):
        if self._right_stack.currentIndex() == self.PAGE_CHANGES and self._game_card.game:
            self._right_stack.setCurrentIndex(self.PAGE_GAMES)       # the game that was selected already

    def open_changes(self):
        if self._sidebar_stack.currentIndex() != self.TAB_GAMES:
            self._switch_tab(self.TAB_GAMES)
        if self._changes_page.layout() is None:                      # built on first use
            lay = QVBoxLayout(self._changes_page)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.addWidget(ChangesPage(self._changes, self._changes_page))
        self._right_stack.setCurrentIndex(self.PAGE_CHANGES)

    def _update_changes_btn(self):
        n = len(self._changes.changes())
        self._changes_btn.setVisible(bool(n))
        self._changes_btn.setText(f"Δ {n}")
        tip = tr("What changed? {value_1} new").format(value_1=n)
        self._changes_btn.setToolTip(tip)
        self._changes_btn.setAccessibleName(tip)

    def _on_game_written(self, target: dict):
        """A sync tab wrote the editor to a game: remember which profile it was."""
        key = game_key_for_target(target)
        if not key:
            return
        LINKS.record(key, name=plain_title(target.get("title", "")),
                     launcher=str(target.get("kind", "")).capitalize(), target=target,
                     profile=self.settings_manager.get_current_profile(), fp=state_fp(self.capture_state()))

    def _palette_games(self) -> List[dict]:
        links = LINKS.all(fields=("profile",))
        return [dict(kind="game", key=g.key, title=g.name, sub=tr("Game") + f" · {g.launcher}", desc="game",
                     value=(links.get(g.key) or {}).get("profile") or "",
                     fav=FAVS.is_fav("game", g.key), fav_kind="game", fav_key=g.key) for g in self._games_list.games]

    # ===== Starting a game =====
    def play_game(self, game):
        """Start a game through its launcher. When the game would run without what was changed for it,
        ask first: that is easy to forget and looks like a setting without effect."""
        ln = LINKS.get(game.key)
        prof = ln.get("profile")
        edited = bool(prof) and self._dirty and self.settings_manager.get_current_profile() == prof
        code, state = link_status(ln, self.settings_manager.get_profiles())
        behind = code in ("behind", "never", "moved")
        target = ln.get("target") or default_target(game)
        if target and (edited or behind):
            why = state if code == "moved" and not edited else (tr("The editor has unsaved changes to “{profile}”, the profile of this game.") if edited else
                   tr("“{profile}” has changes that were not written to this game yet.")).format(profile=prof)
            box = QMessageBox(QMessageBox.Question, tr("Play {game}").format(game=game.name), why, parent=self)
            write = box.addButton((tr("Save and play") if is_live(ln) and code != "moved" else tr("Save, write and play")) if edited else tr("Write and play"), QMessageBox.AcceptRole)
            plain = box.addButton(tr("Play without them"), QMessageBox.ActionRole)
            box.addButton(QMessageBox.Cancel)
            box.setDefaultButton(write)
            box.exec()
            if box.clickedButton() is write:
                if edited:
                    self._output_bar._save_to_profile()
                    if self._dirty:
                        return                       # the save failed or was cancelled
                if is_live(ln) and code != "moved":  # saving was enough
                    self._start_game(game)
                    return
                results = self.write_profile_to_games(prof, [(game.key, game.name, target)], confirm=False,
                                                      ask_source=True)
                if not results or not results[0][1]:
                    return
            elif box.clickedButton() is not plain:
                return
        self._start_game(game)

    def _start_game(self, game):
        argv = play_argv(game)
        worker = self._launch_check_for(game) if argv else None
        if not argv:
            toast(tr("DRSTool can only start Steam, Lutris and Heroic games."), "warn", 5000)
        elif start_detached(argv):
            if worker is not None:
                self._run_launch_check(worker)
            toast(tr("Starting {game} through {launcher}…").format(game=game.name, launcher=game.launcher), "ok", 5000)
        else:
            toast(tr("Could not start {value_1}").format(value_1=argv[0]), "error", 6000)

    # ===== After Play: did the settings arrive? =====
    def _launch_check_for(self, game):
        """The check for this start, or None. Only a profile that the game really was given is a
        yardstick: after "Play without them" the saved one is not."""
        ln = LINKS.get(game.key)
        prof = self.settings_manager.get_profiles().get(ln.get("profile") or "")
        if not isinstance(prof, dict):
            return None
        fp = profile_fp(prof)
        if not is_live(ln) and ln.get("fp") != fp:
            return None
        return make_worker(game, ln, prof, fp)

    def _run_launch_check(self, worker):
        old = getattr(self, "_launch_checker", None)
        if old is not None:
            old.requestInterruption()                # the newest start is the one that counts
        self._launch_checker = worker
        worker.done.connect(lambda check, w=worker: self._on_launch_checked(w, check))
        TASKS.retain(worker)
        worker.start()

    def _on_launch_checked(self, worker, check):
        if self._launch_checker is worker:
            self._launch_checker = None
        game, text = worker.game, result_text(worker.game.name, check)
        if not text:
            return
        LINKS.set_field(game.key, "check", {**check.summary(), "at": time.time(), "profile": worker.profile,
                                            "fp": worker.fp}, name=game.name)
        if check.status == "problem":
            toast(text, "warn", 10 * 60_000,         # the user is in the game now
                  (tr("Show"), lambda: self._show_live_process(check.pid, worker.profile)))
        else:
            toast(text, "warn" if check.no_nvapi else "ok" if check.status == "ok" else "info", 9000)
        if not self.isActiveWindow():
            desktop_notify("DRSTool", text)

    def _show_live_process(self, pid: int, profile: str):
        self.navigate_to({"kind": "tool", "key": "Live process"})
        self._extra_tools.live.show_process(pid, profile)

    def _apply_target(self, target: dict) -> tuple:
        tab = {"lutris": "Lutris", "steam": "Steam", "heroic": "Heroic", "bottles": "Bottles"}.get(target.get("kind"))
        if tab is None:
            return False, f"no sync tab for “{target.get('kind')}”"
        return self.sync_page(tab).apply_target(target)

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
        steam = [t.get("path") for _k, _n, t in items if t.get("kind") == "steam"]
        closed = free_steam(self, tr("Write to game"), self.sync_page("Steam").backend.busy(), steam[0]) if steam else ""
        if steam and not closed and len(steam) == len(items):
            return []                                # with other launchers' games in the list those are written
        results = []
        for _key, name, target in items:
            ok, msg = self._apply_target(target)
            results.append((name, ok, msg))
        bad = [r for r in results if not r[1]]
        what = f"“{profile}”" if profile else tr("the editor")
        if not bad:
            game = self._games_list.game(items[0][0]) if len(items) == 1 else None
            action = None
            if game is not None and game_uri(game):
                action = (tr("▶ Play"), lambda: self._start_game(game))
            elif closed == CLOSED:
                action = (tr("Start Steam"), lambda: start_detached(launcher_argv("steam", steam[0])))
            toast(tr('Wrote {value_1} to {value_2} game(s)').format(value_1=what,
                     value_2=len(results)), "ok", 9000 if action else 6000, action)
        else:
            QMessageBox.warning(
                self, tr("Write to game"),
                tr('Wrote {value_1} to {value_2} of {value_3} game(s).\n\n').format(value_1=what,
                   value_2=len(results) - len(bad),
                   value_3=len(results))
                + "\n".join(f"{'✔' if ok else '✖'} {n}: {m}" for n, ok, m in results))
        return results

    def load_profile_for_game(self, name: str) -> bool:
        if self._dirty and QMessageBox.question(
                self, tr("Load profile"),
                tr("Load “{value_1}”? The editor's unsaved changes are replaced (Ctrl+Z brings them back).").format(value_1=name),
                QMessageBox.Ok | QMessageBox.Cancel, QMessageBox.Ok) != QMessageBox.Ok:
            return False
        if not self.load_profile_by_name(name):
            return False
        toast(tr('Loaded “{value_1}” into the editor').format(value_1=name), "ok")
        return True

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
            text = (tr("1 game uses an older version of “{value_2}”") if n == 1 else
                    tr("{value_1} games use an older version of “{value_2}”"))
            toast(text.format(value_1=n, value_2=name), "info", 15000,
                  (tr("Update…"), lambda: self.open_linked_games(name)))
