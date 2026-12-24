"""Writing Steam's files needs Steam closed. Offer to close it instead of sending the user away."""

import os

from PySide6.QtCore import QProcess, QTimer
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QMessageBox, QProgressBar, QVBoxLayout

from drstool_core.game_launch import launcher_argv

from .base import _proc_running
from .i18n import tr
from .toasts import toast

FREE, CLOSED = "free", "closed"             # free_steam(): it was not running / it was closed for this


def steam_running() -> bool:
    return _proc_running("steam", "steamwebhelper")


def steam_game_running() -> bool:
    """Steam starts every game below  reaper SteamLaunch AppId=<id> -- …"""
    try:
        pids = [d.name for d in os.scandir("/proc") if d.name.isdigit()]
    except OSError:
        return False
    for pid in pids:
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                args = f.read(4096).split(b"\0")
        except OSError:
            continue
        if b"SteamLaunch" in args and any(a.startswith(b"AppId=") for a in args):
            return True
    return False


def start_detached(argv: list) -> bool:
    res = QProcess.startDetached(argv[0], argv[1:])
    return bool(res[0] if isinstance(res, tuple) else res)


class _ClosingSteam(QDialog):
    """Waits until every Steam process is gone. Accepted = Steam has written its files and left."""
    POLL_MS, SETTLE_MS, LIMIT_MS = 400, 600, 45000

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Closing Steam"))
        self.setModal(True)
        self.setMinimumWidth(360)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        lay.addWidget(QLabel(tr("Waiting for Steam to save its files and close…")))
        bar = QProgressBar()
        bar.setRange(0, 0)
        bar.setTextVisible(False)
        bar.setFixedHeight(6)
        lay.addWidget(bar)
        box = QDialogButtonBox(QDialogButtonBox.Cancel)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        self.timed_out = False
        self._waited = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)
        self._timer.start(self.POLL_MS)

    def _poll(self):
        self._waited += self.POLL_MS
        if not steam_running():
            self._timer.stop()
            QTimer.singleShot(self.SETTLE_MS, self.accept)
        elif self._waited >= self.LIMIT_MS:
            self._timer.stop()
            self.timed_out = True
            self.reject()


def free_steam(parent, title: str, reason: str, data_path=None) -> str:
    """-> FREE | CLOSED | "" (Steam is still running; the user knows, do not write).
    `data_path`: the file to be written, which tells a native from a Flatpak Steam."""
    if not steam_running():
        return FREE
    argv = launcher_argv("steam", data_path)
    if argv[0].endswith("xdg-open") or steam_game_running():
        extra = "" if argv[0].endswith("xdg-open") else "\n\n" + tr("A Steam game is running. Finish it first.")
        QMessageBox.warning(parent, title, reason + extra)
        return ""
    box = QMessageBox(QMessageBox.Question, title, reason, parent=parent)
    box.setInformativeText(tr("DRSTool can close Steam now and go on when it has finished. Running downloads pause."))
    close = box.addButton(tr("Close Steam and continue"), QMessageBox.AcceptRole)
    box.addButton(QMessageBox.Cancel)
    box.setDefaultButton(close)
    box.exec()
    if box.clickedButton() is not close:
        return ""
    if not start_detached([*argv, "-shutdown"]):
        QMessageBox.warning(parent, title, tr("Could not start {value_1}").format(value_1=argv[0]))
        return ""
    wait = _ClosingSteam(parent)
    if wait.exec() == QDialog.Accepted:
        return CLOSED
    if wait.timed_out:
        QMessageBox.warning(parent, title, tr("Steam did not close in time. Close it yourself and try again."))
    return ""


def offer_steam_start(data_path=None):
    """After a write that closed Steam."""
    toast(tr("Steam was closed for this change"), "info", 12000,
          (tr("Start Steam"), lambda: start_detached(launcher_argv("steam", data_path))))
