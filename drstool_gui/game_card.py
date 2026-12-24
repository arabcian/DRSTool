"""Games tab: every installed game in one list, and one card per game that brings together
what is otherwise spread over the DLL Manager, Game hints, Logs, Frametime and the sync tabs:
the linked profile, the Proton / Wine build, DLSS / DXVK versions, the last frametime capture,
the last log errors and the ProtonDB tier.

Everything here only reads; writing a profile to a game goes through the sync tabs'
apply_target() (MainWindow.write_profile_to_games)."""

import json
import re
import time
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import QSettings, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QInputDialog, QLineEdit, QListWidget, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy,
    QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from drstool_core import game_info
from drstool_core.frametime_csv import load_frametime_metrics
from drstool_core.performance_history import trend_report
from drstool_core.session_recorder import SessionStore, session_comparison
from drstool_core.kernel_events import collect as collect_kernel_events, correlate as correlate_kernel_events
from drstool_core.game_report import export_game
from drstool_core.launch_preflight import evaluate as evaluate_preflight
from drstool_core.pacing_advisor import advise as evaluate_pacing
from drstool_core.compatibility import assess as evaluate_compatibility
from drstool_core.game_launch import game_uri
from drstool_core.textmatch import matches, words
from .state import state_from_profile, state_payload

from .base import _CORE_ERR, APP_ID, game_scan, winetricks
from .dll_manager import detect_installed, PD_COMPONENTS, read_prefix_manifest, save_dll_versions
from . import game_hints as _gh
from .i18n import caps, tr
from .favorites import FAVS
from .game_hints import _HINT_CACHE_VER, _hints_cache_path, _HintWorker, pick_appid
from .launchers import SteamBackend
from .links import LINKS, profile_fp
from .logs import _log_analyse, _LOG_RULES, LogViewerWidget
from .sysinfo import SYSHUB
from .tasks import TASKS
from .theme import btn_ss, caption, SCROLLABLE_CONTROL_QSS, T
from .toasts import toast
from .widgets import (
    _COMBO_QSS, _LINEEDIT_QSS, _pack2_table_ss, ElidedLabel, make_header_item, make_list_item,
    setup_sidebar_list, FlowLayout,
)

_KIND_TITLES = {"dlss": "DLSS SR", "dlssd": "DLSS RR", "dlssg": "DLSS FG", "sl_sdk_0": "Streamline"}
_TIER_COLOR = {"platinum": "#b9cde4", "gold": "#d8b638", "silver": "#b0b6c0", "bronze": "#cd8a4a",
               "borked": T["danger"], "native": T["accent"]}
_RULE_TITLE = {code: title for code, _rx, title, *_ in _LOG_RULES}
_LAUNCHERS = ("Steam", "Lutris", "Heroic", "Bottles", "Custom")
_PDB_TTL = 7 * 86400         # a ProtonDB summary older than this is fetched again when the game is opened
_MISS_TTL = 30 * 86400       # a game that matched no Steam app is searched for again only after this


def _ago(ts: float) -> str:
    if not ts:
        return ""
    d = max(0, time.time() - ts)
    for unit, sec in (("d", 86400), ("h", 3600), ("min", 60)):
        if d >= sec:
            return tr("{value_1} %s ago" % unit).format(value_1=int(d // sec))
    return tr("just now")


def _when(ts: float) -> str:
    return f"{datetime.fromtimestamp(ts):%Y-%m-%d %H:%M}  ·  {_ago(ts)}" if ts else ""


def _esc(s: str) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def default_target(game) -> Optional[dict]:
    """Where a sync tab would write this game's configuration (None = no launcher config)."""
    kind, key = game.launcher.lower(), game.key.split(":", 1)[1]
    if game.launcher == "Steam":
        acc = SteamBackend().accounts()
        if not acc:
            return None
        return {"kind": kind, "key": key, "path": acc[0][1], "title": f"{game.name}  [{key}]"}
    if game.launcher == "Lutris":
        for base in game_scan.lutris_dirs():
            yml = base / "games" / f"{key}.yml"
            if yml.is_file():
                return {"kind": kind, "key": key, "path": str(yml), "title": game.name}
        return None
    if game.launcher == "Heroic":
        roots = game_scan.heroic_roots()             # native and Flatpak: the one that knows the game
        for root in sorted(roots, key=lambda r: not (r / "GamesConfig" / f"{key}.json").is_file()):
            return {"kind": kind, "key": key, "path": str(root / "GamesConfig" / f"{key}.json"),
                    "title": f"{game.name}  [{key}]"}
        return None
    if game.launcher == "Bottles" and game.prefix is not None and (game.prefix / "bottle.yml").is_file():
        return {"kind": kind, "key": key, "path": str(game.prefix / "bottle.yml"),
                "title": f"{game.name}  [{key}]"}
    return None


def link_status(link: dict, profiles: dict, fingerprints: Optional[dict] = None) -> tuple:
    """-> (code, text) with code ok | behind | never | noprofile | missing | none."""
    prof = link.get("profile")
    if not prof:
        return ("noprofile", tr("written without a profile")) if link.get("applied_at") else ("none", "")
    if prof not in profiles:
        return "missing", tr("profile “{value_1}” no longer exists").format(value_1=prof)
    if not link.get("fp") or not link.get("applied_at"):
        return "never", tr("linked — not written to the game yet")
    if fingerprints is None:
        current_fp = profile_fp(profiles[prof])
    else:
        if prof not in fingerprints:
            fingerprints[prof] = profile_fp(profiles[prof])
        current_fp = fingerprints[prof]
    if link["fp"] != current_fp:
        return "behind", tr("the profile changed since the last write")
    return "ok", tr("game is up to date with the profile")


# ============================================================================
# Background work
# ============================================================================

class _GameScanWorker(QThread):
    done = Signal(object)                 # game_scan.ScanResult

    def __init__(self, custom: List[str], parent=None):
        super().__init__(parent)
        self._custom = custom

    def run(self):
        try:
            res = game_scan.scan_all(custom=self._custom)
        except Exception as ex:           # noqa: BLE001
            res = game_scan.ScanResult(errors=[str(ex)])
        self.done.emit(res)


class _AppidFindWorker(QThread):
    """Steam store search by game name (network); the card decides what the matches mean."""
    done = Signal(object, str)            # [match dicts], error text

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self._name = name

    def run(self):
        try:
            self.done.emit(_gh.steam_appid_search(self._name), "")
        except Exception as ex:           # noqa: BLE001
            self.done.emit([], str(ex))


class _KernelEventsWorker(QThread):
    done = Signal(str, object)

    def __init__(self, game_key: str, session: dict, parent=None):
        super().__init__(parent)
        self.key, self.session = game_key, dict(session)

    def run(self):
        try:
            result = correlate_kernel_events(self.session, collector=partial(collect_kernel_events, tr=tr))
        except (OSError, ValueError) as ex:
            result = {'status': 'unavailable', 'reason': str(ex), 'events': [], 'count': 0}
        self.done.emit(self.key, result)


class _GameReportWorker(QThread):
    done = Signal(str, str, str)

    def __init__(self, game_key: str, dest: Path, include_kernel: bool, log_file: Optional[Path], parent=None):
        super().__init__(parent)
        self.key, self.dest = game_key, dest
        self.include_kernel, self.log_file = include_kernel, log_file

    def run(self):
        try:
            result = export_game(self.key, output=self.dest, include_kernel=self.include_kernel,
                                 log_file=self.log_file)
            self.done.emit(self.key, str(result), '')
        except (OSError, ValueError, TypeError) as ex:
            self.done.emit(self.key, '', str(ex))


class _CardWorker(QThread):
    """Collects everything the card shows (disk only, no network)."""
    done = Signal(str, dict)

    def __init__(self, game, env: Dict[str, str], link: dict, parent=None):
        super().__init__(parent)
        self._g, self._env, self._link = game, dict(env), dict(link)

    def run(self):
        g, info = self._g, {}
        for name, fn in (("runtime", self._runtime), ("dlls", self._dlls), ("files", self._files),
                         ("log", self._log), ("ft", self._ft), ("pdb", self._pdb),
                         ("sessions", self._sessions)):
            try:
                info[name] = fn(info)
            except Exception as ex:        # noqa: BLE001 - one section must not hide the others
                info[name] = {"error": f"{type(ex).__name__}: {ex}"}
        self.done.emit(g.key, info)

    def _runtime(self, _info):
        return game_info.runtime_info(self._g)

    def _dlls(self, _info):
        g = self._g
        found = game_scan.find_dlls(g)
        out = {"ngx": {k: sorted({d.version_str for d in found.of(k)}, key=_ver) for k in _KIND_TITLES},
               "anti_cheat": list(found.anti_cheat), "truncated": found.truncated, "prefix": {},
               "optiscaler": list(found.optiscaler)}
        if g.prefix is not None:
            manifest = read_prefix_manifest(g.prefix)
            for c in PD_COMPONENTS:
                st = detect_installed(g.prefix, c, manifest_data=manifest)
                out["prefix"][c["name"]] = (st["state"], st["version"])
            save_dll_versions()
        return out

    def _files(self, _info):
        return game_info.game_files(self._g)

    def _log(self, info):
        files = info.get("files") or {}
        dirs = LogViewerWidget._log_dirs()
        for k in ("PROTON_LOG_DIR", "DXVK_LOG_PATH"):
            if self._env.get(k):
                dirs.append(Path(self._env[k]).expanduser())
        logs = game_info.find_logs(self._g, dirs, files.get("dxvk_logs", []), files.get("exes", []))
        if not logs:
            return {}
        p = logs[0]
        lines = game_info.read_tail(p)
        levels, hits = _log_analyse(lines)
        errs = [ln.strip() for ln, lv in zip(lines, levels) if lv == "err"]
        fixes = winetricks.suggest_from_text("\n".join(errs)) if winetricks is not None else []
        return {"path": str(p), "mtime": p.stat().st_mtime, "n_err": len(errs), "errors": errs[-4:],
                "hits": sorted(hits.items(), key=lambda kv: -kv[1]), "others": [str(x) for x in logs[1:6]],
                "fixes": fixes}

    def _ft(self, info):
        files = info.get("files") or {}
        pinned = self._link.get("frametime")
        if pinned and Path(pinned).is_file():
            cands = [Path(pinned)]
        else:
            dirs = game_info.mangohud_output_dirs(self._env) + [Path.home()]
            cands = game_info.find_frametime_logs(self._g, dirs, files.get("exes", []))
        if not cands:
            return {}
        p = max(cands, key=lambda c: c.stat().st_mtime)
        kind, metrics = load_frametime_metrics(str(p))
        return {"path": str(p), "mtime": p.stat().st_mtime, "kind": kind,
                "avg": metrics["average_fps"], "low1": metrics["one_percent_low_fps"],
                "low01": metrics["point_one_percent_low_fps"], "p99": metrics["p99_ms"],
                "stutters": metrics["stutters"], "dur": metrics["duration_s"], "pinned": str(p) == pinned,
                "scene": self._link.get('frametime_scene', '') if str(p) == pinned else ''}

    def _sessions(self, _info):
        return SessionStore().recent(game_key=self._g.key, limit=12)

    def _pdb(self, _info):
        appid = self._link.get("appid") or game_info.steam_appid(self._g)
        if not appid:
            return {"appid": ""}
        try:
            d = json.loads(_hints_cache_path(appid).read_text())
        except (OSError, ValueError):
            return {"appid": appid}
        if d.get("v") != _HINT_CACHE_VER:
            return {"appid": appid}
        return {"appid": appid, "protondb": d.get("protondb"), "ts": d.get("ts", 0), "awacy": d.get("awacy")}


# ============================================================================
# Sidebar: the game list
# ============================================================================

_PRESETS = [("All games", ""), ("No profile", "noprofile"), ("Profile behind", "behind"),
            ("Profile with lint findings", "lint"), ("Anti-cheat", "ac"), ("Older DLSS", "olddlss")]


def _ver(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def _preset_test(code: str, links: dict, profiles: dict, fingerprints: Optional[dict] = None):
    """Predicate on game keys for a Games-list preset filter."""
    if not code:
        return lambda _k: True
    ln = lambda k: links.get(k) or {}                          # noqa: E731
    if code == "noprofile":
        return lambda k: not ln(k).get("profile")
    if code == "behind":
        return lambda k: link_status(ln(k), profiles, fingerprints)[0] in ("behind", "never")
    if code == "ac":
        return lambda k: bool(ln(k).get("ac"))
    if code == "olddlss":
        newest = max((_ver(v.get("dlss", "")) for v in links.values()), default=())
        return lambda k: bool(ln(k).get("dlss")) and _ver(ln(k)["dlss"]) < newest
    from .profile_io import lint_profile                       # "lint": profiles with errors / warnings
    bad = {n for n, p in profiles.items() if isinstance(p, dict)
           and any(i.sev in ("error", "warn") for i in lint_profile(p, SYSHUB.info))}
    return lambda k: ln(k).get("profile") in bad


class GameListWidget(QWidget):
    """Every game found by game_scan, grouped by launcher; linked profiles shown on the right."""
    game_selected = Signal(object)        # game_scan.GameEntry
    scanned = Signal()                    # self.games was (re)filled

    def __init__(self, settings_manager, parent=None):
        super().__init__(parent)
        self.sm = settings_manager
        self.games: List = []
        self._by_key: Dict[str, object] = {}
        self._filter = ""
        self._worker: Optional[_GameScanWorker] = None
        self._scanned = False
        self.want_key = ""                  # selected once the first scan is in (the last session's game)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        row = FlowLayout()                  # the sidebar is narrow: wrap rather than squeeze "Rescan"
        self._count = QLabel("")
        self._count.setStyleSheet(f"color:{T['muted']}; font-size:11px;")
        row.addWidget(self._count)
        row.add_stretch()
        self._preset = QComboBox()
        for label, code in _PRESETS:
            self._preset.addItem(tr(label), code)
        self._preset.setToolTip(tr("Anti-cheat and DLSS are known for the games whose card was opened"))
        self._preset.currentIndexChanged.connect(lambda _i: self.refresh())
        row.addWidget(self._preset)
        self._rescan_btn = QPushButton(tr("↻ Rescan"))
        self._rescan_btn.setCursor(Qt.PointingHandCursor)
        self._rescan_btn.setStyleSheet(btn_ss("ghost", "sm"))
        self._rescan_btn.setToolTip(tr("Find games again (Steam, Lutris, Heroic, Bottles and the "
                                    "folders added in the DLL Manager)"))
        self._rescan_btn.clicked.connect(self.rescan)
        row.addWidget(self._rescan_btn)
        lay.addLayout(row)
        self.list = QListWidget()
        setup_sidebar_list(self.list)
        self.list.currentItemChanged.connect(self._on_current)
        lay.addWidget(self.list, 1)
        LINKS.changed.connect(self.refresh)
        FAVS.changed.connect(self.refresh)
        settings_manager.profiles_changed.connect(self.refresh)
        settings_manager.profile_saved.connect(lambda _n: self.refresh())

    def showEvent(self, ev):               # noqa: N802
        super().showEvent(ev)
        if self._scanned:
            self._select_any()                       # scanned for the search before the tab was opened
        self.ensure_scanned()

    def _select_any(self):
        """Selecting opens the card, so only while the list is on screen."""
        if not self.isVisible() or self.list.currentItem() is not None:
            return
        if self.want_key and self.select_key(self.want_key):
            return
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole):
                self.list.setCurrentRow(i)
                break

    def ensure_scanned(self):
        if not self._scanned:
            self.rescan()

    def rescan(self):
        if _CORE_ERR:
            self._count.setText(_CORE_ERR)
            return
        if self._worker is not None and self._worker.isRunning():
            return
        self._scanned = True
        v = QSettings(APP_ID, APP_ID).value("dllmgr/custom", [])      # the DLL Manager's extra folders
        if isinstance(v, str):
            v = [v] if v else []
        custom = [str(x) for x in (v or [])]
        self._count.setText(tr("finding games …"))
        self.list.empty_hint.set_text(tr("Finding games …"))
        self._rescan_btn.setEnabled(False)
        w = _GameScanWorker(custom, self)
        self._worker = w
        w.done.connect(self._on_scanned)
        w.finished.connect(lambda: self._rescan_btn.setEnabled(True))
        TASKS.track(w, "Games: scan")
        w.start()

    def _on_scanned(self, res):
        self.games = list(res.games)
        self._by_key = {g.key: g for g in self.games}
        if self.games:
            self.list.empty_hint.set_text(tr("Nothing matches"), tr("Clear the filter or pick “All games”"))
        else:
            self.list.empty_hint.set_text(
                tr("No games found"), tr("Rescan, or add game folders in Extra Tools › DLL Manager"))
        self.refresh()
        self.scanned.emit()
        tail = "  ·  " + tr("{value_1} launcher error(s)").format(value_1=len(res.errors)) if res.errors else ""
        self._count.setText(tr('{value_1} game(s){value_2}').format(value_1=len(self.games),
                               value_2=tail))
        self._count.setToolTip("\n".join(res.errors))
        self._select_any()

    def game(self, key: str):
        return self._by_key.get(key)

    def show_all(self):
        self._preset.setCurrentIndex(0)

    def set_filter(self, text: str):
        self._filter = text
        self.refresh()

    def refresh(self, *_):
        cur = self.list.currentItem()
        cur_key = cur.data(Qt.UserRole) if cur else None
        links = LINKS.all(fields=("profile", "applied_at", "fp", "ac", "dlss"))
        profiles = self.sm.get_profiles()
        fingerprints = {}  # local to refresh: no stale hashes after a profile edit
        keep = _preset_test(self._preset.currentData(), links, profiles, fingerprints)
        self.list.blockSignals(True)
        self.list.clear()
        self.list.setProperty("filterText", self._filter)
        pinned = tr("Pinned")
        groups = {launcher: [] for launcher in (pinned, *_LAUNCHERS)}
        pins, query = set(FAVS.all("game")), words(self._filter)
        for g in self.games:
            if g.launcher not in groups or not keep(g.key):
                continue
            if not matches(query, g.name, str((links.get(g.key) or {}).get("profile") or "")):
                continue
            groups[pinned if g.key in pins else g.launcher].append(g)
        for launcher, rows in groups.items():
            if not rows:
                continue
            self.list.addItem(make_header_item(launcher, sum(1 for g in rows if (links.get(g.key) or {})
                                                             .get("profile"))))
            for g in rows:
                ln = links.get(g.key) or {}
                code, why = link_status(ln, profiles, fingerprints)
                prof = ln.get("profile") or ""
                val = ("⟳ " if code in ("behind", "never") else "") + prof
                it = make_list_item(g.name, g.key, is_set=bool(prof), value=val, fav=g.key in pins)
                it.setToolTip(f"{g.name}\n{g.key}" + (tr('\nProfile: {value_1} — {value_2}').format(value_1=prof,
                                                         value_2=why) if prof else ""))
                self.list.addItem(it)
                if g.key == cur_key:
                    self.list.setCurrentItem(it)
        self.list.blockSignals(False)

    def select_key(self, key: str):
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole) == key:
                self.list.setCurrentRow(i)
                return True
        return False

    def _on_current(self, it, _prev=None):
        g = self._by_key.get(it.data(Qt.UserRole)) if it else None
        if g is not None:
            self.game_selected.emit(g)


# ============================================================================
# The card
# ============================================================================

class _Tile(QFrame):
    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.setObjectName("gcTile")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(f"#gcTile {{ background:{T['surface']}; border:1px solid {T['border']};"
                           " border-radius:10px; }")
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(5)
        lay.addWidget(caption(tr(title)))
        self.value = QLabel("…")
        self.value.setStyleSheet(f"color:{T['text']}; font-size:16px; font-weight:700; background:transparent;")
        self.value.setWordWrap(True)
        self.value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.value)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.RichText)
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.detail.setStyleSheet(f"color:{T['text2']}; font-size:12px; background:transparent;")
        lay.addWidget(self.detail)
        self.body = QVBoxLayout()
        self.body.setSpacing(6)
        lay.addLayout(self.body)
        lay.addStretch(1)              # keeps the buttons at the bottom of equal-height tiles
        self.buttons = FlowLayout()         # the tiles are narrow: buttons wrap instead of squeezing
        lay.addSpacing(2)
        lay.addLayout(self.buttons)

    def add_button(self, text: str, fn, kind: str = "default", tip: str = "") -> QPushButton:
        b = QPushButton(tr(text))
        b.setCursor(Qt.PointingHandCursor)
        b.setStyleSheet(btn_ss(kind, "sm"))
        if tip:
            b.setToolTip(tr(tip))
        b.clicked.connect(fn)
        self.buttons.addWidget(b)
        return b

    def set(self, value: str, detail: str = "", color: str = ""):
        self.value.setText(value)
        self.value.setStyleSheet(f"color:{color or T['text']}; font-size:16px; font-weight:700;"
                                 " background:transparent;")
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))


def _rows_html(rows: List[tuple]) -> str:
    """[(label, value, color)] as a two-column table."""
    out = []
    for label, value, color in rows:
        out.append(f'<tr><td style="color:{T["muted"]}; padding-right:14px;">{_esc(label)}</td>'
                   f'<td style="color:{color or T["text"]}; font-family:monospace;">{_esc(value)}</td></tr>')
    return "<table cellspacing=0 cellpadding=1>" + "".join(out) + "</table>"


class GameCardWidget(QWidget):
    """Right-hand page of the Games tab."""

    def __init__(self, settings_manager, parent=None):
        super().__init__(parent)
        self.sm = settings_manager
        self.game = None
        self._info: dict = {}
        self._worker: Optional[_CardWorker] = None
        self._threads: List[QThread] = []
        self._narrow: Optional[bool] = None
        self._req = 0                       # counts ProtonDB requests; only the newest may update the tile
        self._busy: Optional[tuple] = None  # (request no, game key) while a lookup runs
        self._over: Optional[tuple] = None  # (game key, value, detail, colour) shown instead of the summary
        self._auto_for: Optional[str] = None  # game key whose ProtonDB lookup starts once its info is read

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        sc.setStyleSheet(SCROLLABLE_CONTROL_QSS)
        outer.addWidget(sc)
        inner = QWidget()
        sc.setWidget(inner)
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 6, 0)
        lay.setSpacing(12)

        head = QHBoxLayout()
        tv = QVBoxLayout()
        tv.setSpacing(2)
        self._title = QLabel("")
        self._title.setStyleSheet(f"color:{T['text']}; font-size:20px; font-weight:800;")
        self._title.setWordWrap(True)
        tv.addWidget(self._title)
        self._sub = ElidedLabel("")
        self._sub.setStyleSheet(f"color:{T['muted']}; font-size:11px; font-family:{T['mono']};")
        tv.addWidget(self._sub)
        head.addLayout(tv, 1)
        self._play_btn = QPushButton(tr("▶ Play"))
        self._play_btn.setStyleSheet(btn_ss("primary", "sm"))
        self._play_btn.setCursor(Qt.PointingHandCursor)
        self._play_btn.clicked.connect(self.play)
        self._reload_btn = QPushButton(tr("↻ Refresh"))
        self._reload_btn.setStyleSheet(btn_ss("ghost", "sm"))
        self._reload_btn.setCursor(Qt.PointingHandCursor)
        self._reload_btn.setToolTip(tr("Read the game's files, logs and captures again"))
        self._reload_btn.clicked.connect(self.reload)
        head.addWidget(self._reload_btn, 0, Qt.AlignTop)
        self._folder_btn = QPushButton(tr("Open folder"))
        self._folder_btn.setStyleSheet(btn_ss("ghost", "sm"))
        self._folder_btn.setCursor(Qt.PointingHandCursor)
        self._folder_btn.clicked.connect(self._open_folder)
        head.addWidget(self._folder_btn, 0, Qt.AlignTop)
        head.addSpacing(6)
        head.addWidget(self._play_btn, 0, Qt.AlignTop)
        lay.addLayout(head)

        # ── tiles ───────────────────────────────────────────────────────────
        self.t_profile = _Tile(tr("Profile"))
        prow = QHBoxLayout()
        self._prof_combo = QComboBox()
        self._prof_combo.setStyleSheet(_COMBO_QSS)
        self._prof_combo.setToolTip(tr("Link a profile to this game. Writing it to the game is a separate step."))
        self._prof_combo.activated.connect(self._assign_from_combo)
        prow.addWidget(self._prof_combo, 1)
        self.t_profile.body.addLayout(prow)
        self._write_btn = self.t_profile.add_button(tr("Write to game"), self._write, "primary")
        self._load_btn = self.t_profile.add_button(tr("Load in editor"), self._load_profile)
        self._unlink_btn = self.t_profile.add_button(tr("Unlink"), lambda: self._assign(None), "ghost")

        self.t_runtime = _Tile(tr("Proton / Wine"))
        self._tricks_btn = self.t_runtime.add_button(
            tr("Windows libraries…"), lambda: self._open_tricks(), "default",
            tr("Install Visual C++, DirectX / D3DX, .NET and every other winetricks library into this game's prefix"))
        self.t_runtime.add_button(tr("Prefix tools"), self._prefix_menu, "ghost",
                                  tr("winecfg, regedit, stop wineserver, back up or reset the prefix"))

        self.t_dlls = _Tile("DLSS / DXVK")
        self.t_dlls.add_button(tr("DLL Manager"), lambda: self._open_tool("DLL Manager"), "ghost")

        self.t_ft = _Tile(tr("Last frametime capture"))
        self.t_ft.add_button(tr("Pick capture…"), self._pick_capture, "ghost",
                             tr("Use this MangoHud / FLM_CSV file for the game. It stays selected while the file exists; newer captures are not shown."))
        self._ft_open = self.t_ft.add_button(tr("Open in Frametime"), self._open_frametime, "ghost")
        self.t_ft.add_button(tr("Compare runs…"), self._compare_performance, "ghost",
                             tr("Compare repeated captures grouped by profile, scene and runtime"))

        self.t_advisor = _Tile(tr("Launch advisor"))
        self.t_advisor.set(tr("Read-only checks"), tr("Run the preflight, pacing and component-version checks without changing game settings."))
        self.t_advisor.add_button(tr("Preflight"), self._advice_preflight, "default")
        self.t_advisor.add_button(tr("Pacing…"), self._advice_pacing, "ghost")
        self.t_advisor.add_button(tr("Versions…"), self._advice_versions, "ghost")

        self.t_sessions = _Tile(tr("Recorded sessions"))
        self.t_sessions.add_button(tr("Recent sessions…"), self._show_sessions, "ghost",
                                   tr("Read-only session history created by drstool --record"))
        self.t_sessions.add_button(tr("Mark good session…"), self._mark_good_session, "ghost")
        self.t_sessions.add_button(tr("Compare with last good…"), self._compare_good_session, "ghost")
        self.t_sessions.add_button(tr("Kernel events…"), self._show_kernel_events, "ghost",
                                   tr("Correlate visible kernel errors with the latest recorded session (read-only)"))
        self.t_sessions.add_button(tr("Export diagnosis…"), self._export_diagnosis, "default",
                                   tr("Write a private diagnostic ZIP for this game; log and journal are opt-in"))
        self.t_sessions.add_button(tr("Recovery Center"), lambda: self._open_tool("Recovery Center"), "ghost")

        self.t_log = _Tile(tr("Last log errors"))
        self._fix_btn = self.t_log.add_button("", lambda: self._open_tricks(self._fixes()), "primary")
        self._fix_btn.hide()
        self._log_open = self.t_log.add_button(tr("Open in Logs"), self._open_log, "ghost")

        self.t_pdb = _Tile("ProtonDB")
        arow = QHBoxLayout()
        self._appid = QLineEdit()
        self._appid.setPlaceholderText(tr("Steam appid"))
        self._appid.setStyleSheet(_LINEEDIT_QSS)
        self._appid.setMaximumWidth(150)
        self._appid.setToolTip(tr("Games that are not on Steam: the Steam appid of the same game. It is found "
                               "automatically when possible; type one to set it yourself, Enter fetches it."))
        self._appid.editingFinished.connect(self._save_appid)
        self._appid.returnPressed.connect(lambda: self._use_appid(self._appid.text().strip(), False))
        arow.addWidget(self._appid)
        arow.addStretch(1)
        self.t_pdb.body.addLayout(arow)
        self._pdb_btn = self.t_pdb.add_button(tr("Fetch"), self._fetch_pdb, "default",
                                              tr("Download the ProtonDB summary (network)"))
        self.t_pdb.add_button(tr("Game hints"), self._open_hints, "ghost")

        self._tiles = [self.t_profile, self.t_advisor, self.t_runtime, self.t_dlls, self.t_ft,
                       self.t_sessions, self.t_log, self.t_pdb]
        self._grid = QGridLayout()
        self._grid.setHorizontalSpacing(12)
        self._grid.setVerticalSpacing(12)
        lay.addLayout(self._grid)
        self._reflow(False)
        lay.addStretch(1)

        LINKS.changed.connect(self._render_profile)
        settings_manager.profiles_changed.connect(self._render_profile)
        settings_manager.profile_saved.connect(lambda _n: self._render_profile())

    # ── layout ──────────────────────────────────────────────────────────────
    def _reflow(self, narrow: bool):
        if narrow == self._narrow:
            return
        self._narrow = narrow
        for t in self._tiles:
            self._grid.removeWidget(t)
        cols = 1 if narrow else 2
        for i, t in enumerate(self._tiles):
            self._grid.addWidget(t, i // cols, i % cols)
        for c in range(2):
            self._grid.setColumnStretch(c, 1 if c < cols else 0)

    def _equalize(self):
        """Give all six tiles the height of the tallest one, so the grid reads as one even block."""
        for t in self._tiles:
            t.setMinimumHeight(0)
        if self._narrow:                   # one column: each tile keeps its own height
            return
        natural = [t.heightForWidth(t.width()) if t.hasHeightForWidth() and t.width() > 0
                   else t.sizeHint().height() for t in self._tiles]
        for t in self._tiles:
            t.setMinimumHeight(max(natural))

    def resizeEvent(self, ev):             # noqa: N802
        super().resizeEvent(ev)
        self._reflow(self.width() < 720)
        self._equalize()

    # ── data ────────────────────────────────────────────────────────────────
    def _win(self):
        return self.window()

    def link(self) -> dict:
        return LINKS.get(self.game.key) if self.game else {}

    def set_game(self, game):
        self.game = game
        self._info = {}
        self._busy = None
        self._over = None
        self._auto_for = game.key
        self._title.setText(game.name)
        folders = "  ·  ".join(str(f) for f in game.folders) or (str(game.prefix) if game.prefix else "")
        self._sub.setText(f"{game.launcher}  ·  {game.key}  ·  {folders}")
        self._sub.setToolTip("\n".join([game.key] + [str(f) for f in game.folders]
                                       + ([f"prefix: {game.prefix}"] if game.prefix else [])))
        self._folder_btn.setEnabled(bool(game.folders))
        self._play_btn.setEnabled(bool(game_uri(game)))
        self._play_btn.setToolTip(
            tr("Start the game through {launcher}  (F5)").format(launcher=game.launcher) if game_uri(game) else
            tr("DRSTool can only start Steam, Lutris and Heroic games."))
        self._tricks_btn.setEnabled(game.prefix is not None and winetricks is not None)
        self._tricks_btn.setToolTip(
            tr("Install Visual C++, DirectX / D3DX, .NET and every other winetricks library into this "
            "game's prefix") if game.prefix is not None else tr("This game has no Wine prefix"))
        self._fix_btn.hide()
        self._appid.setText("" if game_info.steam_appid(game) else str(self.link().get("appid") or ""))
        for t in self._tiles[1:]:
            if t is not self.t_advisor:         # its text is fixed: nothing is read for it
                t.set("…", tr("reading …"), T["muted"])
        self._render_profile()
        self.reload()

    def reload(self):
        if self.game is None:
            return
        w = self._win()
        env = w.collect_launch_payload().get("env", {}) if hasattr(w, "collect_launch_payload") else {}
        wk = _CardWorker(self.game, env, self.link(), self)
        self._worker = wk
        self._threads = [t for t in self._threads if t.isRunning()] + [wk]
        TASKS.retain(wk)
        # Same game reloaded while an earlier refresh still runs: only the latest result counts,
        # or a slower, older scan finishing last would overwrite the fresh card.
        wk.done.connect(lambda key, info, w=wk: self._on_info(key, info) if w is self._worker else None)
        self._reload_btn.setEnabled(False)
        wk.finished.connect(lambda w=wk: self._reload_btn.setEnabled(True) if w is self._worker else None)
        wk.start()

    def _on_info(self, key: str, info: dict):
        if self.game is None or key != self.game.key:
            return                         # the user moved on to another game
        self._info = info
        self._render_runtime(info.get("runtime") or {})
        self._render_dlls(info.get("dlls") or {})
        self._render_ft(info.get("ft") or {})
        self._render_sessions(info.get("sessions") or [])
        self._render_log(info.get("log") or {})
        self._render_pdb(info.get("pdb") or {})
        self._equalize()
        if self._auto_for == key:
            self._auto_for = None
            self._auto_pdb()

    # ── tiles ───────────────────────────────────────────────────────────────
    def _advice_payload(self):
        """Use the game's *linked* profile, not whatever happens to be in the editor."""
        if not self.game:
            return None
        name = self.link().get('profile')
        prof = self.sm.get_profiles().get(name) if name else None
        if not isinstance(prof, dict):
            QMessageBox.information(self, tr('Launch advisor'),
                                    tr('Link a saved profile to this game before running the checks.'))
            return None
        return state_payload(state_from_profile(prof))

    def _advice_show(self, title: str, report: str):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(760, 520)
        layout = QVBoxLayout(dialog)
        view = QPlainTextEdit(dialog)
        view.setReadOnly(True)
        view.setPlainText(report)
        layout.addWidget(view)
        buttons = QDialogButtonBox(QDialogButtonBox.Close, parent=dialog)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _advice_preflight(self):
        payload = self._advice_payload()
        if payload is None:
            return
        rt = self._info.get('runtime') or {}
        r = evaluate_preflight(payload, prefix=str(self.game.prefix or ''), runtime=rt, tr=tr)
        lines = [tr('Launch preflight: {status}').format(status=tr(r["status"])),
                 tr('No launch command is supplied by the game card; launcher executable is unverified.'),
                 tr('Checks never alter system or game files.'), '']
        for issue in r['findings']:
            lines += [f'[{caps(tr(issue["severity"]))}] {issue["code"]}: {issue["message"]}',
                      tr('  Evidence: {evidence}').format(evidence=issue["evidence"]),
                      tr('  Verify: {verification}').format(verification=issue["verify"]), '']
        self._advice_show(tr('Game launch preflight'), '\n'.join(lines))

    def _advice_pacing(self):
        payload = self._advice_payload()
        if payload is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(tr('VRR / MFG / frame pacing advisor'))
        dialog.resize(760, 620)
        layout = QVBoxLayout(dialog)
        note = QLabel(tr('Optional measured values: leave fields empty if unknown. '
                      'No changes are applied. Base FPS means measured real rendered frames, not output FPS.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        form = QFormLayout()
        edits = {}
        for key, label in (('base_fps', tr('Measured base FPS')), ('refresh_hz', tr('Panel refresh (Hz)')),
                           ('vrr_min', tr('VRR min (Hz)')), ('vrr_max', tr('VRR max (Hz)'))):
            edit = QLineEdit(dialog)
            edit.setPlaceholderText(tr('Unknown'))
            edits[key] = edit
            form.addRow(tr(label), edit)
        mode = QComboBox(dialog)
        mode.addItems([tr('Unknown'), 'FIFO_KHR', 'FIFO_LATEST_READY_KHR', 'MAILBOX_KHR',
                       'IMMEDIATE_KHR', 'FIFO_RELAXED_KHR'])
        form.addRow(tr('Observed swapchain present mode'), mode)
        layout.addLayout(form)
        view = QPlainTextEdit(dialog)
        view.setReadOnly(True)
        layout.addWidget(view, 1)

        def calculate():
            def number(key):
                value = edits[key].text().strip()
                if not value:
                    return None
                try:
                    return float(value)
                except ValueError:
                    return float('nan')
            kwargs = {key: number(key) for key in edits}
            r = evaluate_pacing(payload, **kwargs, present_mode=mode.currentText()
                                if mode.currentIndex() else '', tr=tr)
            lines = [tr('Read-only pacing report'), '', tr('Configured limiters: ')
                     + str(next((x['value'] for x in r['observations']
                                 if x['key'] == 'configured_caps'), {})), '']
            for item in r['findings']:
                lines += [f'[{caps(tr(item["severity"]))}] {item["code"]}: {item["message"]}', '']
            estimate = next((x['value'] for x in r['observations']
                             if x['key'] == 'estimated_display_fps'), None)
            if estimate is not None:
                lines += [tr('Hypothetical output: {fps:.1f} FPS (not a measurement)').format(fps=estimate)]
            view.setPlainText('\n'.join(lines))
        actions = QHBoxLayout()
        run = QPushButton(tr('Analyze'), dialog)
        run.clicked.connect(calculate)
        actions.addWidget(run)
        actions.addStretch(1)
        close = QPushButton(tr('Close'), dialog)
        close.clicked.connect(dialog.reject)
        actions.addWidget(close)
        layout.addLayout(actions)
        calculate()
        dialog.exec()

    def _advice_versions(self):
        payload = self._advice_payload()
        if payload is None:
            return
        dxvk, ok = QInputDialog.getText(self, tr('DXVK version'),
                                       tr('Known DXVK version (e.g. 2.7 or 3.0); leave empty if unknown:'))
        if not ok:
            return
        build, ok = QInputDialog.getItem(self, tr('DXVK build origin'),
                                         tr('Identify build only if known (forks are not upstream):'),
                                         ['unknown', 'upstream', 'fork'], 0, False)
        if not ok:
            return
        proton, ok = QInputDialog.getText(self, tr('Proton version'),
                                         tr('Known Proton version (optional):'))
        if not ok:
            return
        proton_build = 'unknown'
        if proton:
            proton_build, ok = QInputDialog.getItem(self, tr('Proton origin'), tr('Build origin:'),
                                                     ['unknown', 'upstream', 'fork'], 0, False)
            if not ok:
                return
        r = evaluate_compatibility(payload,
                                   versions={'dxvk': dxvk, 'proton': proton},
                                   builds={'dxvk': build, 'proton': proton_build}, tr=tr)
        summary = {tr(status): count for status, count in r["summary"].items()}
        lines = [tr('Version compatibility: {summary}').format(summary=summary),
                 tr('Evidence: built-in catalog, not a live upstream check.'),
                 tr('Unknown means unverified, NOT supported or unsupported.'), '']
        for item in r['items']:
            lines += [f'[{tr(item["status"]).upper()}] {item["key"]}: {item["reason"]}',
                      tr('  Evidence: {evidence}').format(evidence=item.get("source") or tr("no version metadata")), '']
        self._advice_show(tr('Version-aware profile settings'), '\n'.join(lines))

    def _render_profile(self, *_):
        if self.game is None:
            return
        ln = self.link()
        profiles = self.sm.get_profiles()
        prof = ln.get("profile") or ""
        code, why = link_status(ln, profiles)
        color = {"ok": T["accent"], "behind": T["warn"], "never": T["warn"],
                 "missing": T["danger"]}.get(code, T["muted"])
        lines = []
        if why:
            glyph = {"ok": "✔", "behind": "⟳", "never": "○", "missing": "✖", "noprofile": "•"}.get(code, "")
            lines.append(f'<span style="color:{color}">{glyph} {_esc(why)}</span>')
        if ln.get("applied_at"):
            tgt = ln.get("target") or {}
            lines.append(tr("Last written {value_1}").format(value_1=_esc(_when(ln["applied_at"])))
                         + (f"<br><span style='color:{T['muted']}'>{_esc(Path(tgt.get('path', '')).name)}"
                            f" ({_esc(tgt.get('kind', ''))})</span>" if tgt else ""))
        n_same = len(LINKS.games_for(prof)) - 1 if prof else 0
        if n_same > 0:
            lines.append(tr("{value_1} other game(s) use this profile").format(value_1=n_same))
        self.t_profile.set(prof or tr("No profile"), "<br>".join(lines), T["text"] if prof else T["muted"])

        self._prof_combo.blockSignals(True)
        self._prof_combo.clear()
        self._prof_combo.addItem(tr("— link a profile —"), None)
        for n in sorted(profiles, key=str.lower):
            self._prof_combo.addItem(n, n)
        i = self._prof_combo.findData(prof) if prof else 0
        self._prof_combo.setCurrentIndex(max(i, 0))
        self._prof_combo.blockSignals(False)

        tgt = ln.get("target") or default_target(self.game)
        can_write = tgt is not None and code != "missing"
        self._write_btn.setEnabled(can_write)
        self._write_btn.setText(tr("Write to game") if prof else tr("Write editor to game"))
        self._write_btn.setToolTip(
            (tr("Write into this game's launcher config. If the editor holds another profile "
             "you choose: write the editor as it is, or load the linked profile first.") if prof else
             tr("Write the editor's current configuration into the launcher's config of this game."))
            if can_write else tr("No launcher config to write to (custom folder or launcher not found)."))
        self._load_btn.setEnabled(bool(prof) and prof in profiles)
        self._unlink_btn.setEnabled(bool(prof))
        self._equalize()

    def _render_runtime(self, rt: dict):
        if rt.get("error"):
            self.t_runtime.set("?", _esc(rt["error"]), T["danger"])
            return
        conf = rt.get("configured") or ""
        if conf == "Steam default" and rt.get("last_used"):
            conf = ""                      # the build that really runs it says more
        value = conf or rt.get("last_used") or tr(rt.get("runner") or "—")
        rows = []
        if rt.get("runner"):
            rows.append((tr("runner"), tr(rt["runner"]), ""))
        if rt.get("configured"):
            rows.append((tr("configured"), rt["configured"], ""))
        if rt.get("last_used"):
            differs = rt.get("configured") not in ("", "Steam default", rt["last_used"])
            rows.append((tr("last ran with"), rt["last_used"], T["warn"] if differs else ""))
        if rt.get("extra"):
            rows.append(("bottle", rt["extra"], ""))
        if self.game.prefix is not None:
            rows.append(("prefix", str(self.game.prefix), T["muted"]))
        self.t_runtime.set(value, _rows_html(rows))

    def _render_dlls(self, d: dict):
        if d.get("error"):
            self.t_dlls.set("?", _esc(d["error"]), T["danger"])
            return
        ngx = d.get("ngx") or {}
        rows = [(_KIND_TITLES[k], " / ".join(v) if v else "—", "" if v else T["faint"])
                for k, v in ngx.items()]
        for name, (state, ver) in (d.get("prefix") or {}).items():
            if self.game.prefix_manager == "Proton" and state in ("none", ""):
                txt, col = tr("from Proton"), T["muted"]
            else:
                txt = {"none": "—", "unknown": "?", "mixed": tr("mixed ({value_1})").format(value_1=ver)}.get(state, ver or "?")
                col = T["warn"] if state in ("mixed", "unknown") else ("" if state == "ok" else T["faint"])
            rows.append((name, txt, col))
        dlss = ngx.get("dlss") or []
        seen = LINKS.get(self.game.key)
        for field, val in (("dlss", dlss[-1] if dlss else ""), ("ac", ",".join(d.get("anti_cheat") or []))):
            if seen.get(field, "") != val:             # only on change: set_field re-renders the list
                LINKS.set_field(self.game.key, field, val, name=self.game.name)
        head = f"DLSS {dlss[-1]}" if dlss else ("Streamline" if ngx.get("sl_sdk_0") else tr("no DLSS"))
        dx = next((v for n, (s, v) in (d.get("prefix") or {}).items() if n == "DXVK" and s == "ok" and v), "")
        value = head + (f"  ·  DXVK {dx}" if dx else "")
        extra = ""
        for _dir, ver in d.get("optiscaler") or []:
            rows.append(("OptiScaler", ver or tr("installed (version unknown)"), ""))
        if d.get("anti_cheat"):
            extra += (f'<br><span style="color:{T["warn"]}">⚠ '
                      + tr("anti-cheat: {value_1} — swap DLLs with care").format(
                          value_1=_esc(", ".join(d["anti_cheat"][:3]))) + "</span>")
        if d.get("truncated"):
            extra += f'<br><span style="color:{T["muted"]}">{tr("folder too large, scan stopped early")}</span>'
        self.t_dlls.set(value, _rows_html(rows) + extra)

    def _render_ft(self, ft: dict):
        self._ft_open.setEnabled(bool(ft.get("path")))
        if ft.get("error"):
            self.t_ft.set(tr("unreadable"), _esc(ft["error"]), T["danger"])
            return
        if not ft.get("path"):
            self.t_ft.set(tr("no capture"), tr("No MangoHud log with this game's name in the MangoHud "
                          "output folder. Log a run (MangoHud tab: output_folder + toggle key) or pick a file."),
                          T["muted"])
            return
        fmt = lambda v, f="{:.1f}": "—" if v is None else f.format(v)   # noqa: E731
        rows = [(tr("1% low"), fmt(ft.get("low1")) + " FPS", ""), (tr("0.1% low"), fmt(ft.get("low01")) + " FPS", ""),
                (tr("p99 frametime"), fmt(ft.get("p99"), "{:.2f}") + " ms", ""),
                (tr("stutters"), fmt(ft.get("stutters"), "{:.0f}"), T["warn"] if (ft.get("stutters") or 0) else ""),
                (tr("duration"), fmt(ft.get("dur")) + " s", "")]
        src = (f'<br><span style="color:{T["muted"]}">{_esc(Path(ft["path"]).name)}'
               f'{" (" + tr("picked") + ")" if ft.get("pinned") else ""} · {_esc(_when(ft.get("mtime", 0)))}</span>')
        if self.game is not None and ft.get("avg") is not None:
            record = {k: ft.get(k) for k in ("path", "mtime", "avg", "low1", "low01",
                                                   "p99", "stutters", "dur", "kind", "scene")}
            record['proton'] = (self._info.get('runtime') or {}).get('last_used') or ''
            record['driver'] = SYSHUB.info.nv_driver if SYSHUB.info else ''
            prefix = (self._info.get('dlls') or {}).get('prefix') or {}
            for component, key in (('DXVK', 'dxvk'), ('vkd3d-proton', 'vkd3d')):
                state, version = prefix.get(component, ('', ''))
                record[key] = version if state == 'ok' else ''
            LINKS.add_perf(self.game.key, record)
        self.t_ft.set(tr('{value_1} FPS avg').format(value_1=fmt(ft.get('avg'))), _rows_html(rows) + src + self._perf_history_html())

    def _perf_history_html(self) -> str:
        """Captures grouped by the configuration that was written when they were recorded."""
        hist = LINKS.get(self.game.key).get("perf") or [] if self.game is not None else []
        groups: dict = {}
        for r in hist:
            groups.setdefault((r.get("profile") or "?", r.get("fp") or ""), []).append(r)
        if len(hist) < 2:
            return ""
        cur_fp = LINKS.get(self.game.key).get("fp", "")
        rows = []
        for (prof, fp), runs in sorted(groups.items(), key=lambda kv: kv[1][-1].get("mtime") or 0)[-5:]:
            avgs = [r["avg"] for r in runs if r.get("avg") is not None]
            lows = [r["low1"] for r in runs if r.get("low1") is not None]
            label = f"{prof} · {fp[:6] or tr('older')}" + (" (" + tr("now") + ")" if fp and fp == cur_fp else "")
            rows.append((label, tr("{value_1} avg / {value_2} 1% · {value_3} run(s) · {value_4}").format(
                value_1=f"{sum(avgs) / len(avgs):.1f}" if avgs else "—",
                value_2=f"{sum(lows) / len(lows):.1f}" if lows else "—",
                value_3=len(runs), value_4=_when(runs[-1].get("mtime") or 0)), ""))
        return f'<br><b>{tr("By profile version")}</b>{_rows_html(rows)}'


    def _render_sessions(self, sessions: list):
        if isinstance(sessions, dict) and sessions.get('error'):
            self.t_sessions.set(tr('unavailable'), _esc(sessions['error']), T['warn'])
            return
        if not isinstance(sessions, list) or not sessions:
            self.t_sessions.set(tr('No recordings'),
                tr('Use drstool --record PROFILE -- COMMAND (Steam launch options supported). '
                'A game key is inferred for Steam or supplied with --game-key.'), T['muted'])
            return
        most = sessions[0]
        rows = [(tr('Last session'), _when(most.get('started_at') or 0), ''),
                (tr('Exit'), tr(most.get('status', '?')) +
                 (" (" + tr('code {value_1}').format(value_1=most['exit_code']) + ")" if most.get('exit_code') is not None else ''),
                 T['danger'] if most.get('status') in ('launch_failed', 'nonzero_exit', 'signaled', 'interrupted') else '')]
        if most.get('scene'):
            rows.append((tr('Scene'), most['scene'], ''))
        self.t_sessions.set(tr('{count} recent').format(count=len(sessions)), _rows_html(rows))

    def _show_sessions(self):
        if self.game is None:
            return
        ss = self._info.get('sessions') or []
        if not isinstance(ss, list) or not ss:
            QMessageBox.information(self, tr('Game sessions'), tr('No recorded session for this game yet.'))
            return
        lines = []
        for e in ss[:12]:
            code = e.get('exit_code')
            lines.append(f"{_when(e.get('started_at') or 0)}  {tr(e.get('status', '?'))}"
                         + (' · ' + tr('code {value_1}').format(value_1=code) if code is not None else '')
                         + (f" · {e.get('scene')}" if e.get('scene') else '')
                         + "\n  " + tr("profile: {value_1}").format(value_1=e.get('profile')) + f" [{str(e.get('profile_fp') or '')[:8]}]"
                         + f"\n  id: {e.get('id')}")
        QMessageBox.information(self, tr('Game sessions'), '\n\n'.join(lines))

    def _mark_good_session(self):
        if self.game is None:
            return
        key = self.game.key
        store = SessionStore()
        title = tr('Mark good session')
        sessions = [e for e in store.recent(game_key=key) if e.get('status') == 'completed']
        if not sessions:
            QMessageBox.information(self, title, tr('No completed recording for this game.'))
            return
        choices = [f"{_when(e.get('started_at') or 0)} · {e.get('profile') or '?'} · {e['id'][:8]}"
                   for e in sessions]
        choice, accepted = QInputDialog.getItem(self, title, tr('Select a session that worked well:'),
                                                choices, 0, False)
        if not accepted:
            return
        try:
            store.set_reference(key, sessions[choices.index(choice)]['id'])
        except (OSError, ValueError) as ex:
            QMessageBox.warning(self, title, _esc(str(ex)))
            return
        QMessageBox.information(self, title, tr('Reference session saved for this game.'))

    def _compare_good_session(self):
        if self.game is None:
            return
        key = self.game.key
        store = SessionStore()
        title = tr('Compare with last good session')
        try:
            reference = store.reference(key)
        except (OSError, ValueError) as ex:
            QMessageBox.warning(self, title, _esc(str(ex)))
            return
        if reference is None:
            QMessageBox.information(self, title, tr('Mark a completed session as good first.'))
            return
        started = reference.get('started_at') or 0
        latest = max(store.recent(game_key=key),
                     key=lambda e: e.get('started_at') or 0, default=None)
        if latest is None or (latest.get('started_at') or 0) <= started:
            QMessageBox.information(self, title, tr('No newer recording for this game.'))
            return
        lines = [tr("Reference: {value_1}").format(value_1=_when(started)),
                 tr("Latest: {value_1}").format(
                     value_1=f"{_when(latest['started_at'])} · {tr(latest.get('status', '?'))}"), '']
        for label, old, new in session_comparison(reference, latest):
            status = tr('unknown') if not old or not new else tr('same') if old == new else tr('changed')
            lines.append(f"{tr(label)}: {old or tr('unknown')} → {new or tr('unknown')} ({status})")
        dialog = QMessageBox(self)
        dialog.setWindowTitle(title)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText('\n'.join(lines))
        dialog.exec()

    def _show_kernel_events(self):
        if self.game is None:
            return
        ss = self._info.get('sessions') or []
        if not isinstance(ss, list) or not ss:
            QMessageBox.information(self, tr('Kernel events'),
                                    tr('No recorded game session. Start with drstool --record to associate events.'))
            return
        worker = _KernelEventsWorker(self.game.key, ss[0], self)
        self._threads = [t for t in self._threads if t.isRunning()] + [worker]
        worker.done.connect(self._on_kernel_events)
        TASKS.track(worker, f'Kernel events: {self.game.name}')
        worker.start()

    def _on_kernel_events(self, game_key: str, report: dict):
        if self.game is None or self.game.key != game_key:
            return
        if report['status'] != 'ok':
            QMessageBox.warning(self, tr('Kernel events'),
                                tr('Kernel events could not be read: {reason}').format(reason=report.get('reason') or tr('unknown')))
            return
        lines = [tr('Temporal correlation only — not proof that this game caused an event.'), '']
        for e in report.get('events', [])[:50]:
            lines.append(f"{datetime.fromtimestamp(e['timestamp']):%H:%M:%S} "
                         f"[{tr(e['relation'])}] {e['category']} "
                         + (f"Xid {e['xid']} " if e.get('xid') is not None else '')
                         + str(e['message'])[:250])
        if not report['events']:
            lines.append(tr('No matching events in the available journal window.'))
        QMessageBox.information(self, tr('Kernel event correlation'), '\n'.join(lines))

    def _export_diagnosis(self):
        if self.game is None:
            return
        from drstool_core.game_report import default_report_path
        suggested = default_report_path(game_key=self.game.key)
        path, _ = QFileDialog.getSaveFileName(self, tr('Export game diagnostic report'),
                                              str(Path.home() / suggested.name),
                                              'ZIP archives (*.zip)')
        if not path:
            return
        if not path.endswith('.zip'):
            path += '.zip'
        if Path(path).exists():
            QMessageBox.warning(self, tr('Diagnostic report'), tr('Destination already exists. Choose a new name.'))
            return
        ask = QMessageBox.question(self, tr('Include kernel events?'),
                                   tr('Read kernel errors from the system journal around the last recorded session? '
                                   'This is optional; entries can contain hardware identifiers.'),
                                   QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                                   QMessageBox.No)
        if ask == QMessageBox.Cancel:
            return
        include_kernel = ask == QMessageBox.Yes
        log_path = (self._info.get('log') or {}).get('path')
        include_log = False
        if log_path:
            ask_log = QMessageBox.question(self, tr('Include game log?'),
                                           tr('Include a redacted excerpt (up to 128 KiB) of the latest game log? '
                                           'Review the ZIP before sharing.'),
                                           QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                                           QMessageBox.No)
            if ask_log == QMessageBox.Cancel:
                return
            include_log = ask_log == QMessageBox.Yes
        worker = _GameReportWorker(self.game.key, Path(path), include_kernel,
                                   Path(log_path) if include_log else None, self)
        self._threads = [t for t in self._threads if t.isRunning()] + [worker]
        worker.done.connect(self._on_diagnosis_exported)
        TASKS.track(worker, f'Export diagnosis: {self.game.name}')
        worker.start()

    def _on_diagnosis_exported(self, game_key: str, dest: str, error: str):
        if self.game is None or self.game.key != game_key:
            return
        if error:
            QMessageBox.warning(self, tr('Diagnostic report'), tr('Export failed: {error}').format(error=error))
        else:
            QMessageBox.information(self, tr('Diagnostic report'),
                                    tr('Report saved to:\n{path}\n\nReview its contents before sharing.').format(path=dest))

    def _compare_performance(self):
        if self.game is None:
            return
        report = trend_report(self.link().get('perf') or [])
        lines = [tr(report['message']), '']
        for group in report['groups'][-12:]:
            metrics = group['metrics']
            lines.append(tr("{profile} · {fingerprint} · {runs} run(s) · {fps:.1f} FPS avg · {scene}").format(
                profile=group["profile"] or "?", fingerprint=group["fp"][:8] or "?", runs=group["runs"],
                fps=metrics.get("avg", 0), scene=group["scene"] or tr("scene not labeled")))
        cmp = report['comparison']
        if cmp:
            lines.extend(['', tr('Most recent profile-version comparison:')])
            for metric, v in cmp['changes'].items():
                if v['pct'] is not None:
                    lines.append(f"{metric}: {v['pct']:+.1f}%")
                elif v['after'] != v['before']:      # from 0: a percentage means nothing
                    lines.append(f"{metric}: {v['before']:g} → {v['after']:g} ({v['abs']:+g})")
            if cmp['warnings']:
                lines.extend(['', tr('Comparison is not controlled:'),
                              *('- ' + tr(w) for w in cmp['warnings'])])
            if cmp['possible_regression']:
                lines.append(tr('Possible regression: {metrics}').format(metrics=', '.join(cmp['regressed_metrics'])))
        lines.extend(['', tr('This is descriptive; matching labels cannot prove identical test scenes.')])
        QMessageBox.information(self, tr('Game performance trend'), '\n'.join(lines))

    def _fixes(self) -> list:
        """Libraries the last log asks for that the prefix does not have yet -> [(verb, why)]."""
        pfx = self.game.prefix if self.game is not None else None
        if pfx is None or winetricks is None:
            return []
        have = winetricks.installed_verbs(pfx)
        return [(v, w) for v, w in (self._info.get("log") or {}).get("fixes", []) if v not in have]

    def _render_log(self, lg: dict):
        self._log_open.setEnabled(bool(lg.get("path")))
        fixes = self._fixes()
        self._fix_btn.setVisible(bool(fixes))
        if fixes:
            names = ", ".join(v for v, _w in fixes[:3]) + (" …" if len(fixes) > 3 else "")
            self._fix_btn.setText(tr("Fix: install {libraries}…").format(libraries=names))
            self._fix_btn.setToolTip(tr("The log says a Windows library is missing in this prefix:") + "\n"
                                     + "\n".join(f"• {v} — {w}" for v, w in fixes))
        if lg.get("error"):
            self.t_log.set(tr("unreadable"), _esc(lg["error"]), T["danger"])
            return
        if not lg.get("path"):
            hint = ("Run the game with logging on (top bar: Log on, or PROTON_LOG=1)."
                    if self.game.prefix is not None else "No DXVK / Proton log found for this game.")
            self.t_log.set(tr("no log"), tr(hint), T["muted"])
            return
        hits = lg.get("hits") or []
        n_err = lg.get("n_err", 0)
        if hits:
            count = len(hits)
            text = "{count} known problem" if count == 1 else "{count} known problems"
            value, color = tr(text).format(count=count), T["danger"]
        elif n_err:
            text = "{count} error line" if n_err == 1 else "{count} error lines"
            value, color = tr(text).format(count=n_err), T["warn"]
        else:
            value, color = tr("no errors"), T["accent"]
        parts = []
        if hits:
            parts.append("<br>".join(f'<span style="color:{T["danger"]}">●</span> '
                                     f"{_esc(tr(_RULE_TITLE.get(c, c)))} <span style='color:{T['muted']}'>×{n}</span>"
                                     for c, n in hits[:5]))
        if lg.get("errors"):
            parts.append("<span style='font-family:monospace; font-size:11px; color:%s'>%s</span>" % (
                T["text2"], "<br>".join(_esc(e if len(e) < 150 else e[:147] + "…") for e in lg["errors"])))
        parts.append(f'<span style="color:{T["muted"]}">{_esc(Path(lg["path"]).name)} · '
                     f'{_esc(_when(lg.get("mtime", 0)))}</span>')
        self.t_log.set(value, "<br>".join(parts), color)

    def _render_pdb(self, p: dict):
        appid = p.get("appid", "")
        is_steam = bool(game_info.steam_appid(self.game))
        self._appid.setVisible(not is_steam)
        if not self._appid.hasFocus():
            self._appid.setText(appid if not is_steam else "")
        busy = self._busy is not None and self.game is not None and self._busy[1] == self.game.key
        self._pdb_btn.setEnabled(not busy)           # always available: with no appid it searches Steam
        if self._over is not None and self.game is not None and self._over[0] == self.game.key:
            self.t_pdb.set(self._over[1], self._over[2], self._over[3])
            return
        pd = p.get("protondb")
        if p.get("error"):
            self.t_pdb.set("?", _esc(p["error"]), T["danger"])
        elif not appid:
            self.t_pdb.set(tr("no appid"), tr("Press Fetch to find this game on Steam, or type its Steam appid."),
                           T["muted"])
        elif p.get("norating"):
            self.t_pdb.set(tr("no rating"), tr('ProtonDB has no summary for appid {value_1} yet.').format(value_1=appid), T["muted"])
        elif not pd or not pd.get("tier"):
            self.t_pdb.set(tr("not fetched"), tr('appid {value_1}').format(value_1=appid), T["muted"])
        else:
            tier = str(pd.get("tier"))
            rows = [(tr("trending"), str(pd.get("trendingTier") or "—"), _TIER_COLOR.get(str(pd.get("trendingTier")), "")),
                    (tr("best reported"), str(pd.get("bestReportedTier") or "—"),
                     _TIER_COLOR.get(str(pd.get("bestReportedTier")), "")),
                    (tr("reports"), str(pd.get("total") or "—"), ""), (tr("confidence"), str(pd.get("confidence") or "—"), "")]
            ac = p.get("awacy")
            if ac:
                rows.append((tr("anti-cheat"), f"{ac.get('status') or '?'} ({', '.join(ac.get('anticheats') or [])})",
                             {"Supported": T["accent"], "Running": T["accent"], "Broken": T["danger"],
                              "Denied": T["danger"]}.get(ac.get("status"), T["warn"])))
            self.t_pdb.set(tier.capitalize(), _rows_html(rows) +
                           tr('<br><span style="color:{value_1}">appid {value_2} · fetched {value_3}</span>').format(value_1=T['muted'],
                              value_2=_esc(appid),
                              value_3=_ago(p.get('ts', 0))),
                           _TIER_COLOR.get(tier, T["text"]))

    # ── actions ─────────────────────────────────────────────────────────────
    def _assign_from_combo(self, _i):
        self._assign(self._prof_combo.currentData())

    def _assign(self, profile: Optional[str]):
        if self.game is None:
            return
        LINKS.assign(self.game.key, profile, name=self.game.name, launcher=self.game.launcher)
        if profile:
            toast(tr('Linked “{value_1}” to {value_2} — Write to game puts it into the launcher').format(value_1=profile,
                     value_2=self.game.name), "ok")

    def _write(self):
        w = self._win()
        if self.game is None or not hasattr(w, "write_profile_to_games"):
            return
        ln = self.link()
        tgt = ln.get("target") or default_target(self.game)
        if tgt is None:
            return
        w.write_profile_to_games(ln.get("profile") or None, [(self.game.key, self.game.name, tgt)],
                                 ask_source=True)

    def play(self):
        w = self._win()
        if self.game is not None and hasattr(w, "play_game"):
            w.play_game(self.game)

    def fill_menu(self, m):
        """Right-click menu of the games list; the clicked game is the one on the card."""
        for btn, fn in ((self._play_btn, self.play), (self._write_btn, self._write),
                        (self._load_btn, self._load_profile), (self._folder_btn, self._open_folder)):
            a = m.addAction(btn.text())
            a.setEnabled(btn.isEnabled())
            a.triggered.connect(fn)
        m.addSeparator()
        m.addAction(tr("Copy name")).triggered.connect(
            lambda _c=False, t=self.game.name: QApplication.clipboard().setText(t))
        appid = game_info.steam_appid(self.game) or str(self.link().get("appid") or "")
        if appid:
            m.addAction(tr("Copy Steam appid ({appid})").format(appid=appid)).triggered.connect(
                lambda _c=False: QApplication.clipboard().setText(appid))

    def _load_profile(self):
        prof = self.link().get("profile")
        w = self._win()
        if prof and hasattr(w, "load_profile_for_game"):
            w.load_profile_for_game(prof)

    def _open_tricks(self, suggest=None):
        if self.game is None or self.game.prefix is None or winetricks is None:
            return
        from .winetricks_dialog import WinetricksDialog
        from drstool_core.prefix_map import other_games
        games = getattr(getattr(self._win(), "_games_list", None), "games", None) or []
        shared = [g["name"] for g in other_games(games, self.game)]
        WinetricksDialog(self.game.prefix, self.game.name, self, suggest=suggest, game=self.game,
                         shared_with=shared).exec()
        self.reload()                      # the log / DLL tiles may have changed

    def _prefix_menu(self):
        from PySide6.QtGui import QCursor
        from PySide6.QtWidgets import QMenu
        if self.game is None or self.game.prefix is None:
            toast(tr("This game has no Wine prefix"), "info")
            return
        m = QMenu(self)
        for label, act in (("winecfg", "winecfg"), ("Registry editor (regedit)", "regedit"),
                           ("Stop wineserver (wineserver -k)", "kill")):
            m.addAction(tr(label)).triggered.connect(lambda _c=False, a=act: self._prefix_run(a))
        m.addSeparator()
        m.addAction(tr("Back up prefix (.tar.gz)…")).triggered.connect(self._prefix_backup)
        m.addAction(tr("Reset prefix…")).triggered.connect(self._prefix_reset)
        m.exec(QCursor.pos())

    def _prefix_run(self, action: str, then=None):
        """Start a prefix tool; `then` is called once it has ended (not when the user cancels or
        the tool cannot be started; the latter is reported)."""
        from PySide6.QtCore import QProcess, QProcessEnvironment
        from .winetricks_dialog import choose_prefix_runner
        accepted, runner = choose_prefix_runner(self.game, self)
        if not accepted:
            return
        try:
            plan = winetricks.prefix_command(self.game.prefix, action, runner=runner)
        except (RuntimeError, ValueError) as ex:
            toast(str(ex), "error")
            return
        proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        for k, v in plan.env.items():
            env.insert(k, v)
        proc.setProcessEnvironment(env)
        name = self.game.name

        def failed(err):
            if err == QProcess.FailedToStart:       # finished() never comes in this case
                toast(tr("Could not start {value_1}").format(value_1=plan.argv[0]), "error")
                proc.deleteLater()
        proc.errorOccurred.connect(failed)
        proc.finished.connect(proc.deleteLater)
        if then is not None:
            proc.finished.connect(lambda *_: then())
        proc.started.connect(lambda: toast(tr('{value_1}: {value_2} started').format(
            value_1=name, value_2=' '.join(plan.argv[1:]) or action), "info"))
        proc.start(plan.argv[0], plan.argv[1:])

    def _prefix_backup(self):
        from PySide6.QtCore import QProcess
        pfx = self.game.prefix
        dest = Path.home() / ".local/share/drstool/prefix-backups"
        try:
            dest.mkdir(parents=True, exist_ok=True)
        except OSError as ex:
            toast(tr('Prefix backup failed: {value_1}').format(value_1=ex), "error", 8000)
            return
        out = dest / f"{re.sub(r'[^A-Za-z0-9._-]+', '_', self.game.name)}-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
        proc = QProcess(self)

        def ended(code, status):
            if code == 0 and status == QProcess.NormalExit:
                toast(tr('Prefix backed up to {value_1}').format(value_1=out), "ok", 8000)
            elif code == 1 and status == QProcess.NormalExit:     # tar: a file changed while read
                toast(tr('Prefix backed up to {value_1}, but some files changed meanwhile. Close the game and '
                         'repeat it to be sure.').format(value_1=out), "warn", 9000)
            else:
                out.unlink(missing_ok=True)         # a cut-off archive must not pass for a backup
                toast(tr('Prefix backup failed (tar exit {value_1})').format(value_1=code), "error", 8000)

        def failed(err):
            if err == QProcess.FailedToStart:
                toast(tr("Could not start {value_1}").format(value_1="tar"), "error")
                proc.deleteLater()
        proc.errorOccurred.connect(failed)
        proc.finished.connect(ended)
        proc.finished.connect(proc.deleteLater)
        proc.start("tar", ["-czf", str(out), "-C", str(pfx.parent), pfx.name])
        toast(tr('Backing up {value_1} …').format(value_1=pfx), "info")

    def _prefix_reset(self):
        from PySide6.QtWidgets import QMessageBox
        pfx = self.game.prefix
        aside = pfx.with_name(f"{pfx.name}.drstool-reset-{time.strftime('%Y%m%d-%H%M%S')}")
        if QMessageBox.question(
                self, tr("Reset prefix"),
                tr('Move the prefix aside so the launcher creates a fresh one on the next start?\n\n{value_1}\n→ {value_2}\n\nSaves inside the prefix stay in the moved folder; rename it back to undo.').format(value_1=pfx,
                   value_2=aside.name), QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return

        def move():
            try:
                pfx.rename(aside)
            except OSError as ex:
                toast(tr('Reset failed: {value_1}').format(value_1=ex), "error")
                return
            toast(tr('Prefix moved to {value_1}').format(value_1=aside), "ok", 8000)
            self.reload()
        # Only once wineserver is gone: moving a prefix that is still in use splits it in two.
        self._prefix_run("kill", then=move)

    def _open_folder(self):
        if self.game and self.game.folders:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.game.folders[0])))

    def _open_tool(self, title: str):
        w = self._win()
        if hasattr(w, "navigate_to"):
            w.navigate_to({"kind": "tool", "key": title})
        return w

    def _pick_capture(self):
        if self.game is None:
            return
        start = str(QSettings(APP_ID, APP_ID).value("frametime/last_dir", str(Path.home())))
        p, _ = QFileDialog.getOpenFileName(self, tr('Frametime capture of {value_1}').format(value_1=self.game.name), start,
                                           "Logs (*.csv *.log *.txt);;All files (*)")
        if p:
            scene, accepted = QInputDialog.getText(self, tr('Benchmark scene'),
                tr('Scene/test label (leave empty if unknown). Use the same label only for identical tests:'))
            if not accepted:
                return
            LINKS.set_field(self.game.key, 'frametime_scene', scene.strip()[:160], name=self.game.name)
            LINKS.set_field(self.game.key, "frametime", p, name=self.game.name)
            self.reload()

    def _open_frametime(self):
        p = (self._info.get("ft") or {}).get("path")
        w = self._open_tool("Frametime")
        if p and hasattr(w, "_extra_tools"):
            w._extra_tools.frametime.load_file(0, p)

    def _open_log(self):
        p = (self._info.get("log") or {}).get("path")
        w = self._open_tool("Logs")
        if p and hasattr(w, "_extra_tools"):
            w._extra_tools.logview.open_path(Path(p))

    def _open_hints(self):
        appid = (self._info.get("pdb") or {}).get("appid", "")
        w = self._open_tool("Game hints")
        if appid and hasattr(w, "_extra_tools"):
            hw = w._extra_tools.hints
            hw._appid.setText(appid)
            hw._fetch(False)

    def _known_appid(self) -> str:
        """The Steam appid of this game: its own (Steam) or the one remembered for it."""
        if self.game is None:
            return ""
        return game_info.steam_appid(self.game) or str(self.link().get("appid") or "")

    def _link_time(self, field: str) -> float:
        try:
            return float(self.link().get(field) or 0)
        except (TypeError, ValueError):
            return 0.0

    def _save_appid(self):
        """Editing finished: remember a typed appid (no lookup; Enter or Fetch does that)."""
        if self.game is None or game_info.steam_appid(self.game):
            return
        v = self._appid.text().strip()
        if v and not v.isdigit():
            toast(tr("A Steam appid is a number"), "warn")
            return
        if v != (self.link().get("appid") or ""):
            LINKS.set_field(self.game.key, "appid", v, name=self.game.name)

    def _begin(self, value: str, detail: str) -> int:
        """Show a running lookup on the tile; returns the request number that must still be current."""
        self._req += 1
        self._busy = (self._req, self.game.key)
        self._over = (self.game.key, value, detail, T["muted"])
        self._render_pdb(self._info.get("pdb") or {})
        self._equalize()
        return self._req

    def _end(self, token: int) -> bool:
        """True when `token` is still the running request (a newer one or a switch to another game wins)."""
        if self._busy is None or self._busy[0] != token:
            return False
        self._busy = None
        return True

    def _set_over(self, value: str, detail: str, colour: str):
        self._over = (self.game.key, value, detail, colour)
        self._render_pdb(self._info.get("pdb") or {})
        self._equalize()

    def _auto_pdb(self):
        """Opening a game: ProtonDB summary from the cache when fresh, otherwise look it up now."""
        appid = self._known_appid()
        if appid:
            pd = self._info.get("pdb") or {}
            fresh = bool(pd.get("protondb")) and time.time() - float(pd.get("ts") or 0) < _PDB_TTL
            if not fresh:
                self._start_pdb(appid, False)
            return
        if self._link_time("appid_miss") and time.time() - self._link_time("appid_miss") < _MISS_TTL:
            self._set_over(tr("not on Steam"), tr("No Steam game matched this title (searched again after 30 days). "
                           "Type its appid to set it yourself."), T["muted"])
            return
        self._find_appid()

    def _find_appid(self):
        """No appid known: search Steam by the game's name."""
        g = self.game
        token = self._begin(tr("looking up …"), tr('searching Steam for “{value_1}”').format(value_1=g.name))
        w = _AppidFindWorker(g.name, self)
        self._threads = [t for t in self._threads if t.isRunning()] + [w]
        w.done.connect(lambda items, err, t=token, k=g.key: self._on_found(t, k, items, err))
        TASKS.track(w, f"ProtonDB: find appid for {g.name}")
        w.start()

    def _on_found(self, token: int, key: str, items, err: str):
        if not self._end(token) or self.game is None or self.game.key != key:
            return
        if err:
            self._set_over("?", tr('Steam search failed: {value_1}').format(value_1=err), T["danger"])
            return
        best = pick_appid(list(items or []))
        if best is not None:                        # a clear winner: take it, the user can still change it
            if not game_info.steam_appid(self.game):
                LINKS.set_field(key, "appid", best["id"], name=self.game.name)
                LINKS.set_field(key, "appid_miss", "")
            self._appid.setText(best["id"])
            self._start_pdb(best["id"], False)
            return
        if items:
            self._set_over(tr("choose"), tr('{value_1} Steam games look similar: type the right appid above, or pick it in Game hints.').format(value_1=len(items)), T["warn"])
            return
        LINKS.set_field(key, "appid_miss", str(time.time()))
        self._set_over(tr("not on Steam"), tr("No Steam game matched this title. Type its appid to set it yourself."),
                       T["muted"])

    def _start_pdb(self, appid: str, force: bool):
        key = self.game.key
        token = self._begin(tr("fetching …"), tr('appid {value_1} · ProtonDB').format(value_1=appid))
        th = _HintWorker(appid, force, self)
        self._threads = [t for t in self._threads if t.isRunning()] + [th]
        th.done.connect(lambda res, t=token, k=key, a=appid: self._on_pdb(t, k, a, res))
        TASKS.track(th, f"ProtonDB: {appid}")
        th.start()

    def _use_appid(self, text: str, force: bool):
        """Typed appid (Enter): remember it for this game and fetch its summary."""
        g = self.game
        if g is None or not text:
            return
        if not text.isdigit():
            toast(tr("A Steam appid is a number"), "warn")
            return
        if not game_info.steam_appid(g) and text != str(self.link().get("appid") or ""):
            LINKS.set_field(g.key, "appid", text, name=g.name)
        if self._link_time("appid_miss"):
            LINKS.set_field(g.key, "appid_miss", "")
        self._start_pdb(text, force)

    def _fetch_pdb(self):
        """Fetch button: the typed or remembered appid, forced to refresh; without one, search Steam."""
        if self.game is None:
            return
        typed = "" if game_info.steam_appid(self.game) else self._appid.text().strip()
        appid = typed or self._known_appid()
        if appid:
            self._use_appid(appid, True)
        else:
            self._find_appid()

    def _on_pdb(self, token: int, key: str, appid: str, res: dict):
        if not self._end(token) or self.game is None or self.game.key != key:
            return
        self._over = None
        p = {"appid": appid, "protondb": res.get("protondb"), "ts": res.get("ts", time.time())}
        if not res.get("protondb"):
            p["norating"] = True
        self._info["pdb"] = p
        self._render_pdb(p)
        self._equalize()

    def shutdown(self):
        for t in self._threads:
            if t.isRunning():
                if hasattr(t, 'cancel'):
                    t.cancel()
                t.requestInterruption()


# ============================================================================
# "This profile is used by N games" — update dialog
# ============================================================================

class LinkedGamesDialog(QDialog):
    """Games linked to one profile; tick the ones to write the saved profile to."""

    def __init__(self, profile: str, profiles: dict, parent=None, only_outdated: bool = True):
        super().__init__(parent)
        self.chosen: List[tuple] = []          # [(game key, name, target)]
        self.setWindowTitle(tr('Games using “{value_1}”').format(value_1=profile))
        self.resize(720, 420)
        lay = QVBoxLayout(self)
        links = LINKS.all(fields=("profile", "name", "launcher", "target", "fp", "applied_at"), profile=profile)
        keys = sorted(links, key=lambda k: str(links[k].get("name") or k).casefold())
        fp = profile_fp(profiles.get(profile))
        behind = [k for k in keys if links[k].get("fp") != fp]
        intro = QLabel(
            tr('<b>{value_1}</b> game(s) are linked to <b>{value_2}</b>; <b>{value_3}</b> of them still have an older version of it.').format(value_1=len(keys),
               value_2=_esc(profile),
               value_3=len(behind)) if keys else
            tr('No game is linked to <b>{value_1}</b> yet — write it to a game from the Games tab or a sync tab.').format(value_1=_esc(profile)))
        intro.setWordWrap(True)
        intro.setStyleSheet(f"color:{T['text2']};")
        lay.addWidget(intro)
        self._tree = QTreeWidget()
        self._tree.setHeaderLabels([tr("Game"), tr("Launcher"), tr("Last written"), tr("Status")])
        self._tree.setRootIsDecorated(False)
        self._tree.setStyleSheet(_pack2_table_ss())
        self._tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        lay.addWidget(self._tree, 1)
        for k in keys:
            ln = links[k]
            code, why = link_status(ln, profiles, {profile: fp})
            tgt = ln.get("target")
            it = QTreeWidgetItem([str(ln.get("name") or k), str(ln.get("launcher") or ""),
                                  _when(ln.get("applied_at", 0)) or tr("never"), why])
            it.setData(0, Qt.UserRole, (k, str(ln.get("name") or k), tgt))
            it.setToolTip(0, k)
            if tgt:
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(0, Qt.Checked if (code != "ok" or not only_outdated) else Qt.Unchecked)
            else:
                it.setFlags(it.flags() & ~Qt.ItemIsEnabled)
                it.setText(3, tr("not written yet — use Write to game on its card once"))
            self._tree.addTopLevelItem(it)
        btns = QHBoxLayout()
        note = QLabel(tr("The saved profile is loaded into the editor and written with a backup of each file. "
                      "Steam must be closed for Steam games."))
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{T['muted']}; font-size:11px;")
        btns.addWidget(note, 1)
        self._ok = QPushButton(tr("Update selected"))
        self._ok.setStyleSheet(btn_ss("primary"))
        self._ok.clicked.connect(self._accept)
        cancel = QPushButton(tr("Close"))
        cancel.setStyleSheet(btn_ss("ghost"))
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)
        btns.addWidget(self._ok)
        lay.addLayout(btns)
        self._tree.itemChanged.connect(lambda *_: self._sync())
        self._sync()

    def _checked(self) -> List[tuple]:
        out = []
        for i in range(self._tree.topLevelItemCount()):
            it = self._tree.topLevelItem(i)
            if it.flags() & Qt.ItemIsUserCheckable and it.checkState(0) == Qt.Checked:
                out.append(it.data(0, Qt.UserRole))
        return out

    def _sync(self):
        n = len(self._checked())
        self._ok.setEnabled(n > 0)
        self._ok.setText(tr('Update {value_1} game{value_2}').format(value_1=n,
                            value_2='s' if n != 1 else '') if n else tr("Update selected"))

    def _accept(self):
        self.chosen = self._checked()
        self.accept()

