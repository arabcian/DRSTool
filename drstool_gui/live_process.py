"""Live process page: compare configured and actual environment of a running game."""

import os

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QListWidget, QListWidgetItem, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from drstool_core import proc_threads
from drstool_core.live_process import (  # noqa: F401  _is_game_process: used by tests
    _is_game_process, drs_ids_in_logs, list_game_procs, mapped_components, module_origin, nvapi_log_files,
    read_proc_environ, read_proc_modules,
)
from drstool_core.provenance import inspect_environment, source_chain

from .catalog_data import ALL_ENV_VARS
from .launch_verify import expected_env
from .lint import _on
from .i18n import tr
from .theme import T
from .tool_ui import _tool_btn
from .widgets import _desc_label, _LAUNCHER_QSS, _table_qss, _title_label


class ThreadMonitorDialog(QDialog):
    SECONDS = 30

    def __init__(self, pid, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Thread CPU usage — PID {pid}").format(pid=pid))
        self.resize(530, 360)
        self._pid = pid
        self._samples = self.SECONDS
        layout = QVBoxLayout(self)
        self._status = QLabel(tr("Sampling thread CPU usage…"))
        layout.addWidget(self._status)
        self._table = QTableWidget(0, 3)
        self._table.setHorizontalHeaderLabels(["TID", tr("Thread"), tr("CPU (% of one core)")])
        self._table.setEditTriggers(QTableWidget.NoEditTriggers)
        self._table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        layout.addWidget(self._table)
        close = _tool_btn(tr("Close"))
        close.clicked.connect(self.close)
        layout.addWidget(close)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._sample)
        self.finished.connect(self._timer.stop)
        self._previous = None
        self._timer.start()
        self._sample()

    def _sample(self):
        try:
            current = proc_threads.snapshot(self._pid)
            if self._previous is None:
                self._previous = current
                return
            rows = proc_threads.usage(self._previous, current)
        except (FileNotFoundError, ProcessLookupError):
            self._timer.stop()
            message = (tr("Process exited before the first CPU sample.") if self._samples == self.SECONDS
                       else tr("Process exited. Showing the last CPU sample."))
            self._status.setText(message)
            return
        except (OSError, ValueError, IndexError) as ex:
            self._timer.stop()
            self._status.setText(tr("Could not read thread counters: {error}").format(error=ex))
            return

        self._previous = current
        self._table.setRowCount(len(rows))
        for row, (tid, name, percent) in enumerate(rows):
            for col, value in enumerate((str(tid), name, f"{percent:.1f}")):
                self._table.setItem(row, col, QTableWidgetItem(value))
        self._samples -= 1
        if self._samples:
            self._status.setText(tr("Process still running. {seconds} s remaining.").format(seconds=self._samples))
        else:
            self._timer.stop()
            self._status.setText(tr("Process still running at the end of the sample."))


class LiveProcessWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 8, 4, 4)
        lay.setSpacing(8)
        lay.addWidget(_title_label(tr("Live process check")))
        lay.addWidget(_desc_label(
            tr("Select the running game and compare what DRSTool is configured to set with the environment "
            "the process really received, plus which DXVK / vkd3d-proton / dxvk-nvapi / NGX DLLs and Vulkan "
            "layers are actually mapped into it. Answers “did the launcher swallow my variables?”.")))
        row = QHBoxLayout()
        self._only = QCheckBox(tr("only Wine / Proton processes"))
        self._only.setChecked(True)
        self._only.setStyleSheet(f"color:{T['text2']};")
        self._only.toggled.connect(lambda _c: self.rescan())
        row.addWidget(self._only)
        row.addStretch(1)
        self._monitor = _tool_btn(tr("Monitor threads (30 s)"))
        self._monitor.setEnabled(False)
        self._monitor.clicked.connect(self._monitor_threads)
        row.addWidget(self._monitor)
        rb = _tool_btn(tr("Refresh"))
        rb.clicked.connect(self.rescan)
        row.addWidget(rb)
        lay.addLayout(row)
        self._plist = QListWidget()
        self._plist.setStyleSheet(_LAUNCHER_QSS)
        self._plist.setMaximumHeight(130)
        self._plist.currentItemChanged.connect(lambda *_: self.inspect())
        lay.addWidget(self._plist)
        self._sum = QLabel("")
        self._sum.setWordWrap(True)
        self._sum.setStyleSheet(f"color:{T['text2']}; font-size:12px;")
        lay.addWidget(self._sum)
        self._env = QTableWidget(0, 5)
        self._env.setHorizontalHeaderLabels([tr(h) for h in ("Variable", "Profile / source", "Expected", "Process", "Status")])
        for col, width in enumerate((185, 200, 160, 160)):
            self._env.setColumnWidth(col, width)
        self._mod = QTableWidget(0, 3)
        self._mod.setHorizontalHeaderLabels([tr("Component"), tr("File"), tr("Origin")])
        for t, stretch in ((self._env, 1), (self._mod, 1)):
            t.verticalHeader().setVisible(False)
            t.setEditTriggers(QTableWidget.NoEditTriggers)
            t.setSelectionMode(QTableWidget.NoSelection)
            t.setStyleSheet(_table_qss())
            t.horizontalHeader().setStretchLastSection(True)
            lay.addWidget(t, stretch)
        self._first = True
        self._written = (0, "")            # (pid, profile): opened from a launch check of that profile

    def showEvent(self, ev):               # noqa: N802
        super().showEvent(ev)
        if self._first:
            self._first = False
            self.rescan()

    def rescan(self):
        self._plist.blockSignals(True)
        self._plist.clear()
        for pid, rss, comm, cmd in list_game_procs(self._only.isChecked()):
            it = QListWidgetItem(f"{pid:>7}  {rss:7.0f} MB  {comm[:18]:<18}  {cmd[:110]}")
            it.setData(Qt.UserRole, pid)
            self._plist.addItem(it)
        self._plist.blockSignals(False)
        if self._plist.count():
            self._plist.setCurrentRow(0)
        else:
            self._monitor.setEnabled(False)
            self._env.setRowCount(0)
            self._mod.setRowCount(0)
            self._sum.setText(tr("No matching process running."))

    def show_process(self, pid: int, profile: str):
        """Select a process and compare it with a saved profile instead of the editor."""
        self._first = False
        self._written = (pid, profile)
        self.rescan()
        for only in (True, False):                       # a native game is not in the Wine list
            for i in range(self._plist.count()):
                if self._plist.item(i).data(Qt.UserRole) == pid:
                    self._plist.setCurrentRow(i)
                    self.inspect()
                    return
            if only and self._only.isChecked():
                self._only.setChecked(False)             # rescans
        self._plist.setCurrentRow(-1)
        self._env.setRowCount(0)
        self._mod.setRowCount(0)
        self._sum.setText(tr("Process {pid} has ended, so it cannot be inspected any more.").format(pid=pid))

    def _monitor_threads(self):
        item = self._plist.currentItem()
        if item is not None:
            dialog = ThreadMonitorDialog(item.data(Qt.UserRole), self)
            dialog.setAttribute(Qt.WA_DeleteOnClose)
            dialog.show()

    def inspect(self):
        it = self._plist.currentItem()
        self._monitor.setEnabled(it is not None)
        if it is None:
            return
        pid = it.data(Qt.UserRole)
        w = self.window()
        exp = w.collect_launch_payload().get("env", {}) if hasattr(w, "collect_launch_payload") else {}
        sm = getattr(w, 'settings_manager', None)
        profile = sm.get_current_profile() if sm is not None else None
        written = ""
        if pid == self._written[0] and sm is not None and isinstance(sm.get_profile(self._written[1]), dict):
            profile = written = self._written[1]
            exp = expected_env(sm.get_profile(profile))
        read_error = ''
        try:
            env = read_proc_environ(pid)
            mods = read_proc_modules(pid)
        except OSError as ex:
            env, mods = None, []
            read_error = str(ex)
        t = self._env
        t.setRowCount(0)
        origins = source_chain(sm.get_raw_profiles(), profile) if profile else {}
        known = tuple(e.name for e in ALL_ENV_VARS)
        rows = inspect_environment(exp, env, sources=origins, known_keys=known)
        ok = sum(r['status'] == 'configured' for r in rows)
        bad = sum(r['status'] in ('absent', 'overridden') for r in rows)
        colors = {'configured': T['accent'], 'absent': T['danger'],
                  'overridden': T['warn'], 'inherited': T['muted'],
                  'unverifiable': T['muted']}
        for row in rows:
            r = t.rowCount()
            t.insertRow(r)
            origin = ' → '.join(row['source'])
            for c, txt in enumerate((row['key'], origin, row['expected'], row['actual'], tr(row['status']))):
                cell = QTableWidgetItem(txt)
                cell.setToolTip(origin if c == 1 else txt)
                if c == 4:
                    cell.setForeground(QColor(colors[row['status']]))
                t.setItem(r, c, cell)
        m = self._mod
        m.setRowCount(0)
        if read_error:
            self._sum.setText(tr('⚠ pid {value_1}: /proc unavailable ({value_2}). Configured values are unverifiable, not necessarily missing.').format(value_1=pid,
                                 value_2=read_error))
            return
        found = {}
        for label, path in mapped_components(mods):
            r = m.rowCount()
            m.insertRow(r)
            for c, txt in enumerate((label, os.path.basename(path), module_origin(path) or path)):
                cell = QTableWidgetItem(txt)
                cell.setToolTip(path)
                m.setItem(r, c, cell)
            found.setdefault(label, []).append(path)
        notes = [tr("Compared with the saved profile “{name}”, not with the editor.").format(name=written)] if written else []
        if "DXVK_NVAPI_DRS_SETTINGS" in exp and "dxvk-nvapi" not in found:
            notes.append(tr("⚠ DRS settings are configured but no nvapi DLL is mapped — they cannot take effect "
                            "(PROTON_ENABLE_NVAPI / DXVK_ENABLE_NVAPI missing, or the game has not loaded NVAPI yet)."))
        drs = env.get("DXVK_NVAPI_DRS_SETTINGS", "")
        if drs:
            logs = nvapi_log_files(env)
            if not logs:
                notes.append(tr("DRS read-back: no dxvk-nvapi log found (set DXVK_NVAPI_LOG_LEVEL=info and "
                                "DXVK_NVAPI_LOG_PATH, or PROTON_LOG=1)."))
            else:
                seen, missing = drs_ids_in_logs(drs, logs)
                notes.append(tr("DRS read-back: {seen}/{total} setting id(s) appear in {logs}").format(
                    seen=len(seen), total=len(seen) + len(missing), logs=", ".join(p.name for p in logs))
                    + (tr(" — not mentioned: {value_1}").format(value_1=", ".join(missing[:6])) if missing else "") + ".")
        if _on(exp, "MANGOHUD") and "MangoHud" not in found:
            notes.append(tr("⚠ MANGOHUD is set but libMangoHud is not loaded."))
        self._sum.setText(tr('pid {value_1}: {value_2} variable(s) match, {value_3} absent/overridden. {value_4} component group(s) loaded. Profile → launcher → process is inferred from configured values and /proc; the exact stage that changed a variable cannot be proven. ').format(value_1=pid,
                             value_2=ok,
                             value_3=bad,
                             value_4=len(found)) + " ".join(notes))
