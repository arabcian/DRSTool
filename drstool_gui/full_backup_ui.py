"""Full backup: the dialogs, the settings behind them and the folder that mirrors the profiles.
The work is done in drstool_core.full_backup and drstool_core.profile_mirror."""

import logging
import time
from pathlib import Path
from typing import Dict, Optional

from PySide6.QtCore import QFileSystemWatcher, QObject, QSettings, Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QMessageBox,
    QPushButton, QVBoxLayout,
)

from drstool_core import full_backup as fb, profile_mirror as pm

from .base import APP_ID
from .favorites import FAVS
from .i18n import tr
from .links import LINKS
from .theme import btn_ss, HINT_SS, T
from .toasts import toast

_log = logging.getLogger(__name__)

SECTION_NAMES = {"profiles": "Profiles", "links": "Which game uses which profile", "catalog": "Personal catalog",
                 "recipes": "My recipes", "dxvk": "dxvk.conf files", "flm": "vk_flip_meter settings",
                 "favorites": "Favorites", "appearance": "Appearance and language"}
_MODES = ((fb.MERGE, "Add what is missing"), (fb.REPLACE, "Replace"), (fb.SKIP, "Skip"))


def read_settings() -> Dict[str, object]:
    qs = QSettings(APP_ID, APP_ID)
    return {k: qs.value(k) for k in (*fb.FAVORITES, *fb.APPEARANCE) if qs.contains(k)}


def save_settings(values: Dict[str, object]) -> None:
    qs = QSettings(APP_ID, APP_ID)
    for key, value in values.items():
        if value is None:
            qs.remove(key)
        else:
            qs.setValue(key, value)
    qs.sync()


def count_text(count: fb.Count) -> str:
    parts = [text.format(value_1=n) for n, text in (
        (count.added, tr("{value_1} new")), (count.changed, tr("{value_1} changed")),
        (count.removed, tr("{value_1} removed"))) if n]
    return ", ".join(parts) or tr("no change")


def flagged_text(data: dict) -> str:
    return "\n".join(f"{name}: {', '.join(names)}" for name, names in fb.flagged(data).items())


def recover_interrupted() -> None:
    """At startup: put back the files of a restore that was cut off half way."""
    for item in fb.recover():
        if item["notes"]:
            toast(tr("An interrupted restore could not be rolled back completely: {value_1}").format(
                value_1=item["folder"]), "warn", 15000)
        else:
            toast(tr("An interrupted restore was rolled back."), "info", 9000)


def _label(text: str, style: str = "", parent=None) -> QLabel:
    label = QLabel(text, parent)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setStyleSheet(style)
    return label


class BackupDialog(QDialog):
    """Save, restore, and the folder with one file per profile."""

    def __init__(self, window):
        super().__init__(window)
        self._window = window
        self.setWindowTitle(tr("Full backup"))
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.addWidget(_label(tr("One file with everything you made here, for another computer or a new installation.")))
        lay.addWidget(_label(tr("Included: {value_1}").format(
            value_1=", ".join(tr(n) for n in SECTION_NAMES.values())), HINT_SS))
        lay.addWidget(_label(tr("Not included: {value_1}").format(value_1=", ".join(tr(n) for n in fb.LEFT_OUT)), HINT_SS))
        row = QHBoxLayout()
        for text, style, act in ((tr("Save backup…"), "primary", self._save), (tr("Restore backup…"), "default", self._open)):
            b = QPushButton(text)
            b.setStyleSheet(btn_ss(style, "md"))
            b.clicked.connect(act)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        head = _label(tr("Folder with one file per profile"), f"color:{T['text']};font-weight:600;margin-top:8px;")
        lay.addWidget(head)
        lay.addWidget(_label(tr("Every saved profile is also written to this folder, for git or Syncthing. DRSTool does not "
                                "send it anywhere. When a file there changes, DRSTool asks before it takes the change."),
                             HINT_SS))
        row = QHBoxLayout()
        self._folder = _label("")
        row.addWidget(self._folder, 1)
        choose = QPushButton(tr("Choose…"))
        choose.setStyleSheet(btn_ss("default", "sm"))
        choose.clicked.connect(self._choose)
        row.addWidget(choose)
        self._stop = QPushButton(tr("Stop"))
        self._stop.setStyleSheet(btn_ss("ghost", "sm"))
        self._stop.setToolTip(tr("The files stay in the folder"))
        self._stop.clicked.connect(lambda: self._set_folder(""))
        row.addWidget(self._stop)
        lay.addLayout(row)
        box = QDialogButtonBox(QDialogButtonBox.Close)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        self._show_folder()

    def _show_folder(self):
        folder = self._window._mirror.folder()
        self._folder.setText(folder or tr("No folder chosen"))
        self._stop.setVisible(bool(folder))

    def _choose(self):
        folder = QFileDialog.getExistingDirectory(self, tr("Folder with one file per profile"),
                                                  self._window._mirror.folder() or str(Path.home()))
        if folder:
            self._set_folder(folder)

    def _set_folder(self, folder: str):
        self._window._mirror.set_folder(folder)
        self._show_folder()

    def _save(self):
        name = str(Path.home() / f"drstool-backup-{time.strftime('%Y%m%d')}.zip")
        path, _f = QFileDialog.getSaveFileName(self, tr("Save backup"), name, "ZIP (*.zip)")
        if not path:
            return
        try:
            fb.write(Path(path), fb.collect(read_settings()))
        except (OSError, ValueError) as ex:
            QMessageBox.warning(self, tr("Full backup"), str(ex))
            return
        toast(tr("Backup saved: {value_1}").format(value_1=path), "ok", 8000)

    def _open(self):
        path, _f = QFileDialog.getOpenFileName(self, tr("Restore backup"), str(Path.home()), "ZIP (*.zip)")
        if not path:
            return
        try:
            data = fb.read(Path(path))
        except (OSError, ValueError) as ex:
            QMessageBox.warning(self, tr("Restore backup"), str(ex) + "\n\n" + tr("Nothing was changed."))
            return
        if RestoreDialog(self._window, data).exec() == QDialog.Accepted:
            self.accept()


class RestoreDialog(QDialog):
    def __init__(self, window, data: dict):
        super().__init__(window)
        self._window, self._data = window, data
        self._plan: Optional[fb.Plan] = None
        self.setWindowTitle(tr("Restore backup"))
        self.setMinimumWidth(620)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.addWidget(_label(tr("Choose what to do with each part. “Add what is missing” keeps everything that is here. "
                                "The state before is saved first."), HINT_SS))
        grid = QGridLayout()
        grid.setColumnStretch(2, 1)
        self._modes: Dict[str, QComboBox] = {}
        self._counts: Dict[str, QLabel] = {}
        for row, section in enumerate(s for s in fb.SECTIONS if s in data):
            name = QLabel(tr(SECTION_NAMES[section]))
            combo = self._modes[section] = QComboBox()
            for mode, text in _MODES:
                combo.addItem(tr(text), mode)
            name.setBuddy(combo)
            combo.setAccessibleName(name.text())
            combo.currentIndexChanged.connect(lambda _i: self._refresh())
            count = self._counts[section] = QLabel("")
            count.setStyleSheet(f"color:{T['muted']};")
            for column, w in enumerate((name, combo, count)):
                grid.addWidget(w, row, column)
        lay.addLayout(grid)
        self._keep = QCheckBox(tr("Also restore the variables that load libraries, programs or shell code"))
        self._keep.setChecked(True)
        self._keep.toggled.connect(lambda _on: self._refresh())
        flags = flagged_text(data)
        lay.addWidget(self._keep)
        lines = flags.split("\n")
        flag_label = _label("\n".join(lines[:8] + (["…"] if len(lines) > 8 else [])), f"color:{T['warn']};font-size:12px;")
        lay.addWidget(flag_label)
        self._keep.setVisible(bool(flags))
        flag_label.setVisible(bool(flags))
        self._note = _label("", f"color:{T['warn']};font-size:12px;")
        lay.addWidget(self._note)
        box = QDialogButtonBox(QDialogButtonBox.Cancel)
        self._go = box.addButton(tr("Restore"), QDialogButtonBox.AcceptRole)
        box.rejected.connect(self.reject)
        box.accepted.connect(self._restore)
        lay.addWidget(box)
        self._refresh()

    def _refresh(self):
        modes = {s: c.currentData() for s, c in self._modes.items()}
        try:
            self._plan = fb.plan(self._data, modes, read_settings(), keep_flagged=self._keep.isChecked())
            held = ", ".join(self._plan.held_back)
            note = tr("Not added, because the base profile is different here: {value_1}").format(value_1=held) if held else ""
        except (OSError, ValueError) as ex:
            self._plan, note = None, str(ex)
        self._note.setText(note)
        self._note.setVisible(bool(note))
        self._go.setEnabled(bool(self._plan))
        for section, label in self._counts.items():
            count = self._plan.counts.get(section) if self._plan else None
            label.setText(count_text(count) if count is not None else "")

    def _restore(self):
        try:
            folder = fb.apply(self._plan, read_settings(), save_settings)
        except (OSError, ValueError, RuntimeError) as ex:
            QMessageBox.warning(self, tr("Restore backup"), str(ex) + "\n\n" + tr("Nothing was changed."))
            self._refresh()
            return
        _log.info("backup restored, state before: %s", folder)
        w = self._window
        w.settings_manager.reload_from_disk(False)
        FAVS.reload()
        LINKS.changed.emit()
        toast(tr("Backup restored. The state before is in {value_1}").format(value_1=folder), "ok", 15000,
              (tr("Restart now"), w._restart_now))
        self.accept()


class ProfileMirror(QObject):
    """Writes the profile folder after every save and watches it for changes from outside."""

    def __init__(self, window, banner):
        super().__init__(window)
        self._window, self._banner = window, banner
        self._watch = QFileSystemWatcher(self)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(800)           # git and Syncthing replace many files at once
        self._timer.timeout.connect(self.sync)
        self._watch.directoryChanged.connect(lambda _p: self._timer.start())
        self._watch.fileChanged.connect(lambda _p: self._timer.start())
        window.settings_manager.disk_written.connect(self._timer.start)
        QTimer.singleShot(2500, self, self.sync)

    def folder(self) -> str:
        return str(QSettings(APP_ID, APP_ID).value("backup/mirror_dir", "") or "")

    def set_folder(self, folder: str):
        QSettings(APP_ID, APP_ID).setValue("backup/mirror_dir", folder)
        self._banner.drop("mirror")
        self.sync()

    def sync(self, overwrite: bool = False):
        folder = self.folder()
        if not folder:
            if self._watch.directories() + self._watch.files():
                self._watch.removePaths(self._watch.directories() + self._watch.files())
            return
        sm = self._window.settings_manager
        if sm.disk_differs():                  # another window saved: its banner is settled first
            return
        try:
            found = pm.Mirror(Path(folder)).save(sm.get_raw_profiles(), overwrite=overwrite)
        except (OSError, ValueError) as ex:
            _log.warning("profile folder: %s", ex)
            self._window.statusBar().showMessage(tr("The profile folder was not updated: {value_1}").format(value_1=ex),
                                                 9000, "warn")
            return
        self._arm(folder)
        if found:
            self._ask(found)
        else:
            self._banner.drop("mirror")

    def _arm(self, folder: str):
        paths = {folder, *map(str, Path(folder).glob("*.json"))}       # a file edited in place is no directory event
        have = set(self._watch.directories() + self._watch.files())
        if have - paths:
            self._watch.removePaths(sorted(have - paths))
        if paths - have:
            self._watch.addPaths(sorted(paths - have))

    def _ask(self, found: pm.Incoming):
        parts = [text.format(value_1=n) for n, text in (
            (len(found.changed), tr("{value_1} changed or new")), (len(found.removed), tr("{value_1} removed")),
            (len(found.broken), tr("{value_1} unreadable"))) if n]
        actions = [(tr("Keep mine, overwrite the folder"), lambda: self.sync(overwrite=True))]
        if found.changed or found.removed:
            actions.insert(0, (tr("Take the changes…"), lambda: self._take(found)))
        self._banner.post("mirror", tr("The profile folder was changed outside DRSTool: {value_1}. It is not updated until "
                                       "you decide.").format(value_1=", ".join(parts)), actions)

    def _take(self, found: pm.Incoming):
        lines = [f"+ {n}" for n in found.changed] + [f"− {n}" for n in found.removed]
        text = "\n".join(lines[:15] + (["…"] if len(lines) > 15 else []))
        if flags := flagged_text({"profiles": found.changed}):
            text += "\n\n" + tr("These load libraries, programs or shell code:") + "\n" + flags
        if QMessageBox.question(self._window, tr("Take the changes…"), text, QMessageBox.Ok | QMessageBox.Cancel,
                                QMessageBox.Ok) != QMessageBox.Ok:
            self._ask(found)
            return
        sm = self._window.settings_manager
        if sm.restore_all_profiles(pm.take(sm.get_raw_profiles(), found)):
            toast(tr("Profiles taken from the folder. The profile history has the state before."), "ok", 8000)
