"""Output bar: command / environment preview with copy and apply actions."""

from typing import Dict, Optional, TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu, QMessageBox, QPushButton,
    QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from drstool_core.change_plan import plan as profile_change_plan, render as render_profile_changes
from drstool_core.risk import risk_level

from .base import APP_TITLE
from .i18n import tr
from .launch_line import build_launch_line
from .settings_manager import SettingsManager
from .icons import set_icon
from .theme import btn_ss, caption, HINT_SS, T
from .widgets import ElidedLabel

if TYPE_CHECKING:
    from .env_widgets import EnvVarsWidget
    from .gamescope import GamescopeFlagsWidget


# ============================================================================
# Output Bar - Modern Layout
# ============================================================================

class OutputBarWidget(QWidget):
    """
    The generated launch string, always visible below the editor.
    One row per output (GPU arch + DRS string, env vars, gamescope while it is on),
    each value elided to the available width and click-to-copy. The chevron folds the
    rows away; the summary and the Copy / Save / Reset actions stay.
    """

    def __init__(self, settings_manager: SettingsManager, parent=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self._env_widget: Optional['EnvVarsWidget'] = None  # set after construction
        self._gamescope_widget: Optional['GamescopeFlagsWidget'] = None  # set after construction
        self._dirty = False

        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setObjectName("outputBar")
        self.setStyleSheet(f"#outputBar {{ background:{T['bg']}; border-top:1px solid {T['border']}; }}")

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 8, 16, 10)
        root.setSpacing(8)

        # ── Header: fold button + live summary + actions ─────────────────
        head = QHBoxLayout()
        head.setSpacing(6)
        self._fold_btn = QToolButton()
        self._fold_btn.setStyleSheet(btn_ss("ghost", "sm") + "QToolButton{padding:3px;}")
        self._fold_btn.setFocusPolicy(Qt.TabFocus)
        self._fold_btn.setCursor(Qt.PointingHandCursor)
        self._fold_btn.clicked.connect(lambda: self.set_folded(not self._folded))
        head.addWidget(self._fold_btn)
        head.addWidget(caption(tr("Launch string"), T["text"]))
        self._summary = QLabel("")
        self._summary.setStyleSheet(HINT_SS)
        head.addSpacing(6)
        head.addWidget(self._summary)
        head.addStretch(1)

        self._btn_ss_primary = btn_ss("primary")
        self._btn_ss_quiet = btn_ss("default")
        self._btn_ss_dirty = btn_ss("warn")

        reset_btn = QPushButton(tr("Reset"))
        reset_btn.setStyleSheet(btn_ss("ghost"))
        reset_btn.setToolTip(tr("Clear every DRS setting, the GPU arch, env vars and gamescope flags"))
        reset_btn.clicked.connect(self._reset_all)

        self._save_profile_btn = QPushButton(tr("Save"))
        self._save_profile_btn.setStyleSheet(self._btn_ss_quiet)
        self._save_profile_btn.setEnabled(False)
        self._save_profile_btn.clicked.connect(self._save_to_profile)

        steam_btn = QPushButton(tr("Steam line"))
        steam_btn.setStyleSheet(self._btn_ss_quiet)
        steam_btn.setToolTip(tr("Copy  env … gamescope … -- %command%  for Steam's launch options"))
        steam_btn.clicked.connect(self._copy_steam_env)

        copy_btn = QPushButton(tr("Copy all"))
        copy_btn.setToolTip(tr("Copy the full launch string  (Ctrl+Shift+C)"))
        copy_btn.setStyleSheet(self._btn_ss_primary)
        menu = QMenu(copy_btn)
        act_plain = QAction(tr("Copy as shell environment"), menu)
        act_plain.triggered.connect(lambda: self._copy_all(steam=False))
        act_steam = QAction(tr("Copy as Steam launch options  (… %command%)"), menu)
        act_steam.triggered.connect(lambda: self._copy_all(steam=True))
        menu.addAction(act_plain)
        menu.addAction(act_steam)
        menu.addSeparator()
        act_imp = QAction(tr("Import a launch line…  (Ctrl+Shift+V)"), menu)
        act_imp.triggered.connect(lambda: self._call_win("open_import_dialog"))
        act_exp = QAction(tr("Explain the current launch line…"), menu)
        act_exp.triggered.connect(lambda: self._call_win("open_explain_dialog"))
        menu.addAction(act_imp)
        menu.addAction(act_exp)
        menu.addSeparator()
        act_share = QAction(tr("Copy share code (DRSTOOL1:…)"), menu)
        act_share.setToolTip(tr("The whole configuration as one line of text — paste it in a chat or forum"))
        act_share.triggered.connect(lambda: self._call_win("copy_share_code"))
        menu.addAction(act_share)
        more_btn = QToolButton()
        more_btn.setToolTip(tr("More ways to copy, import and explain"))
        more_btn.setAccessibleName(more_btn.toolTip())
        more_btn.setPopupMode(QToolButton.InstantPopup)
        more_btn.setStyleSheet(self._btn_ss_quiet + "QToolButton{padding:3px 7px;}")
        set_icon(more_btn, "chevron-down", T["text2"], 14)
        more_btn.setMenu(menu)
        copy_btn.clicked.connect(lambda: self._copy_all(steam=False))

        for b in (reset_btn, self._save_profile_btn, steam_btn, copy_btn, more_btn):
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(30)
            head.addWidget(b)
        root.addLayout(head)

        # ── One labelled row per output ──────────────────────────────────
        console = self._console = QFrame()
        console.setObjectName("launchConsole")
        console.setStyleSheet(f"#launchConsole {{ background:{T['sunken']}; border:1px solid {T['border']};"
                              " border-radius:8px; }")
        grid = QGridLayout(console)
        grid.setContentsMargins(12, 6, 8, 6)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(0)

        def tag(text, tip):
            k = QLabel(text)
            k.setToolTip(tip)
            k.setStyleSheet(HINT_SS)
            return k

        def val():
            v = ElidedLabel()
            v.setFixedHeight(24)
            v.copied.connect(lambda _t: self._show_feedback("Copied"))
            return v

        grid.addWidget(tag("GPU", "DXVK_NVAPI_GPU_ARCH"), 0, 0)
        self._arch_value = val()
        self._arch_value.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._arch_value.setFixedWidth(104)
        self._settings_value = val()
        arch_row = QHBoxLayout()
        arch_row.setSpacing(10)
        arch_row.addWidget(self._arch_value)
        arch_row.addWidget(tag("DRS", "DXVK_NVAPI_DRS_SETTINGS"))
        arch_row.addWidget(self._settings_value, 1)
        grid.addLayout(arch_row, 0, 1)
        grid.addWidget(tag(tr("Environment"), tr("Environment variables")), 1, 0)
        self._env_value = val()
        grid.addWidget(self._env_value, 1, 1)
        self._gamescope_tag = tag("Gamescope", "gamescope … --")
        grid.addWidget(self._gamescope_tag, 2, 0)
        self._gamescope_value = val()
        grid.addWidget(self._gamescope_value, 2, 1)
        grid.setColumnStretch(1, 1)
        root.addWidget(console)
        self._folded = False
        self.set_folded(False)

        self.settings_manager.settings_changed.connect(self._update)
        self.settings_manager.arch_changed.connect(self._update)
        self.settings_manager.profile_loaded.connect(self._on_profile_loaded)
        self.settings_manager.profiles_changed.connect(self._update)
        self._update()

    def set_dirty(self, dirty: bool):
        self._dirty = dirty
        self._update()

    def set_folded(self, on: bool):
        self._folded = on
        self._console.setVisible(not on)
        set_icon(self._fold_btn, "chevron-up" if on else "chevron-down", T["muted"], 16)
        self._fold_btn.setToolTip(tr("Show the launch string") if on else tr("Hide the launch string"))
        self._fold_btn.setAccessibleName(self._fold_btn.toolTip())

    def is_folded(self) -> bool:
        return self._folded

    @staticmethod
    def _set_value(lab: ElidedLabel, text: str, empty: str):
        lab.setText(text or empty)
        # setStyleSheet() re-polishes the label; this runs on every edit,
        # so only touch it when the empty/filled state actually flips.
        if lab.property("_empty_ss") == (not text):
            return
        lab.setProperty("_empty_ss", not text)
        lab.setStyleSheet(
            f"QLabel{{ background:transparent; padding:2px 6px; color:{T['text'] if text else T['faint']};"
            f" font-family:{T['mono']}; font-size:12px; border-radius:4px; }}"
            f"QLabel:hover{{ background:{T['raised']}; }}")

    def _update(self):
        arch = self.settings_manager.get_arch()
        self._set_value(self._arch_value, arch.code if arch else "", tr("not set"))
        self._set_value(self._settings_value, self.settings_manager.get_settings_string(), tr("none"))
        # Row 2: env vars string
        self._set_value(self._env_value, self._env_widget.get_env_string() if self._env_widget is not None else "",
                        tr("none"))
        # Row 3: gamescope command (CLI flags, ends in '--' — no %command%
        # or launcher assumed; the person appends their own launch command)
        gs = self._gamescope_widget is not None and self._gamescope_widget.is_enabled()
        self._set_value(self._gamescope_value, self._gamescope_widget.build_command() if gs else "", tr("disabled"))
        self._gamescope_tag.setVisible(gs)
        self._gamescope_value.setVisible(gs)

        n_env = len(self._env_widget.get_env_dict()) if self._env_widget is not None else 0
        self._summary.setText(
            tr("{drs} DRS  ·  {env} variables").format(drs=len(self.settings_manager.get_settings_list()), env=n_env)
            + ("  ·  gamescope" if gs else ""))

        current = self.settings_manager.get_current_profile()
        self._save_profile_btn.setEnabled(current is not None)
        dirty = bool(current) and self._dirty
        self._save_profile_btn.setText(tr("Save •") if dirty else tr("Save"))
        self._save_profile_btn.setStyleSheet(self._btn_ss_dirty if dirty else self._btn_ss_quiet)
        if current:
            self._save_profile_btn.setToolTip(
                tr('Save to profile "{value_1}"  (Ctrl+S)').format(value_1=current)
                + (tr("\nThere are unsaved changes.") if dirty else ""))
        else:
            self._save_profile_btn.setToolTip(
                tr("Load or create a profile in the Profiles tab first"))

    def _on_profile_loaded(self, name):
        self._update()

    def build_launch_string(self, steam: bool = False) -> str:
        if self._env_widget is not None:
            text = self._env_widget.get_full_combined_string()
        else:
            text = self.settings_manager.get_full_env_string()
        if self._gamescope_widget is not None and self._gamescope_widget.is_enabled():
            gs_str = self._gamescope_widget.build_command()
            if gs_str:
                text = f"{text} {gs_str}" if text else gs_str
        if steam:
            # gamescope's command already ends in "--" (plus mangohud if
            # enabled), so %command% slots straight in after it.
            text = f"{text} %command%" if text else "%command%"
        return text

    def _copy_all(self, steam: bool = False):
        self._commit_pending_edit()
        text = self.build_launch_string(steam)
        if text and text != "%command%":
            QApplication.clipboard().setText(text)
            self._show_feedback("Copied Steam launch options" if steam else "Copied launch string")
        else:
            self._show_feedback("Nothing to copy yet", "warn")

    def _copy_steam_env(self):
        win = self.window()
        if not hasattr(win, "collect_launch_payload"):
            return self._copy_all(steam=True)
        self._commit_pending_edit()
        p = win.collect_launch_payload()
        if not p["env"] and not p["gs_cmd"]:
            self._show_feedback("Nothing to copy yet", "warn")
            return
        QApplication.clipboard().setText(build_launch_line(p, "%command%", True))
        self._show_feedback("Copied: env … gamescope … -- %command%")

    def _commit_pending_edit(self):
        editor = getattr(self.window(), "_env_editor", None)
        if editor is not None:
            editor.commit_pending_edit()

    def _save_to_profile(self):
        self._commit_pending_edit()
        current = self.settings_manager.get_current_profile()
        if current:
            env_vars = self._env_widget.get_env_dict() if self._env_widget else {}
            gs_enabled = False
            gs_flags: Dict[str, str] = {}
            if self._gamescope_widget is not None:
                gs_enabled = self._gamescope_widget.is_enabled()
                gs_flags = self._gamescope_widget.get_flag_values()
            proposed = {
                "settings": self.settings_manager.get_settings_list(),
                "arch": self.settings_manager.get_arch().code if self.settings_manager.get_arch() else None,
                "env_vars": env_vars,
                "gamescope_enabled": gs_enabled,
                "gamescope_flags": gs_flags,
            }
            saved = self.settings_manager.get_profile(current)
            if isinstance(saved, dict):
                changes = profile_change_plan(saved, proposed)
                if changes:
                    risk = risk_level(env_vars)
                    text = (f"Profile: {current}\nChanges: {len(changes)}\n"
                            f"Configuration risk: {risk} (advisory only)\n\n"
                            + render_profile_changes(changes))
                    dialog = QMessageBox(self)
                    dialog.setWindowTitle(tr("Review profile changes"))
                    dialog.setText(tr("Review the changes before overwriting the saved profile."))
                    dialog.setDetailedText(text)
                    dialog.setStandardButtons(QMessageBox.Save | QMessageBox.Cancel)
                    dialog.setDefaultButton(QMessageBox.Cancel)
                    if dialog.exec() != QMessageBox.Save:
                        return
            if self.settings_manager.save_profile(
                    current, env_vars, gamescope_enabled=gs_enabled,
                    gamescope_flags=gs_flags):
                self._show_feedback(tr("Saved to: {path}").format(path=current))
            else:
                self._show_feedback(tr("Save failed: {path} (see error message)").format(path=current))

    def _reset_all(self):
        reply = QMessageBox.question(
            self,
            tr("Reset All Settings"),
            tr("Do you want to reset all settings to default?\n\n"
            "This will remove all configured settings, clear GPU architecture "
            "selection, and clear all DXVK/VKD3D-Proton env vars.\n\n"
            "(Undo with Ctrl+Z.)"),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if reply == QMessageBox.Yes:
            win = self.window()
            if win is not None and hasattr(win, "_pending_label"):
                win._pending_label = "Reset everything"
            self.settings_manager.reset_everything()
            if win:
                # Clear env widget
                if hasattr(win, '_env_widget'):
                    win._env_widget.reset_all_values()
                # Clear Gamescope CLI-flag builder
                if hasattr(win, '_gamescope'):
                    win._gamescope.reset_all_values()
                # Clear env editor right panel
                if hasattr(win, '_env_editor'):
                    win._env_editor.discard_pending_edit()
                    if win._env_editor._current_ev is not None:       # it still shows the old value
                        win._env_editor.set_var(win._env_editor._current_ev)
                # Reset window title
                win.setWindowTitle(APP_TITLE)
                # Forget remembered right-panel state per tab — otherwise
                # switching tabs after a reset could restore a now-stale
                # editor page index with nothing behind it.
                if hasattr(win, '_tab_right_memory'):
                    win._tab_right_memory = {}
                # Restore the correct right-panel page for whichever tab is
                # currently active.  Simply calling setCurrentIndex(0) (the
                # old behaviour) left the Extra Tools tab (index 3) showing
                # a blank panel because its right-panel page is 4, not 0 —
                # and _switch_tab(3) is never re-called while the user stays
                # on that tab, so the page never got fixed without a
                # restart or profile load.
                if hasattr(win, '_sidebar_stack') and hasattr(win, '_switch_tab'):
                    active = win._sidebar_stack.currentIndex()
                    win._switch_tab(active)
                if hasattr(win, '_populate_settings'):
                    win._populate_settings()
                if hasattr(win, '_populate_arch_list'):
                    win._populate_arch_list()
            self._show_feedback("All settings reset!")

    def _show_feedback(self, msg, kind="ok"):
        self.window().statusBar().showMessage(tr(msg), 2000, kind)

    def _call_win(self, fn: str):
        w = self.window()
        if hasattr(w, fn):
            getattr(w, fn)()
