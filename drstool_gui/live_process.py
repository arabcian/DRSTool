"""Live process page: compare configured and actual environment of a running game."""

import os
import re
from pathlib import Path
from typing import Dict, List

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QListWidget, QListWidgetItem, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from drstool_core import proc_threads
from drstool_core.provenance import inspect_environment, source_chain

from .catalog_data import ALL_ENV_VARS
from .lint import _on
from .i18n import tr
from .theme import T
from .tool_ui import _tool_btn
from .widgets import _desc_label, _LAUNCHER_QSS, _table_qss, _title_label


# ----------------------------------------------------------------------------
# Live process check: did the configured environment / DLLs reach the game?
# ----------------------------------------------------------------------------

_WINE_PROGRAMS = re.compile(r"wine(64)?(-staging|-preloader|64-preloader)?|proton|umu-run|gamescope(-wl)?")
_INTERPRETERS = re.compile(r"(python[\d.]*|bash|sh|env)")
_WINE_NOISE = ("services.exe", "winedevice.exe", "plugplay.exe", "explorer.exe", "rpcss.exe",
               "svchost.exe", "conhost.exe", "start.exe", "tabtip.exe", "wineserver", "crashhandler",
               "steamwebhelper", "steam.exe", "pressure-vessel", "reaper", "lsteamclient", "winedbg")


def _is_game_process(argv: List[str], exe: str) -> bool:
    """Judged by the program that runs, not by the text of its arguments: an editor or a
    file manager with "wine" or ".exe" in its command line is not a game."""
    programs = [re.split(r"[/\\]", argv[0])[-1].lower()]
    if _INTERPRETERS.fullmatch(programs[0]):         # python3 …/proton run game.exe
        programs += [re.split(r"[/\\]", a)[-1].lower() for a in argv[1:] if not a.startswith("-")][:1]
    if any(noise in p for p in programs for noise in _WINE_NOISE):
        return False
    return (os.path.basename(exe).startswith("wine")  # Windows programs run in wine(64)-preloader
            or any(p.endswith(".exe") or _WINE_PROGRAMS.fullmatch(p) for p in programs))

_MOD_RULES = [
    ("DXVK (d3d8/9/10/11/dxgi)", r"/(d3d8|d3d9|d3d10core|d3d11|dxgi)\.dll$"),
    ("D3D12 (vkd3d-proton)", r"/(d3d12|d3d12core)\.dll$"),
    ("dxvk-nvapi", r"/nvapi(64)?\.dll$"),
    ("NGX / DLSS", r"/_?nvngx[^/]*\.dll$"),
    ("Streamline", r"/sl\.[a-z_.]+\.dll$"),
    ("nvcuda / PhysX", r"/(nvcuda|physxcore|physx3)[^/]*\.dll$"),
    ("winevulkan", r"/winevulkan\.(dll|so)$"),
    ("MangoHud", r"libMangoHud"),
    ("vk_flip_meter", r"cpu_flip_meter"),
    ("Vulkan layer / overlay", r"VkLayer|vkbasalt|libgamescope|gamescope_layer"),
    ("OptiScaler / ReShade", r"(?i)optiscaler|reshade"),
    ("NVIDIA driver", r"libGLX_nvidia|libnvidia-glcore|libnvidia-vulkan|libnvidia-rtcore|libnvidia-eglcore"),
    ("Mesa Vulkan", r"libvulkan_(radeon|intel|lvp)"),
]


def _origin(path: str) -> str:
    lp = path.lower()
    for key, name in (("dxvk-nvapi", "dxvk-nvapi"), ("vkd3d", "vkd3d-proton"), ("dxvk", "DXVK")):
        if key in lp:
            return name
    if "/lib/wine/" in lp or "/lib64/wine/" in lp or "/files/lib" in lp:
        return "Wine builtin"
    if "/steamapps/common/" in lp:
        return "game / Proton folder"
    return ""


def list_game_procs(only_wine: bool = True) -> List[tuple]:
    """[(pid, rss_mb, name, cmdline)] of this user's processes, biggest first."""
    uid, me, page = os.getuid(), os.getpid(), os.sysconf("SC_PAGE_SIZE")
    out = []
    try:
        names = [n for n in os.listdir("/proc") if n.isdigit()]
    except OSError:
        return out
    for n in names:
        pid = int(n)
        if pid == me:
            continue
        try:
            if os.stat(f"/proc/{n}").st_uid != uid:
                continue
            with open(f"/proc/{n}/cmdline", "rb") as f:
                argv = f.read().rstrip(b"\0").decode("utf-8", "replace").split("\0")
            cmd = " ".join(argv).strip()
            if not cmd:
                continue
            if only_wine:
                try:
                    exe = os.readlink(f"/proc/{n}/exe")
                except OSError:
                    exe = ""
                if not _is_game_process(argv, exe):
                    continue
            with open(f"/proc/{n}/statm") as f:
                rss = int(f.read().split()[1]) * page / 1048576
            with open(f"/proc/{n}/comm") as f:
                comm = f.read().strip()
        except (OSError, ValueError, IndexError):
            continue
        out.append((pid, rss, comm, cmd))
    out.sort(key=lambda r: -r[1])
    return out


def read_proc_environ(pid: int) -> Dict[str, str]:
    env = {}
    raw = Path(f"/proc/{pid}/environ").read_bytes()
    for item in raw.split(b"\0"):
        if b"=" in item:
            k, v = item.split(b"=", 1)
            env[k.decode("utf-8", "replace")] = v.decode("utf-8", "replace")
    return env


def read_proc_modules(pid: int) -> List[str]:
    paths, seen = [], set()
    with open(f"/proc/{pid}/maps", "rb") as f:
        for ln in f:
            parts = ln.decode("utf-8", "replace").rstrip("\n").split(None, 5)
            if len(parts) == 6 and parts[5].startswith("/"):
                p = parts[5].replace(" (deleted)", "")
                if p not in seen:
                    seen.add(p)
                    paths.append(p)
    return paths


def nvapi_log_files(env: Dict[str, str]) -> List[Path]:
    """Logs the running game's dxvk-nvapi can have written: DXVK_NVAPI_LOG_PATH, or the Proton log."""
    out = []
    d = env.get("DXVK_NVAPI_LOG_PATH")
    if d and Path(d).is_dir():
        out += sorted(Path(d).glob("*nvapi*.log"))
    appid = env.get("SteamAppId") or env.get("SteamGameId")
    if appid:
        p = Path(env.get("PROTON_LOG_DIR") or Path.home()) / f"steam-{appid}.log"
        if p.is_file():
            out.append(p)
    return out


def _log_tail(path: Path, max_chars: int = 2_000_000) -> str:
    # A UTF-8 character takes at most four bytes. This also leaves room
    # for CRLF line endings before returning the requested number of characters.
    max_bytes = 4 * max_chars
    with path.open("rb") as f:
        size = f.seek(0, os.SEEK_END)
        f.seek(max(0, size - max_bytes))
        text = f.read(max_bytes).decode("utf-8", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")[-max_chars:].lower()


def drs_ids_in_logs(drs: str, files: List[Path]) -> tuple:
    """Which ids of a DXVK_NVAPI_DRS_SETTINGS value the logs mention -> (seen, not seen)."""
    patterns = []
    for pair in filter(None, (x.strip() for x in drs.split(","))):
        key = pair.split("=", 1)[0].strip()
        try:                                        # any zero padding, never a prefix of a longer id
            rx = rf"\b0x0*{int(key, 0):x}\b"
        except ValueError:
            rx = rf"\b{re.escape(key.lower())}\b"
        patterns.append((key, re.compile(rx)))
    pending = dict(patterns)
    for path in files:
        if not pending:
            break
        try:
            text = _log_tail(path)
        except OSError:
            continue
        for key, rx in list(pending.items()):
            if rx.search(text):
                del pending[key]
    seen, missing = [], []
    for key, _ in patterns:
        (missing if key in pending else seen).append(key)
    return seen, missing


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
        read_error = ''
        try:
            env = read_proc_environ(pid)
            mods = read_proc_modules(pid)
        except OSError as ex:
            env, mods = None, []
            read_error = str(ex)
        t = self._env
        t.setRowCount(0)
        sm = getattr(w, 'settings_manager', None)
        profile = sm.get_current_profile() if sm is not None else None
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
        for path in mods:
            for label, rx in _MOD_RULES:
                if re.search(rx, path):
                    r = m.rowCount()
                    m.insertRow(r)
                    for c, txt in enumerate((label, os.path.basename(path), _origin(path) or path)):
                        cell = QTableWidgetItem(txt)
                        cell.setToolTip(path)
                        m.setItem(r, c, cell)
                    found.setdefault(label, []).append(path)
                    break
        notes = []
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
