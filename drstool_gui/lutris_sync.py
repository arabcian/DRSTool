"""Lutris game-config sync (reads and writes a game's YAML)."""

import logging
import time
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from drstool_core import lutris_config as core, run_target
from drstool_core.lutris_config import ForeignPrefixError
from drstool_core.lutris_config_scan import scan_game_configs
from drstool_core.models import GamescopeFlagDef

from .base import _HAVE_YAML, _PENDING_BAKS, _YAML_LOADER, yaml
from .catalog_data import ALL_ENV_VARS, GAMESCOPE_FLAGS
from .flm import FLM_LEGACY_ENV_KEYS
from .gamescope import GamescopeFlagsWidget
from .i18n import tr
from .launch_import import _parse_drs_string, ParsedLaunch
from .live_line import LiveLineCheck, need_profile_text
from .lgtune import lgtune_mode, lgtune_install_error, valid_lgtune_profile
from .lookup import arch_by_code
from .settings_manager import SettingsManager
from .toasts import offer_undo
from .tasks import TASKS, _NAV
from .theme import btn_ss, HINT_SS, LABEL_SS, state_ss, TITLE_SS
from .widgets import _LINEEDIT_QSS, _MONO_BOX_QSS

_log = logging.getLogger(__name__)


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

    # After a successful write: {"kind": "lutris", "key": <yml stem>, "path", "title"}
    applied = Signal(dict)

    _LGTUNE_WRAPPER_PATH = core.LGTUNE_WRAPPER
    _LGTUNE_SESSION_PATH = core.LGTUNE_SESSION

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
        return ({v.name for v in ALL_ENV_VARS} | set(core.DERIVED_ENV)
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
        header.setStyleSheet(TITLE_SS)
        layout.addWidget(header)

        if not _HAVE_YAML:
            warn = QLabel(
                tr("PyYAML not found (import yaml failed). Install it "
                "(pip install pyyaml / your distro's python-yaml package) "
                "to enable Lutris sync.")
            )
            warn.setWordWrap(True)
            warn.setStyleSheet(state_ss(False))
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
        desc.setStyleSheet(HINT_SS)
        layout.addWidget(desc)

        # ── Games folder + rescan ─────────────────────────────────────────────
        scan_row = QHBoxLayout()
        scan_row.setSpacing(4)
        self._path_label = QLineEdit()
        self._path_label.setReadOnly(True)
        self._path_label.setStyleSheet(_LINEEDIT_QSS)
        scan_row.addWidget(self._path_label, stretch=1)
        browse_btn = QPushButton(tr("Browse…"))
        browse_btn.clicked.connect(self._browse_games_dir)
        rescan_btn = QPushButton(tr("Rescan"))
        rescan_btn.clicked.connect(self._scan_games)
        scan_row.addWidget(browse_btn)
        scan_row.addWidget(rescan_btn)
        layout.addLayout(scan_row)

        self._games_dir: Path = self._default_games_dir()
        self._path_label.setText(str(self._games_dir))

        # ── Game picker ───────────────────────────────────────────────────────
        self._game_combo = QComboBox()
        self._game_combo.currentIndexChanged.connect(self._on_game_selected)
        layout.addWidget(self._game_combo)

        # ── Lutris Game Tune (PRE/POST/RUN wrapper commands) ──────────────────
        # Everything DRSTool currently has configured (DRS settings + all
        # env vars from whichever tabs/profile are active) is always synced —
        # there's no opt-out here anymore. This box only holds the handful of
        # settings that aren't already tracked elsewhere in the GUI.
        # Explicit indicator styling — the default Qt checkbox indicator is
        # nearly invisible against this dark theme, so give it a real
        # border + a bright checked state.
        lgtune_group = QGroupBox(tr("Lutris Game Tune"))
        lgtune_layout = QVBoxLayout(lgtune_group)
        lgtune_layout.setSpacing(10)

        self._chk_lgtune = QCheckBox(
            tr("Wire Lutris Game Tune (per-launch supervisor)")
        )
        lgtune_layout.addWidget(self._chk_lgtune)

        nice_row = QHBoxLayout()
        nice_row.setSpacing(6)
        nice_lbl = QLabel(tr("RUN nice value:"))
        nice_lbl.setStyleSheet(LABEL_SS)
        self._lgtune_nice = QSpinBox()
        self._lgtune_nice.setRange(-20, -1)
        self._lgtune_nice.setValue(-10)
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
        lgtune_note.setStyleSheet(HINT_SS)
        lgtune_layout.addWidget(lgtune_note)

        layout.addWidget(lgtune_group)
        self._live = LiveLineCheck()
        layout.addWidget(self._live)
        layout.addWidget(self._live.guard)

        # ── Preview ───────────────────────────────────────────────────────────
        self._preview = QPlainTextEdit()
        self._preview.setReadOnly(True)
        self._preview.setStyleSheet(_MONO_BOX_QSS)
        self._preview.setPlaceholderText(tr("Select a game to preview the resulting YAML changes..."))
        layout.addWidget(self._preview, stretch=1)

        # ── Actions ───────────────────────────────────────────────────────────
        btn_row = QHBoxLayout()
        btn_row.setSpacing(4)
        self._apply_btn = QPushButton(tr("Write to Lutris config"))
        self._apply_btn.clicked.connect(self._apply_to_game)
        self._apply_btn.setStyleSheet(btn_ss("primary"))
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
        btn_row.addWidget(self._import_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        self._status_label = QLabel("")
        self._status_label.setWordWrap(True)
        self._status_label.setStyleSheet(HINT_SS)
        layout.addWidget(self._status_label)

        for w in (self._chk_lgtune, self._live, self._live.guard):
            w.stateChanged.connect(self._update_preview)
        self._lgtune_nice.valueChanged.connect(self._update_preview)
        self._lgtune_profile.textChanged.connect(self._update_preview)
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(0)
        self._preview_timer.timeout.connect(self._update_preview)
        self.settings_manager.settings_changed.connect(self.schedule_preview)
        self.settings_manager.arch_changed.connect(self.schedule_preview)

        self._scan_games()

    # ── Discovery ─────────────────────────────────────────────────────────────

    _default_games_dir = staticmethod(core.games_dir)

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
        TASKS.track(worker, 'Lutris: ' + tr('scan'), _NAV('Lutris', 'sync'))
        worker.scanned.connect(self._on_scan_complete)
        worker.finished.connect(self._scan_finished)
        worker.start()

    def scan_now(self):
        """Scan and wait for the result: the headless CLI has no event loop for the thread."""
        self._scan_timer.stop()
        self._scan_again = False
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
        index = self._game_combo.currentIndex()
        selected = self._games[index].path if 0 <= index < len(self._games) else None
        self._games = entries
        self._game_combo.blockSignals(True)
        self._game_combo.clear()
        for game in entries:
            self._game_combo.addItem(f'{game.game_name}  ({game.slug})')
        self._game_combo.blockSignals(False)
        if entries:
            self._status_label.setText(tr('Found {value_1} game config(s) in {value_2}').format(value_1=len(entries),
                                          value_2=self._games_dir))
            # a rescan must not move the write target to another game
            keep = next((i for i, g in enumerate(entries) if g.path == selected), 0)
            self._game_combo.blockSignals(True)
            self._game_combo.setCurrentIndex(keep)
            self._game_combo.blockSignals(False)
            self._on_game_selected(keep)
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
                self._live.blockSignals(True)
                self._live.guard.blockSignals(True)
                self._live.use_for(entry.path, run_target.has_live_command(self._current_yaml_text),
                                   run_target.has_guard(self._current_yaml_text))
                self._live.guard.blockSignals(False)
                self._live.blockSignals(False)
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
        return core.flag_lookup(GAMESCOPE_FLAGS)

    def _unrecognised_env_vars(self) -> set:
        """Vars in the selected file that carry one of our prefixes but are not
        in ALL_ENV_VARS — reported, never removed."""
        if self._current_yaml_text is None:
            return set()
        try:
            return core.unrecognised_env(self._current_yaml_text, self._managed_env_keys())
        except Exception:
            _log.debug("ignored error", exc_info=True)
            return set()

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
            found = core.read_config(self._current_yaml_text, self._flag_lookup())
        except Exception as e:
            QMessageBox.critical(self, tr("Parse failed"), tr('Could not parse YAML: {value_1}').format(value_1=e))
            return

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

        if self._gamescope_widget is not None:
            self._gamescope_widget.load_flag_values(found.gamescope, found.flags)
            notes += found.gamescope_notes

        # The DRS string and the GPU arch go to the SettingsManager, not to the env widget:
        # that would be a second, conflicting source of truth.
        win = self.window()
        if win is not None and hasattr(win, "_env_widget"):
            win._env_widget.load_values(found.env)
        parsed = ParsedLaunch()
        if found.drs:
            _parse_drs_string(found.drs, parsed)
        arch_code: Optional[str] = None
        if found.arch:
            a = arch_by_code(found.arch.strip().upper())
            if a:
                arch_code = a.code
            else:
                notes.append(f"DXVK_NVAPI_GPU_ARCH={found.arch!r} is not a known arch — skipped")
        notes.extend(text for sev, text in parsed.notes if sev == "warn")
        self.settings_manager.replace_state(parsed.drs, arch_code)

        self._chk_lgtune.setChecked(found.tune is not None)
        self._lgtune_profile.setText(found.tune.profile if found.tune else "")
        if found.tune_nice_found:
            self._lgtune_nice.setValue(found.tune.nice)
        notes += found.tune_notes

        self._update_preview()
        msg = tr("Loaded from YAML.")
        if notes:
            msg += "  " + "  |  ".join(notes)
        self._status_label.setText(msg)

    def _split_gamescope(self, env: Dict[str, str]):
        """(system.* keys, system.env variables, warnings) for the current settings."""
        gs = self._gamescope_widget
        index = self._game_combo.currentIndex()
        live = ""
        if self._live.isChecked() and 0 <= index < len(self._games):
            # Lutris does not tell the game's config id to the command, so the line names it.
            live, env, gs = self._live.command(f"lutris:{self._games[index].path.stem}"), {}, None
        tune = None
        if self._chk_lgtune.isChecked():
            tune = core.GameTune(self._lgtune_nice.value(), self._lgtune_profile.text().strip(),
                                 lgtune_mode() == "polkit")
        system, remaining, warnings = core.split_settings(
            env, gamescope=gs is not None and gs.is_enabled(), flags=gs.get_flag_values() if gs is not None else {},
            mangohud=gs is not None and gs.mangohud_enabled(), tune=tune, live=live, flag_defs=GAMESCOPE_FLAGS, tr=tr)
        if tune is not None:
            if not self._lgtune_available():
                warnings.append(lgtune_install_error(self._LGTUNE_SESSION_PATH, self._LGTUNE_WRAPPER_PATH))
            if not valid_lgtune_profile(tune.profile):
                warnings.append(tr("Invalid or missing Game Tune profile."))
        return system, remaining, warnings

    def showEvent(self, ev):               # noqa: N802
        super().showEvent(ev)
        if getattr(self, "_preview_stale", False):
            self._update_preview()

    def schedule_preview(self, *_):
        """Preview once after the current change. Loading a profile emits four change signals, and
        each one used to run the whole YAML merge."""
        if not _HAVE_YAML:                # the page has no preview then
            return
        if self.isVisible():
            self._preview_timer.start()
        else:
            self._preview_stale = True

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
        return core.merge(original_text, system_keys, env_vars, owned, tr=tr)

    _owned = staticmethod(core.owned)

    def _lgtune_available(self) -> bool:
        return not lgtune_install_error(self._LGTUNE_SESSION_PATH, self._LGTUNE_WRAPPER_PATH)

    def _apply_to_game(self, *_, confirm: bool = True, expected_text: str | None = None) -> bool:
        """True when the file was written or already matched; False on any failure/abort
        (the CLI reports its exit status from this, not from the status label)."""
        index = self._game_combo.currentIndex()
        if not (0 <= index < len(self._games)):
            return False
        entry = self._games[index]
        if self._live.isChecked() and not self.settings_manager.get_current_profile():
            self._status_label.setText(need_profile_text())
            return False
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
            todo = core.plan(entry.path, original_text, system_keys, env_vars, tr=tr)
        except Exception as e:
            QMessageBox.critical(self, tr("Merge failed"), tr('Could not merge: {value_1}').format(value_1=e))
            return False

        # A removal-only round is still a real change. The old guard bailed
        # out whenever nothing was being WRITTEN, so clearing a control in
        # the GUI could never propagate to disk.
        total = todo.total
        sys_changed, env_changed, sys_removed, env_removed = (
            todo.sys_changed, todo.env_changed, todo.sys_removed, todo.env_removed)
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
            target, backup_path, owner_error = core.write(todo)
        except core.ConfigChanged:
            self.refresh_yaml_from_disk()
            QMessageBox.warning(
                self, tr("File changed on disk"),
                tr('{value_1} was modified while the confirmation dialog was open.\nNothing was written. The preview has been refreshed — review it and apply again.').format(value_1=entry.path.name))
            return False
        except Exception as e:
            QMessageBox.critical(self, tr("Write failed"), tr('Could not write {value_1}: {value_2}').format(value_1=entry.path,
                                                              value_2=e))
            return False
        _PENDING_BAKS.append((target, backup_path, time.monotonic()))
        if owner_error is not None:
            QMessageBox.warning(self, tr('Ownership record unavailable'),
                                tr('Lutris YAML was updated, but DRSTool could not save its ownership record: {value_1}\nFuture updates will preserve untracked values rather than delete them.').format(value_1=owner_error))

        self._current_yaml_text = todo.text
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

    def _target(self, entry: "LutrisGameEntry") -> dict:
        return {"kind": "lutris", "key": entry.path.stem, "path": str(entry.path), "title": entry.game_name,
                **self._live.mark()}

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
            self.scan_now()                         # the background scan would answer too late
            i = find()
        if i < 0:
            return False, f"{path.name} could not be read"
        self._game_combo.blockSignals(True)
        self._game_combo.setCurrentIndex(i)
        self._game_combo.blockSignals(False)
        self._on_game_selected(i)
        self._live.setChecked(target.get("mode") == "live")
        self._live.guard.setChecked(bool(target.get("guard")))
        ok = self._apply_to_game(confirm=False)
        return ok, self._status_label.text()
