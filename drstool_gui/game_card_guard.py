"""Game card: what safe launch (`--guard`) does for this game right now."""

import time

from PySide6.QtWidgets import QLabel

from drstool_core import launch_guard

from .dialogs import ChangesDialog
from .game_card_common import _esc, _when
from .i18n import tr
from .links import LINKS, profile_fp
from .theme import T


class GuardMixin:
    """Part of the Profile tile of GameCardWidget; hidden unless safe launch replaces the settings."""

    def _build_guard(self):
        self._guard_label = QLabel("")
        self._guard_label.setWordWrap(True)
        self._guard_label.setStyleSheet(f"color:{T['warn']}; font-size:12px; background:transparent;")
        self.t_profile.body.addWidget(self._guard_label)
        self._guard_diff = self.t_profile.add_button(tr("Difference…"), self._show_guard_diff, "default",
                                                     tr("Compare the crashing profile with the settings used instead"))
        self._guard_lab = self.t_profile.add_button(tr("Search in Crash Lab"), self._guard_to_lab, "default",
                                                    tr("Load the profile and find the setting that crashes the game"))
        self._guard_retry = self.t_profile.add_button(tr("Try the profile again"), self._guard_try_again, "ghost",
                                                      tr("The next start uses the profile and the crash count starts at zero"))

    def _guard_state(self):
        """(decision, last working copy or None) for the linked profile."""
        ln = self.link()
        prof = self.sm.get_profiles().get(ln.get("profile") or "")
        sessions = self._info.get("sessions")
        if not isinstance(prof, dict) or not isinstance(sessions, list) or not any(s.get("guard") for s in sessions):
            return launch_guard.Decision(), None
        copy = launch_guard.KnownGood().load(self.game.key)
        try:
            since = float(ln.get("guard_retry") or 0)
        except (TypeError, ValueError):
            since = 0.0
        return launch_guard.current(sessions, profile_fp(prof), known_fp=copy["fp"] if copy else "", since=since), copy

    def _render_guard(self):
        state, copy = self._guard_state() if self.game is not None else (launch_guard.Decision(), None)
        for w in (self._guard_label, self._guard_diff, self._guard_lab, self._guard_retry):
            w.setVisible(state.active)
        if not state.active:
            return
        text = tr("⚠ Safe launch is active: the profile crashed the game at start {count} times in a row.").format(
            count=state.crashes)
        if state.mode == launch_guard.KNOWN_GOOD:
            text += " " + tr("The next start uses “{name}” as it worked on {when}.").format(
                name=copy.get("name") or "?", when=_when(copy.get("saved_at") or 0))
        else:
            text += " " + tr("The next start uses no DRSTool settings, because no other working copy is known.")
        self._guard_label.setText(text + " " + tr("Changing the profile starts over."))

    def _show_guard_diff(self):
        state, copy = self._guard_state()
        name = self.link().get("profile")
        if not state.active or not name:
            return
        known = state.mode == launch_guard.KNOWN_GOOD
        other = ({**copy["profile"], "env_vars": {**(copy["profile"].get("env_vars") or {}), **copy["env"]}}
                 if known else {})
        ChangesDialog(self.sm.get_profiles()[name], other, _esc(name),
                      tr("last working settings") if known else tr("no settings"),
                      tr("Safe launch"), parent=self).exec()

    def _guard_to_lab(self):
        name, w = self.link().get("profile"), self._win()
        if not name or not hasattr(w, "load_profile_for_game"):
            return
        if not w._editor_matches(name):
            w.load_profile_for_game(name)
        if w._editor_matches(name):                    # not when the user kept the editor's changes
            w._open_bisect()

    def _guard_try_again(self):
        if self.game is not None:
            LINKS.set_field(self.game.key, "guard_retry", time.time(), name=self.game.name)
            self._render_guard()
