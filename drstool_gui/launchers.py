"""Steam / Heroic / Bottles backends, launcher sync page and Launch line page."""

import logging
import hashlib
import json
import os
import shlex
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QVBoxLayout, QWidget,
)

from drstool_core import launcher_paths, run_target
from drstool_core.file_transactions import Change, apply as apply_file_transaction
from drstool_core.textmatch import matches, words

from .base import _atomic_write, _backup_file, _HAVE_YAML, _proc_running, _YAML_LOADER, yaml
from .gamescope import GamescopeFlagsWidget
from .i18n import tr
from .last_dir import keep_dir, start_file
from .launch_line import build_launch_line, gamescope_arg_string
from .live_line import LiveLineCheck, need_profile_text
from .lutris_sync import LutrisSyncWidget
from .steam_process import CLOSED, free_steam, offer_steam_start, steam_running
from .steam_utils import (
    proton_tool_dirs, STEAM_COMPAT_PATH, steam_compat_tools, steam_config_vdf,
    UMU_STORES, vdf_get_app_value, vdf_get_launch_options, vdf_remove_app_block,
    vdf_set_app_value, vdf_set_launch_options,
)
from .theme import T
from .tasks import TASKS, _NAV
from .toasts import offer_undo, toast
from .tool_ui import _tool_btn
from .widgets import _COMBO_QSS, _LAUNCHER_QSS, _LINEEDIT_QSS, _MONO_BOX_QSS, FlowLayout

_log = logging.getLogger(__name__)


# ── backends ────────────────────────────────────────────────────────────────

@dataclass
class LEntry:
    key: str
    title: str
    path: Optional[Path] = None
    extra: dict = field(default_factory=dict)


class LauncherBackend:
    name = ""
    blurb = ""
    live_line = False                  # can start games through `drstool --run @game`

    def unavailable(self) -> str:
        return ""

    def accounts(self) -> List[tuple]:
        return []                      # [(label, id)]

    def scan(self, account=None) -> List[LEntry]:
        return []

    def current(self, e: LEntry) -> str:
        return ""

    def proposed(self, e: LEntry, payload: dict, opts: dict) -> str:
        return ""

    def busy(self) -> str:
        return ""

    def extra_preview(self, e: LEntry, opts: dict) -> str:
        return ""

    def apply(self, e: LEntry, payload: dict, opts: dict) -> str:
        raise NotImplementedError


class SteamBackend(LauncherBackend):
    name = "Steam"
    live_line = True
    _PREVIEW_CACHE_MAX_BYTES = 2 * 1024 * 1024
    blurb = ("Writes the launch options of an installed game into Steam's localconfig.vdf "
             "(a timestamped .bak is kept next to it). Steam must be closed — it rewrites that "
             "file on exit and would discard the change.")

    @staticmethod
    def roots() -> List[Path]:
        return launcher_paths.steam_roots(marker="userdata")

    def unavailable(self):
        return "" if self.roots() else tr("No Steam installation found (~/.local/share/Steam, flatpak).")

    def accounts(self):
        res = []
        for root in self.roots():
            for ud in sorted((root / "userdata").iterdir()):
                cfg = ud / "config" / "localconfig.vdf"
                if ud.name.isdigit() and ud.name != "0" and cfg.is_file():
                    name = launcher_paths.steam_persona_name(cfg)
                    res.append((f"{name or 'account'}  ({ud.name})", str(cfg)))
        return res

    _libraries = staticmethod(launcher_paths.steam_libraries)

    def _preview_text(self, path: Path) -> str:
        if not hasattr(self, '_preview_cache'):
            self._preview_cache = {}
        st = path.stat()
        fingerprint = (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino, st.st_dev)
        cached = self._preview_cache.get(path)
        if cached is not None and cached[0] == fingerprint:
            return cached[1]
        self._preview_cache.pop(path, None)
        value = path.read_text(errors="replace")
        if st.st_size <= self._PREVIEW_CACHE_MAX_BYTES and len(value) <= self._PREVIEW_CACHE_MAX_BYTES:
            self._preview_cache[path] = (fingerprint, value)
            if len(self._preview_cache) > 8:
                self._preview_cache.pop(next(iter(self._preview_cache)))
        return value


    def scan(self, account=None):
        cfg = Path(account) if account else None
        if cfg is None:
            acc = self.accounts()
            cfg = Path(acc[0][1]) if acc else None
        if cfg is None:
            return []
        root = cfg.parents[3]                      # <root>/userdata/<id>/config/localconfig.vdf
        out, seen = [], set()
        for lib in self._libraries(root):
            for appid, name, _dir in launcher_paths.steam_apps(lib):
                if appid in seen or launcher_paths.STEAM_TOOL_NAMES.match(name):
                    continue
                seen.add(appid)
                out.append(LEntry(appid, f"{name}  [{appid}]", cfg))
        out.sort(key=lambda e: e.title.lower())
        return out

    def current(self, e):
        try:
            return vdf_get_launch_options(self._preview_text(e.path), e.key)
        except OSError:
            return ""

    def proposed(self, e, payload, opts):
        return build_launch_line(payload, "%command%", opts.get("use_env", True))

    def busy(self):
        return tr("Steam is running — close it first (it rewrites localconfig.vdf on exit).") \
            if steam_running() else ""

    def apply(self, e, payload, opts):
        self.undo_transaction = None
        raw = e.path.read_bytes()
        text = raw.decode("utf-8")
        new = vdf_set_launch_options(text, e.key, self.proposed(e, payload, opts))
        # sanity: re-parse and read back
        if vdf_get_launch_options(new, e.key) != self.proposed(e, payload, opts):
            raise ValueError("Self-check failed: edited VDF does not read back identically — aborted.")
        ct = opts.get("compat_tool") or ""
        cfg_new = None
        if ct:                                     # prepare first so a failure aborts before any write
            cfg = steam_config_vdf(e.path)
            craw = cfg.read_bytes()
            ctext = craw.decode("utf-8")
            if ct == "__default__":
                cfg_new = vdf_remove_app_block(ctext, STEAM_COMPAT_PATH, e.key)
                ok = vdf_get_app_value(cfg_new, STEAM_COMPAT_PATH, e.key, "name") == ""
            else:
                cfg_new = vdf_set_app_value(ctext, STEAM_COMPAT_PATH, e.key, "name", ct)
                cfg_new = vdf_set_app_value(cfg_new, STEAM_COMPAT_PATH, e.key, "config",
                                            vdf_get_app_value(cfg_new, STEAM_COMPAT_PATH, e.key, "config"))
                if not vdf_get_app_value(cfg_new, STEAM_COMPAT_PATH, e.key, "priority"):
                    cfg_new = vdf_set_app_value(cfg_new, STEAM_COMPAT_PATH, e.key, "priority", "250")
                ok = vdf_get_app_value(cfg_new, STEAM_COMPAT_PATH, e.key, "name") == ct
            if not ok:
                raise ValueError("Self-check failed: config.vdf does not read back as intended — aborted.")
        # Transactional multi-file update: the second target failing must not
        # leave localconfig.vdf partially applied. The core journal records
        # per-target SHA-256 values, rejects external edits and rolls back.
        if self.busy():
            raise RuntimeError(self.busy())
        state_dir = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state')
        txn_dir = (state_dir / 'drstool' / 'steam-transactions' /
                   f'{time.time_ns()}-{os.getpid()}')
        with tempfile.TemporaryDirectory(prefix='.drstool-steam-') as work:
            staging = Path(work)
            local_src = staging / 'localconfig.vdf'
            local_src.write_text(new, encoding='utf-8')
            changes = [Change(e.path, local_src, 'localconfig.vdf', 'launch options', hashlib.sha256(raw).hexdigest())]
            if cfg_new is not None:
                cfg_src = staging / 'config.vdf'
                cfg_src.write_text(cfg_new, encoding='utf-8')
                changes.append(Change(cfg, cfg_src, 'config.vdf', 'compatibility override', hashlib.sha256(craw).hexdigest()))
            apply_file_transaction(changes, txn_dir)
        self.undo_transaction = txn_dir
        msg = tr("Steam launch options written for {value_1}. Transaction backup: {value_2}").format(
            value_1=e.title, value_2=txn_dir)
        if cfg_new is not None:
            msg += " " + (tr("Proton override removed.") if ct == "__default__" else
                          tr("Proton set to {value_1}.").format(value_1=ct))
        return msg

    def extra_preview(self, e, opts):
        try:
            cur = vdf_get_app_value(self._preview_text(steam_config_vdf(e.path)),
                                    STEAM_COMPAT_PATH, e.key, "name")
        except (OSError, ValueError):
            cur = ""
        ct = opts.get("compat_tool") or ""
        new = (tr("remove the per-game override") if ct == "__default__" else ct) if ct else tr("unchanged")
        return "── Proton (config.vdf) ──\n" + tr("current: {value_1}\nnew: {value_2}").format(
            value_1=cur or tr("(Steam default)"), value_2=new)


class HeroicBackend(LauncherBackend):
    name = "Heroic"
    live_line = True
    blurb = ("Writes environment variables and gamescope/MangoHud wrappers into Heroic's "
             "GamesConfig/<game>.json (or the global defaults). Only variables DRSTool owns are "
             "replaced; your other entries stay. Close Heroic first, otherwise it may overwrite.")

    roots = staticmethod(launcher_paths.heroic_roots)

    def unavailable(self):
        return "" if self.roots() else tr("No Heroic config found (~/.config/heroic, flatpak).")

    @staticmethod
    def _titles(root: Path) -> Dict[str, str]:
        titles: Dict[str, str] = {}
        files = [root / "store_cache" / n for n in
                 ("legendary_library.json", "gog_library.json", "nile_library.json",
                  "zoom_library.json")] + [root / "sideload_apps" / "library.json"]

        def walk(o):
            if isinstance(o, dict):
                if "app_name" in o and "title" in o:
                    titles[str(o["app_name"])] = str(o["title"])
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        for f in files:
            try:
                walk(json.loads(f.read_text(errors="replace")))
            except Exception:
                _log.debug("ignored error", exc_info=True)
        return titles

    def scan(self, account=None):
        out = []
        roots = self.roots()
        for root in roots:                          # native and Flatpak Heroic can exist side by side
            where = ("  (Flatpak)" if "/.var/app/" in str(root) else "  (native)") if len(roots) > 1 else ""
            cfgf = root / "config.json"
            out.append(LEntry("__global__", tr("★ All games (global defaults)") + where, cfgf, {"global": True}))
            titles = self._titles(root)
            gdir = root / "GamesConfig"
            if gdir.is_dir():
                for f in sorted(gdir.glob("*.json")):
                    out.append(LEntry(f.stem, f"{titles.get(f.stem, f.stem)}  [{f.stem}]{where}", f))
        return out

    @staticmethod
    def _node(data: dict, e: LEntry) -> dict:
        if e.extra.get("global"):
            return data.setdefault("defaultSettings", {})
        return data.setdefault(e.key, {})

    def _load(self, e):
        try:
            d = json.loads(e.path.read_text(errors="replace"))
            return d if isinstance(d, dict) else {}
        except Exception:
            _log.debug("ignored error", exc_info=True)
            return {}

    def current(self, e):
        d = self._load(e)
        node = d.get("defaultSettings", {}) if e.extra.get("global") else d.get(e.key, {})
        envs = [f'{x.get("key")}={x.get("value")}' for x in node.get("enviromentOptions") or []
                if isinstance(x, dict)]
        wr = [f'{x.get("exe")} {x.get("args", "")}'.strip() for x in node.get("wrapperOptions") or []
              if isinstance(x, dict)]
        return "env:\n  " + "\n  ".join(envs or ["(none)"]) + "\nwrappers:\n  " + "\n  ".join(wr or ["(none)"])

    @staticmethod
    def _wrappers(payload):
        w = []
        if payload.get("live"):
            exe, *args = shlex.split(payload["live"])
            w.append({"exe": exe, "args": shlex.join(args)})
        if payload.get("gs_on"):
            args = gamescope_arg_string(payload.get("gs_flags") or {})
            w.append({"exe": "gamescope", "args": (args + " --").strip()})
            if payload.get("mangohud"):
                w.append({"exe": "mangohud", "args": "--dlsym"})
        return w

    def proposed(self, e, payload, opts):
        envs = [f"{k}={v}" for k, v in (payload.get("env") or {}).items()]
        wr = [f'{w["exe"]} {w["args"]}' for w in self._wrappers(payload)]
        return "env:\n  " + "\n  ".join(envs or ["(none)"]) + "\nwrappers:\n  " + "\n  ".join(wr or ["(none)"])

    def busy(self):
        return tr("Heroic is running — it may overwrite this file when it exits.") \
            if _proc_running("heroic") else ""

    def apply(self, e, payload, opts):
        # Not _load(): it maps an unreadable file to {}, which would then be written back
        # with only DRSTool's keys in it.
        data = json.loads(e.path.read_text(errors="replace")) if e.path.is_file() else {}
        if not isinstance(data, dict):
            raise ValueError(f"{e.path.name} is not a JSON object — nothing written.")
        node = self._node(data, e)
        owned = LutrisSyncWidget._managed_env_keys()
        keep = [x for x in node.get("enviromentOptions") or []
                if isinstance(x, dict) and x.get("key") not in owned
                and opts.get("written_env", {}).get(x.get("key")) != x.get("value")]
        keep += [{"key": k, "value": str(v)} for k, v in (payload.get("env") or {}).items()]
        node["enviromentOptions"] = keep
        wkeep = [w for w in node.get("wrapperOptions") or []
                 if isinstance(w, dict) and os.path.basename(str(w.get("exe", ""))) not in ("gamescope", "mangohud")
                 and not run_target.is_live_command(f'{shlex.quote(str(w.get("exe", "")))} {w.get("args", "")}'.strip())]
        new_w = self._wrappers(payload)
        node["wrapperOptions"] = new_w + wkeep
        if any(w["exe"] == "mangohud" for w in new_w):
            node["showMangohud"] = False           # avoid wrapping gamescope from the outside
        bak = _backup_file(e.path) if e.path.is_file() else None
        e.path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(e.path, json.dumps(data, indent=2, ensure_ascii=False))
        return tr("Heroic config written for {value_1}.").format(value_1=e.title) + (
            tr(' Backup: {value_1}').format(value_1=bak.name) if bak else "")


class BottlesBackend(LauncherBackend):
    name = "Bottles"
    blurb = ("Writes Environment_Variables and the gamescope/MangoHud toggles into the bottle's "
             "bottle.yml. Bottles settings are per bottle (not per game). Gamescope flags without a "
             "Bottles equivalent are listed in the preview and skipped.")

    # gamescope flag -> (Parameters key, type)
    _MAP = {"--nested-width": ("gamescope_game_width", int), "--nested-height": ("gamescope_game_height", int),
            "--output-width": ("gamescope_window_width", int), "--output-height": ("gamescope_window_height", int),
            "--framerate-limit": ("gamescope_fps", int), "--nested-unfocused-refresh": ("gamescope_fps_no_focus", int),
            "--borderless": ("gamescope_borderless", bool), "--fullscreen": ("gamescope_fullscreen", bool)}

    roots = staticmethod(launcher_paths.bottles_roots)

    def unavailable(self):
        if not _HAVE_YAML:
            return tr("PyYAML is required to edit bottle.yml.")
        return "" if self.roots() else tr("No Bottles directory found (~/.local/share/bottles, flatpak).")

    def scan(self, account=None):
        out = []
        for root in self.roots():
            for d in sorted(root.iterdir()):
                f = d / "bottle.yml"
                if f.is_file():
                    name = d.name
                    try:
                        name = (yaml.load(f.read_text(), Loader=_YAML_LOADER) or {}).get("Name", d.name)
                    except Exception:
                        _log.debug("ignored error", exc_info=True)
                    out.append(LEntry(d.name, f"{name}  [{d.name}]", f))
        return out

    def _load(self, e):
        try:
            d = yaml.load(e.path.read_text(), Loader=_YAML_LOADER) or {}
            return d if isinstance(d, dict) else {}
        except Exception:
            _log.debug("ignored error", exc_info=True)
            return {}

    def _plan(self, payload):
        params: Dict[str, object] = {}
        skipped = []
        gs_on = bool(payload.get("gs_on"))
        params["gamescope"] = gs_on
        params["mangohud"] = bool(payload.get("mangohud"))
        if gs_on:
            flags = payload.get("gs_flags") or {}
            for flag, val in flags.items():
                if flag == GamescopeFlagsWidget.MANGOHUD_KEY:
                    continue
                m = self._MAP.get(flag)
                if not m:
                    skipped.append(flag if val == "" else f"{flag} {val}")
                    continue
                key, typ = m
                try:
                    params[key] = True if typ is bool else int(val)
                except ValueError:
                    skipped.append(f"{flag} {val}")
        return params, skipped

    def current(self, e):
        d = self._load(e)
        envs = d.get("Environment_Variables") or {}
        p = d.get("Parameters") or {}
        gp = {k: v for k, v in p.items() if k.startswith("gamescope") or k == "mangohud"}
        return ("Environment_Variables:\n  " + "\n  ".join(f"{k}={v}" for k, v in envs.items()) +
                "\nParameters:\n  " + "\n  ".join(f"{k}: {v}" for k, v in gp.items()))

    def proposed(self, e, payload, opts):
        params, skipped = self._plan(payload)
        txt = ("Environment_Variables (DRSTool-owned part):\n  " +
               "\n  ".join(f"{k}={v}" for k, v in (payload.get("env") or {}).items()) +
               "\nParameters:\n  " + "\n  ".join(f"{k}: {v}" for k, v in params.items()))
        if skipped:
            txt += "\n\n" + tr("No Bottles equivalent (skipped):") + " " + ", ".join(skipped)
        return txt

    def apply(self, e, payload, opts):
        # Not _load(): it maps an unreadable file to {}, which would wipe the bottle's config.
        d = yaml.load(e.path.read_text(), Loader=_YAML_LOADER) or {}
        if not isinstance(d, dict):
            raise ValueError(f"{e.path.name} is not a YAML mapping — nothing written.")
        envs = dict(d.get("Environment_Variables") or {})
        owned = LutrisSyncWidget._managed_env_keys()
        for k in list(envs):
            if k in owned:
                del envs[k]
        envs.update({k: str(v) for k, v in (payload.get("env") or {}).items()})
        d["Environment_Variables"] = envs
        params = dict(d.get("Parameters") or {})
        for k in [k for k in params if k.startswith("gamescope") and k not in ("gamescope",)]:
            if k in {v[0] for v in self._MAP.values()}:
                del params[k]
        new_p, _skipped = self._plan(payload)
        params.update(new_p)
        d["Parameters"] = params
        bak = _backup_file(e.path)
        _atomic_write(e.path, yaml.safe_dump(d, sort_keys=False, allow_unicode=True,
                                             default_flow_style=False))
        return tr("bottle.yml updated for {value_1}. Backup: {value_2}").format(value_1=e.title, value_2=bak.name)


class _LauncherScanThread(QThread):
    scanned = Signal(object, object, str)

    def __init__(self, backend: LauncherBackend, keep: bool, account):
        super().__init__()
        self.backend, self.keep, self.account = backend, keep, account

    def cancel(self):
        self.requestInterruption()

    def run(self):
        accounts = None
        try:
            if not self.keep:
                accounts = self.backend.accounts()
                ids = [ident for _, ident in accounts]
                account = self.account if self.account in ids else (ids[0] if ids else None)
            else:
                account = self.account
            if self.isInterruptionRequested():
                return
            entries = self.backend.scan(account)
            if not self.isInterruptionRequested():
                self.scanned.emit(accounts, entries, '')
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.scanned.emit(accounts, [], str(exc))


class LauncherSyncWidget(QWidget):
    """One tab per launcher (Steam / Heroic / Bottles): pick target -> preview -> apply."""
    # After a successful write: {"kind", "key", "path", "title"} (MainWindow links it to the profile)
    applied = Signal(dict)

    def __init__(self, backend: LauncherBackend, parent=None):
        super().__init__(parent)
        self.backend = backend
        self._entries: List[LEntry] = []
        self._scan_thread = None
        self._queued_scan = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 8, 4, 4)
        lay.setSpacing(8)

        info = QLabel(tr(backend.blurb))
        info.setWordWrap(True)
        info.setStyleSheet(f"color:{T['muted']}; font-size:12px;")
        lay.addWidget(info)

        row = QHBoxLayout()
        self._acct = QComboBox()
        self._acct.setVisible(False)
        self._acct.currentIndexChanged.connect(lambda _i: self.rescan(keep_account=True))
        row.addWidget(self._acct)
        self._filter = QLineEdit()
        self._filter.setPlaceholderText(tr("Filter targets…"))
        self._filter.setClearButtonEnabled(True)
        self._filter.textChanged.connect(self._apply_filter)
        row.addWidget(self._filter, 1)
        b = _tool_btn(tr("Rescan"))
        b.clicked.connect(lambda: self.rescan())
        row.addWidget(b)
        lay.addLayout(row)

        self._list = QListWidget()
        self._list.setStyleSheet(_LAUNCHER_QSS)
        self._list.setMinimumHeight(150)
        self._list.currentItemChanged.connect(lambda *_: self._on_selected())
        lay.addWidget(self._list, 1)

        self._use_env = QCheckBox(tr("Prefix variables with  env  (env A=1 gamescope … -- %command%)"))
        self._use_env.setChecked(True)
        self._use_env.setVisible(backend.name == "Steam")
        self._use_env.toggled.connect(lambda _c: self.refresh_preview())
        self._use_env.setStyleSheet(f"color:{T['text2']};")
        lay.addWidget(self._use_env)

        self._live = LiveLineCheck()
        self._live.setVisible(backend.live_line)
        self._live.toggled.connect(lambda _c: self.refresh_preview())
        lay.addWidget(self._live)
        self._live.guard.setVisible(backend.live_line)
        self._live.guard.toggled.connect(lambda _c: self.refresh_preview())
        lay.addWidget(self._live.guard)

        self._compat_root = None
        self._compat = QComboBox()
        self._compat.setStyleSheet(_COMBO_QSS)
        self._compat.setVisible(backend.name == "Steam")
        self._compat.setToolTip(tr("Writes the per-game compatibility tool (CompatToolMapping in "
                                "config.vdf) together with the launch options."))
        self._compat.currentIndexChanged.connect(lambda _i: self.refresh_preview())
        lay.addWidget(self._compat)

        self._preview = QPlainTextEdit()
        self._preview.setReadOnly(True)
        self._preview.setStyleSheet(_MONO_BOX_QSS)
        self._preview.setMinimumHeight(150)
        lay.addWidget(self._preview, 1)

        btns = QHBoxLayout()
        self._apply_btn = _tool_btn(tr('Apply to {value_1}').format(value_1=backend.name), bg="#26330f", border="#4a7300",
                                    fg="#cfe9a0", bold=True)
        self._apply_btn.clicked.connect(self._apply)
        btns.addWidget(self._apply_btn)
        cp = _tool_btn(tr("Copy new value"))
        cp.clicked.connect(self._copy)
        btns.addWidget(cp)
        btns.addStretch(1)
        lay.addLayout(btns)
        self._status = QLabel("")
        self._status.setWordWrap(True)
        self._status.setStyleSheet(f"color:{T['muted']}; font-size:12px;")
        lay.addWidget(self._status)

        un = backend.unavailable()
        if un:
            self._status.setText("⚠ " + un)
            self._apply_btn.setEnabled(False)
        self._first_scan = True

    def showEvent(self, ev):               # noqa: N802
        super().showEvent(ev)
        if self._first_scan:
            self._first_scan = False
            QTimer.singleShot(0, self.rescan)

    # -- data -----------------------------------------------------------------
    def _payload(self, live: Optional[bool] = None, guard: bool = False) -> dict:
        """`live` / `guard`: what a link asks for (None = what the page shows)."""
        if live is None and self._live.isChecked():
            return run_target.live_payload(self._live.command())
        if live:
            return run_target.live_payload(run_target.live_command(guard=guard))
        w = self.window()
        return w.collect_launch_payload() if hasattr(w, "collect_launch_payload") else {}

    def _current_profile(self) -> Optional[str]:
        sm = getattr(self.window(), "settings_manager", None)
        return sm.get_current_profile() if sm is not None else None

    def _on_selected(self):
        e = self._sel()
        if e is not None and self.backend.live_line:
            self._live.blockSignals(True)
            text = self.backend.current(e)
            self._live.guard.blockSignals(True)
            self._live.use_for(e.path, run_target.has_live_command(text), run_target.has_guard(text))
            self._live.guard.blockSignals(False)
            self._live.blockSignals(False)
        self.refresh_preview()

    def rescan(self, keep_account: bool = False):
        if self._scan_thread is not None and self._scan_thread.isRunning():
            self._queued_scan = keep_account
            return
        be = self.backend
        if be.unavailable():
            return
        acct = self._acct.currentData() if self._acct.count() else None
        self._status.setText(tr('Scanning targets…'))
        self._apply_btn.setEnabled(False)
        self._scan_thread = _LauncherScanThread(be, keep_account, acct)
        TASKS.track(self._scan_thread, f"{be.name}: {tr('scan')}", _NAV(be.name, 'sync'))
        self._scan_thread.scanned.connect(self._on_scanned)
        self._scan_thread.finished.connect(self._scan_finished)
        self._scan_thread.start()

    def _scan_finished(self):
        if self._queued_scan is not None:
            keep = self._queued_scan
            self._queued_scan = None
            QTimer.singleShot(0, lambda: self.rescan(keep_account=keep))

    def _on_scanned(self, accounts, entries, error):
        if self._queued_scan is not None:  # the selection changed while scanning
            return
        if accounts is not None:
            selected = self._acct.currentData()
            self._acct.blockSignals(True)
            self._acct.clear()
            for label, ident in accounts:
                self._acct.addItem(label, ident)
            index = self._acct.findData(selected)
            if index >= 0:
                self._acct.setCurrentIndex(index)
            self._acct.setVisible(self._acct.count() > 1)
            self._acct.blockSignals(False)
        self._entries = entries
        self._list.clear()
        for e in self._entries:
            it = QListWidgetItem(e.title)
            it.setData(Qt.UserRole, e)
            self._list.addItem(it)
        self._apply_filter(self._filter.text())
        self._status.setText((tr('⚠ scan failed: {value_1}').format(value_1=error) if error else
                              tr('{value_1} target(s) found.').format(value_1=len(self._entries)) if self._entries else
                              tr('No targets found.')))
        self._apply_btn.setEnabled(bool(self._entries))
        self.refresh_preview()

    def _apply_filter(self, text):
        query = words(text)
        for i in range(self._list.count()):
            it = self._list.item(i)
            it.setHidden(not matches(query, it.text()))

    def _sel(self) -> Optional[LEntry]:
        it = self._list.currentItem()
        return it.data(Qt.UserRole) if it else None

    def _opts(self) -> dict:
        return {"use_env": self._use_env.isChecked(), "written_env": self._written_env(self._live.isChecked()),
                "compat_tool": (self._compat.currentData() or "") if self.backend.name == "Steam" else ""}

    def _written_env(self, live: bool) -> Dict[str, str]:
        """For a live line: variables outside the catalog that an earlier write put there."""
        return {k: str(v) for k, v in (self._payload(live=False).get("env") or {}).items()} if live else {}

    def _fill_compat(self, e):
        if self.backend.name != "Steam":
            return
        root = e.path.parents[3]
        if root == self._compat_root:
            return
        self._compat_root = root
        self._compat.blockSignals(True)
        self._compat.clear()
        self._compat.addItem(tr("Proton: leave unchanged"), "")
        self._compat.addItem(tr("Proton: Steam default (remove per-game override)"), "__default__")
        for name, label in steam_compat_tools(root):
            self._compat.addItem(tr("Proton: ") + label, name)
        self._compat.blockSignals(False)

    def refresh_preview(self):
        e = self._sel()
        if e is None:
            self._preview.setPlainText(tr("Select a target above to preview what will be written."))
            return
        p = self._payload()
        try:
            self._fill_compat(e)
            cur = self.backend.current(e)
            new = self.backend.proposed(e, p, self._opts())
            more = self.backend.extra_preview(e, self._opts())
        except Exception as ex:
            self._preview.setPlainText(f"⚠ {ex}")
            return
        self._preview.setPlainText(tr('── current ──\n{value_1}\n\n── new ──\n{value_2}').format(value_1=cur or '(empty)',
                                      value_2=new or '(empty)')
                                   + (f"\n\n{more}" if more else ""))

    def _copy(self):
        e = self._sel()
        p = self._payload()
        txt = (self.backend.proposed(e, p, self._opts()) if e else
               build_launch_line(p, "%command%", True))
        QApplication.clipboard().setText(txt)
        self._status.setText(tr("Copied."))

    def _apply(self):
        e = self._sel()
        if e is None:
            self._status.setText(tr("Pick a target first."))
            return
        is_steam = isinstance(self.backend, SteamBackend)
        busy = "" if is_steam else self.backend.busy()       # Steam: offered to be closed below
        if busy:
            QMessageBox.warning(self, self.backend.name, busy)
            return
        live = self._live.isChecked()
        profile = self._current_profile()
        if live and (not profile or e.extra.get("global")):
            self._status.setText(tr("⚠ Pick a single game for the live line.") if profile else need_profile_text())
            return
        if QMessageBox.question(
                self, tr('Write to {value_1}').format(value_1=self.backend.name),
                tr('Write the live line for “{value_2}” to:\n\n{value_1}\n\nA timestamped backup of the file is kept.').format(
                    value_1=e.title, value_2=profile) if live else
                tr('Write the current DRSTool configuration to:\n\n{value_1}\n\nA timestamped backup of the file is kept.').format(value_1=e.title),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        steam = free_steam(self, self.backend.name, self.backend.busy(), e.path) if is_steam else ""
        if is_steam and not steam:
            return
        try:
            msg = self.backend.apply(e, self._payload(), self._opts())
            self._status.setText("✔ " + msg)
            if is_steam and self.backend.undo_transaction:
                txn = self.backend.undo_transaction
                toast(msg, "ok", 12000, (tr("Undo"), lambda: self._undo_steam(txn)))
            else:
                offer_undo(msg)
            self.applied.emit(self._target(e, live, self._live.guard.isChecked()))
        except Exception as ex:
            self._status.setText(tr('⚠ failed: {value_1}').format(value_1=ex))
            QMessageBox.critical(self, self.backend.name, str(ex))
        if steam == CLOSED:
            offer_steam_start(e.path)
        self.refresh_preview()

    def _undo_steam(self, txn: Path):
        try:
            journal = json.loads((txn / 'transaction.json').read_text(encoding='utf-8'))
            steam = free_steam(self, self.backend.name, self.backend.busy(), journal['entries'][0]['target'])
            if not steam:
                toast(tr("Steam Undo: {error}").format(error=self.backend.busy()), 'warn', 7000)
                return
            changes = [
                Change(Path(e['target']), txn / 'files' / e['backup'], e['backup'],
                       e['label'], e['new_sha256'], e['old_sha256'])
                for e in journal['entries']
            ]
            undo_dir = txn.parent / f'{time.time_ns()}-{os.getpid()}'
            apply_file_transaction(changes, undo_dir)
        except (OSError, ValueError, RuntimeError) as ex:
            toast(tr("Steam Undo: {error}").format(error=ex), 'warn', 7000)
        else:
            toast(tr("Restored {count} Steam file(s) from backup").format(count=len(changes)), 'ok', 5000)
            if steam == CLOSED:
                offer_steam_start(changes[0].target)
        self.refresh_preview()

    def _target(self, e: LEntry, live: bool, guard: bool = False) -> dict:
        return {"kind": self.backend.name.lower(), "key": e.key, "path": str(e.path), "title": e.title,
                **({"mode": "live"} if live else {}), **({"guard": True} if live and guard else {})}

    def apply_target(self, target: dict) -> tuple:
        """Write the current configuration to a target recorded by `applied` earlier, without
        asking (the caller confirmed). The Proton override is left as it is. -> (ok, message)"""
        busy = self.backend.busy()
        if busy:
            return False, busy
        path = Path(target.get("path") or "")
        if not path.is_file() and self.backend.name != "Heroic":
            return False, f"{path} no longer exists"
        e = LEntry(str(target.get("key", "")), str(target.get("title", "")), path)
        live, guard = target.get("mode") == "live", bool(target.get("guard"))
        if live and not self._current_profile():
            return False, need_profile_text()
        try:
            msg = self.backend.apply(e, self._payload(live, guard), {"use_env": True, "compat_tool": "",
                                                              "written_env": self._written_env(live)})
        except Exception as ex:                    # noqa: BLE001 - reported per game
            return False, str(ex)
        self.applied.emit(self._target(e, live, guard))
        if self.isVisible():
            self.refresh_preview()
        return True, msg


class LaunchLineWidget(QWidget):
    """One-click `env … gamescope … -- %command%` (or any other command)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 8, 4, 4)
        lay.setSpacing(8)
        t = QLabel(tr("Runnable launch line"))
        t.setStyleSheet(f"color:{T['text']}; font-size:15px; font-weight:700;")
        lay.addWidget(t)
        d = QLabel(tr("Built from everything currently set (arch, DRS settings, environment, "
                   "gamescope, MangoHud). Use %command% for Steam, or type your own command to "
                   "get a line you can paste into a terminal or save as a launcher script."))
        d.setWordWrap(True)
        d.setStyleSheet(f"color:{T['muted']}; font-size:12px;")
        lay.addWidget(d)

        form = QHBoxLayout()
        _cl = QLabel(tr("Command:"))
        _cl.setStyleSheet(f"color:{T['text2']};")
        form.addWidget(_cl)
        self._cmd = QLineEdit("%command%")
        self._cmd.setStyleSheet(f"QLineEdit{{background:{T['surface']};border:1px solid {T['border']};"
                                f"color:{T['text']};padding:3px 8px;border-radius:4px;min-height:26px;"
                                f"font-family:{T['mono']};}}")
        self._cmd.textChanged.connect(lambda _t: self.refresh())
        form.addWidget(self._cmd, 1)
        self._use_env = QCheckBox(tr("use  env  prefix"))
        self._use_env.setChecked(True)
        self._use_env.setStyleSheet(f"color:{T['text2']};")
        self._use_env.toggled.connect(lambda _c: self.refresh())
        form.addWidget(self._use_env)
        lay.addLayout(form)

        # umu-launcher: run the .exe through umu-run with PROTONPATH / GAMEID / STORE
        urow = QHBoxLayout()
        self._umu = QCheckBox(tr("umu-run"))
        self._umu.setToolTip(tr("Wrap the command with umu-launcher (command = path to the .exe). "
                             "Adds PROTONPATH, GAMEID, STORE and WINEPREFIX."))
        self._umu.setStyleSheet(f"color:{T['text2']};")
        self._umu.toggled.connect(lambda _c: self.refresh())
        urow.addWidget(self._umu)
        self._umu_proton = QComboBox()
        self._umu_proton.setEditable(True)
        self._umu_proton.setStyleSheet(_COMBO_QSS)
        self._umu_proton.setToolTip(tr("PROTONPATH: GE-Proton / UMU-Latest (umu downloads it) or an installed Proton directory"))
        self._umu_proton.addItem("GE-Proton")
        self._umu_proton.addItem("UMU-Latest")
        for label, d in proton_tool_dirs():
            self._umu_proton.addItem(label, d)
        self._umu_proton.currentTextChanged.connect(lambda _t: self.refresh())
        urow.addWidget(self._umu_proton, 2)
        self._umu_gid = QLineEdit("umu-0")
        self._umu_gid.setToolTip(tr("GAMEID: umu-<steam appid> picks umu's protonfixes for that game; umu-0 = none"))
        self._umu_gid.setStyleSheet(_LINEEDIT_QSS)
        self._umu_gid.setMaximumWidth(120)
        self._umu_gid.textChanged.connect(lambda _t: self.refresh())
        urow.addWidget(self._umu_gid)
        self._umu_store = QComboBox()
        self._umu_store.setStyleSheet(_COMBO_QSS)
        self._umu_store.setToolTip("STORE")
        for st in UMU_STORES:
            self._umu_store.addItem(st or "(no STORE)", st)
        self._umu_store.currentIndexChanged.connect(lambda _i: self.refresh())
        urow.addWidget(self._umu_store)
        self._umu_pfx = QLineEdit()
        self._umu_pfx.setPlaceholderText(tr("WINEPREFIX (optional)"))
        self._umu_pfx.setStyleSheet(_LINEEDIT_QSS)
        self._umu_pfx.textChanged.connect(lambda _t: self.refresh())
        urow.addWidget(self._umu_pfx, 2)
        lay.addLayout(urow)

        self._out = QPlainTextEdit()
        self._out.setReadOnly(True)
        self._out.setStyleSheet(_MONO_BOX_QSS)
        self._out.setMinimumHeight(140)
        lay.addWidget(self._out, 1)

        row = FlowLayout()                  # wraps on narrow windows / longer translations
        b1 = _tool_btn(tr("Copy line"), bg="#26330f", border="#4a7300", fg="#cfe9a0", bold=True)
        b1.clicked.connect(self._copy)
        row.addWidget(b1)
        b2 = _tool_btn(tr("Copy for Steam (%command%)"))
        b2.clicked.connect(self._copy_steam)
        row.addWidget(b2)
        b3 = _tool_btn(tr("Save as launcher script…"))
        b3.clicked.connect(self._save_script)
        row.addWidget(b3)
        b4 = _tool_btn(tr("Copy live line"))
        b4.setToolTip(tr("drstool --run PROFILE -- <command>\n"
                      "Reads the saved profile every time the game starts, so later edits apply\n"
                      "without pasting the line or syncing the launcher again.\n"
                      "Needs a saved profile, and `drstool` on the PATH the launcher uses."))
        b4.clicked.connect(self._copy_live)
        row.addWidget(b4)
        b5 = _tool_btn(tr("Copy line for any game"))
        b5.setToolTip(tr("drstool --run @game -- <command>\n"
                      "The same line for every Steam and Heroic game: the profile linked to the game on the\n"
                      "Games page is used, so renaming or swapping it needs no new line."))
        b5.clicked.connect(self._copy_any_game)
        row.addWidget(b5)
        lay.addLayout(row)
        self._status = QLabel("")
        self._status.setStyleSheet(f"color:{T['muted']}; font-size:12px;")
        lay.addWidget(self._status)
        lay.addStretch(0)

    def _payload(self):
        w = self.window()
        return w.collect_launch_payload() if hasattr(w, "collect_launch_payload") else {}

    def build_line(self, cmd: Optional[str] = None, steam: bool = False, force_env: bool = False) -> str:
        """The launch line; with umu-run enabled the command is wrapped as `umu-run <exe>`."""
        p = dict(self._payload())
        cmd = (self._cmd.text().strip() if cmd is None else cmd.strip()) or "%command%"
        if self._umu.isChecked() and not steam:
            env = dict(p.get("env") or {})
            pp = self._umu_proton.currentData() or self._umu_proton.currentText().strip()
            if pp:
                env["PROTONPATH"] = pp
            if self._umu_gid.text().strip():
                env["GAMEID"] = self._umu_gid.text().strip()
            if self._umu_store.currentData():
                env["STORE"] = self._umu_store.currentData()
            if self._umu_pfx.text().strip():
                env["WINEPREFIX"] = os.path.expanduser(self._umu_pfx.text().strip())
            p["env"] = env
            cmd = "umu-run " + ("<game.exe>" if cmd == "%command%" else cmd)
        return build_launch_line(p, cmd, self._use_env.isChecked() or force_env)

    def refresh(self):
        self._out.setPlainText(self.build_line())

    def showEvent(self, ev):               # noqa: N802
        super().showEvent(ev)
        self.refresh()

    def _copy(self):
        QApplication.clipboard().setText(self._out.toPlainText())
        self._status.setText(tr("Copied."))

    def _copy_steam(self):
        QApplication.clipboard().setText(self.build_line("%command%", steam=True))
        self._status.setText(tr("Copied Steam launch options."))

    def _copy_live(self):
        w = self.window()
        name = w.settings_manager.get_current_profile() if hasattr(w, "settings_manager") else None
        if not name:
            self._status.setText(tr("⚠ Save this configuration as a profile first: the live line names a profile."))
            return
        cmd = self._cmd.text().strip() or "%command%"
        QApplication.clipboard().setText(f"drstool --run {shlex.quote(name)} -- {cmd}")
        self._status.setText(tr('Copied. The game reads the saved profile "{value_1}" at every start.').format(value_1=name))

    def _copy_any_game(self):
        QApplication.clipboard().setText(f"{run_target.live_command()} {self._cmd.text().strip() or '%command%'}")
        self._status.setText(tr("Copied. Every game that starts with it uses the profile linked to it on the Games page."))

    def _save_script(self):
        path, _ = QFileDialog.getSaveFileName(self, tr("Save launcher script"),
                                              start_file("scripts", "drstool-launch.sh"), "Shell script (*.sh)")
        if not path:
            return
        keep_dir("scripts", path)
        cmd = self._cmd.text().strip()
        inner = '"$@"' if cmd in ("", "%command%") else cmd
        # `exec A=1 cmd` makes sh exec a program named "A=1": a script always needs `env`.
        line = self.build_line(inner, force_env=True)
        try:
            Path(path).write_text(f"#!/bin/sh\n# generated by DRSTool\nexec {line}\n")
            os.chmod(path, 0o755)
            self._status.setText(tr('Saved {value_1}').format(value_1=path))
        except OSError as ex:
            self._status.setText(f"⚠ {ex}")
