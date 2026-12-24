"""Game card: copy OptiScaler into the game's folder and take it out again (drstool_core/optiscaler_files.py)."""

import logging
import os
import threading
import urllib.error
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QMessageBox, QVBoxLayout

from drstool_core import net, optiscaler, optiscaler_files as of, safe_archive
from drstool_core.http_download import DownloadCancelled

from .game_card_common import _esc
from .i18n import tr
from .tasks import TASKS
from .theme import T
from .toasts import toast
from .tool_ui import _tool_btn
from .widgets import _COMBO_QSS

_log = logging.getLogger(__name__)


class _Job(QThread):
    """One function in the background."""
    done = Signal(object)
    failed = Signal(str)
    progress = Signal(str)

    def __init__(self, work):
        super().__init__()
        self._work = work
        self.cancelled = threading.Event()

    def cancel(self):
        self.cancelled.set()

    def run(self):
        try:
            self.done.emit(self._work(self))
        except DownloadCancelled:
            self.failed.emit("")
        except urllib.error.HTTPError as ex:
            self.failed.emit(net.rate_limit_note(ex) or str(ex))
        except Exception as ex:                       # noqa: BLE001 - shown in the dialog
            _log.info("OptiScaler", exc_info=True)
            self.failed.emit(str(ex) or type(ex).__name__)


def _ask(parent, title: str, text: str, details: str = "", yes: str = "") -> bool:
    box = QMessageBox(QMessageBox.Question, title, text, QMessageBox.Cancel, parent)
    box.setTextFormat(Qt.PlainText)
    if details:
        box.setDetailedText(details)
    go = box.addButton(yes or title, QMessageBox.AcceptRole)
    box.setDefaultButton(QMessageBox.Cancel)
    box.exec()
    return box.clickedButton() is go


def _ask_settings(parent, title: str) -> Optional[bool]:
    """Keep the edited settings? None = cancel."""
    answer = QMessageBox.question(
        parent, title, tr("You changed the settings of OptiScaler in this game. Keep a copy outside the game folder "
                          "for the next installation?"),
        QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, QMessageBox.Yes)
    return {QMessageBox.Yes: True, QMessageBox.No: False}.get(answer)


def remove_installation(parent, it: of.Installed) -> bool:
    title = tr("Remove OptiScaler")
    if not _ask(parent, title, tr("Remove the OptiScaler files from {folder}? Only files that DRSTool added are deleted. "
                                  "Close the game first.").format(folder=it.folder)):
        return False
    try:
        keep = False
        if of.changed_settings(it):
            keep = _ask_settings(parent, title)
            if keep is None:
                return False
        left = of.remove(it, keep_settings=keep)
    except (OSError, ValueError, RuntimeError) as ex:
        QMessageBox.warning(parent, title, tr("OptiScaler could not be removed completely: {error}").format(error=ex))
        return False
    if left:
        QMessageBox.information(parent, title, tr("Something else changed these files since the installation, so they "
                                                  "were left in place:") + "\n\n" + "\n".join(left))
    toast(tr("OptiScaler was removed from the game folder"), "ok")
    return True


def remove_record(parent, record: Path) -> bool:
    """The same from the Recovery Center, which only knows the journal's folder."""
    try:
        it = of.read_record(record)
    except (OSError, ValueError) as ex:
        QMessageBox.warning(parent, tr("Remove OptiScaler"), str(ex))
        return False
    return remove_installation(parent, it)


class OptiScalerFilesDialog(QDialog):
    def __init__(self, card, status: optiscaler.Status):
        super().__init__(card)
        self.card, self.game, self.status = card, card.game, status
        self.changed = False
        self.own = of.installed(self.game.key)
        self._job: Optional[_Job] = None
        self._writing = False
        self.setWindowTitle(tr("OptiScaler files · {name}").format(name=self.game.name))
        self.resize(660, 440)
        lay = QVBoxLayout(self)
        self.text = QLabel()
        self.text.setTextFormat(Qt.RichText)
        self.text.setWordWrap(True)
        self.text.setOpenExternalLinks(True)
        self.text.setTextInteractionFlags(Qt.TextBrowserInteraction)
        lay.addWidget(self.text, 1)
        form = QFormLayout()
        self.folder = QComboBox()
        self.folder.setStyleSheet(_COMBO_QSS)
        self.folder.setAccessibleName(tr("Folder of the game program"))
        self.folder.currentIndexChanged.connect(self._list_names)
        other = _tool_btn(tr("Other folder…"))
        other.clicked.connect(self._other_folder)
        row = QHBoxLayout()
        row.addWidget(self.folder, 1)
        row.addWidget(other)
        self._folder_label, self._name_label = QLabel(tr("Folder of the game program:")), QLabel(tr("Load it as:"))
        form.addRow(self._folder_label, row)
        self.proxy = QComboBox()
        self.proxy.setStyleSheet(_COMBO_QSS)
        self.proxy.setAccessibleName(tr("File name OptiScaler is loaded as"))
        form.addRow(self._name_label, self.proxy)
        self._new = [self._folder_label, self._name_label, self.folder, other, self.proxy]
        lay.addLayout(form)
        self.state = QLabel()
        self.state.setTextFormat(Qt.PlainText)
        self.state.setWordWrap(True)
        lay.addWidget(self.state)
        row = QHBoxLayout()
        self.go = _tool_btn("", bold=True)
        self.go.clicked.connect(self._download)
        self.to_profile = _tool_btn(tr("Add to the profile…"))
        self.to_profile.clicked.connect(self._override)
        self.take_out = _tool_btn(tr("Remove…"))
        self.take_out.clicked.connect(self._remove)
        for button in (self.go, self.to_profile, self.take_out):
            row.addWidget(button)
        row.addStretch(1)
        close = _tool_btn(tr("Close"))
        close.clicked.connect(self.reject)
        row.addWidget(close)
        lay.addLayout(row)
        self._show()
        if self.own is None and not self._blockers():
            self.state.setText(tr("Looking for the game program…"))
            self._start(_Job(lambda _job: of.exe_folders(self.game)), self._on_folders)

    # ── what is shown ───────────────────────────────────────────────────────

    def _blockers(self) -> list:
        own = self.own is not None and all(os.path.realpath(f) == str(self.own.folder) for f in self.status.folders)
        return of.blockers(self.status, self.game, own=own)

    def _show(self):
        from .game_card_optiscaler import reason_text
        own, blocked = self.own, self._blockers()
        env = self.card._optiscaler_env()
        good, bad, warn = T["accent"], T["danger"], T["warn"]
        lines = []

        def add(text, color="", mark=""):
            lines.append(f'<span style="color:{color}">{mark} {_esc(text)}</span>' if color else _esc(text))
        if own is None:
            lines.append(f"<h3>{_esc(tr('Not installed by DRSTool'))}</h3>")
        else:
            lines.append("<h3>" + _esc(tr("OptiScaler {version} is installed").format(version=own.version)
                                       if own.complete else tr("The installation was interrupted")) + "</h3>")
            add(tr("{folder}, loaded as {name}").format(folder=own.folder, name=own.proxy))
            if not own.complete:
                add(tr("Remove it to put the folder back to how it was."), warn, "⚠")
        add(tr("This copies OptiScaler next to the game program, for Proton and Wine builds that cannot add it "
               "themselves. Files of the game are never replaced, and removing it leaves the folder as it was."))
        texts = {of.NOT_WINDOWS: tr("No Proton or Wine prefix was found for this game. Start it once, then reload the card."),
                 of.PROTON_WAY: tr("The linked profile already lets Proton add OptiScaler. Turn that off first; two copies "
                                   "get in each other's way.")}
        for reason in blocked:
            add(texts.get(reason) or reason_text(reason, self.status), bad, "✖")
        if optiscaler.SCAN_INCOMPLETE in self.status.reasons:
            add(reason_text(optiscaler.SCAN_INCOMPLETE, self.status), warn, "⚠")
        elif not blocked:
            add(tr("Do not use it in online matches. It can get an account banned, also where no anti-cheat was found."),
                warn, "⚠")
        if not safe_archive.can_extract_7z():
            add(tr("To unpack it, bsdtar (libarchive) or 7-Zip has to be installed."), bad, "✖")
        needs_override = False
        if own is not None and own.complete:
            entry = f"{of.KEY}={of.set_override('', own.proxy, of.MODE)}"
            if env is not None and of.loads_native(env.get(of.KEY, ""), own.proxy):
                add(tr("The linked profile has {entry}, so Wine loads it.").format(entry=entry), good, "✓")
            else:
                needs_override = True
                add(tr("Without {entry} in the environment of the game, Wine does not load it.").format(entry=entry), warn, "⚠")
                if env is None:
                    add(tr("Link a saved profile to this game first."))
        lines.append(_esc(tr("Separate project, not part of DRSTool. License: {license}, with parts from AMD, Intel and "
                             "Microsoft under their own licenses. Source:").format(license=of.LICENSE))
                     + f' <a href="{optiscaler.SOURCE}">{optiscaler.SOURCE}</a>')
        self.text.setText("<br><br>".join(lines))
        for widget in self._new:
            widget.setVisible(own is None)
        self.go.setText(tr("Download and preview…") if own is None else tr("Look for a newer version…"))
        self.go.setVisible(own is None or own.complete)
        self.go.setEnabled(self._job is None and not blocked and safe_archive.can_extract_7z()
                           and (own is not None or bool(self.proxy.currentText())))
        self.take_out.setVisible(own is not None)
        self.take_out.setEnabled(self._job is None)
        self.to_profile.setVisible(needs_override and env is not None)
        self.to_profile.setEnabled(self._job is None)

    # ── folder and name ─────────────────────────────────────────────────────

    def _on_folders(self, found):
        self.state.setText("" if found else tr("No 64-bit game program was found. Choose its folder yourself."))
        for folder, exe in found[:12]:
            self._add_folder(folder, exe)
        self._list_names()

    def _add_folder(self, folder: Path, exe: str = ""):
        shown = str(folder)
        for top in self.game.folders:
            if folder.is_relative_to(top):
                shown = str(folder.relative_to(top.parent))
        self.folder.addItem(f"{shown}   ({exe})" if exe else shown, str(folder))
        self.folder.setItemData(self.folder.count() - 1, str(folder), Qt.ToolTipRole)

    def _other_folder(self):
        start = self.folder.currentData() or str(self.game.folders[0] if self.game.folders else Path.home())
        chosen = QFileDialog.getExistingDirectory(self, tr("Folder of the game program"), start)
        if not chosen:
            return
        if not of.inside_game(self.game, Path(chosen)):
            QMessageBox.warning(self, self.windowTitle(), tr("Choose a folder inside the game's folder."))
            return
        self._add_folder(Path(chosen))
        self.folder.setCurrentIndex(self.folder.count() - 1)

    def _list_names(self, *_):
        """Only names that the folder does not have yet."""
        self.proxy.clear()
        folder = self.folder.currentData()
        if folder:
            names = of.free_names(Path(folder))
            self.proxy.addItems(names)
            if not names:
                self.state.setText(tr("The folder already has every file name OptiScaler could use."))
            elif names[0] != of.PROXIES[0]:
                self.state.setText(tr("The folder has its own {taken}, so {name} is suggested.").format(
                    taken=of.PROXIES[0], name=names[0]))
            else:
                self.state.setText("")
        self._show()

    # ── work ────────────────────────────────────────────────────────────────

    def _start(self, job: _Job, then, title: str = ""):
        self._job = job
        job.done.connect(lambda result: self._finished(job, then, result))
        job.failed.connect(lambda error: self._failed(job, error))
        job.progress.connect(self.state.setText)
        if title:
            TASKS.track(job, title, None, job.progress, job.failed)
        else:
            TASKS.retain(job)
        self._show()
        job.start()

    def _finished(self, job, then, result):
        if self._job is job:
            self._job, self._writing = None, False
            self.own = of.installed(self.game.key)
            then(result)
            self._show()

    def _failed(self, job, error: str):
        if self._job is job:
            self._job, self._writing = None, False
            self.own = of.installed(self.game.key)
            self.state.setText(error)
            self._show()

    def reject(self):
        if self._writing:
            return                                    # takes seconds; the result belongs on screen
        if self._job is not None:
            self._job.cancel()
            self._job = None
        super().reject()

    def _download(self):
        old = self.own
        folder = old.folder if old else Path(self.folder.currentData())
        proxy = old.proxy if old else self.proxy.currentText()
        answer = threading.Event()                    # set when the question below was answered
        choice = {"go": False}

        def work(job: _Job):
            job.progress.emit(tr("Asking GitHub for the newest version…"))
            release = of.newest()
            if old and release.version == old.version:
                return None
            with of.workspace() as tmp:
                plan = of.prepare(self.game, folder, release, proxy, tmp, replaces=old, cancelled=job.cancelled,
                                  progress=lambda have, _all: job.progress.emit(
                                      tr("Downloading OptiScaler {version}: {have} of {all} MB").format(
                                          version=release.version, have=have >> 20, all=release.size >> 20)))
                job.planned.emit(plan)
                while not answer.wait(0.2):
                    if job.cancelled.is_set():
                        return False
                if not choice["go"]:
                    return False
                job.progress.emit(tr("Copying the files…"))
                return of.replace(old, plan) if old else of.install(plan)

        def ask(plan: of.Plan):
            if self._job is job:
                choice["go"] = self._writing = self._confirm(plan)
            answer.set()
        job = _PlanJob(work)
        job.planned.connect(ask)
        self._start(job, self._installed, tr("OptiScaler: download"))

    def _confirm(self, plan: of.Plan) -> bool:
        names = [str(target.relative_to(plan.folder)) for _source, target in plan.files]
        text = tr("{count} new files ({size} MB) are added to {folder}. OptiScaler is loaded as {name}.").format(
            count=len(names), size=plan.size >> 20, folder=plan.folder, name=plan.proxy)
        if plan.kept:
            text += "\n\n" + tr("The game has these files itself; they stay as they are:") + " " + ", ".join(plan.kept)
        if self.own is not None:
            text += "\n\n" + tr("Version {version} is removed first. Your settings are taken over.").format(
                version=self.own.version)
        text += "\n\n" + tr("Close the game first.")
        return _ask(self, tr("Install OptiScaler {version}").format(version=plan.version), text, "\n".join(names), tr("Install"))

    def _installed(self, result):
        if result is None:
            self.state.setText(tr("This is the newest version."))
        elif result is False:
            self.state.setText(tr("Nothing was changed."))
        else:
            self.changed = True
            self.state.setText(tr("OptiScaler {version} is installed. In the game, the Insert key opens its menu.").format(
                version=result.version))
            env = self.card._optiscaler_env()
            if env is not None and not of.loads_native(env.get(of.KEY, ""), result.proxy):
                self._override()

    def _override(self):
        own, env = self.own, self.card._optiscaler_env()
        if own is None or env is None:
            return
        before = of.override_mode(env.get(of.KEY, ""), own.proxy)
        if self.card._change_linked_profile(tr("Let Wine load OptiScaler"),
                                            lambda now: of.override_ops(now, own.proxy, of.MODE)):
            of.note_override(own, self.card.link().get("profile") or "", before)
            toast(tr("Saved in “{name}”. Write the profile to the game to use it.").format(name=own.in_profile), "ok")
        self._show()

    def _remove(self):
        own = self.own
        if own is None or not remove_installation(self, own):
            self.own = of.installed(self.game.key)
            self._show()
            return
        self.changed, self.own = True, None
        env = self.card._optiscaler_env()
        if env is not None and own.in_profile == self.card.link().get("profile") \
                and of.override_mode(env.get(of.KEY, ""), own.proxy) == of.MODE != own.before:
            self.card._change_linked_profile(tr("Undo the change for OptiScaler"),
                                             lambda now: of.override_ops(now, own.proxy, own.before))
        self.accept()


class _PlanJob(_Job):
    planned = Signal(object)
