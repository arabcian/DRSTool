"""Moving games to another Proton / Wine build: game list, preview, write, undo."""

import logging
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox,
    QPlainTextEdit, QVBoxLayout,
)

from drstool_core import game_scan, runner_migration as rm

from .base import _proc_running
from .i18n import tr
from .steam_process import CLOSED, free_steam, offer_steam_start, steam_running
from .tasks import TASKS
from .theme import btn_ss, HINT_SS
from .toasts import toast
from .widgets import _COMBO_QSS, _MONO_BOX_QSS

_log = logging.getLogger(__name__)


def _steam_reason() -> str:
    return tr("Steam is running — close it first (it rewrites config.vdf on exit).")


class _ScanThread(QThread):
    scanned = Signal(object, object, object)          # games, names of the old build, installed builds

    def __init__(self, builds: List[Path]):
        super().__init__()
        self._builds = builds

    def run(self):
        try:
            games = game_scan.scan_all().games
            names = [n for b in self._builds for n in rm.names_of(str(b))]
            installed = rm.all_builds()
        except Exception:                             # noqa: BLE001 - shown as an empty list
            _log.exception("scan for the migration failed")
            games, names, installed = [], [], {}
        self.scanned.emit(games, names, installed)


class MigrateDialog(QDialog):
    migrated = Signal(str)                            # a line for the Tool Manager log

    def __init__(self, builds: List[Path], parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Move games to another build"))
        self.resize(760, 600)
        self._games: list = []
        self._names: List[str] = []
        self._plan: Optional[rm.Plan] = None
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("From {value_1} to:").format(value_1=", ".join(b.name for b in builds))))
        self._target = QComboBox()
        self._target.setStyleSheet(_COMBO_QSS)
        self._target.currentIndexChanged.connect(self._list_games)
        row.addWidget(self._target, 1)
        lay.addLayout(row)
        self._list = QListWidget()
        self._list.setAccessibleName(tr("Games that use this build"))
        self._list.itemChanged.connect(lambda _i: self._timer.start())
        lay.addWidget(self._list, 1)
        self._diff = QPlainTextEdit()
        self._diff.setReadOnly(True)
        self._diff.setStyleSheet(_MONO_BOX_QSS)
        self._diff.setAccessibleName(tr("Changes in the launcher files"))
        lay.addWidget(self._diff, 1)
        note = QLabel(tr(rm.PREFIX_NOTE))
        note.setWordWrap(True)
        note.setStyleSheet(HINT_SS)
        lay.addWidget(note)
        self._status = QLabel(tr("Looking for games…"))
        self._status.setWordWrap(True)
        lay.addWidget(self._status)
        box = QDialogButtonBox(QDialogButtonBox.Cancel)
        self._go = box.addButton(tr("Move games"), QDialogButtonBox.AcceptRole)
        self._go.setStyleSheet(btn_ss("primary"))
        self._go.setEnabled(False)
        box.accepted.connect(self._apply)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        self._timer = QTimer(self)                    # several boxes ticked at once: one preview
        self._timer.setSingleShot(True)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._preview)
        self._scan = TASKS.retain(_ScanThread(builds))
        self._scan.scanned.connect(self._on_scanned)
        self._scan.start()

    def _on_scanned(self, games, names, installed):
        self._games, self._names = games, names
        self._target.blockSignals(True)
        for name in sorted(set(installed) - set(names), key=str.casefold, reverse=True):
            self._target.addItem(f"{name}   ({', '.join(sorted(installed[name]))})", name)
        self._target.blockSignals(False)
        self._list_games()

    def _compute(self, keys=None) -> Optional[rm.Plan]:
        target = self._target.currentData()
        if not target or not self._names:
            return None
        try:
            return rm.plan(self._games, self._names, target, keys=keys)
        except (OSError, ValueError) as ex:
            self._status.setText(str(ex))
            return None

    def _list_games(self, *_):
        """All games of the old build; blocked ones say why and cannot be ticked."""
        self._list.blockSignals(True)
        self._list.clear()
        plan = self._compute()
        for item in plan.items if plan else ():
            name = tr("Steam default (games without their own build)") if item.key == "steam:0" else item.name
            text = f"{name}   [{item.launcher}]   {item.old}"
            row = QListWidgetItem(text + (f"   —   {tr(item.reason)}" if item.status == rm.BLOCKED else ""))
            row.setData(Qt.UserRole, item.key)
            if item.status == rm.BLOCKED:
                row.setFlags(Qt.ItemIsSelectable)
            else:
                row.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
                row.setCheckState(Qt.Checked)
            row.setToolTip(item.file)
            self._list.addItem(row)
        self._list.blockSignals(False)
        self._preview()

    def _keys(self) -> List[str]:
        rows = (self._list.item(i) for i in range(self._list.count()))
        return [r.data(Qt.UserRole) for r in rows if r.flags() & Qt.ItemIsUserCheckable and r.checkState() == Qt.Checked]

    def _preview(self):
        keys = self._keys()
        self._plan = self._compute(keys) if keys else None
        self._diff.setPlainText(self._plan.diff() if self._plan else "")
        self._go.setEnabled(bool(self._plan and self._plan.files))
        if self._target.count() == 0:
            self._status.setText(tr("No other build is installed."))
        elif self._list.count() == 0:
            self._status.setText(tr("No game is set to use this build."))
        else:
            self._status.setText(tr("{value_1} game(s) selected, {value_2} file(s) change.").format(
                value_1=len(keys), value_2=len(self._plan.files) if self._plan else 0))

    def _apply(self):
        self._timer.stop()
        self._preview()                               # a box ticked right before the click counts
        plan = self._plan
        if plan is None or not plan.files:
            return
        if any(i.launcher == "Heroic" for i in plan.ready) and _proc_running("heroic"):
            QMessageBox.warning(self, self.windowTitle(),
                                tr("Heroic is running — it may overwrite this file when it exits."))
            return
        steam = ""
        config = next((Path(i.file) for i in plan.ready if i.launcher == "Steam"), None)
        if config is not None:
            steam = free_steam(self, self.windowTitle(), _steam_reason(), config)
            if not steam:
                return
            if steam == CLOSED:                       # Steam has just rewritten its file
                self._preview()
                plan = self._plan
        try:
            if plan is None or not plan.files:
                raise ValueError(tr("The files changed; check the list again."))
            folder = rm.apply(plan)
        except (OSError, ValueError, RuntimeError) as ex:
            QMessageBox.critical(self, self.windowTitle(), tr("Nothing was changed: {value_1}").format(value_1=ex))
            self._list_games()
        else:
            message = tr("{value_1} game(s) moved to {value_2}").format(value_1=len(plan.ready), value_2=plan.target)
            window = self.parent()
            toast(message, "ok", 15000, (tr("Undo"), lambda: undo_migration(folder, window)))
            self.migrated.emit(message)
            self.accept()
        if steam == CLOSED:
            offer_steam_start(config)


def undo_migration(folder: Path, parent=None) -> bool:
    try:
        config = next((t for t in rm.targets(folder) if t.name == "config.vdf"), None)
        steam = free_steam(parent, tr("Undo"), _steam_reason(), config) if config is not None else ""
        if config is not None and not steam:
            return False
        count = rm.undo(folder)
    except (OSError, ValueError, KeyError, RuntimeError) as ex:
        toast(tr("Undo failed, nothing was changed: {value_1}").format(value_1=ex), "error", 9000)
        return False
    toast(tr("{value_1} file(s) restored").format(value_1=count), "ok", 5000)
    if steam == CLOSED:
        offer_steam_start(config)
    return True


def recover_interrupted() -> None:
    """At startup: put back the files of a move that was cut off half way."""
    for item in rm.recover(steam_running=steam_running):
        if item["notes"]:
            toast(tr("An interrupted move of games could not be rolled back completely. See the Recovery Center."),
                  "warn", 15000)
        else:
            toast(tr("An interrupted move of games to another build was rolled back."), "info", 9000)
