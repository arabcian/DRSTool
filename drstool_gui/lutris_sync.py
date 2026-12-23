"""Lutris game-config sync (reads and writes a game's YAML)."""

import logging
import glob
import hashlib
import json
from drstool_core.file_transactions import atomic_write_json
from drstool_core.yaml_merge import merge_lutris_yaml
from drstool_core.lutris_config_scan import scan_game_configs
import os
import re
import shlex
import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QPushButton, QSizePolicy, QSpinBox, QVBoxLayout, QWidget,
)

from drstool_core.models import GamescopeFlagDef

from .base import _HAVE_YAML, _PENDING_BAKS, _YAML_LOADER, yaml
from .catalog_data import ALL_ENV_VARS, GAMESCOPE_FLAGS
from .flm import FLM_LEGACY_ENV_KEYS
from .gamescope import GamescopeFlagsWidget
from .i18n import tr
from .launch_import import _parse_drs_string, ParsedLaunch
from .lgtune import lgtune_mode, lgtune_install_error, valid_lgtune_profile
from .lookup import arch_by_code
from .settings_manager import SettingsManager
from .toasts import offer_undo
from .tasks import TASKS, _NAV

_log = logging.getLogger(__name__)


class ForeignPrefixError(ValueError):
    """The game has its own command prefix, which Game Tune must not replace."""


# ============================================================================
# Lutris game-config sync
# ============================================================================
#
# Lutris stores one YAML file per game under
# ~/.local/share/lutris/games/<slug>-<id>.yml (or under
# $XDG_DATA_HOME/lutris/games/ if XDG_DATA_HOME is set). The env vars we
# care about live at system.env — a flat string->string mapping, exactly
# like the sample alan-wake-2-*.yml. This widget lets the user pick a
# discovered Lutris game and merge the currently-configured env vars
# (DRS settings + DXVK/VKD3D/NV/FLM vars) straight into that file's
# system.env block, instead of retyping them one at a time into Lutris'
# own UI or hand-writing a pre-launch script.
#
# Merge, never blind-overwrite: existing keys in the game's system.env
# that we're not touching are left alone; keys we ARE writing are
# overwritten with the tool's current value; everything else in the
# YAML (game.*, wine.*, system.gamescope, etc.) is round-tripped
# untouched. A timestamped .bak copy of the original file is written
# next to it before every save.
class LutrisGameEntry:
    __slots__ = ("path", "slug", "game_name", "runner")

    def __init__(self, path: Path, slug: str, game_name: str, runner: str):
        self.path = path
        self.slug = slug
        self.game_name = game_name
        self.runner = runner


class _LutrisScanThread(QThread):
    scanned = Signal(object, object, str)

    def __init__(self, folder: Path, cached: dict):
        super().__init__()
        self.folder = folder
        self.cached = dict(cached)

    def cancel(self):
        self.requestInterruption()

    def run(self):
        try:
            rows, cache = scan_game_configs(self.folder, self.cached,
                                            self.isInterruptionRequested)
            if not self.isInterruptionRequested():
                self.scanned.emit([LutrisGameEntry(*row) for row in rows], cache, '')
        except FileNotFoundError:
            if not self.isInterruptionRequested():
                self.scanned.emit([], {}, tr('Folder not found: {value_1}').format(value_1=self.folder))
        except OSError as exc:
            if not self.isInterruptionRequested():
                self.scanned.emit([], {}, str(exc))


class LutrisSyncWidget(QWidget):
    """Discovers Lutris per-game YAML configs and writes whatever DRSTool
    currently has configured into the game's YAML.

    Gamescope settings come from two different places and are merged here:

      From the Gamescope CLI-flag builder (DXVK/VKD3D/NV/FLM/Gamescope tab ->
      "Gamescope Launch Flags" item):
        Master "Enable Gamescope" toggle -> system.gamescope: true
          (Lutris's own native "launch this game through gamescope" switch —
          Lutris builds the actual gamescope invocation itself; we never
          write a raw "gamescope ..." command string into the YAML)
        --output-width + --output-height     -> gamescope_output_res        "WxH"
        --nested-width + --nested-height     -> gamescope_game_res          "WxH"
        --framerate-limit                    -> gamescope_fps_limiter
        --sharpness                          -> gamescope_fsr_sharpness
        --hdr-enabled                        -> gamescope_hdr              (bool)
        --force-grab-cursor                  -> gamescope_force_grab_cursor (bool)
      (the per-flag mappings above are only written while the master toggle
      is enabled — get_flag_values() returns {} otherwise; this key set
      matches Cihan's confirmed working Lutris YAML layout — no
      gamescope_hdr_enabled / gamescope_grab / gamescope_vrr_enabled /
      gamescope_upscale_mode / gamescope_fps_limiter_no_focus keys exist)

      Every other gamescope flag that's currently set (--filter, --scaler,
      --adaptive-sync, --rt, --nested-unfocused-refresh, ...) has no native
      Lutris key, so it's packed into a single raw CLI-flag string and
      written to gamescope_flags, e.g.:
        gamescope_flags: --scaler integer --filter nearest --adaptive-sync --rt

      From the Env Vars tab (Gamescope category — genuine env vars only:
      STEAM_GAMESCOPE_*, ENABLE_GAMESCOPE_WSI, STEAM_MULTIPLE_XWAYLANDS, ...)
      goes straight into system.env, same as every other env var category.

      Lutris Game Tune (optional, own group below): when enabled, writes
      prelaunch_command / postexit_command / prefix_command pointing at
      lutris-game-tune-wrapper PRE / POST / RUN <nice>, straight into
      system.* — no extra confirmation beyond the normal "Write to
      Lutris config" dialog.
    """

    # ── Gamescope CLI flag → Lutris system.* key mappings ─────────────────────
    # Single flag → single Lutris key (string value, passed through as-is)
    _FLAG_TO_LUTRIS: Dict[str, str] = {
        "--framerate-limit":            "gamescope_fps_limiter",
        "--sharpness":                  "gamescope_fsr_sharpness",
    }
    # Single flag → single Lutris key (bare toggle -> Python bool)
    _FLAG_TO_LUTRIS_BOOL: Dict[str, str] = {
        "--hdr-enabled":       "gamescope_hdr",
        "--force-grab-cursor": "gamescope_force_grab_cursor",
    }
    # Two flags (W, H) → one Lutris key as "WxH" string
    _FLAG_PAIR_TO_LUTRIS: Dict[str, tuple] = {
        "gamescope_output_res": ("--output-width",  "--output-height"),
        "gamescope_game_res":   ("--nested-width",   "--nested-height"),
    }
    # lutris-game-tune-wrapper install path (kept in sync with LGTUNE_WRAPPER)
    # After a successful write: {"kind": "lutris", "key": <yml stem>, "path", "title"}
    applied = Signal(dict)

    _LGTUNE_WRAPPER_PATH = "/usr/local/bin/lutris-game-tune-wrapper"
    # system.* keys wired to the lutris-game-tune checkbox
    _LGTUNE_SESSION_PATH = "/usr/local/lib/lutris-game-tune/lgtune-session.py"
    _LGTUNE_KEYS = ("prelaunch_command", "postexit_command", "prefix_command")


    # Env vars are derived from the DRS grid + arch selector rather than typed
    # into the Env Vars tab, so they never appear in ALL_ENV_VARS.
    _DERIVED_ENV_KEYS = ("DXVK_NVAPI_DRS_SETTINGS", "DXVK_NVAPI_GPU_ARCH")

    @classmethod
    def _managed_env_keys(cls) -> set:
        """Every system.env variable DRSTool considers itself the owner of.

        Ownership rule for the env block:
        without it, dropping a variable in the Env Vars tab left the old value
        sitting in the YAML forever. That is worse here than in system.*
        because the env block is where the bulk of the configuration lives —
        cutting an FLM setup from 28 variables down to a profile plus four
        would otherwise leave 24 stale ones behind, all still read by the
        layer at startup and all invisible in the GUI that supposedly wrote
        the file.

        Ownership is exactly DRSTool's own catalogue. Anything not in it was
        put there by hand, by Lutris, or by another tool, and is left alone.
        """
        # FLM v3.0 removed these knobs (now auto-tuned inside the layer).
        # They were DRSTool's own catalogue entries, so they are still ours
        # to remove: listing them here makes "Apply" clean old Lutris YAMLs
        # instead of reporting them as unrecognised forever.
        return ({v.name for v in ALL_ENV_VARS} | set(cls._DERIVED_ENV_KEYS)
                | set(FLM_LEGACY_ENV_KEYS))

    def __init__(self, settings_manager: SettingsManager, parent=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self._games: List[LutrisGameEntry] = []
        self._scan_cache = {}
        self._scan_worker = None
        self._scan_again = False
        self._scan_timer = QTimer(self)
        self._scan_timer.setSingleShot(True)
        self._scan_timer.timeout.connect(self._start_scan)
        self._current_yaml_text: Optional[str] = None
        self._gamescope_widget: Optional["GamescopeFlagsWidget"] = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        header = QLabel(tr("Lutris Game Sync"))
        header.setStyleSheet("color:#e8eaf0; font-size:13px; font-weight:700;")
        layout.addWidget(header)

        if not _HAVE_YAML:
            warn = QLabel(
                tr("PyYAML not found (import yaml failed). Install it "
                "(pip install pyyaml / your distro's python-yaml package) "
                "to enable Lutris sync.")
            )
            warn.setWordWrap(True)
            warn.setStyleSheet("color:#e84545; font-size:12px;")
            layout.addWidget(warn)
            layout.addStretch()
            return

        desc = QLabel(
            tr("Scans your Lutris games folder and writes whatever is currently "
            "configured in DRSTool directly into the game's YAML.  Gamescope env "
            "vars are automatically routed: those with a Lutris native key "
            "(output res, game res, fps limit, upscale filter, HDR, VRR, …) go "
            "into system.* — the rest go into system.env as plain env vars.")
        )
        desc.setWordWrap(True)
        desc.setStyleSheet("color:#a8adb8; font-size:11px;")
        layout.addWidget(desc)

        # ── Games folder + rescan ─────────────────────────────────────────────
        scan_row = QHBoxLayout()
        scan_row.setSpacing(4)
        self._path_label = QLineEdit()
        self._path_label.setReadOnly(True)
        self._path_label.setStyleSheet("""
            QLineEdit {
                background: #12151b; border: 1px solid #1d222c;
                color: #a8adb8; font-size: 11px; font-family: monospace;
                padding: 3px 8px; border-radius: 3px; min-height: 26px;
            }
        """)
        scan_row.addWidget(self._path_label, stretch=1)
        _btn_ss = """
            QPushButton {
                border: 1px solid #1d222c; border-radius: 3px; padding: 3px 8px;
                background: #12151b; color: #c8cdd8; font-size: 11px; min-height: 26px;
            }
            QPushButton:hover { border-color: #4a7300; }
        """
        browse_btn = QPushButton("...")
        browse_btn.setFixedWidth(28)
        browse_btn.clicked.connect(self._browse_games_dir)
        browse_btn.setStyleSheet(_btn_ss)
        rescan_btn = QPushButton(tr("Rescan"))
        rescan_btn.clicked.connect(self._scan_games)
        rescan_btn.setStyleSheet(_btn_ss)
        scan_row.addWidget(browse_btn)
        scan_row.addWidget(rescan_btn)
        layout.addLayout(scan_row)

        self._games_dir: Path = self._default_games_dir()
        self._path_label.setText(str(self._games_dir))

        # ── Game picker ───────────────────────────────────────────────────────
        self._game_combo = QComboBox()
        self._game_combo.setStyleSheet("""
            QComboBox {
                background: #12151b; border: 1px solid #1d222c; color: #e8eaf0;
                font-size: 12px; padding: 3px 8px; border-radius: 3px; min-height: 28px;
            }
            QComboBox:hover { border-color: #4a7300; }
        """)
        self._game_combo.currentIndexChanged.connect(self._on_game_selected)
        layout.addWidget(self._game_combo)

        # ── Lutris Game Tune (PRE/POST/RUN wrapper commands) ──────────────────
        # Everything DRSTool currently has configured (DRS settings + all
        # env vars from whichever tabs/profile are active) is always synced —
        # there's no opt-out here anymore. This box only holds the handful of
        # settings that aren't already tracked elsewhere in the GUI.
        _grp_ss = """
            QGroupBox {
                color: #a8adb8; font-size: 11px; font-weight: 700;
                border: 1px solid #1d222c; border-radius: 3px;
                margin-top: 8px; padding-top: 14px;
            }
            QGroupBox::title { subcontrol-origin: margin; left: 6px; padding: 0 4px; }
        """
        # Explicit indicator styling — the default Qt checkbox indicator is
        # nearly invisible against this dark theme, so give it a real
        # border + a bright checked state.
        _chk_ss = """
            QCheckBox { color:#c8cdd8; font-size:13px; }
            QCheckBox::indicator {
                width:15px; height:15px; border:1px solid #5a6478;
                border-radius:3px; background:#181c24;
            }
            QCheckBox::indicator:hover { border-color:#76b900; }
            QCheckBox::indicator:checked { background:#76b900; border:1px solid #76b900; }
        """
        lgtune_group = QGroupBox(tr("Lutris Game Tune"))
        lgtune_group.setStyleSheet(_grp_ss)
        lgtune_group.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        lgtune_layout = QVBoxLayout(lgtune_group)
        lgtune_layout.setSpacing(10)

        self._chk_lgtune = QCheckBox(
            tr("Wire Lutris Game Tune (per-launch supervisor)")
        )
        self._chk_lgtune.setStyleSheet(_chk_ss)
        lgtune_layout.addWidget(self._chk_lgtune)

        nice_row = QHBoxLayout()
        nice_row.setSpacing(6)
        nice_lbl = QLabel(tr("RUN nice value:"))
        nice_lbl.setStyleSheet("color:#c8cdd8; font-size:13px;")
        self._lgtune_nice = QSpinBox()
        self._lgtune_nice.setRange(-20, -1)
        self._lgtune_nice.setValue(-10)
        self._lgtune_nice.setStyleSheet("""
            QSpinBox {
                background: #12151b; border: 1px solid #1d222c; color: #e8eaf0;
                font-size: 13px; font-family: monospace; padding: 2px 4px;
                border-radius: 3px; min-height: 24px;
            }
            QSpinBox:hover { border-color: #4a7300; }
        """)
        nice_row.addWidget(nice_lbl)
        nice_row.addWidget(self._lgtune_nice)
        nice_row.addStretch()
        lgtune_layout.addLayout(nice_row)
        profile_row = QHBoxLayout()
        profile_row.addWidget(QLabel(tr("Profile:")))
        self._lgtune_profile = QLineEdit()
        self._lgtune_profile.setPlaceholderText(tr("Global (or profile filename without .conf)"))
        profile_row.addWidget(self._lgtune_profile)
        lgtune_layout.addLayout(profile_row)

        lgtune_note = QLabel(
            tr("When enabled, writes:\n  prefix_command: {value_1} --nice <nice> --\nA unique PRE/POST session is managed for each launch.\ndirectly into system.* — no separate prompt, same 'Write to Lutris config' confirmation as everything else.").format(value_1=self._LGTUNE_SESSION_PATH)
        )
        lgtune_note.setWordWrap(True)
        lgtune_note.setStyleSheet(
            "color:#7b8496; font-size:13px; font-family:monospace;"
        )
        lgtune_layout.addWidget(lgtune_note)

        layout.addWidget(lgtune_group)

        # ── Preview ───────────────────────────────────────────────────────────
        self._preview = QPlainTextEdit()
        self._preview.setReadOnly(True)
        self._preview.setStyleSheet("""
            QPlainTextEdit {
                background: #0c0e12; border: 1px solid #1d222c;
                color: #9fd63a; font-family: monospace; font-size: 11px; border-radius: 3px;
            }
        """)
        self._preview.setPlaceholderText(tr("Select a game to preview the resulting YAML changes..."))
        layout.addWidget(self._preview, stretch=1)

        # ── Actions ───────────────────────────────────────────────────────────
        btn_row = QHBoxLayout()
        btn_row.setSpacing(4)
        self._apply_btn = QPushButton(tr("Write to Lutris config"))
        self._apply_btn.clicked.connect(self._apply_to_game)
        self._apply_btn.setStyleSheet("""
            QPushButton {
                background: #76b900; color: #000; border: 1px solid #76b900;
                border-radius: 3px; padding: 4px 12px; font-size: 12px;
                font-weight: 700; min-height: 28px;
            }
            QPushButton:hover { background: #8fd400; }
            QPushButton:disabled { background: #2a2f38; color: #7b8496; border-color: #1d222c; }
        """)
        btn_row.addWidget(self._apply_btn)

        # Read-back. Selecting a game used to load its YAML for the PREVIEW
        # only — nothing was ever parsed back into the controls, so DRSTool
        # had no idea what the file already contained and every write was a
        # blind overlay of the current GUI state onto whatever was there.
        self._import_btn = QPushButton(tr("Load from selected game"))
        self._import_btn.setToolTip(
            tr("Parse the selected game's YAML and populate DRSTool from it: "
            "gamescope flags, env vars and lutris-game-tune wiring.\n"
            "Replaces the current GUI state — save a profile first if you "
            "want to keep it.")
        )
        self._import_btn.clicked.connect(self._import_from_yaml)
        self._import_btn.setStyleSheet("""
            QPushButton {
                background: #181c24; color: #dfe3ea; border: 1px solid #2a313d;
                border-radius: 3px; padding: 4px 12px; font-size: 12px;
                font-weight: 600; min-height: 28px;
            }
            QPushButton:hover { background: #232a35; border-color: #4a7300; }
            QPushButton:disabled { background: #14181f; color: #6a7080; }
        """)
        btn_row.addWidget(self._import_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        self._status_label = QLabel("")
        self._status_label.setWordWrap(True)
        self._status_label.setStyleSheet("color:#a8adb8; font-size:11px;")
        layout.addWidget(self._status_label)

        for w in (self._chk_lgtune,):
            w.stateChanged.connect(self._update_preview)
        self._lgtune_nice.valueChanged.connect(self._update_preview)
        self._lgtune_profile.textChanged.connect(self._update_preview)
        self.settings_manager.settings_changed.connect(self._update_preview)
        self.settings_manager.arch_changed.connect(self._update_preview)

        self._scan_games()

    # ── Discovery ─────────────────────────────────────────────────────────────

    @staticmethod
    def _default_games_dir() -> Path:
        data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
        return data_home / "lutris" / "games"

    def _browse_games_dir(self):
        chosen = QFileDialog.getExistingDirectory(
            self, tr("Lutris games folder"), str(self._games_dir)
        )
        if chosen:
            self._games_dir = Path(chosen)
            self._path_label.setText(str(self._games_dir))
            self._scan_games()

    def _scan_games(self):
        # Debounce bursty rescan requests; never parse YAML in the GUI thread.
        self._scan_timer.start(180)
        self._status_label.setText(tr('Scanning Lutris configurations…'))

    def _start_scan(self):
        if self._scan_worker is not None and self._scan_worker.isRunning():
            self._scan_again = True
            return
        self._scan_again = False
        worker = _LutrisScanThread(self._games_dir, self._scan_cache)
        self._scan_worker = worker
        TASKS.track(worker, 'Lutris: scan', _NAV('Lutris'))
        worker.scanned.connect(self._on_scan_complete)
        worker.finished.connect(self._scan_finished)
        worker.start()

    def scan_now(self):
        """Scan and wait for the result: the headless CLI has no event loop for the thread."""
        self._scan_timer.stop()
        self._scan_worker = _LutrisScanThread(self._games_dir, self._scan_cache)
        self._scan_worker.scanned.connect(self._on_scan_complete)
        self._scan_worker.run()

    def _scan_finished(self):
        if self._scan_again:
            self._scan_again = False
            self._scan_timer.start(0)

    def _on_scan_complete(self, entries, cache, error):
        if self._scan_again or self._scan_worker.folder != self._games_dir:
            self._scan_again = True
            return
        self._scan_cache = cache
        self._games = entries
        self._game_combo.blockSignals(True)
        self._game_combo.clear()
        for game in entries:
            self._game_combo.addItem(f'{game.game_name}  ({game.slug})')
        self._game_combo.blockSignals(False)
        if entries:
            self._status_label.setText(tr('Found {value_1} game config(s) in {value_2}').format(value_1=len(entries),
                                          value_2=self._games_dir))
            self._game_combo.setCurrentIndex(0)
            self._on_game_selected(0)
        else:
            self._status_label.setText(error or tr('No .yml files found in {value_1}').format(value_1=self._games_dir))
            self._apply_btn.setEnabled(False)
            self._preview.clear()

    # ── Selection / preview ───────────────────────────────────────────────────

    def _on_game_selected(self, index: int):
        self._current_yaml_text = None
        if 0 <= index < len(self._games):
            entry = self._games[index]
            try:
                with open(entry.path, "r", encoding="utf-8") as f:
                    self._current_yaml_text = f.read()
            except Exception as e:
                self._status_label.setText(tr('Could not read {value_1}: {value_2}').format(value_1=entry.path,
                                              value_2=e))
            w = self.window()
            if hasattr(w, "_ext_track_lutris"):
                w._ext_track_lutris(entry.path)
        self._update_preview()

    def refresh_yaml_from_disk(self):
        """Re-read the selected game's YAML (after an outside edit) and redraw the preview."""
        index = self._game_combo.currentIndex()
        if 0 <= index < len(self._games):
            try:
                self._current_yaml_text = self._games[index].path.read_text(encoding="utf-8")
            except Exception as e:
                self._status_label.setText(tr('Could not read {value_1}: {value_2}').format(value_1=self._games[index].path,
                                              value_2=e))
                return
            self._update_preview()

    def _collect_all_env(self) -> Dict[str, str]:
        """All env vars currently set in DRSTool (DRS settings + every env
        var from whichever tabs/profile are active) — always synced, no
        opt-out checkboxes."""
        result: Dict[str, str] = {}
        arch = self.settings_manager.get_arch()
        if arch:
            result["DXVK_NVAPI_GPU_ARCH"] = arch.code
        settings_str = self.settings_manager.get_settings_string()
        if settings_str:
            result["DXVK_NVAPI_DRS_SETTINGS"] = settings_str
        win = self.window()
        if win and hasattr(win, "_env_widget"):
            result.update(win._env_widget.get_env_dict())
        return result

    def set_gamescope_widget(self, widget: "GamescopeFlagsWidget"):
        """Wire up the CLI-flag builder (Extra Tools -> Gamescope) so its
        settings can be folded into Lutris system.* keys alongside env vars."""
        self._gamescope_widget = widget

    # ── Read-back ──────────────────────────────────────────────────

    @staticmethod
    def _flag_lookup() -> Dict[str, "GamescopeFlagDef"]:
        """Long flag AND short flag -> definition, for parsing a raw CLI string."""
        table: Dict[str, GamescopeFlagDef] = {}
        for gf in GAMESCOPE_FLAGS:
            table[gf.flag] = gf
            if gf.short:
                table[gf.short] = gf
        return table

    @classmethod
    def _parse_gamescope_flags_string(cls, raw: str) -> Dict[str, str]:
        """Turn a gamescope_flags CLI string back into {long_flag: value}.

        Unknown tokens are skipped rather than guessed at: writing them back in
        a mangled form would be worse than dropping them, and the preview shows
        exactly what is about to be written either way.
        """
        table = cls._flag_lookup()
        out: Dict[str, str] = {}
        try:
            tokens = shlex.split(raw or "")
        except ValueError:
            return out
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            gf = table.get(tok)
            if gf is None:
                i += 1
                continue
            if gf.kind == "toggle":
                out[gf.flag] = ""
                i += 1
            else:
                if i + 1 < len(tokens) and not tokens[i + 1].startswith("-"):
                    out[gf.flag] = tokens[i + 1]
                    i += 2
                else:
                    i += 1
        return out

    def _unrecognised_env_vars(self) -> set:
        """Vars in the selected file that carry one of our prefixes but are not
        in ALL_ENV_VARS — reported, never removed."""
        if self._current_yaml_text is None:
            return set()
        try:
            data = yaml.load(self._current_yaml_text, Loader=_YAML_LOADER) or {}
        except Exception:
            _log.debug("ignored error", exc_info=True)
            return set()
        sysdict = data.get("system") or {}
        env_sec = (sysdict.get("env") or {}) if isinstance(sysdict, dict) else {}
        if not isinstance(env_sec, dict):
            return set()
        prefixes = ("FLM_", "DXVK_", "VKD3D_", "PROTON_", "NVPRESENT_")
        known = self._managed_env_keys()
        return {str(k) for k in env_sec
                if str(k).startswith(prefixes) and str(k) not in known}

    def _import_from_yaml(self):
        """Populate DRSTool's controls from the selected game's YAML.

        Counterpart to _apply_to_game. Without it the two directions were
        asymmetric: DRSTool could write into a file but never learn what was
        already in it, which is what made stale keys invisible in the first
        place.
        """
        if self._current_yaml_text is None:
            self._status_label.setText(tr("Select a game first."))
            return
        try:
            data = yaml.load(self._current_yaml_text, Loader=_YAML_LOADER) or {}
        except Exception as e:
            QMessageBox.critical(self, tr("Parse failed"), tr('Could not parse YAML: {value_1}').format(value_1=e))
            return
        sysdict = data.get("system") or {}
        if not isinstance(sysdict, dict):
            sysdict = {}

        reply = QMessageBox.question(
            self, tr("Load from Lutris config"),
            tr("This replaces the gamescope flags, env vars and lutris-game-tune "
            "settings currently in DRSTool with whatever is in this game's YAML.\n\n"
            "Save a profile first if you want to keep the current state. Continue?"),
            QMessageBox.Yes | QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        notes: List[str] = []

        # ── Gamescope: native system.* keys + the raw catch-all string ─────────
        if self._gamescope_widget is not None:
            flags: Dict[str, str] = {}
            enabled = bool(sysdict.get("gamescope", False))

            for flag, key in self._FLAG_TO_LUTRIS.items():
                val = sysdict.get(key)
                if val not in (None, ""):
                    flags[flag] = str(val)

            for flag, key in self._FLAG_TO_LUTRIS_BOOL.items():
                if sysdict.get(key):
                    flags[flag] = ""

            for key, (flag_w, flag_h) in self._FLAG_PAIR_TO_LUTRIS.items():
                raw = str(sysdict.get(key, "") or "").strip().lower()
                if not raw:
                    continue
                parts = raw.split("x")
                if len(parts) == 2 and parts[0].strip().isdigit() and parts[1].strip().isdigit():
                    flags[flag_w] = parts[0].strip()
                    flags[flag_h] = parts[1].strip()
                else:
                    notes.append(f"{key}={raw!r} is not a WxH pair — skipped")

            raw_flags = str(sysdict.get("gamescope_flags", "") or "")
            if raw_flags:
                parsed = self._parse_gamescope_flags_string(raw_flags)
                flags.update(parsed)
                known = set(parsed)
                try:
                    tok_flags = {t for t in shlex.split(raw_flags) if t.startswith("-")}
                except ValueError:
                    tok_flags = set()
                table = self._flag_lookup()
                unknown = {t for t in tok_flags
                           if t not in table or table[t].flag not in known}
                if unknown:
                    notes.append("gamescope_flags: unrecognised token(s) dropped: "
                                 + " ".join(sorted(unknown)))

            # prefix_command round-trip: a MangoHud prefix written by a
            # previous sync (alone, or trailing the lutris-game-tune wrapper)
            # comes back as the pseudo-flag.
            if GamescopeFlagsWidget.MANGOHUD_PREFIX in str(
                    sysdict.get("prefix_command", "") or ""):
                flags[GamescopeFlagsWidget.MANGOHUD_KEY] = \
                    GamescopeFlagsWidget.MANGOHUD_PREFIX

            self._gamescope_widget.load_flag_values(enabled, flags)

        # ── Env vars + DRS settings + GPU arch ─────────────────────────
        env_sec = sysdict.get("env") or {}
        if not isinstance(env_sec, dict):
            env_sec = {}
        # DXVK_NVAPI_DRS_SETTINGS / DXVK_NVAPI_GPU_ARCH are DERIVED from the
        # DRS settings grid + arch selector, so they must not land in the env
        # widget (a second, conflicting source of truth). They go to the
        # SettingsManager instead, mirroring what _apply_to_game wrote.
        derived = {"DXVK_NVAPI_DRS_SETTINGS", "DXVK_NVAPI_GPU_ARCH"}
        win = self.window()
        if win is not None and hasattr(win, "_env_widget"):
            vals = {str(k): str(v) for k, v in env_sec.items() if str(k) not in derived}
            win._env_widget.load_values(vals)

        parsed = ParsedLaunch()
        drs_raw = env_sec.get("DXVK_NVAPI_DRS_SETTINGS")
        if drs_raw not in (None, ""):
            _parse_drs_string(str(drs_raw), parsed)
        arch_code: Optional[str] = None
        arch_raw = env_sec.get("DXVK_NVAPI_GPU_ARCH")
        if arch_raw not in (None, ""):
            a = arch_by_code(str(arch_raw).strip().upper())
            if a:
                arch_code = a.code
            else:
                notes.append(f"DXVK_NVAPI_GPU_ARCH={arch_raw!r} is not a known arch — skipped")
        notes.extend(text for sev, text in parsed.notes if sev == "warn")
        self.settings_manager.replace_state(parsed.drs, arch_code)

        # ── lutris-game-tune ───────────────────────────────────────
        prefix_cmd = str(sysdict.get("prefix_command", "") or "")
        lgtune_on = (self._LGTUNE_WRAPPER_PATH in prefix_cmd or self._LGTUNE_SESSION_PATH in prefix_cmd)
        self._chk_lgtune.setChecked(lgtune_on)
        self._lgtune_profile.clear()
        if lgtune_on:
            try:
                parts = shlex.split(prefix_cmd)
            except ValueError:
                parts = prefix_cmd.split()
            if "--profile" in parts:
                idx = parts.index("--profile")
                if idx + 1 < len(parts):
                    self._lgtune_profile.setText(parts[idx + 1])
            if "RUN" in parts or "--nice" in parts:
                idx = parts.index("--nice" if "--nice" in parts else "RUN")
                if idx + 1 < len(parts):
                    try:
                        self._lgtune_nice.setValue(int(parts[idx + 1]))
                    except ValueError:
                        notes.append(f"prefix_command: could not read the nice value "
                                     f"from {prefix_cmd!r}")

        self._update_preview()
        msg = "Loaded from YAML."
        if notes:
            msg += "  " + "  |  ".join(notes)
        self._status_label.setText(msg)

    def _split_gamescope(self, env: Dict[str, str]):
        """Split settings into (system_keys, remaining_env).

        system_keys: {lutris_key: value} — goes into system.*
        remaining_env: {var: value}       — goes into system.env

        `env` here is genuine env vars only (Gamescope's real STEAM_GAMESCOPE_*
        / ENABLE_GAMESCOPE_WSI vars included) — they all pass straight through
        to system.env. Gamescope's CLI flags (resolution, HDR, VRR, ...) come
        from self._gamescope_widget separately and are the only things mapped
        into system.* here.
        """
        system_keys: Dict[str, object] = {}
        remaining: Dict[str, str] = dict(env)
        warnings: List[str] = []

        flags: Dict[str, str] = {}
        gamescope_on = False
        if self._gamescope_widget is not None:
            gamescope_on = self._gamescope_widget.is_enabled()
            flags = self._gamescope_widget.get_flag_values()

        # Master toggle -> Lutris's own native "run this game through
        # gamescope" boolean. Lutris builds the actual gamescope invocation
        # itself from this + the gamescope_* keys below; we never write a
        # raw "gamescope ..." command string into the YAML.
        # Written EITHER WAY. Emitting the key only when the toggle is on made
        # turning gamescope OFF a no-op: the YAML kept its old `gamescope: true`
        # and Lutris went on launching the game through gamescope while the GUI
        # showed it disabled.
        system_keys["gamescope"] = bool(gamescope_on)

        # Flags consumed by an explicit native-key mapping below — anything
        # left over falls through to the gamescope_flags catch-all string.
        consumed_flags = set(self._FLAG_TO_LUTRIS) | set(self._FLAG_TO_LUTRIS_BOOL)
        for flag_w, flag_h in self._FLAG_PAIR_TO_LUTRIS.values():
            consumed_flags.add(flag_w)
            consumed_flags.add(flag_h)

        # Single → single string mappings
        for flag, lutris_key in self._FLAG_TO_LUTRIS.items():
            if flag in flags and flags[flag]:
                system_keys[lutris_key] = str(flags[flag])

        # Single → single bool mappings. Absent = explicit False, not "skip":
        # a skipped key left the previous `gamescope_hdr: true` in place, so
        # unchecking the box in the GUI changed nothing on disk.
        for flag, lutris_key in self._FLAG_TO_LUTRIS_BOOL.items():
            if gamescope_on:
                system_keys[lutris_key] = flag in flags

        # Pair → "WxH" string mappings.
        # A Lutris resolution key is a single "WxH" string, so it needs BOTH
        # halves. The old code silently skipped the key whenever either half
        # was missing or unparseable — which is why filling in only the width
        # (or clearing only the height) appeared to "not take": the stale
        # WxH already in the YAML simply survived untouched. Now a partial
        # pair is surfaced as a warning, and the key is still emitted as a
        # removal so the file never disagrees with the GUI.
        for lutris_key, (flag_w, flag_h) in self._FLAG_PAIR_TO_LUTRIS.items():
            w_raw = str(flags.get(flag_w, "")).strip()
            h_raw = str(flags.get(flag_h, "")).strip()
            if not gamescope_on:
                continue
            if not w_raw and not h_raw:
                continue                      # deliberately unset → managed removal
            try:
                w_int, h_int = int(w_raw), int(h_raw)
            except (ValueError, TypeError):
                warnings.append(
                    tr("{value_1}: needs both {value_2} and {value_3} (got {value_4}) — key will be removed "
                       "instead of written").format(
                        value_1=lutris_key, value_2=flag_w, value_3=flag_h,
                        value_4=f"{flag_w}={w_raw or '—'}, {flag_h}={h_raw or '—'}")
                )
                continue
            if w_int > 0 and h_int > 0:
                system_keys[lutris_key] = f"{w_int}x{h_int}"
            else:
                warnings.append(
                    tr("{value_1}: {value_2} must both be > 0 (got {value_3}) — key will be removed "
                       "instead of written").format(
                        value_1=lutris_key, value_2=f"{flag_w}/{flag_h}", value_3=f"{w_int}x{h_int}")
                )

        # Everything else currently set (--filter, --scaler, --adaptive-sync,
        # --rt, --nested-unfocused-refresh, ...) has no native Lutris key —
        # pack it into one raw CLI-flag string, e.g.:
        #   gamescope_flags: --scaler integer --filter nearest --adaptive-sync --rt
        if gamescope_on:
            leftover_parts: List[str] = []
            for gf in GAMESCOPE_FLAGS:
                flag = gf.flag
                if flag in consumed_flags or flag not in flags:
                    continue
                val = flags[flag]
                leftover_parts.append(flag if val == "" else f"{flag} {shlex.quote(val)}")
            if leftover_parts:
                system_keys["gamescope_flags"] = " ".join(leftover_parts)

        # MangoHud. Lutris builds the gamescope invocation itself, so there is
        # no '--' here to hang the prefix off — its equivalent is
        # system.prefix_command, which Lutris puts in front of the game's
        # execution command (i.e. exactly where `-- mangohud --dlsym` would
        # have landed in a hand-written command line).
        mangohud_on = (self._gamescope_widget is not None
                       and self._gamescope_widget.mangohud_enabled())

        # lutris-game-tune wiring — written straight into system.* like
        # everything else here; no separate confirmation prompt.
        if self._chk_lgtune.isChecked():
            nice = self._lgtune_nice.value()
            polkit = " --polkit" if lgtune_mode() == "polkit" else ""
            profile = self._lgtune_profile.text().strip()
            profile_arg = f" --profile {shlex.quote(profile)}" if profile else ""
            prefix = f"{self._LGTUNE_SESSION_PATH}{polkit} --nice {nice}{profile_arg} --"
            if not self._lgtune_available():
                warnings.append(lgtune_install_error(self._LGTUNE_SESSION_PATH, self._LGTUNE_WRAPPER_PATH))
            if not valid_lgtune_profile(profile):
                warnings.append(tr("Invalid or missing Game Tune profile."))
            if mangohud_on:
                prefix += f" {GamescopeFlagsWidget.MANGOHUD_PREFIX}"
            system_keys["prefix_command"] = prefix
        elif mangohud_on:
            system_keys["prefix_command"] = GamescopeFlagsWidget.MANGOHUD_PREFIX

        return system_keys, remaining, warnings

    def showEvent(self, ev):               # noqa: N802
        super().showEvent(ev)
        if getattr(self, "_preview_stale", False):
            self._update_preview()

    def _update_preview(self):
        # Connected to every DRS / env / gamescope edit, and each run parses the
        # YAML three times + dumps it. Skip while the tab is hidden; showEvent
        # catches up. Without PyYAML the widget has no preview/buttons at all,
        # and every env/gamescope edit used to raise AttributeError here.
        if not _HAVE_YAML:
            return
        if not self.isVisible():
            self._preview_stale = True
            return
        self._preview_stale = False
        # Read-back only needs a parsed file, not a configured GUI.
        self._import_btn.setEnabled(self._current_yaml_text is not None)
        if not self._games or self._current_yaml_text is None:
            self._preview.clear()
            self._apply_btn.setEnabled(False)
            return

        all_env = self._collect_all_env()
        system_keys, env_vars, warnings = self._split_gamescope(all_env)
        index = self._game_combo.currentIndex()
        if index < 0 or index >= len(self._games):
            self._apply_btn.setEnabled(False)
            return
        if not system_keys and not env_vars and not any(self._owned(self._games[index].path).values()):
            self._preview.setPlainText(tr("(Nothing configured yet — no owned values to remove.)"))
            self._apply_btn.setEnabled(False)
            return

        try:
            new_text, sys_changed, env_changed, sys_removed, env_removed = self._merge_yaml(
                self._current_yaml_text, system_keys, env_vars,
                self._owned(self._games[index].path)
            )
        except ForeignPrefixError as e:
            self._preview.setPlainText(f"⚠ {e}")
            self._apply_btn.setEnabled(False)
            return
        except Exception as e:
            self._preview.setPlainText(tr("(Could not parse this game's YAML: {value_1})").format(value_1=e))
            self._apply_btn.setEnabled(False)
            return

        lines = []
        if warnings:
            lines.append("# ⚠ " + tr("incomplete input — these keys cannot be written:"))
            for w in warnings:
                lines.append(f"#   {w}")
            lines.append("")
        if sys_removed:
            lines.append("# " + tr("{value_1} stale key(s) REMOVED from system.*:").format(value_1=len(sys_removed)))
            for k in sorted(sys_removed):
                lines.append(f"#   - {k}")
            lines.append("")
        if env_removed:
            lines.append("# " + tr("{value_1} stale var(s) REMOVED from system.env:").format(value_1=len(env_removed)))
            for k in sorted(env_removed):
                lines.append(f"#   - {k}")
            lines.append("")
        # Advisory only. A variable that looks like one of ours but isn't in
        # the catalogue is almost always a typo or a flag that was dropped
        # upstream (FLM_VERBOSE, for instance, is read by nothing). It is NOT
        # deleted: DRSTool only removes what it can positively identify as its
        # own, so an unknown name is left for the user to judge.
        unknown = self._unrecognised_env_vars()
        if unknown:
            lines.append("# " + tr("{value_1} unrecognised var(s) left untouched (typo, or dropped upstream?):").format(
                value_1=len(unknown)))
            for k in sorted(unknown):
                lines.append(f"#   ? {k}")
            lines.append("")
        if sys_changed:
            lines.append("# " + tr("{value_1} key(s) → system.* (Lutris native):").format(value_1=len(sys_changed)))
            for k in sorted(sys_changed):
                lines.append(f"#   {k}: {system_keys[k]!r}")
        if env_changed:
            if lines:
                lines.append("")
            lines.append("# " + tr("{value_1} key(s) → system.env:").format(value_1=len(env_changed)))
            for k in sorted(env_changed):
                lines.append(f"#   {k}={env_vars[k]!r}")
        lines.append("")
        lines.append(tr("─── resulting system section ───"))
        try:
            data = yaml.load(new_text, Loader=_YAML_LOADER) or {}
            sys_sec = data.get("system") or {}
            for k in sorted(sys_sec):
                if k == "env":
                    continue
                lines.append(f"  {k}: {sys_sec[k]!r}")
            env_sec = sys_sec.get("env") or {}
            if env_sec:
                lines.append("  env:")
                for k in sorted(env_sec):
                    lines.append(f"    {k}: {env_sec[k]!r}")
        except Exception:
            _log.debug("ignored error", exc_info=True)
        self._preview.setPlainText("\n".join(lines))
        self._apply_btn.setEnabled(True)

    # ── Merge / write ─────────────────────────────────────────────────────────

    @classmethod
    def _merge_yaml(cls, original_text: str, system_keys: Dict[str, object],
                    env_vars: Dict[str, str], owned: Optional[dict] = None):
        """Non-destructive Lutris merge; see the Qt-free core implementation."""
        proposed = system_keys.get("prefix_command")
        if proposed and cls._LGTUNE_SESSION_PATH in str(proposed):
            data = yaml.load(original_text, Loader=_YAML_LOADER) or {}
            existing = (data.get("system") or {}).get("prefix_command") or ""
            if existing and existing != proposed:
                known_session = re.fullmatch(
                    re.escape(cls._LGTUNE_SESSION_PATH) + r"(?: --polkit)? --nice -[0-9]+"
                    r"(?: --profile [A-Za-z0-9][A-Za-z0-9._-]{0,63})? --"
                    r"(?: " + re.escape(GamescopeFlagsWidget.MANGOHUD_PREFIX) + r")?", str(existing))
                known_legacy = re.fullmatch(re.escape(cls._LGTUNE_WRAPPER_PATH) +
                                            r" RUN(?: -[0-9]+)?(?: --)?", str(existing))
                if not (known_session or known_legacy or existing == GamescopeFlagsWidget.MANGOHUD_PREFIX):
                    raise ForeignPrefixError(tr("Custom command prefix preserved; remove or integrate it explicitly before enabling Game Tune."))
        return merge_lutris_yaml(original_text, system_keys, env_vars, owned)

    @staticmethod
    def _ownership_path(target: Path) -> Path:
        state = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state')
        digest = hashlib.sha256(str(target.resolve()).encode('utf-8')).hexdigest()
        return state / 'drstool' / 'lutris-ownership' / (digest + '.json')

    @classmethod
    def _owned(cls, target: Path) -> dict:
        try:
            state = json.loads(cls._ownership_path(target).read_text(encoding='utf-8'))
            if state.get('target') == str(target.resolve()):
                return {'system': state.get('system', {}), 'env': state.get('env', {})}
        except (OSError, ValueError, AttributeError):
            pass
        return {'system': {}, 'env': {}}

    @classmethod
    def _save_owned(cls, target: Path, system: dict, env: dict, old: dict,
                    sys_changed: set, env_changed: set) -> None:
        # Identical values initially written by a user must NOT become ours.
        owners = {'target': str(target.resolve()),
                  'system': {k: v for k, v in system.items()
                             if k in old.get('system', {}) or k in sys_changed},
                  'env': {k: str(v) for k, v in env.items()
                          if k in old.get('env', {}) or k in env_changed}}
        atomic_write_json(cls._ownership_path(target), owners)

    _BACKUP_KEEP = 20

    @classmethod
    def _prune_backups(cls, target: Path):
        """Keep only the newest few timestamped .bak files of this game."""
        try:
            olds = sorted(target.parent.glob(glob.escape(target.name) + ".*.bak"))
            for p in olds[:-cls._BACKUP_KEEP]:
                p.unlink(missing_ok=True)
        except OSError:
            pass

    def _lgtune_available(self) -> bool:
        return not lgtune_install_error(self._LGTUNE_SESSION_PATH, self._LGTUNE_WRAPPER_PATH)

    def _apply_to_game(self, *_, confirm: bool = True, expected_text: str | None = None) -> bool:
        """True when the file was written or already matched; False on any failure/abort
        (the CLI reports its exit status from this, not from the status label)."""
        index = self._game_combo.currentIndex()
        if not (0 <= index < len(self._games)):
            return False
        entry = self._games[index]
        if self._chk_lgtune.isChecked() and not self._lgtune_available():
            self._status_label.setText(lgtune_install_error(self._LGTUNE_SESSION_PATH, self._LGTUNE_WRAPPER_PATH))
            return False
        if self._chk_lgtune.isChecked() and not valid_lgtune_profile(self._lgtune_profile.text().strip()):
            self._status_label.setText(tr("Invalid or missing Game Tune profile."))
            return False
        all_env = self._collect_all_env()
        system_keys, env_vars, warnings = self._split_gamescope(all_env)

        try:
            with open(entry.path, "r", encoding="utf-8") as f:
                original_text = f.read()
            if expected_text is not None and original_text != expected_text:
                self._status_label.setText(tr("Lutris config changed after preview. Preview it again."))
                return False
            ownership = self._owned(entry.path)
            new_text, sys_changed, env_changed, sys_removed, env_removed = self._merge_yaml(
                original_text, system_keys, env_vars, ownership
            )
        except Exception as e:
            QMessageBox.critical(self, tr("Merge failed"), tr('Could not merge: {value_1}').format(value_1=e))
            return False

        # A removal-only round is still a real change. The old guard bailed
        # out whenever nothing was being WRITTEN, so clearing a control in
        # the GUI could never propagate to disk.
        total = (len(sys_changed) + len(env_changed)
                 + len(sys_removed) + len(env_removed))
        if total == 0:
            self._status_label.setText(tr("Nothing to write — file already matches the GUI."))
            self.applied.emit(self._target(entry))
            return True
        sys_line = "\n  • " + tr("{value_1} key(s) into system.*").format(value_1=len(sys_changed)) if sys_changed else ""
        env_line = "\n  • " + tr("{value_1} var(s) into system.env").format(value_1=len(env_changed)) if env_changed else ""
        del_line = ("\n  • " + tr("{value_1} stale key(s) removed from system.*: ").format(value_1=len(sys_removed))
                    + ", ".join(sorted(sys_removed))) if sys_removed else ""
        envdel_line = ("\n  • " + tr("{value_1} stale var(s) removed from system.env: ").format(value_1=len(env_removed))
                       + ", ".join(sorted(env_removed))) if env_removed else ""
        warn_line = ("\n\n⚠ " + "\n⚠ ".join(warnings)) if warnings else ""
        reply = QMessageBox.Yes if not confirm else QMessageBox.question(
            self, tr("Write Lutris config"),
            tr('Write {value_1} change(s) into:\n{value_2}{value_3}{value_4}{value_5}{value_6}{value_7}\n\nA timestamped backup will be created first.').format(value_1=total,
               value_2=entry.path,
               value_3=sys_line,
               value_4=env_line,
               value_5=del_line,
               value_6=envdel_line,
               value_7=warn_line),
            QMessageBox.Yes | QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return False

        # Lutris (or the user) may have touched the file while the dialog was
        # open; merging into stale text would silently overwrite that change.
        try:
            with open(entry.path, "r", encoding="utf-8") as f:
                fresh = f.read()
        except Exception as e:
            QMessageBox.critical(self, tr("Write failed"), tr('Could not re-read {value_1}: {value_2}').format(value_1=entry.path,
                                                              value_2=e))
            return False
        if fresh != original_text:
            self._current_yaml_text = fresh
            self._update_preview()
            QMessageBox.warning(
                self, tr("File changed on disk"),
                tr('{value_1} was modified while the confirmation dialog was open.\nNothing was written. The preview has been refreshed — review it and apply again.').format(value_1=entry.path.name))
            return False

        try:
            # Resolve symlinks first: os.replace() on the link itself would
            # swap the symlink for a regular file.
            target = Path(os.path.realpath(entry.path))
            # Microseconds: two writes in the same second used to reuse one
            # name, so the second copy2 overwrote the backup of the original.
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            backup_path = target.with_name(f"{target.name}.{stamp}.bak")
            shutil.copy2(target, backup_path)
            _PENDING_BAKS.append((target, backup_path, time.monotonic()))
            fd, tmp_name = tempfile.mkstemp(dir=str(target.parent),
                                            prefix=f".{target.name}.", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(new_text)
                    f.flush()
                    os.fsync(f.fileno())
                shutil.copymode(target, tmp_name)   # mkstemp is 0600; keep the original mode
                os.replace(tmp_name, target)
            except BaseException:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
            self._prune_backups(target)
            try:
                self._save_owned(target, system_keys, env_vars, ownership, sys_changed, env_changed)
            except OSError as ex:
                # The YAML write succeeded; a sidecar failure must be
                # reported accurately and not misrepresented as a failed save.
                QMessageBox.warning(self, tr('Ownership record unavailable'),
                                    tr('Lutris YAML was updated, but DRSTool could not save its ownership record: {value_1}\nFuture updates will preserve untracked values rather than delete them.').format(value_1=ex))
        except Exception as e:
            QMessageBox.critical(self, tr("Write failed"), tr('Could not write {value_1}: {value_2}').format(value_1=entry.path,
                                                              value_2=e))
            return False

        self._current_yaml_text = new_text
        w = self.window()
        if hasattr(w, "_ext_mark_lutris"):
            w._ext_mark_lutris()
        self._status_label.setText(
            tr('Wrote {value_1} change(s) to {value_2}  (backup: {value_3})').format(value_1=total,
               value_2=entry.path.name,
               value_3=backup_path.name)
        )
        self._update_preview()
        offer_undo(f"Wrote {total} change(s) to {entry.path.name}")
        self.applied.emit(self._target(entry))
        return True

    @staticmethod
    def _target(entry: "LutrisGameEntry") -> dict:
        return {"kind": "lutris", "key": entry.path.stem, "path": str(entry.path), "title": entry.game_name}

    def apply_target(self, target: dict) -> tuple:
        """Select the game YAML a link points to and write without asking. -> (ok, message)"""
        path = Path(target.get("path") or "")
        if not path.is_file():
            return False, f"{path} no longer exists"

        def find():
            return next((i for i, g in enumerate(self._games) if g.path == path), -1)
        i = find()
        if i < 0:                                   # the game lives in another Lutris folder
            self._games_dir = path.parent
            self._path_label.setText(str(self._games_dir))
            self._scan_games()
            i = find()
        if i < 0:
            return False, f"{path.name} could not be read"
        self._game_combo.blockSignals(True)
        self._game_combo.setCurrentIndex(i)
        self._game_combo.blockSignals(False)
        self._on_game_selected(i)
        ok = self._apply_to_game(confirm=False)
        return ok, self._status_label.text()
