"""Game card: turn OptiScaler on or off through Proton (drstool_core/optiscaler.py)."""

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QVBoxLayout

from drstool_core import optiscaler, optiscaler_files

from .game_card_common import _esc
from .i18n import tr
from .state import state_from_profile
from .theme import T
from .toasts import toast
from .tool_ui import _tool_btn


def reason_text(reason: str, status: optiscaler.Status) -> str:
    return {
        optiscaler.ANTI_CHEAT: tr("This game has anti-cheat ({names}). A foreign DLL in the game can get the account "
                                  "banned, so DRSTool does not turn OptiScaler on here."),
        optiscaler.INSTALLED: tr("OptiScaler is already in the game folder: {folders}. Remove it there first; "
                                 "two copies get in each other's way."),
        optiscaler.NOT_PROTON: tr("The game does not run with Proton. This way needs Proton-GE or Proton-CachyOS."),
        optiscaler.NOT_MENTIONED: tr("The scripts of {build} do not mention OptiScaler, so the variable probably does "
                                     "nothing with it. Proton-GE and Proton-CachyOS 11 can use it."),
        optiscaler.BUILD_UNKNOWN: tr("It is not known if the game's Proton build can use OptiScaler. Proton-GE and "
                                     "Proton-CachyOS 11 can."),
        optiscaler.SCAN_INCOMPLETE: tr("The game folder could not be searched completely, so anti-cheat may have been "
                                       "missed. Do not use OptiScaler in a game with anti-cheat or in online matches."),
        optiscaler.STREAMLINE: tr("The profile also sets PROTON_STREAMLINE_UPGRADE, which cannot be combined with OptiScaler."),
    }[reason].format(names=", ".join(status.anti_cheat), folders=", ".join(status.folders), build=status.build or "?")


class OptiScalerMixin:
    """OptiScaler dialog of GameCardWidget."""

    def _optiscaler_env(self) -> dict | None:
        """Variables of the linked profile, None without one."""
        prof = self.sm.get_profiles().get(self.link().get("profile") or "")
        return state_from_profile(prof)["env"] if isinstance(prof, dict) else None

    def _optiscaler_status(self) -> optiscaler.Status | None:
        """None while the game's folders are still being read."""
        dlls, facts = self._info.get("dlls"), self._info.get("optiscaler")
        if dlls is None or facts is None:
            return None
        env = self._optiscaler_env() or {}
        listed = ((self._info.get("pdb") or {}).get("awacy") or {}).get("anticheats") or []
        there = list(dlls.get("optiscaler") or [])
        own = optiscaler_files.installed(self.game.key)      # the card may have been read before the installation
        if own is not None and str(own.folder) not in [os.path.realpath(folder) for folder, _version in there]:
            there.append((str(own.folder), own.version))
        return optiscaler.check(facts, env, anti_cheat=[*(dlls.get("anti_cheat") or []), *listed], installed=there,
                                scan_complete=not (dlls.get("error") or dlls.get("truncated")))

    def _open_optiscaler(self):
        if self.game is None:
            return
        status = self._optiscaler_status()
        if status is None:
            toast(tr("The game folder is still being read"), "info")
            return
        linked = isinstance(self.sm.get_profiles().get(self.link().get("profile") or ""), dict)
        dialog = QDialog(self)
        dialog.setWindowTitle(f"OptiScaler · {self.game.name}")
        dialog.resize(620, 380)
        lay = QVBoxLayout(dialog)
        head = tr("On in the linked profile") if status.enabled else tr("Off in the linked profile")
        lines = [f"<h3>{_esc(head if linked else tr('No profile'))}</h3>",
                 _esc(tr("OptiScaler lets a game use another upscaler (DLSS, FSR, XeSS) and can add frame generation. "
                         "Proton downloads it and puts it into the game when it starts; DRSTool only sets "
                         "PROTON_USE_OPTISCALER in the profile. It does not work with every game."))]
        for reason in status.reasons:
            blocking = reason in optiscaler.BLOCKING
            lines.append(f'<span style="color:{T["danger" if blocking else "warn"]}">{"✖" if blocking else "⚠"} '
                         f'{_esc(reason_text(reason, status))}</span>')
        if status.name:
            lines.append(_esc(tr("The game has its own dxgi.dll, so {name} is chosen for OptiScaler.").format(name=status.name)))
        if not linked:
            lines.append(_esc(tr("Link a saved profile to this game first.")))
        lines.append(tr("Separate project, not part of DRSTool. Source and license:")
                     + f' <a href="{optiscaler.SOURCE}">{optiscaler.SOURCE}</a>')
        text = QLabel("<br><br>".join(lines))
        text.setTextFormat(Qt.RichText)
        text.setWordWrap(True)
        text.setOpenExternalLinks(True)
        text.setTextInteractionFlags(Qt.TextBrowserInteraction)
        lay.addWidget(text, 1)
        row = QHBoxLayout()
        change = _tool_btn(tr("Turn off…") if status.enabled else tr("Turn on…"), bold=True)
        change.setObjectName("change")
        change.setEnabled(linked and (status.enabled or not status.blocked))
        change.clicked.connect(lambda: self._optiscaler_change(status, dialog))
        row.addWidget(change)
        files = _tool_btn(tr("Files in the game folder…"))
        files.setObjectName("files")
        files.setToolTip(tr("For a Proton or Wine build that cannot add OptiScaler itself"))
        files.clicked.connect(lambda: self._open_optiscaler_files(dialog))
        row.addWidget(files)
        row.addStretch(1)
        close = _tool_btn(tr("Close"))
        close.clicked.connect(dialog.reject)
        row.addWidget(close)
        lay.addLayout(row)
        dialog.exec()

    def _open_optiscaler_files(self, dialog: QDialog):
        from .game_card_optiscaler_files import OptiScalerFilesDialog
        files = OptiScalerFilesDialog(self, self._optiscaler_status())
        files.exec()
        if files.changed:
            dialog.accept()
            self.reload()

    def _optiscaler_change(self, status: optiscaler.Status, dialog: QDialog):
        on = not status.enabled
        if self._change_linked_profile(tr("Turn OptiScaler on") if on else tr("Turn OptiScaler off"),
                                       lambda env: optiscaler.changes(status, on, env)):
            toast(tr("Saved in “{name}”. Write the profile to the game to use it.").format(name=self.link().get("profile")), "ok")
            dialog.accept()
