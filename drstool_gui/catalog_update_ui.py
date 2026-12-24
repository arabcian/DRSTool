"""Catalog update dialog: which catalog is in use, what a newer one changes, install and go back."""

from typing import Optional

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QVBoxLayout

from drstool_core import catalog, catalog_package as cp

from .i18n import tr
from .tasks import _NAV, TASKS
from .toasts import toast
from .tool_ui import _tool_btn
from .widgets import _MONO_BOX_QSS, _pack2_title


class _FetchWorker(QThread):
    done = Signal(object, str)              # (package or None, error)

    def run(self):
        try:
            self.done.emit(cp.fetch(), "")
        except (OSError, ValueError) as ex:
            self.done.emit(None, str(ex))


def changes_text(changes: dict) -> str:
    titles = {"env": tr("Environment variables"), "drs": tr("DRS settings"), "gamescope": tr("Gamescope flags"),
              "dxvk_config": tr("dxvk.conf keys"), "vkd3d_config": tr("VKD3D_CONFIG flags"), "recipes": tr("Recipes"),
              "driver_notes": tr("Driver notes"), "compatibility": tr("Compatibility rules"),
              "dependencies": tr("Dependency rules")}
    kinds = {"added": tr("added"), "changed": tr("changed"), "removed": tr("removed")}
    lines = []
    for part, found in changes.items():
        lines.append(titles[part])
        for kind, names in found.items():
            more = len(names) - 40
            lines.append(f"  {kinds[kind]} ({len(names)}): " + ", ".join(names[:40])
                         + (" " + tr("… {count} more").format(count=more) if more > 0 else ""))
    return "\n".join(lines) or tr("Only texts change.")


class CatalogUpdateDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Catalog update"))
        self.resize(760, 480)
        self._package: Optional[cp.Package] = None
        self._worker: Optional[_FetchWorker] = None
        lay = QVBoxLayout(self)
        lay.addWidget(_pack2_title(
            "Catalog update", "Gets new settings with their descriptions, translations and rules from the latest "
            "DRSTool release on GitHub, without updating DRSTool. Only a package with DRSTool's signature is used."))
        self._used = QLabel()
        self._used.setWordWrap(True)
        lay.addWidget(self._used)
        self._status = QLabel()
        self._status.setWordWrap(True)
        lay.addWidget(self._status)
        self._changes = QPlainTextEdit()
        self._changes.setReadOnly(True)
        self._changes.setStyleSheet(_MONO_BOX_QSS)
        lay.addWidget(self._changes, 1)
        row = QHBoxLayout()
        self._check = _tool_btn(tr("Check now"), bold=True)
        self._check.clicked.connect(self._start)
        self._install = _tool_btn(tr("Install"), bold=True)
        self._install.clicked.connect(self._on_install)
        self._back = _tool_btn(tr("Go back"))
        self._back.setToolTip(tr("Remove the newest catalog update"))
        self._back.clicked.connect(self._on_back)
        close = _tool_btn(tr("Close"))
        close.clicked.connect(self.reject)
        for b in (self._check, self._install, self._back):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(close)
        lay.addLayout(row)
        self._refresh()

    def _refresh(self):
        status = cp.status()
        used = catalog.package()
        text = (tr("In use: catalog update {date}").format(date=used.date) if used
                else tr("In use: the catalog that came with DRSTool {version}").format(version=status["built_in"]))
        if status["in_use"] != (used.date if used else "built-in"):
            after = tr("the built-in catalog") if status["in_use"] == "built-in" else status["in_use"]
            text += "\n" + tr("After a restart: {catalog}").format(catalog=after)
        for date, why in status["not_used"].items():
            text += "\n" + tr("Not used: {date} ({reason})").format(date=date, reason=why)
        self._used.setText(text)
        self._check.setEnabled(status["updates_possible"])
        self._install.setEnabled(self._package is not None)
        self._back.setEnabled(bool(status["installed"]))
        if not status["updates_possible"]:
            self._status.setText(tr("Catalog updates are not set up yet: this DRSTool has no key to check a package with."))

    def _start(self):
        if self._worker is not None and self._worker.isRunning():
            return
        self._package = None
        self._changes.clear()
        self._check.setEnabled(False)
        self._status.setText(tr("Checking…"))
        self._worker = _FetchWorker()
        TASKS.track(self._worker, "Catalog update: check", _NAV("Upstream drift"))
        self._worker.done.connect(self._on_done)
        self._worker.start()

    def _on_done(self, package, error: str):
        used = cp.newest()
        if error:
            self._status.setText(tr("The catalog could not be checked: {error}").format(error=error))
        elif not cp.is_newer(package, used):
            self._status.setText(tr("Your catalog is up to date."))
        else:
            self._package = package
            self._status.setText(tr("Catalog {date} is available. It changes:").format(date=package.date))
            self._changes.setPlainText(changes_text(cp.compare(used.read if used else catalog.builtin, package.read)))
        self._refresh()

    def _on_install(self):
        try:
            cp.install(self._package)
        except (OSError, ValueError) as ex:
            QMessageBox.warning(self, tr("Catalog update"), tr("Nothing was installed: {error}").format(error=ex))
            return
        self._package = None
        self._changes.clear()
        self._status.setText(tr("Installed. Restart DRSTool to use it."))
        toast(tr("Catalog installed. Restart DRSTool to use it."), "ok")
        self._refresh()

    def _on_back(self):
        try:
            date = cp.rollback()
        except OSError as ex:
            QMessageBox.warning(self, tr("Catalog update"), str(ex))
            return
        self._package = None
        self._changes.clear()
        self._status.setText(tr("Removed catalog update {date}. Restart DRSTool to go back.").format(date=date))
        self._refresh()
