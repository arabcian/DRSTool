"""The "What changed?" page and the background comparison behind it (drstool_core.change_feed)."""

import copy
import logging
import threading
import time
from typing import List, Optional

from PySide6.QtCore import QObject, QSettings, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea, QVBoxLayout, QWidget

from drstool_core import change_feed as cf, driver_advisor, game_scan
from drstool_core.update_check import UpdateStore

from .base import APP_ID
from .i18n import tr
from .links import LINKS, profile_fp
from .tasks import TASKS
from .theme import btn_ss, HINT_SS, SCROLLABLE_CONTROL_QSS, T

_log = logging.getLogger(__name__)
START_DELAY_MS = 6000                          # after the window, the system probe and the first page

_KIND_NAMES = {cf.DRIVER: "Driver version", cf.RUNNER: "Proton / Wine versions", cf.DLL: "Replaced DLLs",
               cf.BEHIND: "Games behind their profile", cf.STALE: "Outdated settings", cf.UPDATE: "New versions"}


def kind_name(kind: str) -> str:
    return tr(_KIND_NAMES[kind])


def describe(c: cf.Change) -> tuple:
    """-> (title, detail) of a change."""
    step = f"{c.old} → {c.new}"
    if c.kind == cf.DRIVER:
        return tr("The NVIDIA driver changed"), "\n".join([step, *(tr(str(n)) for n in c.data.get("notes") or [])])
    if c.kind == cf.RUNNER:
        return tr("{value_1} runs with another Proton / Wine version").format(value_1=c.subject), step
    if c.kind == cf.DLL:
        return (tr("A DLL that DRSTool installed in {value_1} was replaced").format(value_1=c.subject),
                tr("Probably by a game update: {value_1}").format(value_1=c.data.get("file", "")))
    if c.kind == cf.BEHIND:
        return (tr("{value_1} is behind its profile").format(value_1=c.subject),
                tr("“{value_1}” has changes that were not written to this game.").format(value_1=c.data.get("profile", "")))
    if c.kind == cf.STALE:
        return (tr("“{value_1}” has settings that current releases no longer read").format(value_1=c.subject),
                ", ".join(map(str, c.data.get("names") or [])))
    return tr("{value_1} {value_2} is available").format(value_1=c.subject, value_2=c.new), tr(
        "Installed: {value_1}").format(value_1=c.data.get("installed", ""))


_FIX_TEXT = {cf.DRIVER: "Open Cache", cf.RUNNER: "Open game", cf.DLL: "Open DLL Manager", cf.BEHIND: "Update…",
             cf.STALE: "Load and check", cf.UPDATE: "Open"}


class _CompareThread(QThread):
    """Everything that reads files. `games` None = scan the libraries; full False = only what is
    known without reading game folders."""

    def __init__(self, feed: cf.ChangeFeed, profiles: dict, links: dict, full: bool, games: Optional[list],
                 custom: List[str]):
        super().__init__()
        self._args = feed, profiles, links, full, games, custom
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def run(self):
        try:
            self._compare(*self._args)
        except cf.NewerState:
            _log.info("change feed: last_seen.json belongs to a newer DRSTool")
        except Exception:                      # noqa: BLE001 - never more than a missing list
            _log.warning("change feed: comparison failed", exc_info=True)

    def _compare(self, feed, profiles, links, full, games, custom):
        fingerprints = {str(ln.get("profile")): "" for ln in links.values()}
        fingerprints = {n: profile_fp(profiles[n]) for n in fingerprints if isinstance(profiles.get(n), dict)}
        facts = {cf.BEHIND: cf.behind_facts(links, fingerprints), cf.STALE: cf.stale_facts(profiles),
                 cf.UPDATE: cf.update_facts(UpdateStore().pending())}
        hashes = None
        if full:
            facts[cf.DRIVER] = cf.driver_facts(driver_advisor.installed_driver(), profiles)
            if games is None:
                games = game_scan.scan_all(custom=custom).games
            facts[cf.RUNNER] = cf.runner_facts(games, cancelled=self._cancel.is_set)
            hashes = feed.hashes()
            facts[cf.DLL] = cf.dll_facts(hashes, cancelled=self._cancel.is_set)
        if not self._cancel.is_set():
            feed.compare(facts, hashes=hashes)


class ChangeWatcher(QObject):
    """Owned by the main window: compares after the start, after a library scan and after an edit."""
    changed = Signal()                         # the comparison is done, or the list was edited

    def __init__(self, window):
        super().__init__(window)
        self._window = window
        self._thread: Optional[_CompareThread] = None
        self._full = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._run)
        QTimer.singleShot(START_DELAY_MS, self, lambda: self.schedule(full=True, delay=0))
        LINKS.changed.connect(self.schedule)
        window.settings_manager.profiles_changed.connect(self.schedule)
        window.settings_manager.profile_saved.connect(lambda _n: self.schedule())
        window._games_list.scanned.connect(lambda: self.schedule(full=True))

    @property
    def feed(self) -> cf.ChangeFeed:
        return cf.ChangeFeed()

    def changes(self) -> List[cf.Change]:
        try:
            return self.feed.changes()
        except cf.NewerState:
            return []

    def hidden(self) -> List[str]:
        try:
            return self.feed.hidden()
        except cf.NewerState:
            return []

    def running(self) -> bool:
        return self._thread is not None and self._thread.isRunning()

    def schedule(self, full: bool = False, delay: int = 1500):
        self._full = self._full or full
        self._timer.start(delay)

    def _run(self):
        if self.running():
            self._timer.start(500)
            return
        sm, gl = self._window.settings_manager, self._window._games_list
        custom = QSettings(APP_ID, APP_ID).value("dllmgr/custom", [])
        self._thread = th = TASKS.retain(_CompareThread(
            self.feed, copy.deepcopy(sm.get_profiles()),
            LINKS.all(fields=("name", "profile", "fp", "applied_at", "target")), self._full, list(gl.games) or None,
            [custom] if isinstance(custom, str) and custom else list(custom or [])))
        self._full = False
        th.finished.connect(self.changed)
        th.start()

    def _edit(self, fn):
        try:
            fn(self.feed)
        except (OSError, ValueError):
            _log.warning("change feed: not saved", exc_info=True)
        self.changed.emit()

    def seen(self, changes: List[cf.Change]):
        self._edit(lambda feed: feed.seen(changes))

    def hide(self, kind: str, on: bool = True):
        self._edit(lambda feed: feed.hide(kind, on))

    def fix(self, c: cf.Change):
        w, game = self._window, str(c.data.get("game") or "")
        if c.kind == cf.BEHIND:
            target, prof = LINKS.get(game).get("target"), str(c.data.get("profile") or "")
            if target:
                w.write_profile_to_games(prof, [(game, c.subject, target)])
            else:
                w.navigate_to({"kind": "game", "key": game})
        elif c.kind == cf.STALE:
            if w.load_profile_for_game(c.subject):
                w._open_linter()
        elif c.kind == cf.RUNNER:
            w.navigate_to({"kind": "game", "key": game})
        elif c.kind == cf.UPDATE and not c.data.get("page"):
            QDesktopServices.openUrl(QUrl(str(c.data.get("url") or "")))
        else:
            w.navigate_to({"kind": "tool", "key": {cf.DRIVER: "Cache", cf.DLL: "DLL Manager"}.get(
                c.kind, str(c.data.get("page")))})


class ChangesPage(QWidget):
    def __init__(self, watcher: ChangeWatcher, parent=None):
        super().__init__(parent)
        self._watcher = watcher
        self._changes: List[cf.Change] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        head = QHBoxLayout()
        title = QLabel(tr("What changed?"))
        title.setStyleSheet(f"color:{T['text']};font-size:20px;font-weight:700;")
        head.addWidget(title, 1)
        self._look = QPushButton(tr("Look again"))
        self._look.setStyleSheet(btn_ss("ghost", "sm"))
        self._look.clicked.connect(self._look_again)
        head.addWidget(self._look)
        self._hidden = QPushButton(tr("Hidden kinds"))
        self._hidden.setStyleSheet(btn_ss("ghost", "sm"))
        self._hidden.clicked.connect(self._hidden_menu)
        head.addWidget(self._hidden)
        self._all = QPushButton(tr("Seen all"))
        self._all.setStyleSheet(btn_ss("default", "sm"))
        self._all.clicked.connect(lambda: self._watcher.seen(self._changes))
        head.addWidget(self._all)
        lay.addLayout(head)
        note = QLabel(tr("Differences since you last looked: driver, Proton and Wine versions, replaced DLLs, games behind "
                         "their profile, outdated settings and new versions."))
        note.setWordWrap(True)
        note.setStyleSheet(HINT_SS)
        lay.addWidget(note)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setStyleSheet(SCROLLABLE_CONTROL_QSS)
        lay.addWidget(self._scroll, 1)
        watcher.changed.connect(self.refresh)
        self.refresh()

    def _look_again(self):
        self._look.setEnabled(False)
        self._watcher.schedule(full=True, delay=0)

    def refresh(self):
        self._look.setEnabled(True)
        self._hidden.setVisible(bool(self._watcher.hidden()))
        changes = self._watcher.changes()
        self._all.setVisible(bool(changes))
        if changes == self._changes and self._scroll.widget() is not None:
            return
        self._changes = changes
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(8)
        for c in changes:
            lay.addWidget(self._row(c))
        if not changes:
            empty = QLabel(tr("Nothing changed since you last looked."))
            empty.setStyleSheet(f"color:{T['muted']};font-size:13px;")
            lay.addWidget(empty)
        lay.addStretch(1)
        self._scroll.setWidget(body)

    def _row(self, c: cf.Change) -> QWidget:
        title, detail = describe(c)
        box = QFrame()
        box.setObjectName("changeRow")
        box.setStyleSheet(f"#changeRow{{background:{T['surface']};border:1px solid {T['border']};border-radius:8px;}}")
        lay = QHBoxLayout(box)
        lay.setContentsMargins(14, 10, 12, 10)
        text = QVBoxLayout()
        text.setSpacing(3)
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(c.noticed))
        for line, style in ((title, f"color:{T['text']};font-weight:600;font-size:13px;"),
                            (detail, f"color:{T['text']};font-size:12px;"),
                            (tr("Noticed {value_1}").format(value_1=when), f"color:{T['muted']};font-size:11px;")):
            label = QLabel(line)
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            label.setStyleSheet(style)
            text.addWidget(label)
        lay.addLayout(text, 1)
        for name, style, act in ((tr(_FIX_TEXT[c.kind]), "default", lambda: self._watcher.fix(c)),
                                 (tr("Got it"), "ghost", lambda: self._watcher.seen([c]))):
            b = QPushButton(name)
            b.setStyleSheet(btn_ss(style, "sm"))
            b.setAccessibleName(f"{name}: {title}")
            b.clicked.connect(lambda _c=False, act=act: act())
            lay.addWidget(b, 0, Qt.AlignTop)
        more = QPushButton("⋯")
        more.setStyleSheet(btn_ss("ghost", "sm"))
        more.setAccessibleName(f"{tr('More')}: {title}")
        more.clicked.connect(lambda: self._row_menu(more, c))
        lay.addWidget(more, 0, Qt.AlignTop)
        return box

    def _row_menu(self, button: QPushButton, c: cf.Change):
        menu = QMenu(self)
        menu.addAction(tr("Do not show this kind: {value_1}").format(value_1=kind_name(c.kind))).triggered.connect(
            lambda: self._watcher.hide(c.kind))
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()))

    def _hidden_menu(self):
        menu = QMenu(self)
        for kind in self._watcher.hidden():
            menu.addAction(tr("Show again: {value_1}").format(value_1=kind_name(kind))).triggered.connect(
                lambda _c=False, k=kind: self._watcher.hide(k, False))
        menu.exec(self._hidden.mapToGlobal(self._hidden.rect().bottomLeft()))
