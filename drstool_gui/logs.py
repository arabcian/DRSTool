"""Proton / DXVK / vkd3d-proton log viewer."""

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import QThread, QTimer, Signal, Qt
from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPlainTextEdit, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from drstool_core.catalog import DATA_DIR

from .i18n import tr
from .last_dir import keep_dir, start_dir
from .catalog_data import LOG_ENV_ON
from .tasks import TASKS
from .theme import T
from .tool_ui import _tool_btn
from .widgets import (
    _COMBO_QSS, _desc_label, _LINEEDIT_QSS, _MONO_BOX_QSS, _table_qss, _title_label, _xdg,
)


# ----------------------------------------------------------------------------
# Log viewer (Proton / DXVK / vkd3d-proton) with known-problem detection
# ----------------------------------------------------------------------------

_LOG_ERR = re.compile(r"\b(?:err|error|fatal)\b\s*:|VK_ERROR_|\bERR\b:", re.I)
_LOG_WARN = re.compile(r"\bwarn(?:ing)?\b\s*:", re.I)
_LOG_FIXME = re.compile(r"\bfixme\b\s*:", re.I)

# (code, regex, title, hint, fixes[(var, value)])
_LOG_RULES = [(r["code"], r["regex"], r["title"], r["hint"], [tuple(f) for f in r["fixes"]])
              for r in json.loads((DATA_DIR / "log_rules.json").read_text(encoding="utf-8"))]


# Lower-case substrings that every match of the rule must contain (a superset of its pattern's
# literals). The regex only runs on lines that hold one of them: 111k lines took 1.2 s without.
_LOG_GATES = {
    "nvapi": ("nvapi",),
    "nvcuda": ("nvcuda",),
    "device-lost": ("vk_error_device_lost", "device lost"),
    "oom": ("memory",),
    "ntsync": ("ntsync",),
    "esync": ("too many open files", "esync"),
    "vk-device": ("vkcreate", "vk_error_", "no suitable vulkan", "failed to create"),
    "vk-ext": ("vk_error_", "vulkan"),
    "ngx": ("ngx",),
    "import-dll": ("import_dll",),
}


def _log_level(ln: str) -> str:
    low = ln.lower()
    if ("err" in low or "fatal" in low) and _LOG_ERR.search(ln):
        return "err"
    if "warn" in low and _LOG_WARN.search(ln):
        return "warn"
    if "fixme" in low and _LOG_FIXME.search(ln):
        return "fixme"
    return "info"


def _log_analyse(lines: List[str]):
    """-> (severity per line, {rule code: match count}); same result as running every
    regex over every line, only cheaper."""
    levels = [_log_level(ln) for ln in lines]
    text = "\n".join(lines)
    low = text.lower()
    hits: Dict[str, int] = {}
    for code, rx, *_ in _LOG_RULES:
        n = 0
        if len(low) != len(text):                 # lower() changed the length: offsets would drift
            n = len(re.findall(rx, text))
        else:
            crx, seen = re.compile(rx), set()
            for key in _LOG_GATES[code]:
                i = low.find(key)
                while i >= 0:
                    ls = text.rfind("\n", 0, i) + 1
                    le = text.find("\n", i)
                    le = len(text) if le < 0 else le
                    if ls not in seen:
                        seen.add(ls)
                        n += len(crx.findall(text, ls, le))
                    i = low.find(key, le)
        if n:
            hits[code] = n
    return levels, hits


class LogHighlighter(QSyntaxHighlighter):
    def __init__(self, doc):
        super().__init__(doc)
        self._fmts = {}
        for level, col in (("err", T["danger"]), ("warn", T["warn"]), ("fixme", T["muted"])):
            f = self._fmts[level] = QTextCharFormat()
            f.setForeground(QColor(col))

    def highlightBlock(self, text):        # noqa: N802
        f = self._fmts.get(_log_level(text))
        if f is not None:
            self.setFormat(0, len(text), f)


_LOG_SIG = 64      # bytes before the read position kept to notice a log rewritten in place


class _LogLoadThread(QThread):
    # generation, file position, lines, levels, hits, (device/inode, bytes just before the position)
    done = Signal(int, int, object, object, object, object)
    failed = Signal(int, str)

    def __init__(self, gen: int, path: Path, max_read: int):
        super().__init__()
        self._gen, self._path, self._max = gen, path, max_read

    def run(self):
        try:
            with open(self._path, "rb") as f:
                st = os.fstat(f.fileno())
                start = max(0, st.st_size - self._max)
                f.seek(start)
                data = f.read(self._max)
                if start:
                    first_break = data.find(b"\n")
                    start += first_break + 1 if first_break >= 0 else len(data)
                    data = data[first_break + 1:] if first_break >= 0 else b""
        except OSError as ex:
            self.failed.emit(self._gen, f"⚠ {ex}")
            return
        # A line still being written stays in the file: the tail reads it whole,
        # so it is neither split in two nor cut inside a multi-byte character.
        data = LogViewerWidget._whole_lines(data, False)
        pos = start + len(data)
        lines = data.decode("utf-8", "replace").splitlines()
        if len(lines) > 200000:
            lines = lines[-150000:]
        levels, hits = _log_analyse(lines)
        self.done.emit(self._gen, pos, lines, levels, hits,
                       ((st.st_dev, st.st_ino), data[-_LOG_SIG:]))


class LogViewerWidget(QWidget):
    MAX_READ = 6 * 1024 * 1024
    MAX_SHOW = 4000

    def __init__(self, parent=None):
        super().__init__(parent)
        self._path: Optional[Path] = None
        self._pos = 0
        self._ident = None                   # (device, inode) of the file being followed
        self._sig = b""                      # the bytes just before self._pos
        self._lines: List[str] = []
        self._levels: List[str] = []
        self._hits: Dict[str, int] = {}
        self._rules_shown: Optional[Dict[str, int]] = None     # the hits the table was filled from
        self._matches: List[int] = []
        self._match_index = -1
        self._context_lines: List[str] = []
        self._buffer_chars = 0
        self._n_shown = 0                     # lines matching the filter (the view keeps MAX_SHOW)
        self._gen = 0                        # id of the latest load request
        self._loading = False
        self._loaders: List[QThread] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 8, 4, 4)
        lay.setSpacing(8)
        lay.addWidget(_title_label(tr("Log viewer")))
        lay.addWidget(_desc_label(
            tr("Opens a Proton log (PROTON_LOG=1 → ~/steam-<appid>.log), DXVK / vkd3d-proton logs, or any text log. "
            "Filters by severity, follows a running game, and recognises common failure signatures "
            "(NVAPI, ntsync, device lost, OOM, esync limits …).")))
        row = QHBoxLayout()
        self._combo = QComboBox()
        self._combo.setStyleSheet(_COMBO_QSS)
        self._combo.currentIndexChanged.connect(self._on_pick)
        row.addWidget(self._combo, 1)
        for label, fn in (("Browse…", self._browse), ("Rescan", self._scan_logs),
                          ("Enable logging vars", self._enable_logging)):
            b = _tool_btn(label)
            b.clicked.connect(fn)
            row.addWidget(b)
        lay.addLayout(row)
        row = QHBoxLayout()
        self._chk = {}
        for key, label, on in (("err", "errors", True), ("warn", "warnings", True),
                               ("fixme", "fixme", False), ("info", "other", False)):
            c = QCheckBox(label)
            c.setChecked(on)
            c.setStyleSheet(f"color:{T['text2']};")
            c.toggled.connect(lambda _c: self._render())
            self._chk[key] = c
            row.addWidget(c)
        self._find = QLineEdit()
        self._find.setPlaceholderText(tr("search…"))
        self._find.setClearButtonEnabled(True)
        self._find.setStyleSheet(_LINEEDIT_QSS)
        # debounce: each keystroke used to re-render up to MAX_SHOW lines + the highlighter
        self._find_timer = QTimer(self)
        self._find_timer.setSingleShot(True)
        self._find_timer.setInterval(150)
        self._find_timer.timeout.connect(self._render)
        self._find.textChanged.connect(lambda _t: self._find_timer.start())
        row.addWidget(self._find, 1)
        self._follow = QCheckBox(tr("follow"))
        self._follow.setStyleSheet(f"color:{T['text2']};")
        self._follow.toggled.connect(self._follow_changed)
        row.addWidget(self._follow)
        lay.addLayout(row)
        self._rules = QTableWidget(0, 4)
        self._rules.setHorizontalHeaderLabels([tr("Detected"), "×", tr("Hint"), ""])
        self._rules.verticalHeader().setVisible(False)
        self._rules.setEditTriggers(QTableWidget.NoEditTriggers)
        self._rules.setSelectionMode(QTableWidget.SingleSelection)
        self._rules.setSelectionBehavior(QTableWidget.SelectRows)
        self._rules.cellClicked.connect(self._jump_to_rule)
        self._rules.cellActivated.connect(self._jump_to_rule)
        self._rules.setWordWrap(True)
        self._rules.setMaximumHeight(150)
        hh = self._rules.horizontalHeader()
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        self._rules.setStyleSheet(_table_qss())
        lay.addWidget(self._rules)
        self._navigation = QWidget()
        navigation = QHBoxLayout(self._navigation)
        navigation.setContentsMargins(0, 0, 0, 0)
        self._match_status = QLabel()
        navigation.addWidget(self._match_status, 1)
        self._previous_match = _tool_btn(tr("Previous match"))
        self._previous_match.clicked.connect(lambda: self._show_match(self._match_index - 1))
        navigation.addWidget(self._previous_match)
        self._next_match = _tool_btn(tr("Next match"))
        self._next_match.clicked.connect(lambda: self._show_match(self._match_index + 1))
        navigation.addWidget(self._next_match)
        copy = _tool_btn(tr("Copy context"))
        copy.clicked.connect(lambda: QApplication.clipboard().setText("\n".join(self._context_lines)))
        navigation.addWidget(copy)
        back = _tool_btn(tr("Back to log"))
        back.clicked.connect(self._render)
        navigation.addWidget(back)
        self._navigation.setVisible(False)
        lay.addWidget(self._navigation)
        self._view = QPlainTextEdit()
        self._view.setReadOnly(True)
        self._view.setLineWrapMode(QPlainTextEdit.NoWrap)
        self._view.setMaximumBlockCount(self.MAX_SHOW)
        self._view.setStyleSheet(_MONO_BOX_QSS)
        self._hl = LogHighlighter(self._view.document())
        lay.addWidget(self._view, 1)
        self._status = QLabel("")
        self._status.setStyleSheet(f"color:{T['muted']}; font-size:12px;")
        self._status.setWordWrap(True)
        lay.addWidget(self._status)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tail)
        self._first = True

    # -- discovery --------------------------------------------------------
    @staticmethod
    def _log_dirs() -> List[Path]:
        dirs = [Path.home(), _xdg("XDG_CACHE_HOME", ".cache") / "drstool" / "logs",
                _xdg("XDG_DATA_HOME", ".local/share") / "lutris" / "logs"]
        return dirs

    def _scan_logs(self):
        w = self.window()
        env = w.collect_launch_payload().get("env", {}) if hasattr(w, "collect_launch_payload") else {}
        dirs = self._log_dirs()
        for k in ("PROTON_LOG_DIR", "DXVK_LOG_PATH"):
            if env.get(k):
                dirs.append(Path(os.path.expanduser(env[k])))
        found = {}
        for d in dirs:
            try:
                for p in d.glob("*.log"):                 # steam-*.log included
                    if p.is_file():
                        st = p.stat()
                        found[p] = (st.st_mtime, st.st_size)
            except OSError:
                continue
        cur = self._combo.currentData()
        self._combo.blockSignals(True)
        self._combo.clear()
        self._combo.addItem(tr("Select a log…"), None)
        for p, (mt, size) in sorted(found.items(), key=lambda kv: -kv[1][0])[:60]:
            self._combo.addItem(f"{p.name}   {datetime.fromtimestamp(mt):%m-%d %H:%M}   "
                                f"{size / 1048576:.1f} MB   {p.parent}", p)
        i = next((n for n in range(1, self._combo.count()) if self._combo.itemData(n) == cur), -1) if cur else -1
        if cur and i < 0:                       # opened from elsewhere: keep it selected, it is still shown
            self._combo.addItem(cur.name, cur)
            i = self._combo.count() - 1
        self._combo.setCurrentIndex(max(i, 0))
        self._combo.blockSignals(False)

    def showEvent(self, ev):               # noqa: N802
        super().showEvent(ev)
        if self._first:
            self._first = False
            self._scan_logs()

    def _browse(self):
        p, _ = QFileDialog.getOpenFileName(self, tr("Open log"), start_dir("logs"), "Logs (*.log *.txt);;All files (*)")
        if p:
            keep_dir("logs", p)
            self.open_path(Path(p), "browsed")

    def open_path(self, p: Path, why: str = "game card"):
        """Show one log file (from the file dialog or a game card)."""
        if self._first:                        # run the discovery scan now, it would replace the list
            self._first = False
            self._scan_logs()
        self._combo.blockSignals(True)
        self._combo.addItem(f"{p.name}   ({why})", p)
        self._combo.setCurrentIndex(self._combo.count() - 1)
        self._combo.blockSignals(False)
        self._load(p)

    def _on_pick(self, _i):
        p = self._combo.currentData()
        if p:
            self._load(p)

    def _enable_logging(self):
        w = self.window()
        d = _xdg("XDG_CACHE_HOME", ".cache") / "drstool" / "logs"
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError as ex:
            self._status.setText(f"⚠ {ex}")
            return
        # Full verbose profile, not just PROTON_LOG=1: a WINEDEBUG=-all /
        # DXVK_LOG_LEVEL=none left over from "Log off" would otherwise win over
        # Proton's logging defaults and leave the log nearly empty.
        for k, v in (*LOG_ENV_ON.items(), ("PROTON_LOG_DIR", str(d)), ("DXVK_LOG_PATH", str(d))):
            w.set_env_var(k, v)
        self._status.setText(tr('Verbose logging profile set (Log on; PROTON_LOG_DIR, DXVK_LOG_PATH → {value_1}). Run the game, then Rescan.').format(value_1=d))

    # -- reading ----------------------------------------------------------
    @staticmethod
    def _whole_lines(data: bytes, final: bool) -> bytes:
        """Cut a trailing, still-being-written line off (it is read again on the
        next tail) — reading mid-line used to split it into two bogus lines."""
        if final or data.endswith(b"\n"):
            return data
        cut = data.rfind(b"\n")
        return data[:cut + 1] if cut >= 0 else b""

    def _ingest(self, lines: List[str]) -> bool:
        """Per-line severity and signature counts are computed once per line
        unless older lines have to be discarded."""
        levels, hits = _log_analyse(lines)
        self._lines += lines
        self._levels += levels
        self._buffer_chars += sum(len(line) + 1 for line in lines)
        drop = max(0, len(self._lines) - 150000) if len(self._lines) > 200000 else 0
        self._buffer_chars -= sum(len(self._lines[i]) + 1 for i in range(drop))
        # Leave room for the next appends so an active log need not be
        # reanalysed in full each time another line is written.
        if self._buffer_chars > self.MAX_READ:
            target = self.MAX_READ * 3 // 4
            while drop < len(self._lines) - 1 and self._buffer_chars > target:
                self._buffer_chars -= len(self._lines[drop]) + 1
                drop += 1
        if drop:
            del self._lines[:drop]
            del self._levels[:drop]
            hits = _log_analyse(self._lines)[1]          # trimmed: recount what is left
            self._hits = {}
        for code, n in hits.items():
            self._hits[code] = self._hits.get(code, 0) + n
        return bool(drop)

    def _drop_loader(self, th: QThread):
        # `finished` is emitted from the worker just before it exits: wait for the
        # exit before dropping the last reference, or a still-running QThread is destroyed.
        th.wait()
        self._loaders.remove(th)

    def _load(self, path: Path):
        """Reads and analyses on a worker thread (a 6 MB log froze the window for ~1.5 s)."""
        self._clear_match()
        self._path = path
        self._gen += 1
        self._loading = True
        self._status.setText(tr('Loading {value_1}…').format(value_1=path.name))
        th = _LogLoadThread(self._gen, path, self.MAX_READ)
        self._loaders.append(TASKS.retain(th))
        th.done.connect(self._on_loaded)
        th.failed.connect(self._on_load_failed)
        th.finished.connect(lambda t=th: self._drop_loader(t))
        th.start()

    def _on_load_failed(self, gen: int, msg: str):
        if gen == self._gen:
            self._loading = False
            # Never show the previous file's text under the new file's name.
            self._lines, self._levels, self._hits, self._buffer_chars = [], [], {}, 0
            self._pos, self._ident, self._sig = 0, None, b""
            self._render()
            self._status.setText(msg)

    def _on_loaded(self, gen: int, pos: int, lines, levels, hits, state=None):
        if gen != self._gen:                  # a newer file was picked meanwhile
            return
        self._loading = False
        self._pos = pos
        self._ident, self._sig = state if state else (None, b"")
        self._lines, self._levels, self._hits = lines, levels, hits
        self._buffer_chars = sum(len(line) + 1 for line in lines)
        self._render()

    def _tail(self):
        p = self._path
        if p is None or self._loading:
            return
        try:
            with open(p, "rb") as f:
                st = os.fstat(f.fileno())
                ident = (st.st_dev, st.st_ino)
                if self._ident is None:
                    self._ident = ident
                if ident != self._ident or st.st_size < self._pos:
                    self._load(p)             # replaced or truncated: start over with the new file
                    return
                if st.st_size == self._pos:
                    return
                f.seek(self._pos - len(self._sig))
                if f.read(len(self._sig)) != self._sig:
                    self._load(p)             # rewritten in place and already longer again
                    return
                data = f.read(self.MAX_READ)
        except OSError:
            return
        # A single line longer than MAX_READ is taken as it is.
        data = self._whole_lines(data, len(data) >= self.MAX_READ)
        if not data:
            return
        self._pos += len(data)
        self._sig = (self._sig + data)[-_LOG_SIG:]
        new = data.decode("utf-8", "replace").splitlines()
        trimmed = self._ingest(new)
        if trimmed or self._find_timer.isActive():
            self._render()                    # buffer was trimmed / a filter edit is pending
            return
        # Only the new lines: re-filtering the whole buffer and re-setting (and
        # re-highlighting) the view every second janked the UI while a game logs.
        want = {k for k, c in self._chk.items() if c.isChecked()}
        needle = self._find.text().lower()
        add = [ln for ln, lv in zip(new, self._levels[len(self._levels) - len(new):])
               if lv in want and (not needle or needle in ln.lower())]
        if add:
            sb = self._view.verticalScrollBar()
            at_end = sb.value() >= sb.maximum() - 4
            self._view.appendPlainText("\n".join(add))     # maximumBlockCount drops the oldest
            self._n_shown += len(add)
            if at_end or self._follow.isChecked():
                sb.setValue(sb.maximum())
        self._render_summary()

    def _follow_changed(self, on):
        if on:
            if self._matches:
                self._render()
            self._timer.start()
        else:
            self._timer.stop()

    def _clear_match(self):
        self._matches = []
        self._match_index = -1
        self._context_lines = []
        self._navigation.setVisible(False)
        if self._follow.isChecked():
            self._timer.start()

    def _jump_to_rule(self, row, _column):
        item = self._rules.item(row, 0)
        if self._loading or item is None:
            return
        code = item.data(Qt.UserRole)
        pattern = next((rx for key, rx, *_ in _LOG_RULES if key == code), None)
        if pattern is None:
            return
        rx = re.compile(pattern)
        gates = _LOG_GATES[code]
        self._matches = []
        for index, line in enumerate(self._lines):
            low = line.lower()
            if any(gate in low for gate in gates) and rx.search(line):
                self._matches.append(index)
        if self._matches:
            self._timer.stop()
            self._find_timer.stop()
            self._show_match(0)
        else:
            self._render()

    def _show_match(self, match):
        if not 0 <= match < len(self._matches):
            return
        self._match_index = match
        center = self._matches[match]
        start = max(0, center - 5)
        self._context_lines = self._lines[start:center + 6]
        self._view.setPlainText("\n".join(self._context_lines))
        cursor = QTextCursor(self._view.document().findBlockByNumber(center - start))
        cursor.select(QTextCursor.LineUnderCursor)
        self._view.setTextCursor(cursor)
        self._view.centerCursor()
        self._match_status.setText(tr("Match {current} of {total}").format(
            current=match + 1, total=len(self._matches)))
        self._previous_match.setEnabled(match > 0)
        self._next_match.setEnabled(match + 1 < len(self._matches))
        self._navigation.setVisible(True)

    def _render(self):
        self._clear_match()
        want = {k for k, c in self._chk.items() if c.isChecked()}
        needle = self._find.text().lower()
        shown = [ln for ln, lv in zip(self._lines, self._levels)
                 if lv in want and (not needle or needle in ln.lower())]
        self._n_shown = len(shown)
        sb = self._view.verticalScrollBar()
        at_end = sb.value() >= sb.maximum() - 4
        self._view.setPlainText("\n".join(shown[-self.MAX_SHOW:]))
        if at_end or self._follow.isChecked():
            sb.setValue(sb.maximum())
        self._render_summary()

    def _fill_rules(self):
        self._rules.setRowCount(0)
        w = self.window()
        for code, rx, title, hint, fixes in _LOG_RULES:
            hits = self._hits.get(code, 0)
            if not hits:
                continue
            r = self._rules.rowCount()
            self._rules.insertRow(r)
            detection = QTableWidgetItem(tr(title))
            detection.setData(Qt.UserRole, code)
            detection.setToolTip(tr("Go to matching log lines"))
            self._rules.setItem(r, 0, detection)
            self._rules.setItem(r, 1, QTableWidgetItem(str(hits)))
            self._rules.setItem(r, 2, QTableWidgetItem(tr(hint)))
            if fixes and hasattr(w, "set_env_var"):
                b = _tool_btn(tr("Apply: ") + ", ".join(f"{k}={v}" for k, v in fixes))
                b.clicked.connect(lambda _c=False, fx=fixes: [w.set_env_var(k, v) for k, v in fx])
                self._rules.setCellWidget(r, 3, b)
        self._rules.resizeRowsToContents()

    def _render_summary(self):
        trimmed = self._n_shown > self.MAX_SHOW
        if self._hits != self._rules_shown:          # following a log: most seconds bring no new match
            self._rules_shown = dict(self._hits)
            self._fill_rules()
        n_err = self._levels.count("err")
        self._status.setText(tr('{value_1}: {value_2} lines, {value_3} error line(s)').format(value_1=self._path.name if self._path else '',
                                value_2=len(self._lines),
                                value_3=n_err)
                             + (tr(' — showing the last {value_1}').format(value_1=self.MAX_SHOW) if trimmed else ""))
