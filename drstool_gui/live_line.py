"""The "live line" option of the launcher pages: write `drstool --run @game` instead of the settings."""

from PySide6.QtWidgets import QCheckBox

from drstool_core import run_target

from .i18n import tr
from .theme import T


class LiveLineCheck(QCheckBox):
    """Ticked = the game reads its linked profile at every start. Greyed out, with the reason as the
    tooltip, where the launcher could not run `drstool`."""

    def __init__(self, parent=None):
        super().__init__(tr("Live line: read the saved profile at every start"), parent)
        self.setStyleSheet(f"color:{T['text2']};")
        self._why = {
            "": tr("Writes  drstool --run @game  instead of the settings and removes the ones written before.\n"
                   "Later profile changes, and another profile linked on the Games page, apply without writing again."),
            "sandbox": tr("Not available: this launcher runs in a sandbox (Flatpak / Snap) that cannot start drstool."),
            "not-installed": tr("Not available: there is no drstool command on the PATH (DRSTool runs from its folder)."),
            "renamed": tr("Not available: the name of the DRSTool file must end in .AppImage."),
        }
        self.setToolTip(self._why[""])
        # Its own checkbox; the page puts it below this one.
        self.guard = QCheckBox(tr("Safe launch: after two crashes at start, use the last settings that worked"))
        self.guard.setStyleSheet(f"color:{T['text2']}; margin-left:20px;")
        self.guard.setToolTip(tr("Adds  --guard  to the live line. DRSTool then stays in the background while the game runs and\n"
                                 "records how it ended. A crash = the game ends with an error in its first 60 seconds."))
        self.guard.setEnabled(False)
        self.toggled.connect(self.guard.setEnabled)

    def command(self, game_key: str = "") -> str:
        return run_target.live_command(game_key, guard=self.guard.isChecked())

    def mark(self) -> dict:
        """What a link remembers about the written line."""
        if not self.isChecked():
            return {}
        return run_target.mark(self.guard.isChecked())

    def use_for(self, data_path, written: bool, guarded: bool = False) -> None:
        """A game was selected: `written` = its launcher config holds the live line now."""
        self.guard.setChecked(guarded)
        self.guard.setEnabled(written)
        reason = run_target.live_unavailable(data_path)
        self.setEnabled(not reason or written)         # an existing line can always be taken out
        self.setToolTip(self._why[reason])
        self.setChecked(written)


def need_profile_text() -> str:
    return tr("⚠ Save this configuration as a profile first: the live line uses the profile linked to the game.")
