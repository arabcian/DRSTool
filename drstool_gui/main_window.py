"""MainWindow."""

import logging
import time
from pathlib import Path
from typing import Dict, List, Optional, TYPE_CHECKING

from PySide6.QtCore import QEvent, QPoint, QSettings, Qt, QTimer
from PySide6.QtGui import QActionGroup, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLayout, QLineEdit, QListWidget,
    QMainWindow,
    QMenu, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSplitter,
    QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from drstool_core import draft, recipes as recipes_core, support_bundle
from drstool_core.risk import assess_profile, risk_level
from drstool_core.models import GPUArch
from drstool_core.version import VERSION, version_text

from .i18n import tr
from .main_games import GameLinksMixin
from .main_history import HistoryMixin
from .main_items import ItemActionsMixin
from .main_session import SessionMixin
from .app_dialogs import _qbool, _spawn_restart, AppearanceDialog, ShortcutsDialog, THEME_NAMES
from .active_settings import ActiveSettingsDialog, PausedItems
from .arch_widgets import ArchDetailWidget, ArchListWidget
from .changes import ChangeWatcher
from .crash_lab import SEARCH as CRASH_SEARCH, TRIAGE as CRASH_TRIAGE, CrashLabSidebar, CrashLabWidget
from . import base as _base
from .backdrop import Backdrop, HORIZON_HIGH, HORIZON_LOW, HORIZON_MID, icon_pixmap, Stage
from .base import _CORE_ERR, APP_ID, APP_TITLE, ICON_PATH, share_code
from .catalog_data import ALL_ENV_VARS, ALL_SETTINGS, GPU_ARCHS
from .dialogs import PlanDialog
from .dxvk_conf import DxvkConfWidget
from .env_widgets import EnvVarEditorWidget, EnvVarsWidget
from .external_change import ExternalChangeBanner, ExternalChangeWatcher
from .extra_tools import ExtraToolsWidget
from .favorites import FAVS, install_fav_menu
from .game_card import GameCardWidget, GameListWidget
from .full_backup_ui import BackupDialog, ProfileMirror, recover_interrupted as recover_restore
from .gamescope import GamescopeFlagsWidget
from .history import HistoryWidget
from .launch_import import looks_like_launch_text
from .launch_line import build_launch_line
from .launchers import (
    BottlesBackend, HeroicBackend, LauncherSyncWidget, LaunchLineWidget, SteamBackend,
)
from .links import LINKS
from .lint import lint_config, LintIssue
from .lookup import (
    _ENV_BY_NAME, canonical_drs_key, canonical_drs_value, custom_drs_setting, drs_lookup,
    env_def,
)
from .lutris_sync import LutrisSyncWidget
from .motion import FadeStack
from .nip_import import NipImportWidget
from .output_bar import OutputBarWidget
from .palette import CommandPalette
from .profile_io import profile_share_code, unique_profile_name
from .profiles import ProfileManagerWidget
from .perf_trace import GuiPerfTimer
from .recipe_ui import RecipeGallery
from .recipes import all_recipes, recipe_coverage, recipe_plan, recipe_requirement, recipe_text
from .runner_migration_ui import recover_interrupted
from .setting_editor import SettingEditorWidget
from .settings_list import SettingsListWidget
from .settings_manager import SettingsManager
from .state import (
    state_as_profile, UndoTimeline,
)
from .steam_shortcuts_ui import ShortcutWidget, SteamShortcutsWidget
from .sysinfo import drs_unavailable, env_unavailable, SYSHUB
from .tasks import TASKS
from .theme import (
    APPEARANCE, btn_ss, LOOK, pill_ss, SCROLLABLE_CONTROL_QSS, set_frame_zone, set_page_zone, T,
)
from .toasts import _install_toasts, toast, ToastStatusBar
from .tool_ui import ExtraToolsSidebarWidget
from .update_notice import update_mode, UpdateNotifier
from .widgets import _fmt_drs_value, BrandMark, EmptyState, FlowLayout, NavSegment, NavTab

_log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from .recipes import Recipe


class MainWindow(HistoryMixin, SessionMixin, ItemActionsMixin, GameLinksMixin, QMainWindow):
    # Tab indices (sidebar stack pages). Nav order on screen matches.
    TAB_DRS, TAB_ARCH, TAB_ENV, TAB_GAMES, TAB_PROFILES, TAB_TOOLS, TAB_CRASH = range(7)
    # Right-stack pages
    PAGE_EMPTY, PAGE_SETTING, PAGE_ARCH, PAGE_ENV, PAGE_GAMESCOPE, PAGE_TOOLS, PAGE_LUTRIS, PAGE_GAMES, \
        PAGE_CRASH, PAGE_CHANGES = range(10)

    FRAME = 10                                 # margin around the bars and the page in a look

    # tab -> glyph, title, hint of the empty page
    EMPTY_HINTS = {
        0: ("\u25c8", "Pick a DRS setting",
            "Settings that are part of the launch string carry a dot; their value shows on the right."),
        1: ("\u25a3", "Pick a GPU generation to spoof",
            "Sets DXVK_NVAPI_GPU_ARCH. Leave it unset to report the real card."),
        2: ("\u2630", "Pick an environment variable",
            "DXVK, VKD3D-Proton, Proton, Wine, NVIDIA, Gamescope and more. Variables that are set carry a dot."),
        3: ("\u25b6", "Pick a game",
            "One card per game: linked profile, Proton build, DLSS / DXVK versions, the last frametime "
            "capture, log errors and the ProtonDB tier."),
    }

    def __init__(self):
        perf = GuiPerfTimer("MainWindow.startup")
        super().__init__()
        self.settings_manager = SettingsManager()
        self.all_settings = ALL_SETTINGS
        self._dirty = False
        self.paused = PausedItems()            # entries switched off in "Active settings"
        # Undo timeline: every change settles for a moment, then is snapshotted.
        self._timeline: Optional[UndoTimeline] = None
        self._pending_label: Optional[str] = None
        self._restoring = False
        self._shown_custom_drs: frozenset = frozenset()
        self._state_timer = QTimer(self)
        self._state_timer.setSingleShot(True)
        self._state_timer.setInterval(350)
        self._state_timer.timeout.connect(self._on_state_settled)
        self._draft_timer = QTimer(self)       # unsaved edits go to disk, see main_session
        self._draft_timer.setSingleShot(True)
        self._draft_timer.setInterval(1500)
        self._draft_timer.timeout.connect(self._write_draft)
        self._qsettings = QSettings(APP_ID, APP_ID)
        self._restart_pending = False
        self._closing_for_tasks = False
        self._closing_polls = 0

        self.setWindowTitle(APP_TITLE)
        if QApplication.windowIcon().isNull() and ICON_PATH.is_file():      # app.main() sets it for all windows
            self.setWindowIcon(QIcon(str(ICON_PATH)))
        self.setMinimumSize(980, 640)
        self.setStyleSheet(f"""
            QMainWindow {{ background: {T['bg']}; }}
            QSplitter::handle:horizontal {{ background: {'transparent' if LOOK else T['bg']}; width: 4px; }}
            QSplitter::handle:horizontal:hover {{ background: {T['accent_dim']}; }}
        """)

        central = self._backdrop = Backdrop()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        if LOOK:                             # the bars and the page float on the backdrop
            main_layout.setContentsMargins(self.FRAME, 8, self.FRAME, 0)
            main_layout.setSpacing(8)

        self._output_bar = OutputBarWidget(self.settings_manager, self)

        main_layout.addWidget(self._build_nav())
        self._ext_banner = ExternalChangeBanner()
        main_layout.addWidget(self._ext_banner)
        splitter = self._splitter = QSplitter(Qt.Horizontal)
        # The sidebar is one shared widget behind every tab: if the splitter
        # could collapse it to 0 every tab's left pane would vanish at once
        # with no visible handle to drag it back.
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(10 if LOOK else 4)
        main_layout.addWidget(splitter, 1)
        self._build_sidebar(splitter)
        self._build_pages(splitter)
        # setSizes() must run after both panes are in the splitter.
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([340, 900])
        main_layout.addWidget(self._output_bar)
        self._build_status_bar()
        for part in (self._nav, self._sidebar, self._output_bar, self.statusBar()):
            set_frame_zone(part)
        for tab in self._nav_tabs if LOOK else ():
            tab._restyle(tab.isChecked())    # its icon is painted in the frame's colours
        self._connect_signals()
        self._start()
        perf.report()

    # ===== Construction, in the order __init__ calls it =====
    def _build_nav(self) -> QWidget:
        """The bar on top: tabs, undo / redo, status pills, profile chip and menu."""
        # Used to be five buttons squeezed into the 320px sidebar, where the
        # labels were clipped ("S Settin", "PU Arch"). Now a full-width bar
        # with live badges (how many things each tab contributes).
        nav = self._nav = QWidget()
        nav.installEventFilter(self)                   # LayoutRequest -> _fit_nav
        self._nav_sig = None
        nav.setObjectName("navBar")
        nav.setAttribute(Qt.WA_StyledBackground, True)
        nav.setStyleSheet(f"#navBar {{ background:qlineargradient(x1:0,y1:0,x2:0,y2:1,"
                          f" stop:0 #11141a, stop:1 {T['bg']}); border-bottom:1px solid {T['border']}; }}")
        if LOOK:
            nav.setStyleSheet(f"#navBar {{ background:{T['frame_bg']}; border:1px solid {T['frame_line']}; border-radius: 16px; }}")
        nav.setFixedHeight(50)
        # The nav adapts after resize, so its expanded labels must not set the window minimum.
        nav.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        nav_layout = self._nav_layout = QHBoxLayout(nav)
        nav_layout.setSizeConstraint(QLayout.SetNoConstraint)
        self._nav_short = False                        # right-hand controls as glyphs only
        nav_layout.setContentsMargins(16, 0, 14, 0)
        nav_layout.setSpacing(0)
        self._brand = BrandMark()
        nav_layout.addWidget(self._brand)
        nav_layout.addSpacing(18)

        seg = self._nav_seg = NavSegment()

        def _icon(name):
            return lambda color, ratio: icon_pixmap(name, color, 16, ratio)

        self._settings_tab = NavTab(tr("DRS Settings"), "\u25c8", _icon("drs"))
        self._arch_tab = NavTab(tr("GPU Arch"), "\u25a3", _icon("arch"))
        self._env_tab = NavTab(tr("Environment"), "\u2630", _icon("env"))
        self._env_tab.setToolTip(tr("DXVK, VKD3D-Proton, forks, DXVK-NVAPI, NVIDIA, Proton, "
                                 "Wine, vk_flip_meter and Gamescope"))
        self._flm_tab = NavTab(tr("Extra Tools"), "\u2692", _icon("tools"))
        self._profiles_tab = NavTab(tr("Profiles"), "\u25a4", _icon("profiles"))
        self._games_tab = NavTab(tr("Games"), "\u25b6", _icon("games"))
        self._games_tab.setToolTip(tr("Every installed game with its profile, Proton, DLSS / DXVK, "
                                   "frametime, log errors and ProtonDB tier"))
        self._crash_tab = NavTab(tr("Crash Lab"), "\u26a0", _icon("crash"))
        self._crash_tab.setToolTip(tr("Crash triage (log + Xid signatures) and the guided search "
                                   "for the setting that makes a game crash"))
        self._nav_tabs = [self._settings_tab, self._arch_tab, self._env_tab,
                          self._games_tab, self._profiles_tab, self._flm_tab, self._crash_tab]
        for idx, btn in enumerate(self._nav_tabs):
            btn.clicked.connect(lambda _c=False, i=idx: self._switch_tab(i))
            # the title is part of the tooltip: a narrow window hides it (NavTab.set_compact)
            btn.setToolTip(btn._title.text() + "\n" + (btn.toolTip() + "\n" if btn.toolTip() else "")
                           + tr('Ctrl+{value_1}').format(value_1=idx + 1))
            seg.add_tab(btn)
        self._settings_tab.setChecked(True)
        seg.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        nav_layout.addWidget(seg, 0, Qt.AlignVCenter)
        nav_layout.addStretch(1)

        self._build_nav_actions(nav_layout)
        self._build_nav_status(nav_layout)
        self._build_nav_menu(nav_layout)
        return nav

    def _build_nav_actions(self, nav_layout: QHBoxLayout):
        _nav_btn_ss = btn_ss("ghost", "sm")
        self._undo_btn = QToolButton()
        self._undo_btn.setText("↶")
        self._undo_btn.setPopupMode(QToolButton.MenuButtonPopup)
        self._undo_menu = QMenu(self._undo_btn)
        self._undo_menu.aboutToShow.connect(self._fill_history_menu)
        self._undo_btn.setMenu(self._undo_menu)
        self._undo_btn.clicked.connect(self.undo)
        self._redo_btn = QToolButton()
        self._redo_btn.setText("↷")
        self._redo_btn.clicked.connect(self.redo)
        self._recipes_btn = QPushButton(tr("✦ Recipes"))
        self._recipes_btn.setToolTip(tr("Curated one-click bundles (DLSS, HDR, Reflex, stutter, laptop dGPU…)\n"
                                     "Every recipe opens a preview with a lint forecast first."))
        self._recipes_btn.clicked.connect(self.open_recipes)
        for _b in (self._undo_btn, self._redo_btn, self._recipes_btn):
            _b.setCursor(Qt.PointingHandCursor)
            _b.setFixedHeight(30)
            _b.setStyleSheet(_nav_btn_ss)
            _b.setFocusPolicy(Qt.NoFocus)
            nav_layout.addWidget(_b)
            nav_layout.addSpacing(2)
        _sep = QFrame()
        _sep.setFixedSize(1, 22)
        _sep.setStyleSheet(f"background:{T['border_hi']};")
        nav_layout.addSpacing(8)
        nav_layout.addWidget(_sep)
        nav_layout.addSpacing(10)

    def _build_nav_status(self, nav_layout: QHBoxLayout):
        self._log_btn = QPushButton()
        self._log_btn.setCursor(Qt.PointingHandCursor)
        self._log_btn.setFixedHeight(28)
        self._log_btn.clicked.connect(self._toggle_logging)
        nav_layout.addWidget(self._log_btn)
        nav_layout.addSpacing(6)
        self._lint_btn = QPushButton(tr("Lint \u2714"))
        self._lint_btn.setCursor(Qt.PointingHandCursor)
        self._lint_btn.setFixedHeight(28)
        self._lint_btn.setToolTip(tr("Configuration consistency check — click to see the findings"))
        self._lint_btn.clicked.connect(self._open_linter)
        self._set_lint_button(0, 0)
        nav_layout.addWidget(self._lint_btn)
        nav_layout.addSpacing(6)
        self._tasks_btn = QPushButton()
        self._tasks_btn.setCursor(Qt.PointingHandCursor)
        self._tasks_btn.setFixedHeight(28)
        self._tasks_btn.clicked.connect(self._tasks_menu)
        self._tasks_btn.hide()
        self._tasks_shown = None                       # (text, colour, tooltip) on the button
        nav_layout.addWidget(self._tasks_btn)
        TASKS.changed.connect(self._update_tasks_btn)
        nav_layout.addSpacing(4)
        self._changes_btn = QPushButton()
        self._changes_btn.setCursor(Qt.PointingHandCursor)
        self._changes_btn.setFixedHeight(28)
        self._changes_btn.setStyleSheet(pill_ss(T["warn"]))
        self._changes_btn.clicked.connect(self.open_changes)
        self._changes_btn.hide()
        nav_layout.addWidget(self._changes_btn)
        nav_layout.addSpacing(4)

        self._profile_chip = QPushButton()
        self._profile_chip.setFlat(True)
        self._profile_chip.setCursor(Qt.PointingHandCursor)
        self._profile_chip.setFocusPolicy(Qt.NoFocus)
        self._profile_chip.clicked.connect(self._open_profile_menu)
        self._style_chip(T["muted"], False)
        nav_layout.addWidget(self._profile_chip)
        nav_layout.addSpacing(6)

    def _build_nav_menu(self, nav_layout: QHBoxLayout):
        self._menu_btn = QToolButton()
        self._menu_btn.setText(tr("\u2699  Menu  \u25be"))
        self._menu_btn.setToolTip(tr("Active settings, view, appearance, keyboard shortcuts, background tasks, Crash Lab"))
        self._menu_btn.setPopupMode(QToolButton.InstantPopup)
        self._menu_btn.setCursor(Qt.PointingHandCursor)
        self._menu_btn.setFixedHeight(30)
        self._menu_btn.setStyleSheet(btn_ss("default", "sm") + "QToolButton{font-size:13px;}"
                                     "QToolButton::menu-indicator{image:none;width:0;}")
        _mm = QMenu(self._menu_btn)
        _mm.addAction(tr("Active settings…") + "\tCtrl+E").triggered.connect(self.open_active_settings)
        self._list_act = _mm.addAction(tr("Side list") + "\tF9")
        self._list_act.setCheckable(True)
        self._list_act.setChecked(True)
        self._list_act.toggled.connect(self._show_side_list)
        self._output_act = _mm.addAction(tr("Launch string") + "\tF8")
        self._output_act.setCheckable(True)
        self._output_act.toggled.connect(lambda on: self._output_bar.set_folded(not on))
        _mm.aboutToShow.connect(lambda: self._output_act.setChecked(not self._output_bar.is_folded()))
        _mm.addSeparator()
        themes = _mm.addMenu(tr("Theme"))
        group = QActionGroup(themes)
        for key, label in THEME_NAMES.items():
            act = themes.addAction(tr(label))
            act.setCheckable(True)
            act.setChecked(key == APPEARANCE["theme"])
            act.triggered.connect(lambda _c=False, k=key: self.set_theme(k))
            group.addAction(act)
        _mm.addAction(tr("Appearance…\tCtrl+,")).triggered.connect(self.open_appearance)
        _mm.addAction(tr("Keyboard shortcuts\tF1")).triggered.connect(self.open_shortcuts)
        _mm.addAction(tr("Background tasks")).triggered.connect(self._tasks_menu)
        _mm.addAction(tr("Full backup…")).triggered.connect(lambda: BackupDialog(self).exec())
        _mm.addAction(tr("What changed?")).triggered.connect(self.open_changes)
        self._updates_act = _mm.addAction(tr("Check for updates"))
        self._updates_act.triggered.connect(lambda: self._updates.check_now())
        _mm.aboutToShow.connect(lambda: self._updates_act.setVisible(update_mode() != "off"))
        _mm.addSeparator()
        _mm.addAction(tr("Crash triage\tCtrl+7")).triggered.connect(self._open_crash_triage)
        _mm.addAction(tr("Find the breaking setting")).triggered.connect(self._open_bisect)
        _mm.addSeparator()
        about = _mm.addAction(f"DRSTool {VERSION}")
        about.setToolTip(tr("Copy the version"))
        about.triggered.connect(self._copy_version)
        self._menu_btn.setMenu(_mm)
        nav_layout.addWidget(self._menu_btn)

    def _copy_version(self):
        text = f"DRSTool {version_text()}"
        QApplication.clipboard().setText(text)
        toast(tr("Copied: {value_1}").format(value_1=text), "ok")

    def _build_sidebar(self, splitter: QSplitter):
        sidebar = self._sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setAttribute(Qt.WA_StyledBackground, True)
        sidebar.setStyleSheet(f"#sidebar {{ background:{T['bg']}; }}")
        if LOOK:
            sidebar.setStyleSheet(f"#sidebar {{ background:{T['frame_bg']}; border:1px solid {T['frame_line']}; border-radius: 16px; }}")
        sidebar.setMinimumWidth(260)
        sidebar.setMaximumWidth(900)
        splitter.addWidget(sidebar)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(10, 12, 6, 8)
        sidebar_layout.setSpacing(8)

        self._search = QLineEdit()
        set_page_zone(self._search)
        self._search.setPlaceholderText(tr("\u2315  Filter…   Ctrl+F   ·   everything: Ctrl+K"))
        self._search.setClearButtonEnabled(True)
        self._search.setStyleSheet(f"""
            QLineEdit {{
                background: {T['sunken']}; border: 1px solid {T['border']};
                color: {T['text']}; font-size: 12px; padding: 4px 10px;
                border-radius: 8px; min-height: 30px;
            }}
            QLineEdit:hover {{ border-color: {T['border_hi']}; }}
            QLineEdit:focus {{ border-color: {T['accent']}; background:{T['surface']}; }}
            QLineEdit:disabled {{ color: {T['muted']}; background: {T['bg']}; }}
        """)
        # Debounced: every keystroke used to rebuild a ~250-item list.
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(120)
        self._filter_timer.timeout.connect(lambda: self._filter(self._search.text()))
        self._search.textChanged.connect(lambda _t: self._filter_timer.start())
        self._search.installEventFilter(self)          # Enter / Down: into the list
        sidebar_layout.addWidget(self._search)

        # Filter chips: "only set" and "★ favorites" for the DRS / Arch / Env lists
        self._chips = QWidget()
        _cl = FlowLayout(self._chips)      # two lines when the translated chips do not fit the sidebar
        _chip_ss = (f"QToolButton{{background:transparent;border:1px solid {T['border_hi']};"
                    f"border-radius:11px;color:{T['muted']};padding:3px 11px;font-size:11px;font-weight:600;}}"
                    f"QToolButton:hover{{border-color:{T['accent_dim']};}}"
                    f"QToolButton:checked{{background:rgba(118,185,0,0.18);border-color:{T['accent']};"
                    f"color:{T['text']};}}")
        self._chip_set = QToolButton()
        self._chip_set.setText(tr("\u25cf Only set"))
        self._chip_set.setToolTip(tr("Show only entries that are part of the launch string"))
        self._chip_fav = QToolButton()
        self._chip_fav.setText(tr("\u2605 Favorites"))
        self._chip_fav.setToolTip(tr("Show only favorites  (right-click an entry or Ctrl+D to star it)"))
        self._chip_new = QToolButton()
        self._chip_new.setText(tr("New"))
        self._chip_new.setToolTip(tr("Show only the variables the latest catalog update added"))
        for _c in (self._chip_set, self._chip_fav, self._chip_new):
            _c.setCheckable(True)
            _c.setCursor(Qt.PointingHandCursor)
            _c.setStyleSheet(_chip_ss)
            _c.toggled.connect(lambda _x: self._on_chips())
            _cl.addWidget(_c)
        sidebar_layout.addWidget(self._chips)

        self._build_sidebar_pages(sidebar_layout)

    def _build_sidebar_pages(self, sidebar_layout: QVBoxLayout):
        self._sidebar_stack = FadeStack()
        sidebar_layout.addWidget(self._sidebar_stack)

        # Page 0: Settings list
        self._settings_list = SettingsListWidget()
        self._settings_list.setting_selected.connect(self._open_setting)
        self._sidebar_stack.addWidget(self._settings_list)

        # Page 1: Architecture list
        self._arch_list = ArchListWidget()
        self._arch_list.arch_selected.connect(self._select_architecture)
        self._sidebar_stack.addWidget(self._arch_list)

        # Page 2: Env Vars list
        self._env_widget = EnvVarsWidget(self.settings_manager)
        self._env_widget.env_var_selected.connect(self._open_env_var)
        self._env_widget.env_changed.connect(self._on_env_changed)
        self._update_log_btn()
        self._sidebar_stack.addWidget(self._env_widget)

        # Page 3: Games (one card per game on the right)
        self._games_list = GameListWidget(self.settings_manager)
        self._sidebar_stack.addWidget(self._games_list)

        # Page 4: Saved profiles (sidebar) — Lutris Sync lives on the right
        # now; it used to be a sub-tab squeezed into this narrow column while
        # the whole right panel sat empty.
        self._profiles_widget = ProfileManagerWidget(self.settings_manager)
        self._profiles_widget.profile_loaded.connect(self._on_profile_loaded)
        profiles_scroll = QScrollArea()
        profiles_scroll.setWidgetResizable(True)
        profiles_scroll.setStyleSheet(SCROLLABLE_CONTROL_QSS)
        self._sidebar_stack.addWidget(profiles_scroll)
        profiles_scroll.setWidget(self._profiles_widget)

        # Page 5: Extra Tools sidebar (orientation text for both sub-tools)
        self._flm_sidebar = ExtraToolsSidebarWidget()
        self._sidebar_stack.addWidget(self._flm_sidebar)

        # Page 6: Crash Lab sidebar (triage / search)
        self._crash_sidebar = CrashLabSidebar()
        self._sidebar_stack.addWidget(self._crash_sidebar)

    def _build_pages(self, splitter: QSplitter):
        """The right side. The order of addWidget() is the order of the PAGE_* numbers."""
        editor = Stage()
        editor.setObjectName("editorPane")
        editor.setAttribute(Qt.WA_StyledBackground, True)
        editor.setStyleSheet(f"#editorPane {{ background:#0e1015; border-left:1px solid {T['border']}; }}")
        if LOOK:
            editor.setStyleSheet("#editorPane { background:transparent; }")
        splitter.addWidget(editor)
        editor_layout = QVBoxLayout(editor)
        editor_layout.setContentsMargins(*((22, 16, 18, 12) if LOOK == "titanium" else (10, 10, 6, 4) if LOOK else (28, 20, 28, 16)))
        editor_layout.setSpacing(0)

        self._right_stack = FadeStack()
        editor_layout.addWidget(self._right_stack)

        # Page 0: Empty state (text depends on the active tab)
        self._placeholder = EmptyState()
        self._set_empty_page(self.TAB_DRS)
        self._placeholder.action.connect(
            lambda k: {"palette": self._open_palette, "filter": self._focus_search,
                       "import": self.open_import_dialog, "recipes": self.open_recipes}[k]())
        self._right_stack.addWidget(self._placeholder)

        # Page 1: Setting editor
        self._setting_editor = SettingEditorWidget(self.settings_manager)
        self._setting_editor.cleared.connect(self._on_setting_cleared)
        self._setting_editor.effect_state = self.capture_state
        self._right_stack.addWidget(self._setting_editor)

        # Page 2: Architecture detail
        self._arch_detail = ArchDetailWidget()
        self._arch_detail.clear_requested.connect(self._clear_architecture)
        self._right_stack.addWidget(self._arch_detail)

        # Page 3: Env var editor
        self._env_editor = EnvVarEditorWidget()
        self._env_editor.set_list_widget(self._env_widget)
        self._env_editor.effect_state = self.capture_state
        self._right_stack.addWidget(self._env_editor)

        # Page 4: Gamescope CLI-flag builder (real argv flags, not env vars)
        gamescope_scroll = QScrollArea()
        gamescope_scroll.setWidgetResizable(True)
        gamescope_scroll.setStyleSheet(SCROLLABLE_CONTROL_QSS)
        self._right_stack.addWidget(gamescope_scroll)
        self._gamescope = GamescopeFlagsWidget(gamescope_scroll.viewport())
        gamescope_scroll.setWidget(self._gamescope)

        # Page 5: Extra Tools panel (vk_flip_meter + lutris-game-tune sub-tabs)
        self._extra_tools = ExtraToolsWidget(self._right_stack)
        self._right_stack.addWidget(self._extra_tools)
        self._flm_sidebar.bind(self._extra_tools)

        self._build_sync_tabs()                        # Page 6

        # Page 7: Game card (Games tab)
        self._game_page = QWidget()                    # the card is built on first use, see _game_card
        QVBoxLayout(self._game_page).setContentsMargins(0, 0, 0, 0)
        self._built_game_card: Optional[GameCardWidget] = None
        self._right_stack.addWidget(self._game_page)
        self._games_list.game_selected.connect(self._open_game)
        self._games_list.list.itemClicked.connect(self._on_game_clicked)
        self._games_list.changes_requested.connect(self.open_changes)

        # Page 8: Crash Lab (triage + breaking-setting search)
        self._crash_lab = CrashLabWidget(self)
        self._right_stack.addWidget(self._crash_lab)
        self._crash_sidebar.bind(self._crash_lab)

        # Page 9: What changed? (Games tab), built by open_changes()
        self._changes_page = QWidget()
        self._right_stack.addWidget(self._changes_page)

        # Wire the Gamescope CLI-flag builder into the Lutris sync mapping
        self._lutris_sync_widget.set_gamescope_widget(self._gamescope)
        self._gamescope.changed.connect(self._lutris_sync_widget.schedule_preview)

        self._right_stack.setCurrentIndex(self.PAGE_EMPTY)
        self._right_stack.currentChanged.connect(self._place_horizon)

    def _place_horizon(self, page: int):
        """The lit arc of the "horizon" look goes where the page has room for it."""
        self._backdrop.set_level(HORIZON_HIGH if page == self.PAGE_GAMES else HORIZON_MID if page in (
            self.PAGE_EMPTY, self.PAGE_SETTING, self.PAGE_ARCH) else HORIZON_LOW)

    def _build_sync_tabs(self):
        # Page 6: Lutris Sync (Profiles tab)
        # Built top-down (container into the tree, stylesheet, then content): with an
        # application stylesheet every reparent re-styles the whole subtree being moved.
        self._sync_tabs = QTabWidget()
        self._sync_tabs.setStyleSheet(ExtraToolsWidget._TAB_SS)
        self._right_stack.addWidget(self._sync_tabs)

        self._sync_pages: Dict[str, QWidget] = {}
        self._sync_lazy: Dict[str, tuple] = {}

        def _sync_tab(widget, title):
            self._sync_pages[title] = widget
            idx = self._sync_tabs.addTab(widget, tr(title))
            self._sync_tabs.tabBar().setTabData(idx, title)

        def _scrolled_tab(widget, title):
            sc = QScrollArea()
            sc.setWidgetResizable(True)
            sc.setStyleSheet(SCROLLABLE_CONTROL_QSS)
            _sync_tab(sc, title)
            sc.setWidget(widget)
            self._sync_pages[title] = widget

        def _lazy_tab(factory, title, scrolled=False):
            # Built on the first visit: these held a third of all widgets of the window.
            page = QScrollArea() if scrolled else QWidget()
            if scrolled:
                page.setWidgetResizable(True)
            else:
                QVBoxLayout(page).setContentsMargins(0, 0, 0, 0)
            _sync_tab(page, title)
            self._sync_lazy[title] = (page, factory)

        # Launcher sync tabs: runnable line + Lutris + Steam + Heroic + Bottles
        self._launch_line = LaunchLineWidget()
        _sync_tab(self._launch_line, "Launch line")
        self._lutris_sync_widget = LutrisSyncWidget(self.settings_manager)
        self._env_widget.env_changed.connect(self._lutris_sync_widget.schedule_preview)
        _scrolled_tab(self._lutris_sync_widget, "Lutris")
        for _backend, _t in ((SteamBackend, "Steam"), (HeroicBackend, "Heroic"), (BottlesBackend, "Bottles")):
            _lazy_tab(lambda b=_backend: self._launcher_sync(b()), _t, scrolled=True)
        _lazy_tab(DxvkConfWidget, "dxvk.conf")
        _lazy_tab(ShortcutWidget, "Shortcut")
        _lazy_tab(SteamShortcutsWidget, "Add to Steam", scrolled=True)
        _lazy_tab(lambda: HistoryWidget(self.settings_manager), "History")
        _lazy_tab(lambda: NipImportWidget(self.settings_manager), "Import .nip")
        self._sync_tabs.currentChanged.connect(self._on_sync_tab)

    def _build_status_bar(self):
        status_bar = ToastStatusBar()
        self.setStatusBar(status_bar)
        _install_toasts(self)
        status_bar.setStyleSheet(f"""
            QStatusBar {{
                background: {T['status_bg'] if LOOK else T['sunken']}; color: {T['muted']}; font-size: 11px;
                border-top: {'none' if LOOK else '1px solid ' + T['border']}; min-height: 24px; padding-left:8px;
            }}
            QStatusBar::item {{ border:none; }}
        """)
        status_bar.showMessage(tr("Ready"))
        self._sys_lbl = QLabel(tr("probing system…"))
        self._sys_lbl.setStyleSheet(f"color:{T['muted']}; font-size:11px; padding:0 10px;"
                                    f" font-family:{T['mono']};")
        status_bar.addPermanentWidget(self._sys_lbl)

    def _connect_signals(self):
        self.settings_manager.settings_changed.connect(self._on_setting_changed)
        self.settings_manager.arch_changed.connect(self._update_arch_ui)
        self.settings_manager.profile_loaded.connect(lambda _n: self._update_window_title())
        self.settings_manager.profile_save_error.connect(self._on_profile_save_error)
        if self.settings_manager.startup_notice:
            QTimer.singleShot(0, lambda m=self.settings_manager.startup_notice:
                              self._on_profile_save_error(m))
        self.settings_manager.profile_saved.connect(lambda _n: self._set_dirty(False))
        self.settings_manager.profiles_changed.connect(self._refresh_badges)
        self.settings_manager.profiles_changed.connect(self._update_window_title)
        # Profile ↔ game links: every write from a sync tab is remembered per game, and saving
        # a profile offers to bring the games that use it up to date.
        self._lutris_sync_widget.applied.connect(self._on_game_written)     # the others: _launcher_sync
        self.settings_manager.profile_saved.connect(self._suggest_linked_update)
        LINKS.changed.connect(self._refresh_badges)

        # Anything that changes the output marks a loaded profile dirty.
        self.settings_manager.settings_changed.connect(self._mark_dirty)
        self._env_widget.env_changed.connect(self._mark_dirty)
        self._env_editor.pending_edit_changed.connect(self._mark_dirty)
        self._gamescope.changed.connect(self._mark_dirty)
        self._gamescope.changed.connect(
            lambda: self._env_widget.set_gamescope_enabled(self._gamescope.is_enabled()))
        self._gamescope.changed.connect(self._refresh_badges)

        self._connect_background()

    def _connect_background(self):
        """Lint, system probe, favorites, launcher previews and the external change notices."""
        self._lint_timer = QTimer(self)
        self._lint_timer.setSingleShot(True)
        self._lint_timer.setInterval(250)
        self._lint_timer.timeout.connect(self._run_lint)
        self._sync_timer = QTimer(self)
        self._sync_timer.setSingleShot(True)
        self._sync_timer.setInterval(200)
        self._sync_timer.timeout.connect(self._refresh_sync_previews)
        for _sig in (self.settings_manager.settings_changed, self._env_widget.env_changed,
                     self._gamescope.changed):
            _sig.connect(self._schedule_lint)
            _sig.connect(lambda *_: self._sync_timer.start())
        self._extra_tools.linter.fix_requested.connect(self._apply_lint_fix)
        self._ext_watch = ExternalChangeWatcher(self)
        self._ext_watch.track("profiles", SettingsManager._profiles_path())
        self.settings_manager.disk_written.connect(lambda: self._ext_watch.mark("profiles"))
        self._ext_watch.changed.connect(self._on_external_change)
        self._extra_tools.cache.driver_changed.connect(
            lambda msg: self.statusBar().showMessage(msg, 20000, "warn"))
        self._extra_tools.cache.driver_changed.connect(lambda _m: self._driver_lint_report())
        SYSHUB.info_changed.connect(self._on_sysinfo)
        FAVS.changed.connect(self._on_favs_changed)
        install_fav_menu(self._settings_list, "drs", more=lambda m, k: self._item_menu(m, "drs", k))
        install_fav_menu(self._env_widget, "env", more=lambda m, k: self._item_menu(m, "env", k))
        install_fav_menu(self._games_list.list, "game", more=lambda m, _k: self._game_card.fill_menu(m))
        install_fav_menu(self._arch_list, "arch", key_of=lambda a: getattr(a, "code", None))

    def _start(self):
        """First population, the restored session and the timers that begin with the window."""
        self._seen_set_ids = frozenset()
        self._seen_env_keys = frozenset()
        # Initial population
        self._populate_settings()
        self._populate_arch_list()

        # Wire env_widget into output_bar so Copy All includes env vars
        self._output_bar._env_widget = self._env_widget
        self._output_bar._gamescope_widget = self._gamescope
        self._gamescope.changed.connect(self._output_bar._update)
        self._output_bar._update()
        # Per-tab right-panel memory
        self._tab_right_memory: Dict[int, int] = {}

        self._install_shortcuts()
        self._refresh_badges()
        self._update_window_title()
        self._restore_ui_state()
        self._restore_session()
        self._chips.setVisible(self._sidebar_stack.currentIndex() in (self.TAB_DRS, self.TAB_ARCH, self.TAB_ENV))
        self._chip_new.setVisible(self._sidebar_stack.currentIndex() == self.TAB_ENV)
        QTimer.singleShot(300, SYSHUB.refresh)
        QTimer.singleShot(400, recover_interrupted)
        QTimer.singleShot(400, recover_restore)
        self._mirror = ProfileMirror(self, self._ext_banner)
        self._updates = UpdateNotifier(self)
        self._changes = ChangeWatcher(self)
        self._changes.changed.connect(self._update_changes_btn)
        self._updates.changed.connect(self._changes.schedule)
        self._update_changes_btn()
        self._schedule_lint()
        self._timeline = UndoTimeline(self.capture_state())
        self._update_undo_ui()
        self._restore_draft()
        self.setAcceptDrops(True)
        self._install_a11y()

    # ===== Feature pack: launch payload / lint / system / favorites / palette =====
    def collect_launch_payload(self) -> dict:
        """Everything the launch string is made of, as plain data."""
        env: Dict[str, str] = {}
        arch = self.settings_manager.get_arch()
        if arch:
            env["DXVK_NVAPI_GPU_ARCH"] = arch.code
        drs = self.settings_manager.get_settings_list()
        sstr = self.settings_manager.get_settings_string()
        if sstr:
            env["DXVK_NVAPI_DRS_SETTINGS"] = sstr
        env.update(self._env_widget.get_env_dict())
        gs_on = self._gamescope.is_enabled()
        return {"env": env, "drs": drs, "arch": arch.code if arch else "",
                "gs_on": gs_on,
                "gs_flags": self._gamescope.get_flag_values() if gs_on else {},
                "mangohud": self._gamescope.mangohud_enabled(),
                "gs_cmd": self._gamescope.build_command() if gs_on else ""}

    def set_env_var(self, name: str, value: str):
        """Set (or, with an empty value, clear) an environment variable programmatically."""
        if value:
            self._env_widget.set_value(name, value)
        else:
            self._env_widget.clear_value(name)
        if getattr(self._env_editor, "_current_name", "") == name:
            ev = env_def(name)
            if ev:
                self._env_editor.set_var(ev)

    @property
    def _game_card(self) -> GameCardWidget:
        if self._built_game_card is None:
            self._built_game_card = card = GameCardWidget(self.settings_manager, self._game_page)
            self._game_page.layout().addWidget(card)
        return self._built_game_card

    def _launcher_sync(self, backend) -> LauncherSyncWidget:
        w = LauncherSyncWidget(backend)
        w.applied.connect(self._on_game_written)
        return w

    def sync_page(self, title: str) -> QWidget:
        """The widget of a launcher sync tab, by its untranslated title. Built on first use."""
        page, factory = self._sync_lazy.pop(title, (None, None))
        if page is not None:
            w = self._sync_pages[title] = factory()
            if isinstance(page, QScrollArea):
                page.setWidget(w)
            else:
                page.layout().addWidget(w)
        return self._sync_pages[title]

    def _on_sync_tab(self, index: int):
        self.sync_page(self._sync_tabs.tabBar().tabData(index))      # also for a tab restored before the window shows
        self._refresh_sync_previews()

    def _refresh_sync_previews(self):
        # Runs 200 ms after every edit; the Steam/Heroic previews re-read and
        # re-parse localconfig.vdf / JSON each time. Only worth it while shown —
        # _switch_tab() refreshes when the Profiles tab is opened.
        if not self._sync_tabs.isVisible():
            return
        w = self.sync_page(self._sync_tabs.tabBar().tabData(self._sync_tabs.currentIndex()))
        for fn in ("refresh_preview", "refresh"):
            if hasattr(w, fn):
                getattr(w, fn)()
                break

    def _schedule_lint(self, *_):
        self._lint_timer.start()

    def _set_lint_button(self, n_err: int, n_warn: int):
        self._lint_counts = (n_err, n_warn)
        if n_err:
            template = "● {count} error" if n_err == 1 else "● {count} errors"
            txt, col = tr(template).format(count=n_err), T["danger"]
        elif n_warn:
            txt, col = tr("▲ {count} warn").format(count=n_warn), T["warn"]
        else:
            txt, col = tr("\u2713 Lint"), T["muted"]
        if self._nav_short:                           # the sign and the number; the tooltip has the words
            txt = "\u2713" if not (n_err or n_warn) else f"{txt[0]} {n_err or n_warn}"
        self._lint_btn.setText(txt)
        self._lint_btn.setStyleSheet(
            pill_ss(col))

    # -- external change notices (item: profiles.json / selected Lutris YAML) --
    def _ext_track_lutris(self, path):
        self._ext_watch.track("lutris", path)

    def _ext_mark_lutris(self):
        self._ext_watch.mark("lutris")

    def _on_external_change(self, key: str):
        sb = self.statusBar()
        if key == "profiles":
            def do(merge):
                sb.showMessage(self.settings_manager.reload_from_disk(merge), 8000, "info")
            self._ext_banner.post(
                "profiles", tr("profiles.json was changed outside DRSTool (another instance or a script). "
                               "Saving now would overwrite those changes."),
                [(tr("Reload from disk"), lambda: do(False)), (tr("Merge (add new)"), lambda: do(True))])
        elif key == "lutris":
            lw = self._lutris_sync_widget
            def refresh():
                lw.refresh_yaml_from_disk()
                sb.showMessage(tr("Lutris preview refreshed from disk."), 5000, "ok")
            def load():
                lw.refresh_yaml_from_disk()
                lw._import_from_yaml()
            self._ext_banner.post(
                "lutris", tr("The selected Lutris game config changed on disk outside DRSTool."),
                [(tr("Refresh preview"), refresh), (tr("Load into DRSTool…"), load)])

    def _run_lint(self):
        p = self.collect_launch_payload()
        try:
            issues = lint_config(p["env"], p["drs"], p["arch"], p["gs_on"], p["gs_flags"],
                                 p["mangohud"], SYSHUB.info, tr=tr)
        except Exception as ex:                      # a linter bug must never break the editor
            issues = [LintIssue("info", "lint-crash", tr("Linter failed: {error}").format(error=ex))]
        # Explicitly distinguish a risky profile from a configuration error.
        # Risk findings are informational: no user's custom overrides are removed.
        try:
            risk_items = assess_profile(p["env"],
                                        has_ntsync=SYSHUB.info.ntsync_dev if SYSHUB.info.probed else None,
                                        has_nvidia=SYSHUB.info.has_nvidia if SYSHUB.info.probed else None)
            self._extra_tools.linter.set_risk(risk_level(
                p["env"], has_ntsync=SYSHUB.info.ntsync_dev if SYSHUB.info.probed else None,
                has_nvidia=SYSHUB.info.has_nvidia if SYSHUB.info.probed else None), risk_items)
        except Exception:
            _log.exception("Risk assessment failed")
        self._extra_tools.linter.set_issues(issues)
        self._set_lint_button(sum(1 for i in issues if i.sev == "error"),
                              sum(1 for i in issues if i.sev == "warn"))

    def _open_linter(self):
        self._switch_tab(self.TAB_TOOLS)
        self._extra_tools.show_tab("Linter")

    def _apply_lint_fix(self, issue):
        for fx in issue.fixes:
            kind = fx[0]
            if kind == "env_unset":
                self.set_env_var(fx[1], "")
            elif kind == "env_set":
                self.set_env_var(fx[1], fx[2])
            elif kind == "drs_unset":
                self.settings_manager.remove_setting(fx[1])
            elif kind == "gamescope_off":
                self._gamescope._enable_chk.setChecked(False)
            elif kind == "arch_unset":
                self.settings_manager.set_arch(None)
            elif kind == "drs_set":
                s_ = drs_lookup(fx[1])
                self.settings_manager.set_setting(canonical_drs_key(fx[1]), canonical_drs_value(s_, fx[2]))
        self._pending_label = f"Lint fix: {issue.fix_label}"
        self.statusBar().showMessage(tr('Applied fix: {value_1}').format(value_1=issue.fix_label), 3000, "ok")
        self._run_lint()

    def _on_sysinfo(self, info):
        if info.probed:
            gpu = (info.nv_gpus[0] if info.nv_gpus else
                   next((g.name for g in info.vk_gpus if g.is_nvidia), "")) or tr("no NVIDIA GPU")
            parts = [gpu, tr("driver {value_1}").format(value_1=info.nv_driver) if info.nv_driver else "", info.session or ""]
            self._sys_lbl.setText("  \u00b7  ".join(p for p in parts if p))
            if not _base._CLI_MODE:
                from .onboarding import maybe_show_onboarding
                maybe_show_onboarding(self, info)
        self._refresh_availability()
        self._populate_arch_list()
        if self.settings_manager.get_arch():
            self._arch_detail.set_arch(self.settings_manager.get_arch())
        self._schedule_lint()
        if info.probed:
            drv = info.nv_driver or tr("no NVIDIA driver")
            # no timeout = status bar only: a routine probe is not worth a toast over the page
            self.statusBar().showMessage(
                tr('System probe: {value_1}').format(value_1=drv) + (tr(' · Vulkan: {value_1} GPU(s)').format(value_1=len(info.vk_gpus)) if info.vk_ok else ""))

    def _refresh_availability(self):
        tab = self._sidebar_stack.currentIndex()
        self._populate_settings(self._search.text() if tab == self.TAB_DRS else "", quiet=True)
        self._env_widget.populate(self._search.text() if tab == self.TAB_ENV else "")
        cur = self._setting_editor._current_setting
        if cur is not None:
            self._setting_editor.set_setting(cur)
        name = getattr(self._env_editor, "_current_name", "")
        ev = env_def(name)
        if ev:
            self._env_editor.set_var(ev)

    def _on_favs_changed(self):
        tab = self._sidebar_stack.currentIndex()
        self._populate_settings(self._search.text() if tab == self.TAB_DRS else "", quiet=True)
        self._env_widget.populate(self._search.text() if tab == self.TAB_ENV else "")
        self._populate_arch_list()

    def _on_chips(self):
        so, sf = self._chip_set.isChecked(), self._chip_fav.isChecked()
        for lw in (self._settings_list, self._env_widget):
            lw.only_set, lw.only_fav = so, sf
        self._env_widget.only_new = self._chip_new.isChecked()
        tab = self._sidebar_stack.currentIndex()
        self._populate_settings(self._search.text() if tab == self.TAB_DRS else "", quiet=True)
        self._env_widget.populate(self._search.text() if tab == self.TAB_ENV else "")
        self._populate_arch_list()

    def _toggle_current_fav(self):
        tab = self._sidebar_stack.currentIndex()
        kind, key = None, None
        if tab == self.TAB_DRS and self._settings_list.currentItem():
            kind, key = "drs", self._settings_list.currentItem().data(Qt.UserRole)
        elif tab == self.TAB_ENV and self._env_widget.currentItem():
            kind, key = "env", self._env_widget.currentItem().data(Qt.UserRole)
        elif tab == self.TAB_ARCH and self._arch_list.currentItem():
            a = self._arch_list.currentItem().data(Qt.UserRole)
            kind, key = "arch", getattr(a, "code", None)
        elif tab == self.TAB_GAMES and self._games_list.list.currentItem():
            kind, key = "game", self._games_list.list.currentItem().data(Qt.UserRole)
        if not key or (isinstance(key, str) and key.startswith("__")):
            return
        now = FAVS.toggle(kind, key)
        text = tr("★ Added to favorites: {value_1}") if now else tr("Removed from favorites: {value_1}")
        if kind == "game":
            text = tr("Pinned to the top: {value_1}") if now else tr("Unpinned: {value_1}")
            game = self._games_list.game(key)
            key = game.name if game else key
        self.statusBar().showMessage(text.format(value_1=key), 2500, "ok")

    def _palette_items(self) -> List[dict]:
        def both(text):                  # found by the English words as well as the translated ones
            local = tr(text)
            return text if local == text else f"{text} {local}"

        items: List[dict] = []
        state = self.settings_manager.get_settings_list()
        for s in self.all_settings:
            cur = state.get(s.id)
            items.append(dict(kind="drs", key=s.id, title=tr(s.name), sub=f"DRS \u00b7 {tr(s.cat)}",
                              desc=f"{s.name} {both(s.desc)}",
                              is_set=cur is not None,
                              value=_fmt_drs_value(s, cur) if cur is not None else "",
                              fav=FAVS.is_fav("drs", s.id), fav_kind="drs", fav_key=s.id,
                              unavail=drs_unavailable(s)))
        vals = self._env_widget.get_env_dict()
        for ev in ALL_ENV_VARS:
            items.append(dict(kind="env", key=ev.name, title=ev.name, sub=f"Env \u00b7 {ev.cat}", desc=both(ev.desc),
                              is_set=ev.name in vals, value=vals.get(ev.name, ""),
                              fav=FAVS.is_fav("env", ev.name), fav_kind="env", fav_key=ev.name,
                              unavail=env_unavailable(ev)))
        sel = self.settings_manager.get_arch()
        for a in GPU_ARCHS:
            items.append(dict(kind="arch", key=a.code, title=f"{a.name} ({a.arch})", sub="GPU arch",
                              desc=a.example, is_set=bool(sel and sel.code == a.code), value=a.code,
                              fav=FAVS.is_fav("arch", a.code), fav_kind="arch", fav_key=a.code))
        items.append(dict(kind="gamescope", key="gamescope", title="Gamescope launch flags", sub="Builder",
                          desc="gamescope CLI flags", is_set=self._gamescope.is_enabled()))
        current = self.settings_manager.get_current_profile()
        for name in self.settings_manager.get_profiles():
            items.append(dict(kind="profile", key=str(name), title=str(name), sub=tr("Load profile"), desc="profile",
                              is_set=name == current))
        items += self._palette_games()
        # Built from the real tab bars, so new tools never go missing from Ctrl+K.
        for title in self._extra_tools.tab_titles():
            items.append(dict(kind="tool", key=title, title=tr(title), sub=tr("Extra Tools"), desc=""))
        for i in range(self._sync_tabs.count()):
            title = self._sync_tabs.tabBar().tabData(i)
            shown = tr("{launcher} sync").format(launcher=title) if title in ("Lutris", "Steam", "Heroic", "Bottles") else tr(title)
            items.append(dict(kind="sync", key=title, title=shown, sub=tr("Profiles \u203a sync"), desc=""))
        cur = self.capture_state()
        for r in all_recipes():
            _done, _total, full = recipe_coverage(r, cur)
            title, summary = recipe_text(r)
            items.append(dict(kind="recipe", key=r.rid, title=tr("Recipe: {title}").format(title=title), sub=tr("Recipe"),
                              desc=summary + " " + " ".join(r.tags),
                              is_set=full,
                              unavail=recipe_requirement(r)))
        for key, title, desc in (
                ("undo", "Undo", "Ctrl+Z"), ("redo", "Redo", "Ctrl+Shift+Z"),
                ("import", "Import a launch line…", "paste Steam launch options / shell snippet  Ctrl+Shift+V"),
                ("share_import", "Import a share code…", "paste a DRSTOOL1: profile code from someone else"),
                ("share_copy", "Copy share code", "the current editor state as one line of text to share"),
                ("explain", "Explain the current launch line", "what every token does"),
                ("recipes", "Recipes…", "curated bundles  Ctrl+R"),
                ("active", "Active settings…", "everything in the launch string; pause or remove entries  Ctrl+E"),
                ("changes", "Review unsaved changes", "diff editor vs saved profile"),
                ("logging", "Toggle logging", "all log levels on/off"),
                ("copy_steam", "Copy Steam launch options", "env … gamescope … -- %command%"),
                ("save", "Save profile", "Ctrl+S"),
                ("save_as", "Save as a new profile…", "Ctrl+Shift+S"),
                ("shortcuts", "Keyboard shortcuts", "F1"),
                ("appearance", "Appearance…", "theme, accent, density, UI scale  Ctrl+,"),
                ("tasks", "Background tasks", "running and finished downloads / scans"),
                ("support", "Create support bundle…", "system info, debug log and anonymised profiles in one zip")):
            items.append(dict(kind="action", key=key, title=tr(title), sub=tr("Action"), desc=tr(desc)))
        return items

    def _open_palette(self):
        perf = GuiPerfTimer("CommandPalette.build")
        dlg = CommandPalette(self._palette_items(), self, self._palette_recent())

        def late():
            dlg.add_items(self._palette_games())
        self._games_list.scanned.connect(late)
        QTimer.singleShot(0, self._games_list.ensure_scanned)      # until the Games tab was open, no game is known
        perf.report()
        g = self.geometry()
        dlg.move(g.center().x() - dlg.width() // 2, g.top() + 90)
        accepted = dlg.exec() == QDialog.Accepted
        self._games_list.scanned.disconnect(late)
        dlg.deleteLater()
        if accepted and dlg.chosen:
            self._palette_remember(dlg.chosen)
            self.navigate_to(dlg.chosen)

    def navigate_to(self, it: dict):
        kind, key = it["kind"], it["key"]
        if kind in ("drs", "env", "arch"):
            for c in (self._chip_set, self._chip_fav, self._chip_new):          # never hide the target
                c.blockSignals(True)
                c.setChecked(False)
                c.blockSignals(False)
            for lw in (self._settings_list, self._env_widget):
                lw.only_set = lw.only_fav = False
            self._env_widget.only_new = False
            self._search.blockSignals(True)
            self._search.clear()
            self._search.blockSignals(False)
        if kind == "drs":
            self._switch_tab(self.TAB_DRS)
            self._select_item(self._settings_list, key)
        elif kind == "env":
            self._switch_tab(self.TAB_ENV)
            self._select_item(self._env_widget, key)
        elif kind == "profile":
            if self.load_profile_by_name(key):
                self.statusBar().showMessage(tr("Loaded “{value_1}” into the editor").format(value_1=key), 3000, "ok")
        elif kind == "game":
            self._search.clear()
            self._games_list.set_filter("")
            self._games_list.show_all()
            self._games_list.want_key = key
            self._switch_tab(self.TAB_GAMES)
            self._games_list.select_key(key)
        elif kind == "arch":
            self._switch_tab(self.TAB_ARCH)
            for i in range(self._arch_list.count()):
                a = self._arch_list.item(i).data(Qt.UserRole)
                if getattr(a, "code", None) == key:
                    self._arch_list.scrollToItem(self._arch_list.item(i), QListWidget.PositionAtCenter)
                    break
        elif kind == "gamescope":
            self._switch_tab(self.TAB_ENV)
            self._right_stack.setCurrentIndex(self.PAGE_GAMESCOPE)
        elif kind == "tool":
            self._switch_tab(self.TAB_TOOLS)
            self._extra_tools.show_tab(key)
        elif kind == "sync":
            self._switch_tab(self.TAB_PROFILES)
            for i in range(self._sync_tabs.count()):
                if self._sync_tabs.tabBar().tabData(i) == key:
                    self._sync_tabs.setCurrentIndex(i)
                    break
        elif kind == "recipe":
            r = next((x for x in all_recipes() if x.rid == key), None)
            if r:
                self.apply_recipe(r)
        elif kind == "action":
            {"undo": self.undo, "redo": self.redo, "import": self.open_import_dialog,
             "share_import": self.open_share_import, "share_copy": self.copy_share_code,
             "explain": self.open_explain_dialog, "recipes": self.open_recipes,
             "active": self.open_active_settings, "changes": self._show_unsaved_changes, "logging": self._toggle_logging,
             "copy_steam": self._output_bar._copy_steam_env, "save": self._shortcut_save,
             "save_as": self.save_profile_as,
             "shortcuts": self.open_shortcuts, "appearance": self.open_appearance,
             "tasks": self._tasks_menu, "support": self._create_support_bundle}[key]()

    def _select_item(self, lw: QListWidget, key: str):
        for i in range(lw.count()):
            item = lw.item(i)
            if item.data(Qt.UserRole) == key:
                if lw.currentItem() is item:             # no change signal: show its page all the same
                    lw.itemClicked.emit(item)
                lw.setCurrentItem(item)
                lw.scrollToItem(item, QListWidget.PositionAtCenter)
                return

    # ===== Feature pack 4: editor state, undo/redo, import, recipes =====













    def open_import_dialog(self, text: str = ""):
        if not text:
            clip = QApplication.clipboard().text()
            if self._open_shared(clip):
                return
            text = clip if looks_like_launch_text(clip) else ""
        elif self._open_shared(text):
            return
        dlg = PlanDialog(self.capture_state(), "paste", "Import a launch line", text=text, parent=self)
        if dlg.exec() == QDialog.Accepted and dlg.result_state is not None:
            self.apply_state(dlg.result_state, "Import launch line")
            self.statusBar().showMessage(tr("Imported launch line — Ctrl+Z to undo"), 5000, "ok")

    def _open_shared(self, text: str) -> bool:
        """Open a profile or recipe share code; False if `text` has none."""
        if recipes_core.looks_like_code(text):
            self.open_recipes(text)
        elif share_code and share_code.looks_like_code(text):
            self.open_share_import(text)
        else:
            return False
        return True

    def open_share_import(self, text: str = ""):
        self._profiles_widget.open_share_import(text)

    def copy_share_code(self):
        """Share code of the editor as it is now (saved or not)."""
        if _CORE_ERR:
            toast(_CORE_ERR, "error", 8000)
            return
        self._env_editor.commit_pending_edit()
        name = self.settings_manager.get_current_profile() or "Shared profile"
        try:
            code = profile_share_code(name, state_as_profile(self.capture_state()))
        except share_code.ShareCodeError as ex:
            toast(tr('Nothing to share: {value_1}').format(value_1=ex), "warn")
            return
        QApplication.clipboard().setText(code)
        toast(tr('Copied share code of the current editor state ({value_1} characters)').format(value_1=len(code)), "ok")

    def open_explain_dialog(self):
        p = self.collect_launch_payload()
        line = build_launch_line(p, "%command%", False) if (p["env"] or p["gs_cmd"]) else ""
        if not line:
            self.statusBar().showMessage(tr("The launch line is empty — nothing to explain"), 3000, "info")
            return
        PlanDialog(self.capture_state(), "explain", "Explain the launch line",
                   "Every part of the current launch string, decoded with its catalog description.",
                   text=line, parent=self).exec()

    def open_recipes(self, shared: str = ""):
        """The gallery; `shared` is a recipe code to look at first."""
        dlg = RecipeGallery(self.capture_state(), self)
        if shared:
            QTimer.singleShot(0, lambda: dlg.import_recipe(shared))
        if dlg.exec() == QDialog.Accepted and dlg.chosen:
            self.apply_recipe(dlg.chosen)

    def apply_recipe(self, r: "Recipe"):
        ops, notes = recipe_plan(r)
        why = recipe_requirement(r)
        title, sub = recipe_text(r)
        heading = tr("Recipe: {title}").format(title=title)
        dlg = PlanDialog(self.capture_state(), "recipe", heading, sub + (f"   ⚠ {why}" if why else ""), ops=ops,
                         gs_replace=r.gs_replace, parent=self, notes=[("warn", n) for n in notes])
        if dlg.exec() == QDialog.Accepted and dlg.result_state is not None:
            self.apply_state(dlg.result_state, heading)
            self.statusBar().showMessage(tr('Applied recipe “{value_1}” — Ctrl+Z to undo').format(value_1=title), 5000, "ok")

    # Drop a launch line (text) anywhere on the window → import preview
    def dragEnterEvent(self, e):          # noqa: N802
        md = e.mimeData()
        if md.hasText() and not md.hasUrls() and (
                looks_like_launch_text(md.text()) or recipes_core.looks_like_code(md.text())
                or (share_code is not None and share_code.looks_like_code(md.text()))):
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dropEvent(self, e):               # noqa: N802
        md = e.mimeData()
        if md.hasText() and not md.hasUrls():
            e.acceptProposedAction()
            QTimer.singleShot(0, lambda t=md.text(): self.open_import_dialog(t))
        else:
            super().dropEvent(e)

    # ===== Shortcuts / persisted UI state =====
    def _install_shortcuts(self):
        def sc(seq, fn, parent=None, ctx=Qt.WindowShortcut):
            s_ = QShortcut(QKeySequence(seq), parent or self)
            s_.setContext(ctx)
            s_.activated.connect(fn)
            return s_

        sc("Ctrl+F", self._focus_search)
        sc("Escape", self._clear_search, self._search, Qt.WidgetShortcut)
        for i in range(len(self._nav_tabs)):
            sc(f"Ctrl+{i + 1}", lambda i=i: self._switch_tab(i))
        sc("Ctrl+S", self._shortcut_save)
        sc("Ctrl+Shift+S", self.save_profile_as)
        sc("F5", lambda: self._game_card.play() if self._sidebar_stack.currentIndex() == self.TAB_GAMES else None)
        for lw in (self._settings_list, self._env_widget):
            sc("Delete", self._remove_current, lw, Qt.WidgetShortcut)
        sc("Ctrl+Shift+C", lambda: self._output_bar._copy_all(steam=False))
        sc("Ctrl+K", self._open_palette)
        sc("Ctrl+E", self.open_active_settings)
        sc("Ctrl+P", self._open_profile_menu)
        sc("F8", lambda: self._output_bar.set_folded(not self._output_bar.is_folded()))
        sc("F9", self._list_act.toggle)
        sc("Ctrl+D", self._toggle_current_fav)
        sc("Ctrl+Z", self.undo)
        sc("Ctrl+Shift+Z", self.redo)
        sc("Ctrl+Y", self.redo)
        sc("Ctrl+Shift+V", self.open_import_dialog)
        sc("Ctrl+R", self.open_recipes)
        sc("F1", self.open_shortcuts)
        sc("Ctrl+/", self.open_shortcuts)
        sc("Ctrl+,", self.open_appearance)

    # ===== Overview, profile switcher, room for the page =====
    def open_active_settings(self):
        self._env_editor.commit_pending_edit()
        ActiveSettingsDialog(self).exec()

    def _show_side_list(self, on: bool):
        self._sidebar.setVisible(on)

    def _open_profile_menu(self):
        self._build_profile_menu().exec(self._profile_chip.mapToGlobal(QPoint(0, self._profile_chip.height() + 4)))

    def _build_profile_menu(self) -> QMenu:
        """Switch profiles from any page. Loading is an undo step, so nothing typed is lost."""
        m = QMenu(self)
        m.setAttribute(Qt.WA_DeleteOnClose)
        cur = self.settings_manager.get_current_profile()
        names = sorted((str(n) for n in self.settings_manager.get_profiles()), key=str.casefold)
        for name in names[:25]:
            a = m.addAction(name.replace("&", "&&"))
            a.setCheckable(True)
            a.setChecked(name == cur)
            a.triggered.connect(lambda _c=False, n=name: self.load_profile_by_name(n))
        if len(names) > 25:
            m.addAction(tr("{count} more in the Profiles tab").format(count=len(names) - 25)).triggered.connect(
                lambda: self._switch_tab(self.TAB_PROFILES))
        if names:
            m.addSeparator()
        if cur:
            m.addAction(tr("Compare with the saved profile\u2026")).triggered.connect(self._show_unsaved_changes)
            a = m.addAction(tr("Save") + "\tCtrl+S")
            a.setEnabled(self._dirty)
            a.triggered.connect(self._shortcut_save)
        m.addAction(tr("Save as a new profile\u2026") + "\tCtrl+Shift+S").triggered.connect(self.save_profile_as)
        m.addAction(tr("Manage profiles") + "\tCtrl+5").triggered.connect(lambda: self._switch_tab(self.TAB_PROFILES))
        return m

    # ===== Feature pack 6: help, appearance, tasks, session, accessibility =====
    def open_shortcuts(self):
        ShortcutsDialog(self).exec()

    def open_appearance(self):
        dlg = AppearanceDialog(self)
        if dlg.exec() != QDialog.Accepted:
            return
        if dlg.restart_requested:
            self._restart_now()
        elif dlg.needs_restart:
            toast(tr("Appearance saved \u2014 it applies after a restart"), "ok", 9000,
                  (tr("Restart now"), self._restart_now))
        else:
            toast(tr("Settings saved"), "ok")

    def set_theme(self, theme: str):
        """From the menu. Themes are read at start-up, so this offers the restart."""
        self._qsettings.setValue("appearance/theme", theme)
        self._qsettings.sync()
        if theme == APPEARANCE["theme"]:
            return
        toast(tr("Theme saved: {theme}. It applies after a restart.").format(theme=tr(THEME_NAMES[theme])), "ok", 9000,
              (tr("Restart now"), self._restart_now))

    def _restart_now(self):
        self._restart_pending = True
        self.close()                     # asks about unsaved changes first; closeEvent starts the new copy

    def _update_tasks_btn(self):
        ts = TASKS.tasks()
        if not ts or not any(t["state"] == "running" for t in ts) and ts[-1]["state"] != "failed":
            self._tasks_btn.hide()                    # nothing to report; the list stays in the menu
            return
        run = [t for t in ts if t["state"] == "running"]
        if run:
            txt, col = f"\u27f3 {len(run)}", T["accent"]
            tip = tr("Running: ") + ", ".join(t["title"] for t in run)
        else:
            txt, col = "\u2716", T["danger"]
            tip = tr("Last task: ") + ts[-1]["title"]
        if self._tasks_btn.isVisible() and (txt, col, tip) == self._tasks_shown:
            return                                    # a scan reports every game: do not restyle each time
        self._tasks_shown = (txt, col, tip)
        self._tasks_btn.setText(txt)
        self._tasks_btn.setToolTip(tip + tr("\nClick for the task list"))
        self._tasks_btn.setAccessibleName(tr("Background tasks"))
        self._tasks_btn.setStyleSheet(
            f"QPushButton{{background:transparent;border:1px solid {T['border_hi']};border-radius:8px;"
            f"color:{col};padding:2px 10px;font-weight:700;}}QPushButton:hover{{border-color:{col};}}")
        self._tasks_btn.show()

    def _driver_lint_report(self):
        """After a driver change: lint every profile against this machine and summarise."""
        from .profile_io import lint_profile
        hit = []
        for name, prof in self.settings_manager.get_profiles().items():
            if isinstance(prof, dict):
                issues = [i for i in lint_profile(prof, SYSHUB.info) if i.sev in ("error", "warn")]
                if issues:
                    hit.append(f"{name} ({', '.join(sorted({i.code for i in issues}))})")
        if hit:
            toast(tr('New driver: {value_1} profile(s) have lint findings — ').format(value_1=len(hit)) + "; ".join(hit[:5]), "warn", 20000)

    def _open_bisect(self):
        self._switch_tab(self.TAB_CRASH)
        self._crash_lab.show_tab(CRASH_SEARCH)

    def _open_crash_triage(self):
        self._switch_tab(self.TAB_CRASH)
        self._crash_lab.show_tab(CRASH_TRIAGE)

    def _tasks_menu(self):
        m = QMenu(self)
        ts = TASKS.tasks()
        if not ts:
            m.addAction(tr("No background tasks yet")).setEnabled(False)
        now = time.monotonic()
        for t in reversed(ts):
            glyph = {"running": "\u27f3", "done": "\u2714", "failed": "\u2716"}.get(t["state"], "\u2022")
            tail = t["detail"] or {"running": "running\u2026", "done": "done", "failed": "failed"}[t["state"]]
            a = m.addAction(f"{glyph}  {t['title']}  \u2014  {tail}  ({(t['t1'] or now) - t['t0']:.0f}s)")
            if t["nav"]:
                a.triggered.connect(lambda _c=False, n=t["nav"]: self.navigate_to(n))
        m.addSeparator()
        m.addAction(tr("Clear finished")).triggered.connect(TASKS.clear_finished)
        anchor = self._tasks_btn if self._tasks_btn.isVisible() else self._menu_btn
        m.exec(anchor.mapToGlobal(QPoint(0, anchor.height())))

    def load_profile_by_name(self, name: str, *, confirm_unsaved: bool = True) -> bool:
        if name not in self.settings_manager.get_profiles():
            return False
        self._settle_pending_edits()
        if confirm_unsaved and self._dirty:
            answer = QMessageBox.question(
                self, tr("Unsaved changes"),
                tr('Profile "{value_1}" has unsaved changes.\n\nSave them before switching profiles?').format(
                    value_1=self.settings_manager.get_current_profile() or ""),
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
            if answer == QMessageBox.Save:
                self._output_bar._save_to_profile()
                if self._dirty:             # save refused, cancelled or failed
                    return False
            elif answer != QMessageBox.Discard:
                return False
        if not self.settings_manager.load_profile(name):
            return False
        self._on_profile_loaded(name)
        self._settle_pending_edits()
        self._profiles_widget._refresh()
        return True

    def _palette_recent(self) -> List[str]:
        v = self._qsettings.value("palette/recent", [])
        if isinstance(v, str):
            v = [v] if v else []
        return [str(x) for x in (v or [])]

    def _palette_remember(self, it: dict):
        rid = f'{it["kind"]}|{it["key"]}'
        self._qsettings.setValue("palette/recent", ([rid] + [x for x in self._palette_recent() if x != rid])[:12])



    def _install_a11y(self):
        self.setAccessibleName(APP_TITLE)
        for btn in self._nav_tabs:
            btn.setFocusPolicy(Qt.TabFocus)            # reachable with Tab, never steals focus on click
        for w, nm in ((self._undo_btn, "Undo"), (self._redo_btn, "Redo")):
            w.setAccessibleName(nm)
        for w in (self._undo_btn, self._redo_btn, self._recipes_btn, self._profile_chip):
            w.setFocusPolicy(Qt.TabFocus)
        self._menu_btn.setFocusPolicy(Qt.TabFocus)
        self._menu_btn.setAccessibleName(tr("Menu: appearance, shortcuts, tasks"))
        self._search.setAccessibleName(tr("Filter the current list"))
        for lw, nm in ((self._settings_list, "DRS settings list"), (self._env_widget, "Environment variables list"),
                       (self._arch_list, "GPU architecture list"), (self._flm_sidebar, "Extra tools list"),
                       (self._games_list.list, "Games list")):
            lw.setAccessibleName(nm)
        chain = [*self._nav_tabs, self._undo_btn, self._redo_btn, self._recipes_btn, self._log_btn,
                 self._lint_btn, self._tasks_btn, self._profile_chip, self._menu_btn, self._search,
                 self._chip_set, self._chip_fav, self._chip_new]
        for a, b in zip(chain, chain[1:]):
            QWidget.setTabOrder(a, b)

    def _focus_search(self):
        self._list_act.setChecked(True)
        if self._search.isEnabled():
            self._search.setFocus()
            self._search.selectAll()

    def _clear_search(self):
        self._search.clear()
        self._filter("")

    def _shortcut_save(self):
        self._output_bar._save_to_profile()              # asks for a name when no profile is loaded

    def save_profile_as(self):
        """Save the editor under a new name, from any page. On a game's card its name is suggested."""
        profiles = self.settings_manager.get_profiles()
        game = self._game_card.game if self._sidebar_stack.currentIndex() == self.TAB_GAMES else None
        cur = self.settings_manager.get_current_profile()
        suggest = game.name if game and game.name not in profiles else unique_profile_name(cur, profiles) if cur else ""
        name, ok = QInputDialog.getText(self, tr("Save as a new profile"), tr("Profile name:"), text=suggest)
        if not ok or not self._profiles_widget.save_as(name):
            return
        name = name.strip()
        text = tr("Saved to: {path}").format(path=name)
        action = None
        if game and not LINKS.get(game.key).get("profile"):
            action = (tr("Link to {game}").format(game=game.name),
                      lambda: LINKS.assign(game.key, name, name=game.name, launcher=game.launcher))
        self.statusBar().showMessage(text)
        toast(text, "ok", 9000 if action else 3000, action)

    def _restore_ui_state(self):
        try:
            geo = self._qsettings.value("window/geometry")
            if geo is not None:
                self.restoreGeometry(geo)
            else:
                self.resize(1440, 900)
            split = self._qsettings.value("window/splitter")
            if split is not None:
                self._splitter.restoreState(split)
            self._output_bar.set_folded(_qbool(self._qsettings.value("window/output_folded", False)))
            tab = int(self._qsettings.value("window/tab", 0))
            if 0 < tab < len(self._nav_tabs):
                self._switch_tab(tab)
        except Exception:
            _log.debug("ignored error", exc_info=True)
            self.resize(1440, 900)

    def resizeEvent(self, e):             # noqa: N802
        super().resizeEvent(e)
        if hasattr(self, "_brand"):
            self._fit_nav()

    def eventFilter(self, obj, ev):       # noqa: N802
        # A badge, the profile chip or the lint pill changed width: the nav bar may need another step.
        if ev.type() == QEvent.LayoutRequest and obj is self._nav_layout.parentWidget():
            self._fit_nav()
        elif ev.type() == QEvent.KeyPress and obj is self._search and self._filter_key(ev):
            return True
        return super().eventFilter(obj, ev)

    def _fit_nav(self):
        """Shrink the nav bar step by step until it fits the window: wordmark off, then the words of
        the buttons on the right, then the tabs' glyphs, then their titles. (It used to be squeezed instead, so the tabs overlapped.)"""
        lay = self._nav_layout
        rest = tuple(lay.itemAt(i).minimumSize().width() for i in range(lay.count())
                     if lay.itemAt(i).widget() not in (self._brand, self._nav_seg))
        inset = 2 * self.FRAME if LOOK else 0
        width = self.width() - inset                  # the nav spans the central widget inside its margins
        narrow = width <= 1024
        # Reserve room for compact controls even if another pane widens the window slightly.
        budget = self.minimumWidth() - inset if narrow else width
        sig = (width, budget, rest, tuple((t._badge.text(), t.isChecked()) for t in self._nav_tabs))
        if sig == self._nav_sig:                      # our own steps post LayoutRequests too
            return
        self._nav_sig = sig
        margins = (6, 0, 6, 0) if narrow else (16, 0, 14, 0)
        lay.setContentsMargins(*margins)
        for brand_compact, level, short in ((False, 0, False), (True, 0, False), (True, 0, True), (True, 1, True),
                                            (True, 2, True), (True, 3, True), (True, 4, True)):
            self._brand.set_compact(brand_compact)
            self._nav_seg.set_compact(level)
            self._nav_seg.updateGeometry()            # drop the layout's cached size of the segment
            # the buttons on the right drop their words before the tabs do (glyph + tooltip stay)
            if short != self._nav_short:
                self._nav_short = short
                self._set_lint_button(*self._lint_counts)
                self._update_log_btn()
                self._update_window_title()           # the chip: its colour and dot say "unsaved" as well
            self._menu_btn.setText("\u2699" if short else tr("\u2699  Menu  \u25be"))
            self._recipes_btn.setText("\u2726" if short else tr("\u2726 Recipes"))
            lay.invalidate()
            if lay.minimumSize().width() <= budget:
                break

    def closeEvent(self, event):          # noqa: N802
        restart = self._restart_pending
        answered = self._closing_for_tasks           # closed a moment ago, waited for a background task
        if self._closing_for_tasks:
            if TASKS.running():
                event.ignore()
                return
            self._closing_for_tasks = False
        self._settle_pending_edits()
        if answered:
            pass
        elif self._dirty:
            name = self.settings_manager.get_current_profile() or ""
            box = QMessageBox.question(
                self, tr("Unsaved changes"),
                tr('Profile "{value_1}" has unsaved changes.\n\nSave them before closing?').format(value_1=name),
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
                QMessageBox.Save)
            if box == QMessageBox.Cancel:
                self._restart_pending = False    # a later plain close must not start a new copy
                event.ignore()
                return
            if box == QMessageBox.Save:
                self._output_bar._save_to_profile()
                if self._dirty:          # save failed (profile_saved never fired)
                    self._restart_pending = False
                    event.ignore()
                    return
            else:
                draft.clear()
        else:
            self._write_draft()          # without a profile nothing was asked: the edits come back on start
        self._draft_timer.stop()
        try:
            self._qsettings.setValue("window/geometry", self.saveGeometry())
            self._qsettings.setValue("window/splitter", self._splitter.saveState())
            self._qsettings.setValue("window/tab", self._sidebar_stack.currentIndex())
            self._qsettings.setValue("window/output_folded", self._output_bar.is_folded())
            self._save_session()
        except Exception:
            _log.debug("ignored error", exc_info=True)
        try:
            SYSHUB.shutdown()
            if self._built_game_card is not None:
                self._built_game_card.shutdown()
            if self._extra_tools.is_built("dllmgr"):
                self._extra_tools.dllmgr.shutdown()
            if self._extra_tools.is_built("frametime"):
                self._extra_tools.frametime.shutdown()
            TASKS.request_shutdown()
            if TASKS.running():
                # Keep the event loop processing while QThreads finish.
                self._closing_for_tasks = True
                self._closing_polls = 0
                event.ignore()
                self.hide()
                QTimer.singleShot(150, self._poll_pending_close)
                return
        except Exception:
            _log.exception("failed to initiate worker shutdown")
            event.ignore()
            return
        self._restart_pending = False
        draft.release()                  # the new copy reads it
        if restart:
            _spawn_restart()
        super().closeEvent(event)

    def _poll_pending_close(self):
        if not self._closing_for_tasks:
            return
        if not TASKS.running():
            self.close()
            return
        # Counted, not timed: a suspended computer or a blocked event loop gives the task no time to stop.
        self._closing_polls += 1
        if self._closing_polls > 80:                  # about 12 seconds
            # Refuse to destroy still-running QThreads, but let the user retry.
            self._closing_for_tasks = False
            self._restart_pending = False
            self.show()
            QMessageBox.warning(self, tr("Background task still running"),
                                tr("A background operation has not stopped yet. "
                                "The window remains open to avoid corrupting files or "
                                "terminating a QThread while it is running. "
                                "Try closing again after the operation finishes."))
            return
        QTimer.singleShot(150, self._poll_pending_close)

    # ===== Dirty tracking / badges =====
    def _mark_dirty(self, *_):
        self._state_timer.start()
        if self.settings_manager.get_current_profile() and not self._dirty and not self._restoring:
            self._set_dirty(True)

    def _set_dirty(self, dirty: bool):
        self._dirty = dirty
        self._output_bar.set_dirty(dirty)
        self._update_window_title()
        self._update_saved_hint()
        self._draft_timer.start()

    def _refresh_badges(self, *_):
        n_drs = len(self.settings_manager.get_settings_list())
        self._settings_tab.set_badge(str(n_drs) if n_drs else "")
        arch = self.settings_manager.get_arch()
        self._arch_tab.set_badge(arch.code if arch else "")
        n_env = len(self._env_widget.get_env_dict())
        if self._gamescope.is_enabled():
            n_env += 1
        self._env_tab.set_badge(str(n_env) if n_env else "")
        n_prof = len(self.settings_manager.get_profiles())
        self._profiles_tab.set_badge(str(n_prof) if n_prof else "")
        n_linked = sum(LINKS.counts().values())
        self._games_tab.set_badge(str(n_linked) if n_linked else "")

    # ===== Tab switching =====
    def _set_empty_page(self, idx: int):
        glyph, title, hint = self.EMPTY_HINTS.get(idx, ("\u25c7", "", ""))
        self._placeholder.set_content(glyph, tr(title) if title else "", tr(hint) if hint else "")

    def _switch_tab(self, idx):
        perf = GuiPerfTimer("MainWindow.switch_tab")
        # Save current right-panel index for the tab we're leaving
        prev = self._sidebar_stack.currentIndex()
        self._tab_right_memory[prev] = self._right_stack.currentIndex()

        self._sidebar_stack.setCurrentIndex(idx)
        # Select the destination in one operation. The exclusive NavSegment
        # group unchecks the previous button, so the pill and page cannot
        # disagree even when moving to a tab left of the active tab.
        self._nav_tabs[idx].setChecked(True)

        # The filter only applies to the long lists.
        filterable = idx in (self.TAB_DRS, self.TAB_ENV, self.TAB_GAMES)
        self._search.setEnabled(filterable)
        self._search.setVisible(filterable)
        self._placeholder.set_action_visible("filter", filterable)
        self._chips.setVisible(idx in (self.TAB_DRS, self.TAB_ARCH, self.TAB_ENV))
        self._chip_new.setVisible(idx == self.TAB_ENV)

        # Re-apply whatever is typed in the search box to the list we just
        # switched to, so filtering never looks stale across tabs.
        if idx == self.TAB_DRS:
            self._populate_settings(self._search.text())
        elif idx == self.TAB_ENV:
            self._env_widget.populate(self._search.text())
        elif idx == self.TAB_ARCH:
            self._populate_arch_list()
        elif idx == self.TAB_GAMES:
            self._games_list.set_filter(self._search.text())

        self._set_empty_page(idx)

        if idx == self.TAB_PROFILES:
            self._right_stack.setCurrentIndex(self.PAGE_LUTRIS)
            self._refresh_sync_previews()
        elif idx == self.TAB_GAMES:
            self._right_stack.setCurrentIndex(self.PAGE_GAMES if self._game_card.game else self.PAGE_EMPTY)
        elif self._tab_right_memory.get(idx, self.PAGE_EMPTY) != self.PAGE_EMPTY and idx != self.TAB_ARCH:
            self._right_stack.setCurrentIndex(self._tab_right_memory[idx])
        else:
            self._show_tab_page(idx)
        self._update_saved_hint()
        perf.report()

    def _show_tab_page(self, idx: int):
        """The page that goes with what is selected in the tab's list."""
        page = {self.TAB_PROFILES: self.PAGE_LUTRIS, self.TAB_TOOLS: self.PAGE_TOOLS,
                self.TAB_CRASH: self.PAGE_CRASH}.get(idx, self.PAGE_EMPTY)
        if idx == self.TAB_ARCH:
            arch = self.settings_manager.get_arch()
            if arch:
                self._arch_detail.set_arch(arch)
                page = self.PAGE_ARCH
        elif idx == self.TAB_GAMES:
            page = self.PAGE_GAMES if self._game_card.game else self.PAGE_EMPTY
        elif idx in (self.TAB_DRS, self.TAB_ENV):
            item = (self._settings_list if idx == self.TAB_DRS else self._env_widget).currentItem()
            key = item.data(Qt.UserRole) if item else None
            if key:                                      # these show the page as well
                (self._open_setting if idx == self.TAB_DRS else self._open_env_var)(key)
                return
        self._right_stack.setCurrentIndex(page)

    # ===== Settings =====
    def _populate_settings(self, filter_text: str = "", quiet: bool = False):
        current_item = self._settings_list.currentItem()
        current_id = current_item.data(Qt.UserRole) if current_item else None

        state = self.settings_manager.get_settings_list()
        custom = sorted(k for k in state if drs_lookup(k) is None)
        self._shown_custom_drs = frozenset(custom)
        self._settings_list.populate(self.all_settings + [custom_drs_setting(k) for k in custom],
                                     state, filter_text)
        self._seen_set_ids = frozenset(state)

        if current_id:
            for i in range(self._settings_list.count()):
                item = self._settings_list.item(i)
                if item.data(Qt.UserRole) == current_id:
                    if quiet:
                        self._settings_list.blockSignals(True)
                    self._settings_list.setCurrentItem(item)
                    if quiet:
                        self._settings_list.blockSignals(False)
                    break

    def _filter(self, text):
        # Route the search box to whichever list is actually visible. Before
        # this, typing in the search box always filtered the DRS Settings
        # list even while on the Env Vars tab — so filtering silently did
        # nothing for the 62 DXVK/VKD3D/NVIDIA __GL vars.
        active = self._sidebar_stack.currentIndex()
        if active == self.TAB_ENV:
            self._env_widget.populate(text)
        elif active == self.TAB_DRS:
            self._populate_settings(text)
        elif active == self.TAB_GAMES:
            self._games_list.set_filter(text)

    def _open_setting(self, setting_id):
        setting = self._settings_list._by_id.get(setting_id) or drs_lookup(setting_id)
        if setting:
            self._setting_editor.set_setting(setting)
            self._update_saved_hint()
            # Only steal the right panel if the DRS Settings sidebar page is
            # actually the one showing. Without this guard, anything that
            # re-fires currentItemChanged on the (hidden) settings list --
            # e.g. _populate_settings() restoring the previously-selected
            # item after a rebuild -- pops the setting editor into view even
            # while the user is looking at a completely different tab, like
            # Profiles. The editor's content is still kept up to date above;
            # we just don't force it on screen.
            if self._sidebar_stack.currentIndex() == self.TAB_DRS:
                self._right_stack.setCurrentIndex(self.PAGE_SETTING)

    def _on_setting_cleared(self):
        # Fired when the currently-open setting's value is removed (via the
        # Remove Setting button). The editor panel should stay visible,
        # showing the setting with nothing selected yet (SettingEditorWidget
        # already rebuilds itself for this) - it must NOT fall back to the
        # placeholder page, which used to hide the whole right-hand panel.
        pass

    def _open_env_var(self, var_name: str):
        if var_name == EnvVarsWidget.GAMESCOPE_KEY:
            # Gamescope's settings are real argv flags, not KEY=VALUE env
            # vars — show the CLI-flag builder panel instead.
            if self._sidebar_stack.currentIndex() == self.TAB_ENV:
                self._right_stack.setCurrentIndex(self.PAGE_GAMESCOPE)
            return
        ev = env_def(var_name)
        if ev:
            self._env_editor.set_var(ev)
            self._update_saved_hint()
            # Same guard as _open_setting: don't yank the right panel onto
            # the env var editor unless the Env Vars sidebar page is what's
            # actually showing right now.
            if self._sidebar_stack.currentIndex() == self.TAB_ENV:
                self._right_stack.setCurrentIndex(self.PAGE_ENV)

    # ===== Architecture =====
    def _populate_arch_list(self):
        self._arch_list.populate(GPU_ARCHS, self.settings_manager.get_arch(),
                                 self._chip_set.isChecked(), self._chip_fav.isChecked())

    def _select_architecture(self, arch: GPUArch):
        self.settings_manager.set_arch(arch)
        # The arch_changed signal will update the UI, but we update immediately too
        self._arch_detail.set_arch(arch)
        self._right_stack.setCurrentIndex(self.PAGE_ARCH)
        self._populate_arch_list()
        self.statusBar().showMessage(tr('Selected architecture: {value_1} ({value_2})').format(value_1=arch.name,
                                        value_2=arch.code))

    def _clear_architecture(self):
        self.settings_manager.set_arch(None)
        # The arch_changed signal will update the UI
        self._right_stack.setCurrentIndex(self.PAGE_EMPTY)
        self._populate_arch_list()
        self.statusBar().showMessage(tr("Architecture cleared"))

    def _update_arch_ui(self):
        """Called when arch changes (via settings_manager.arch_changed)."""
        arch = self.settings_manager.get_arch()
        self._populate_arch_list()
        if arch:
            self._arch_detail.set_arch(arch)
            # Only switch to arch detail if the arch tab is active
            if self._sidebar_stack.currentIndex() == self.TAB_ARCH:
                self._right_stack.setCurrentIndex(self.PAGE_ARCH)
        else:
            self._arch_detail.set_arch(None)
            if self._sidebar_stack.currentIndex() == self.TAB_ARCH:
                self._right_stack.setCurrentIndex(self.PAGE_EMPTY)
        self.statusBar().showMessage(tr("Architecture updated") if arch else tr("Architecture cleared"))

    # ===== General UI updates =====
    def _on_setting_changed(self):
        # This fires on every single setting edit (settings_changed signal),
        # so it must stay cheap. It used to call _populate_settings(), which
        # clears and rebuilds the entire ~130-item sidebar list (with fresh
        # QListWidgetItem/QFont objects) on every keystroke-adjacent click.
        # refresh_colors() just re-colors the existing items in place.
        state = self.settings_manager.get_settings_list()
        count = len(state)
        arch = self.settings_manager.get_arch()
        arch_str = f" [Arch: {arch.code}]" if arch else ""
        env_count = len(self._env_widget.get_env_dict()) if hasattr(self, '_env_widget') else 0
        env_str = f" · {env_count} env var{'s' if env_count != 1 else ''}" if env_count else ""
        self.statusBar().showMessage(tr('{value_1} setting{value_2} configured{value_3}{value_4}').format(value_1=count,
                                        value_2='s' if count != 1 else '',
                                        value_3=arch_str,
                                        value_4=env_str))
        self._settings_list.refresh_colors(state)
        custom_now = frozenset(k for k in state if drs_lookup(k) is None)
        if custom_now != self._shown_custom_drs:
            self._populate_settings(self._search.text() if self._sidebar_stack.currentIndex() == self.TAB_DRS
                                    else "", quiet=True)
        elif self._settings_list.only_set and \
                frozenset(state) != self._seen_set_ids:
            self._populate_settings(self._search.text() if self._sidebar_stack.currentIndex() == self.TAB_DRS else "",
                                    quiet=True)
        self._refresh_badges()

    def _create_support_bundle(self):
        """'Sorun bildir': one anonymised zip with system info, DRSTool's debug log and the saved profiles."""
        default = Path.home() / f"drstool-report-{time.strftime('%Y%m%d-%H%M%S')}.zip"
        answer = QMessageBox.question(
            self, tr("Support bundle privacy preview"),
            tr("The bundle can include:\n\n"
            "• System and GPU/driver information\n"
            "• Saved profile settings (without known credentials)\n"
            "• Diagnostic debug logs (automatically redacted)\n\n"
            "Please inspect the zip contents before sharing; no automated scrubber can "
            "guarantee removal of all sensitive information. Continue?"),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        path, _ = QFileDialog.getSaveFileName(self, tr("Create support bundle"), str(default), "Zip archive (*.zip)")
        if not path:
            return
        try:
            out = support_bundle.build(Path(path), self.settings_manager.get_profiles(),
                                       support_bundle.system_lines(SYSHUB.info))
        except Exception as ex:
            toast(tr('Support bundle failed: {value_1}').format(value_1=ex), "error")
            return
        toast(tr('Support bundle saved: {value_1}').format(value_1=out), "ok", 6000)

    def _toggle_logging(self):
        """One click: off -> ON (verbose); on or custom -> OFF."""
        self._env_widget.set_logging(self._env_widget.logging_state() == "off")
        # Re-open the visible env var so its editor shows the new value.
        name = getattr(self._env_editor, "_current_name", "")
        ev = env_def(name)
        if ev:
            self._env_editor.set_var(ev)

    def _update_log_btn(self):
        st = self._env_widget.logging_state()
        txt, col = {"on": ("\u25cf Log on", T['accent']),
                    "off": ("\u25cb Log off", T['muted']),
                    "mixed": ("\u25d0 Log custom", T['warn'])}[st]
        self._log_btn.setText(tr(txt)[0] if self._nav_short else tr(txt))
        self._log_btn.setAccessibleName(tr(txt))
        self._log_btn.setToolTip(
            tr(txt).lstrip("\u25cf\u25cb\u25d0 ") + "\n\n" + tr("One-click logging control for all env vars.\n"
            "Off  -> every log level = none/off\n"
            "On   -> verbose: every log level at debug/warn (not trace),\n"
            "        WINEDEBUG = Proton log channels + warn+all\n"
            "Click: Off -> On, On/custom -> Off."))
        self._log_btn.setStyleSheet(
            pill_ss(col))

    def _on_env_changed(self):
        self._update_log_btn()
        env_count = len(self._env_widget.get_env_dict())
        arch = self.settings_manager.get_arch()
        arch_str = f" [Arch: {arch.code}]" if arch else ""
        drs_count = len(self.settings_manager.get_settings_list())
        self.statusBar().showMessage(
            tr('{value_1} DRS setting{value_2} · {value_3} env var{value_4} set{value_5}').format(value_1=drs_count,
               value_2='s' if drs_count != 1 else '',
               value_3=env_count,
               value_4='s' if env_count != 1 else '',
               value_5=arch_str)
        )
        # Keep output bar Copy All up to date
        self._output_bar._update()
        self._refresh_badges()
        keys_now = frozenset(self._env_widget.get_env_dict())
        custom_changed = ({k for k in keys_now if k not in _ENV_BY_NAME}
                          != {k for k in self._seen_env_keys if k not in _ENV_BY_NAME})
        if (self._env_widget.only_set or custom_changed) and keys_now != self._seen_env_keys:
            self._env_widget.populate(self._search.text() if self._sidebar_stack.currentIndex() == self.TAB_ENV else "")
        self._seen_env_keys = frozenset(self._env_widget.get_env_dict())

    def _on_profile_loaded(self, name):
        self._env_editor.discard_pending_edit()
        self._pending_label = tr("Load profile “{name}”").format(name=name)
        self.paused.clear()
        if self.settings_manager.load_warnings:
            toast(tr('Profile “{value_1}”: {value_2}').format(
                value_1=name, value_2="; ".join(self.settings_manager.load_warnings)), "warn", 8000)
        # 1. Reset and reload env vars from profile
        saved_env = self.settings_manager.get_loaded_env_vars()
        self._env_widget.load_values(saved_env)
        # 1b. Restore Gamescope CLI-flag builder state from profile
        self._gamescope.load_flag_values(
            self.settings_manager.get_loaded_gamescope_enabled(),
            self.settings_manager.get_loaded_gamescope_flags(),
        )
        # 2. Refresh editors from the newly loaded state.
        if self._env_editor._current_ev is not None:             # it still shows the values of before
            self._env_editor.set_var(self._env_editor._current_ev)
        if self._setting_editor._current_setting is not None:
            self._setting_editor.set_setting(self._setting_editor._current_setting)
        # 3. Clear per-tab right-panel memory so tabs start fresh
        self._tab_right_memory = {}
        # 4. Repopulate lists (the search box only filters the DRS list while
        #    the DRS tab is showing — an env filter must not hide DRS rows)
        self._populate_settings(self._search.text()
                                if self._sidebar_stack.currentIndex() == self.TAB_DRS else "")
        self._populate_arch_list()
        # 5. The open setting or variable stays open and shows the profile's value
        self._show_tab_page(self._sidebar_stack.currentIndex())
        self._env_widget.set_gamescope_enabled(self._gamescope.is_enabled())
        self._refresh_badges()
        # Loading replays settings/env/gamescope changes; none of that is an
        # unsaved edit.
        self._set_dirty(False)
        self.statusBar().showMessage(tr('Loaded profile: {value_1}').format(value_1=name))

    def _update_window_title(self, *_):
        name = self.settings_manager.get_current_profile()
        if not name:
            self._dirty = False
            self.setWindowTitle(APP_TITLE)
            self._profile_chip.setText(tr("\u25cb  No profile"))
            self._profile_chip.setToolTip(tr("Save a profile in the Profiles tab (Ctrl+5)"))
            self._style_chip(T["muted"], False)
            return
        mark = " •" if self._dirty else ""
        self.setWindowTitle(f"{APP_TITLE} — {name}{mark}")
        if self._dirty:
            self._profile_chip.setText(self._chip_text("\u25cf", name, "" if self._nav_short else tr("  \u2022 unsaved")))
            self._profile_chip.setToolTip(tr("Unsaved changes. Click to switch profiles or compare  (Ctrl+P)"))
            self._style_chip(T["warn"], True)
        else:
            self._profile_chip.setText(self._chip_text("\u25c9", name))
            self._profile_chip.setToolTip(tr("Click to switch profiles or compare  (Ctrl+P)"))
            self._style_chip(T["text2"], True)

    def _on_profile_save_error(self, message: str):
        # Profile persistence failures are silent data-loss risks (the user
        # thinks they clicked "Save" and it worked) — a status bar blip
        # isn't enough visibility for that, so use a modal warning.
        QMessageBox.warning(self, tr("Profile Save Failed"), message)
