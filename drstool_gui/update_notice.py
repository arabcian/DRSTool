"""The optional update check: what is installed, the background thread, the notice and the list."""

import logging
import threading
from typing import Dict, List, Optional

from PySide6.QtCore import QObject, QSettings, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QGridLayout, QLabel, QPushButton, QVBoxLayout

from drstool_core import update_check as uc, version_lines

from . import dll_manager as dm, tool_manager as tm
from .base import APP_ID
from .i18n import tr
from .ngx import ngx_title, NgxClient
from .tasks import TASKS
from .theme import btn_ss, HINT_SS, T
from .toasts import toast

_log = logging.getLogger(__name__)
START_DELAY_MS = 45_000                        # the first scans and the first page come first


def update_mode() -> str:
    mode = str(QSettings(APP_ID, APP_ID).value("updates/mode", uc.OFF))
    return mode if mode in uc.MODES else uc.OFF


def tool_component_id(tool: str, variant: str, line: Optional[int] = None, *, new_major: bool = False) -> str:
    out = f"tool:{tool}" + (f":{variant}" if variant else "")
    return out + (":new-major" if new_major else "" if line is None else f":{line}")


def _tool_components() -> List[uc.Component]:
    have: Dict[tuple, Dict[Optional[int], set]] = {}              # (tool, variant) -> {major line: versions}
    for launcher in tm.tm_discover():
        for e in tm.tm_scan(launcher):
            tool = tm.TM_BY_NAME.get(e.tool)
            if tool is not None and tool.src != "branch":      # a branch archive has no version
                lines = have.setdefault((tool.name, tm.tm_variant(tool, e.version)), {})
                lines.setdefault(tm.tm_line(tool, e.version), set()).add(e.version)
    replies: Dict[str, dict] = {}                               # one request per tool, not per variant or line

    def newest_of(tool):
        if tool.name not in replies:
            replies[tool.name] = tm.tm_newest(tool, tm.tm_versions(tool, tm.tm_release_count(tool)))
        return replies[tool.name]

    def release(tool, v):
        return uc.Release(v.label, tool.url) if v else None

    def in_line(tool, variant, line):
        return release(tool, newest_of(tool).get((variant, line)))

    def above(tool, variant, line):
        by_line = {ln: v for (var, ln), v in newest_of(tool).items() if var == variant}
        return release(tool, version_lines.newer_major(line, by_line))

    out = []
    for (name, variant), lines in sorted(have.items()):
        tool, title = tm.TM_BY_NAME[name], f"{name} {variant}".strip()
        for line, versions in sorted(lines.items(), key=lambda kv: -1 if kv[0] is None else kv[0]):
            out.append(uc.Component(
                tool_component_id(name, variant, line), title if line is None else f"{title} {line}",
                sorted(versions), lambda t=tool, v=variant, n=line: in_line(t, v, n),
                uc.not_installed, "Tool Manager"))
        top = max((n for n in lines if n is not None), default=None)
        if top is not None:                                     # a major that is not installed yet
            out.append(uc.Component(
                tool_component_id(name, variant, new_major=True), title, sorted(lines[top]),
                lambda t=tool, v=variant, n=top: above(t, v, n), uc.not_installed, "Tool Manager"))
    return out


def _dll_components(cancel: threading.Event) -> List[uc.Component]:
    """DLSS / Streamline files in the games and the DXVK family in prefixes DRSTool may update."""
    states: list = []
    custom = QSettings(APP_ID, APP_ID).value("dllmgr/custom", [])
    scan = dm._DllScanWorker([custom] if isinstance(custom, str) and custom else list(custom or []))
    scan._cancel = cancel
    scan.game_ready.connect(states.append, Qt.DirectConnection)
    scan.run()                                                  # in this thread
    out, ngx = [], {}

    def newest_ngx(kind):
        if not ngx:
            ngx["builds"] = NgxClient(cancel=cancel).discover()
        build = next((b for b in ngx["builds"] if b.feature == kind), None)
        return uc.Release(build.version) if build else None
    for kind in dm._DLLM_NGX:
        versions = sorted({d.version_str for s in states for d in s.dlls.of(kind) if d.version})
        if versions:
            out.append(uc.Component(f"ngx:{kind}", ngx_title(kind), versions, lambda k=kind: newest_ngx(k),
                                    uc.newer_number, "DLL Manager"))
    for comp in dm.PD_COMPONENTS:
        versions = sorted({s.prefix[comp["id"]]["version"] for s in states if dm.dllm_prefix_updatable(s)
                           and (s.prefix.get(comp["id"]) or {}).get("state") == "ok"})

        def newest(repo=comp["repo"]):
            rel = dm._gh_release(repo)
            return uc.Release(str(rel.get("tag_name") or "").lstrip("v"), f"https://github.com/{repo}/releases")
        if versions:
            out.append(uc.Component(f"dll:{comp['id']}", comp["name"], versions, newest, uc.newer_number, "DLL Manager"))
    return out


class _CheckThread(QThread):
    checked = Signal(object)                                    # update_check.Result

    def __init__(self):
        super().__init__()
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def run(self):
        components = [uc.app_component()]
        for collect in (_tool_components, lambda: _dll_components(self._cancel)):
            try:
                components += collect()
            except Exception:                                   # noqa: BLE001
                _log.warning("update check: installed components could not be listed", exc_info=True)
        result = uc.check(components, self._cancel.is_set)
        for line in result.failed:
            _log.info("update check: %s", line)
        if not self._cancel.is_set():
            self.checked.emit(result)


class UpdateNotifier(QObject):
    """Owned by the main window. Without the weekly mode it never starts anything by itself."""
    changed = Signal()                                          # the list of pending updates changed

    def __init__(self, window):
        super().__init__(window)
        self._window = window
        self._thread = None
        QTimer.singleShot(START_DELAY_MS, self, self.check_if_due)

    def check_if_due(self) -> bool:
        if not uc.UpdateStore().due(update_mode()):
            return False
        return self._start(manual=False)

    def check_now(self) -> bool:
        """The menu entry; it does not exist in the "off" mode."""
        if update_mode() == uc.OFF:
            return False
        started = self._start(manual=True)
        if started:
            self._window.statusBar().showMessage(tr("Checking for updates …"))
        return started

    def _start(self, manual: bool) -> bool:
        if self._thread is not None and self._thread.isRunning():
            return False
        self._thread = th = TASKS.retain(_CheckThread())        # not tracked: a finished check is no news
        th.checked.connect(lambda result: self._done(result, manual))
        th.start()
        return True

    def _done(self, result: uc.Result, manual: bool):
        store = uc.UpdateStore()
        try:
            store.save(result)
            fresh = store.announce()
        except OSError:
            _log.warning("update check: result not saved", exc_info=True)
            return
        self.changed.emit()
        if manual:
            bar = self._window.statusBar()
            if result.asked and len(result.failed) >= result.asked:
                bar.showMessage(tr("The update check got no answer. Try again later."), 6000, "warn")
            elif store.pending():
                self.show_list()
            else:
                bar.showMessage(tr("Everything is up to date."), 5000, "ok")
        elif fresh:
            names = ", ".join(f"{u.name} {u.version}" for u in fresh[:3]) + (" …" if len(fresh) > 3 else "")
            toast(tr("New versions: {value_1}").format(value_1=names), "info", 12000, (tr("Show"), self.show_list))

    def show_list(self):
        dlg = UpdatesDialog(self._window)
        dlg.skipped.connect(self.changed)
        dlg.exec()


class UpdatesDialog(QDialog):
    skipped = Signal()

    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle(tr("New versions"))
        self.setMinimumWidth(560)
        self._store = uc.UpdateStore()
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        note = QLabel(tr("Nothing is downloaded by itself. Install from the page that Open leads to."))
        note.setWordWrap(True)
        note.setStyleSheet(HINT_SS)
        lay.addWidget(note)
        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)
        pending = self._store.pending()
        for row, u in enumerate(pending):
            name = QLabel(u.name)
            name.setStyleSheet(f"color:{T['text']};font-weight:600;")
            grid.addWidget(name, row, 0)
            grid.addWidget(QLabel(f"{u.installed} → {u.version}"), row, 1)
            open_btn = QPushButton(tr("Open"))
            open_btn.setStyleSheet(btn_ss("default", "sm"))
            open_btn.setAccessibleName(f"{tr('Open')}: {u.name}")
            open_btn.setEnabled(bool(u.page or u.url))
            open_btn.clicked.connect(lambda _c=False, u=u: self._open(u))
            grid.addWidget(open_btn, row, 2)
            skip = QPushButton(tr("Skip this version"))
            skip.setStyleSheet(btn_ss("ghost", "sm"))
            skip.setAccessibleName(f"{tr('Skip this version')}: {u.name} {u.version}")
            skip.clicked.connect(lambda _c=False, u=u, b=skip: self._skip(u, b))
            grid.addWidget(skip, row, 3)
        if not pending:
            lay.addWidget(QLabel(tr("Everything is up to date.")))
        box = QDialogButtonBox(QDialogButtonBox.Close)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

    def _open(self, u: uc.Update):
        self.accept()
        if u.page:
            self.parent().navigate_to({"kind": "tool", "key": u.page})
        else:
            QDesktopServices.openUrl(QUrl(u.url))

    def _skip(self, u: uc.Update, button: QPushButton):
        self._store.skip(u)
        button.setEnabled(False)
        button.setText(tr("Skipped"))
        self.skipped.emit()
