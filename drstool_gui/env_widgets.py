"""Environment variable list and editor pages."""

import re
import shlex
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from drstool_core.models import EnvVarDef

from drstool_core.i18n import translate

from .i18n import caps, current_language, tr
from .catalog_data import (
    ALL_ENV_VARS, DXVK_CONFIG_KEY_NAMES, DXVK_CONFIG_KEYS, DXVK_KEY_GROUPS, ENV_CATEGORY_ORDER,
    grouped_names, LOG_ENV_OFF, LOG_ENV_ON, LOG_ENV_UNSET_OFF, LOG_VKD3D_CONFIG_FLAGS,
    NEW_ENV_VARS, VKD3D_CONFIG_DESCS, VKD3D_FLAG_GROUPS, vkd3d_config_tokens,
)
from .effect_badge import EffectBadge
from .favorites import FAVS
from .perf_trace import GuiPerfTimer
from .field_check import watch
from .lookup import _ENV_BY_NAME, _ENV_NAME_RX, CUSTOM_ENV_CAT, env_def
from .setting_editor import (
    _make_scrollable_control_area, EDITOR_CRUMB_SS, EDITOR_DESC_SS, EDITOR_TITLE_SS, EDITOR_VALUE_SS,
    FLAG_BTN_SS, option_flow,
)
from .settings_manager import SettingsManager
from drstool_core.textmatch import matches, words
from drstool_core.validate import check_int
from .sysinfo import dxvk_cfg_unavailable, env_unavailable, unavail_banner, vkd3d_flag_unavailable
from .theme import btn_ss, caption, HINT_SS, LOOK, T
from .widgets import (
    SelectableSidebarList,
    _LINEEDIT_QSS, _NO_SCROLL_FILTER, _set_layout_enabled, BadgeElidedLabel, FitTitle, make_header_item, make_list_item,
    setup_sidebar_list, update_list_item,
)


# ============================================================================
# Env Vars Tab Widget
# ============================================================================

# ============================================================================
# Env Var List Widget  (left sidebar — same pattern as SettingsListWidget)
# ============================================================================

# One stylesheet per config page (set on the page's container) instead of one
# setStyleSheet() per label/button/combo — dozens of per-widget style
# recalculations were what made the page build slowly and visibly re-flow.
_CFG_PAGE_QSS = FLAG_BTN_SS + f"""
QLabel#cfgGroup{{ color:{T['text']}; font-size:13px; font-weight:600; padding:14px 0 4px 0; }}
QLabel#cfgDesc{{ color:{T['muted']}; font-size:12px; }}
QLabel#cfgKey{{ color:{T['text']}; font-family:{T['mono']}; font-size:12px; }}
{_LINEEDIT_QSS}
"""


def _group_title(title: str) -> str:
    """Section title as shown. The stored one starts with an emoji and is also the key that a
    user catalog refers to, so it is only trimmed here."""
    return tr(re.sub(r"^[^\w]+", "", title))


class _LazyCombo(QComboBox):
    """Combo that only holds its current text until the popup is first opened
    (items are filled in then). A page with ~45 of these used to spend most of
    its build time in addItem()."""

    def __init__(self, options, current=""):
        super().__init__()
        self._opts = list(options)
        self._filled = False
        self.addItem(current)

    def _fill(self):
        if self._filled:
            return
        self._filled = True
        cur = self.currentText()
        self.blockSignals(True)
        self.clear()
        self.addItems([""] + self._opts)
        for i in range(self.count()):
            if self.itemText(i).lower() == cur.lower():
                self.setCurrentIndex(i)
                break
        else:
            self.addItem(cur)
            self.setCurrentText(cur)
        self.blockSignals(False)

    def showPopup(self):
        self._fill()
        super().showPopup()

    def keyPressEvent(self, e):
        self._fill()
        super().keyPressEvent(e)


class EnvVarsWidget(SelectableSidebarList):
    """
    Left-sidebar list of every env var category (DXVK, VKD3D-Proton, forks,
    NVIDIA, Proton, Wine, FLM, Gamescope, ...). Drawn by SidebarDelegate:
    set vars get a green dot and their value previewed on the right.
    """
    env_var_selected = Signal(str)   # emits var name
    env_changed = Signal()           # emits when a value changes (forwarded from editor)

    GAMESCOPE_KEY = "__GAMESCOPE_FLAGS__"

    def __init__(self, settings_manager: SettingsManager, parent=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        # { var_name: current_value_str }  — single source of truth
        self._values: Dict[str, str] = {}
        self._gamescope_on = False
        self._visible: Dict[str, tuple[QListWidgetItem, QListWidgetItem]] = {}
        self._displayed_values: Dict[str, str] = {}
        self.only_set = False
        self.only_fav = False
        self.only_new = False
        self._membership_timer = QTimer(self)
        self._membership_timer.setSingleShot(True)
        self._membership_timer.timeout.connect(
            lambda: self.populate(self.property("filterText") or ""))

        self.setSelectionMode(QListWidget.SingleSelection)
        self.itemClicked.connect(self._on_item_clicked)
        self.currentItemChanged.connect(self._on_current_item_changed)
        setup_sidebar_list(self)
        self.populate()

    @staticmethod
    def _categories() -> List[tuple]:
        """
        (label, [EnvVarDef]) in display order, derived from ALL_ENV_VARS.
        This used to be a hand-written list that silently left out the
        "DXVK Forks" / "VKD3D Forks" categories, so those vars existed in the
        catalog (and in profiles / Lutris sync) but never showed up here.
        Any category not named in ENV_CATEGORY_ORDER is appended at the end
        rather than dropped.
        """
        groups: Dict[str, List[EnvVarDef]] = {}
        for ev in ALL_ENV_VARS:
            groups.setdefault(ev.cat, []).append(ev)
        order = [c for c in ENV_CATEGORY_ORDER if c in groups]
        order += [c for c in groups if c not in order]
        return [(c, groups[c]) for c in order]

    def _all_categories(self) -> List[tuple]:
        """Catalog categories + one for set variables the catalog doesn't know
        (imported launch lines, hand-edited profiles) so they stay editable."""
        cats = self._categories()
        custom = sorted(n for n in self._values if n not in _ENV_BY_NAME)
        if custom:
            cats.append((CUSTOM_ENV_CAT, [ev for n in custom if (ev := env_def(n))]))
        return cats

    def _filter_signature(self, text: str):
        return (text, self.only_set, self.only_fav, self.only_new, current_language())

    def filter_is_current(self, text: str) -> bool:
        return (getattr(self, "_populated_filter", None) == self._filter_signature(text)
                and not self._membership_timer.isActive())

    def _matches_var(self, ev, query, language):
        return ((not query or matches(query, ev.name, ev.cat, translate(ev.cat, language),
                                      ev.desc, translate(ev.desc, language), self._values.get(ev.name, "")))
                and (not self.only_set or ev.name in self._values)
                and (not self.only_fav or FAVS.is_fav("env", ev.name))
                and (not self.only_new or ev.name in NEW_ENV_VARS))

    def populate(self, filter_text: str = ""):
        """
        (Re)build the list. With filter_text, only vars whose name, category,
        description or current value match are shown; empty categories are
        skipped entirely.
        """
        perf = GuiPerfTimer("EnvVars.populate")
        self._membership_timer.stop()
        same_filter = self.property("filterText") == filter_text
        scroll = self.verticalScrollBar().value()
        self._populated_filter = self._filter_signature(filter_text)
        current_item = self.currentItem()
        current_name = current_item.data(Qt.UserRole) if current_item else None

        # clear()+re-add can fire spurious selection-changed signals while
        # typing in the search box — block them for the rebuild.
        self.blockSignals(True)
        # Qt deletes the old items in clear(), including those hidden by the new filter.
        self._visible.clear()
        self.clear()
        self._displayed_values = self._values.copy()
        self.setProperty("filterText", filter_text)      # SidebarDelegate marks the match
        query = words(filter_text)
        language = current_language()

        for cat_label, env_list in self._all_categories():
            matching = (env_list if not (query or self.only_set or self.only_fav or self.only_new)
                        else [ev for ev in env_list if self._matches_var(ev, query, language)])
            show_gs = (cat_label == "Gamescope"
                       and (not query or matches(query, "gamescope", tr("Gamescope launch flags")))
                       and not self.only_fav and not self.only_new
                       and (not self.only_set or self._gamescope_on))
            if not matching and not show_gs:
                continue

            n_set = sum(1 for ev in matching if ev.name in self._values)
            if show_gs and self._gamescope_on:
                n_set += 1
            header = make_header_item(translate(cat_label, language), n_set)
            self.addItem(header)

            if show_gs:
                item = make_list_item(
                    tr("Gamescope launch flags"), self.GAMESCOPE_KEY,
                    is_set=self._gamescope_on,
                    value=tr("on") if self._gamescope_on else "",
                    kind="special")
                self.addItem(item)
                self._visible[self.GAMESCOPE_KEY] = item, header

            for ev in matching:
                val = self._values.get(ev.name)
                item = make_list_item(ev.name, ev.name, is_set=val is not None, value=val or "",
                                      fav=FAVS.is_fav("env", ev.name), unavail=env_unavailable(ev))
                self.addItem(item)
                self._visible[ev.name] = item, header

        if current_name in self._visible:
            self.setCurrentItem(self._visible[current_name][0])
        self.blockSignals(False)
        if same_filter:
            self.verticalScrollBar().setValue(scroll)
        perf.report(count=self.count())

    def set_gamescope_enabled(self, on: bool):
        if on != self._gamescope_on:
            self._gamescope_on = on
            row = self._visible.get(self.GAMESCOPE_KEY)
            query = words(self.property("filterText") or "")
            should_show = (not self.only_fav and not self.only_new
                           and (not self.only_set or on)
                           and (not query or matches(query, "gamescope", tr("Gamescope launch flags"))))
            if should_show != (row is not None):
                self._membership_timer.start(0)
            elif row is not None:
                update_list_item(*row, on, tr("on") if on else "")

    def refresh_colors(self):
        """Update only visible rows whose configured value changed."""
        previous = self._displayed_values
        query = words(self.property("filterText") or "")
        language = current_language()
        for name in self._values.keys() | previous.keys():
            if name == self.GAMESCOPE_KEY:
                continue
            value = self._values.get(name)
            if value == previous.get(name):
                continue
            row = self._visible.get(name)
            ev = env_def(name)
            if ev and (name in _ENV_BY_NAME or value is not None):
                should_show = self._matches_var(ev, query, language)
            else:
                should_show = False
            if should_show != (row is not None):
                # Defer destruction of list items until after any currentItemChanged
                # handler that committed the previous editor's text has returned.
                self._membership_timer.start(0)
            elif row:
                update_list_item(*row, value is not None, value or "")
        self._displayed_values = self._values.copy()

    def _on_item_clicked(self, item):
        if not self.should_reopen_clicked():
            return
        name = item.data(Qt.UserRole)
        if name:
            self.env_var_selected.emit(name)

    def _on_current_item_changed(self, current, previous):
        if current is None:
            return
        name = current.data(Qt.UserRole)
        if name:
            self.note_selection_change()
            self.env_var_selected.emit(name)

    # ── Value store (read/written by EnvVarEditorWidget via MainWindow) ───────

    def set_value(self, name: str, value: str):
        if value and not _ENV_NAME_RX.fullmatch(name or ""):
            return          # never let a non-identifier name reach a shell line
        if value:
            self._values[name] = value
        else:
            self._values.pop(name, None)
        self.refresh_colors()
        self.env_changed.emit()

    def clear_value(self, name: str):
        self._values.pop(name, None)
        self.refresh_colors()
        self.env_changed.emit()

    def get_value(self, name: str) -> str:
        return self._values.get(name, "")

    def get_env_dict(self) -> Dict[str, str]:
        return self._values.copy()

    def get_env_string(self) -> str:
        # shlex.quote() only wraps a value in quotes if it actually needs it
        # (contains spaces, globs, etc), so plain hex/enum values are left
        # untouched. Without this, a value like DXVK_LOG_PATH=/home/cihan/my
        # logs silently split into two separate shell tokens when pasted.
        return " ".join(f"{k}={shlex.quote(v)}" for k, v in self._values.items()
                        if _ENV_NAME_RX.fullmatch(k))

    def reset_all_values(self):
        """Clear all env var values and refresh list colors."""
        self._values.clear()
        self.refresh_colors()
        self.env_changed.emit()

    def logging_state(self) -> str:
        """\"on\" / \"off\" if every logging var matches that profile, else \"mixed\"."""
        v = self._values
        if all(v.get(k) == x for k, x in LOG_ENV_ON.items()):
            return "on"
        if (all(v.get(k) == x for k, x in LOG_ENV_OFF.items())
                and not any(k in v for k in LOG_ENV_UNSET_OFF)
                and not (set(vkd3d_config_tokens(v.get("VKD3D_CONFIG", ""))) & set(LOG_VKD3D_CONFIG_FLAGS))):
            return "off"
        return "mixed"

    def set_logging(self, on: bool):
        """Master logging toggle: apply the ON or OFF profile in one step."""
        if on:
            self._values.update(LOG_ENV_ON)
        else:
            self._values.update(LOG_ENV_OFF)
            for k in LOG_ENV_UNSET_OFF:
                self._values.pop(k, None)
            cfg = [f for f in vkd3d_config_tokens(self._values.get("VKD3D_CONFIG", ""))
                   if f not in LOG_VKD3D_CONFIG_FLAGS]
            if cfg:
                self._values["VKD3D_CONFIG"] = ",".join(cfg)
            else:
                self._values.pop("VKD3D_CONFIG", None)
        self.refresh_colors()
        self.env_changed.emit()

    def load_values(self, values: Dict[str, str]):
        """Replace all values with the given dict and refresh."""
        # Profiles can be imported from other people's files. A key like
        # "X=1; curl …|sh #" was emitted verbatim as `KEY=value` in every
        # copied / synced launch line (only the value was shlex-quoted), i.e.
        # shell injection. Keep only real identifiers with string values.
        self._values = {str(k): str(v) for k, v in (values or {}).items()
                        if _ENV_NAME_RX.fullmatch(str(k)) and v is not None and str(v) != ""}
        self.refresh_colors()
        self.env_changed.emit()

    def get_full_combined_string(self) -> str:
        parts = []
        nvapi_str = self.settings_manager.get_full_env_string()
        if nvapi_str:
            parts.append(nvapi_str)
        env_str = self.get_env_string()
        if env_str:
            parts.append(env_str)
        return " ".join(parts)


# ============================================================================
# Env Var Editor Widget  (right panel — same pattern as SettingEditorWidget)
# ============================================================================

class EnvVarEditorWidget(QWidget):
    """
    Right-panel editor for a single env var.
    Header: large name + category badge + current-value badge.
    Body: description + input control + Clear button.
    Matches SettingEditorWidget layout exactly.
    """
    value_changed = Signal(str, str)   # (name, new_value)  empty = cleared
    pending_edit_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._current_ev: Optional[EnvVarDef] = None
        self._current_name: str = ""
        self._list_widget: Optional[EnvVarsWidget] = None   # back-ref set by MainWindow

        # Free-text fields (_build_text / _build_flags) used to call
        # _set_value() on every single keystroke via textChanged. _set_value
        # propagates into EnvVarsWidget (re-colors ~65 items) and emits
        # value_changed, which MainWindow forwards to a statusbar update and
        # an OutputBar refresh. Typing a path like
        # "/home/cihan/some/long/cache/dir" fired that whole chain ~30 times.
        # Debounce: update the header badge immediately (cheap, local-only),
        # but only commit to the shared list widget after a short pause.
        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.timeout.connect(self._commit_pending_value)
        self._pending_value: str = ""
        self._value_check = None          # validity check of the current field, if any

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self._crumb = QLabel()
        self._crumb.setStyleSheet(EDITOR_CRUMB_SS)
        layout.addWidget(self._crumb)

        header = QHBoxLayout()
        header.setSpacing(8)
        px = 22 if LOOK else 18
        self._name_label = FitTitle(
            EDITOR_TITLE_SS + f"QLabel{{ font-family:{T['mono']}; font-size:{px}px; font-weight:700; }}", px)
        self._name_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        header.addWidget(self._name_label, 1)

        self.effect_state = None              # () -> state of the whole editor, set by MainWindow
        self._effect = EffectBadge(self)
        header.addWidget(self._effect, 0, Qt.AlignVCenter)

        self._saved_btn = QPushButton()               # filled by MainWindow._update_saved_hint()
        self._saved_btn.setCursor(Qt.PointingHandCursor)
        self._saved_btn.setStyleSheet(btn_ss("ghost", "sm"))
        self._saved_btn.clicked.connect(lambda: self.window()._restore_saved_item(self._saved_btn))
        header.addWidget(self._saved_btn, 0, Qt.AlignVCenter)
        self._saved_btn.hide()

        self._value_label = BadgeElidedLabel()
        self._value_label.setStyleSheet(EDITOR_VALUE_SS)
        header.addWidget(self._value_label, 0, Qt.AlignVCenter)
        self._value_label.hide()

        self._clear_btn = QPushButton(tr("Clear"))
        self._clear_btn.setToolTip(tr("Remove this variable from the launch string"))
        self._clear_btn.setCursor(Qt.PointingHandCursor)
        self._clear_btn.clicked.connect(self._on_clear)
        self._clear_btn.setStyleSheet(btn_ss("danger", "sm"))
        header.addWidget(self._clear_btn, 0, Qt.AlignVCenter)
        self._clear_btn.hide()
        layout.addLayout(header)

        self._desc_label = QLabel()
        self._desc_label.setStyleSheet(EDITOR_DESC_SS)
        self._desc_label.setWordWrap(True)
        self._desc_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._desc_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        layout.addWidget(self._desc_label)

        layout.addSpacing(4)
        self._value_caption = caption(tr("Value"))
        layout.addWidget(self._value_caption)

        self._control_widget, self._control_layout, control_scroll = _make_scrollable_control_area()
        layout.addWidget(control_scroll, 1)

    # ── Public ────────────────────────────────────────────────────────────────

    def set_list_widget(self, lw: EnvVarsWidget):
        self._list_widget = lw

    def set_var(self, ev: EnvVarDef):
        # Flush any pending debounced edit for the *previous* var before
        # switching context, or that keystroke would either be lost or
        # (worse) get committed under the new var's name.
        self.commit_pending_edit()
        self._current_ev = ev
        self._current_name = ev.name
        self._build()

    def refresh_effect(self, st: Optional[dict] = None):
        """`st` = the settled editor state; read here when the caller does not have it."""
        if self._current_name and self.effect_state is not None:
            self._effect.show_for("Env", self._current_name, st or self.effect_state())

    # ── Builder ───────────────────────────────────────────────────────────────

    def _build(self):
        ev = self._current_ev
        if not ev:
            return
        self._dxvkcfg_gen = getattr(self, "_dxvkcfg_gen", 0) + 1      # stop a section build still in progress

        cur = self._list_widget.get_value(ev.name) if self._list_widget else ""

        self._name_label.setText(ev.name)
        self._crumb.setText(f"{caps(tr('Environment'))}  \u203a  {caps(tr(ev.cat))}")
        self._value_caption.setText(caps({"enum": tr("Choose one"), "flags": tr("Flags"),
                                     "vkd3d_config": tr("Flags"), "dxvk_config": tr("dxvk.conf keys")}
                                    .get(ev.vtype, tr("Value"))))

        if cur:
            self._value_label.setText(f"= {cur}")
            self._value_label.show()
            self._clear_btn.show()
        else:
            self._value_label.hide()
            self._clear_btn.hide()

        self._desc_label.setText(tr(ev.desc))
        self._desc_label.setMinimumHeight(0)
        self._desc_label.updateGeometry()
        self.layout().activate()
        self._clear_layout(self._control_layout)
        self._value_check = None
        _why = env_unavailable(ev)
        if _why and not cur:                  # with a value the badge says it
            self._control_layout.addWidget(unavail_banner(
                _why, lambda: _set_layout_enabled(self._control_layout, True, 1)))

        if ev.vtype == "enum" and ev.options:
            self._build_enum(ev, cur)
        elif ev.vtype == "vkd3d_config":
            self._build_vkd3d_config(ev, cur)
        elif ev.vtype == "dxvk_config":
            self._build_dxvk_config(ev, cur)
        elif ev.vtype == "flags" and ev.options:
            self._build_flags(ev, cur)
        else:
            self._build_text(ev, cur)

        # Same reasoning as SettingEditorWidget._build_editor(): without this,
        # short controls (e.g. a single line edit) get vertically centered
        # inside the scroll area instead of sitting at the top.
        self._control_layout.addStretch()
        if _why and not cur:
            _set_layout_enabled(self._control_layout, False, 1)
        self.refresh_effect()

    def _clear_layout(self, layout):
        while layout.count():
            child = layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()
            elif child.layout():
                self._clear_layout(child.layout())

    def _build_enum(self, ev: EnvVarDef, cur: str):
        """Enum: same button-grid style as _build_enum_control."""
        if getattr(self, "_enum_group", None) is not None:
            self._enum_group.deleteLater()
        group = self._enum_group = QButtonGroup(self)
        group.setExclusive(True)

        buttons = []
        for opt in ev.options:
            btn = QPushButton(opt)
            btn.setCheckable(True)
            if opt == cur:
                btn.setChecked(True)
            group.addButton(btn)
            btn.clicked.connect(lambda checked, o=opt: self._toggle_enum_option(o))
            buttons.append(btn)
        self._control_layout.addWidget(option_flow(buttons, self._control_widget))

    def _toggle_enum_option(self, opt: str):
        """Enum env-var button click: clicking the currently-set option
        clears the variable instead of re-setting the same value, mirroring
        DRS Settings' enum behavior."""
        cur = self._list_widget.get_value(self._current_name) if self._list_widget else ""
        if cur == opt:
            self._on_clear()
        else:
            self._set_value(opt)

    def _build_vkd3d_config(self, ev: EnvVarDef, cur: str):
        """
        VKD3D_CONFIG: checkable button grid, one button per flag.
        Active flags are parsed from the comma/semicolon-separated cur value.
        Toggling any button rebuilds the value string and emits it.
        """
        tokens = vkd3d_config_tokens(cur)
        active = set(tokens)
        # Tokens the grid doesn't know (flags removed/renamed upstream, fork
        # flags, typos) used to be dropped on the next toggle. Keep them
        # verbatim and append them after the grid's flags.
        self._vkd3d_extra = [t for t in tokens if t not in ev.options]

        # We keep a local dict so toggle logic can read state without re-querying widgets
        self._vkd3d_btns: Dict[str, QPushButton] = {}

        host = QWidget(self._control_widget)   # born in place: a later reparent styles every child again
        host.setUpdatesEnabled(False)          # build off-screen, paint once
        host.setStyleSheet(_CFG_PAGE_QSS)
        grid = QGridLayout(host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(0, 0)
        grid.setColumnStretch(1, 1)

        row = 0
        for title, flags in grouped_names(VKD3D_FLAG_GROUPS, ev.options):
            gl = QLabel(_group_title(title))
            gl.setObjectName("cfgGroup")
            grid.addWidget(gl, row, 0, 1, 2)
            row += 1
            for flag in flags:
                btn = QPushButton(flag)
                btn.setCheckable(True)
                btn.setChecked(flag in active)
                _fw = vkd3d_flag_unavailable(flag)
                if _fw and flag not in active:
                    btn.setEnabled(False)
                    btn.setToolTip(tr("Not supported here: ") + _fw)
                btn.toggled.connect(lambda checked, f=flag: self._on_vkd3d_flag_toggled())
                self._vkd3d_btns[flag] = btn

                desc_lbl = QLabel(tr(VKD3D_CONFIG_DESCS.get(flag, "")))
                desc_lbl.setObjectName("cfgDesc")
                desc_lbl.setWordWrap(True)
                desc_lbl.setMinimumWidth(120)
                desc_lbl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
                grid.addWidget(btn,      row, 0, Qt.AlignTop)
                grid.addWidget(desc_lbl, row, 1, Qt.AlignVCenter)
                row += 1

        # Uniform button width = widest flag. Polish only the widest button
        # (stylesheet padding must count) instead of all of them.
        if self._vkd3d_btns:
            widest = max(self._vkd3d_btns.values(), key=lambda x: len(x.text()))
            widest.ensurePolished()
            bw = widest.sizeHint().width()
            for b in self._vkd3d_btns.values():
                b.setFixedWidth(bw)
        host.setUpdatesEnabled(True)

        self._control_layout.addWidget(host)
        if self._vkd3d_extra:
            note = QLabel(tr("Kept as-is (not a current upstream flag — no effect unless your "
                          "vkd3d-proton build/fork knows it): ") + ", ".join(self._vkd3d_extra))
            note.setWordWrap(True)
            note.setStyleSheet(f"color:{T['warn']}; font-size:12px;")
            self._control_layout.addWidget(note)

    # ── DXVK_CONFIG key picker ───────────────────────────────────────────
    @staticmethod
    def _parse_dxvk_config(cur: str):
        """'a = 1; b = 2' -> ([(key, value), ...] in order). Entries without '='
        are kept with value None so they round-trip verbatim."""
        out = []
        for part in (cur or "").split(";"):
            part = part.strip()
            if not part:
                continue
            if "=" in part:
                k, v = part.split("=", 1)
                out.append((k.strip(), v.strip()))
            else:
                out.append((part, None))
        return out

    def _build_dxvk_config(self, ev: EnvVarDef, cur: str):
        """
        DXVK_CONFIG: one row per curated dxvk.conf key (combo for Auto/True/False
        style keys, line edit for numbers). Unset rows are simply omitted from
        the value. Anything not in DXVK_CONFIG_KEYS stays in 'Other entries'
        verbatim, so hand-written keys are never lost.
        """
        entries = self._parse_dxvk_config(cur)
        known = {k: v for k, v in entries if k in DXVK_CONFIG_KEY_NAMES and v is not None}
        extras = [(f"{k} = {v}" if v is not None else k) for k, v in entries
                  if not (k in DXVK_CONFIG_KEY_NAMES and v is not None)]

        self._dxvkcfg_widgets: Dict[str, QWidget] = {}
        host = QWidget(self._control_widget)   # born in place: a later reparent styles every child again
        host.setUpdatesEnabled(False)          # build off-screen, paint once
        host.setStyleSheet(_CFG_PAGE_QSS)
        grid = QGridLayout(host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(2, 1)
        by_key = {k[0]: k for k in DXVK_CONFIG_KEYS}
        # Keys whose rows are not built yet keep their known value, so an early
        # edit never drops them from the combined value.
        self._dxvkcfg_known = dict(known)
        self._dxvkcfg_gen = getattr(self, "_dxvkcfg_gen", 0) + 1
        gen = self._dxvkcfg_gen
        state = {"r": 0}

        def add_group(title, keys):
            r = state["r"]
            gl = QLabel(_group_title(title))
            gl.setObjectName("cfgGroup")
            grid.addWidget(gl, r, 0, 1, 3)
            r += 1
            for key in keys:
                _k, kind, opt, desc = by_key[key]
                lbl = QLabel(key)
                lbl.setObjectName("cfgKey")
                val = known.get(key, "")
                if kind == "enum":
                    w = _LazyCombo(opt, val)
                    w.setMinimumWidth(90)
                    w.installEventFilter(_NO_SCROLL_FILTER)
                    w.currentIndexChanged.connect(lambda _i: self._set_value(self._dxvkcfg_value()))
                else:
                    w = QLineEdit(val)
                    w.setPlaceholderText(opt)
                    w.setMinimumWidth(90)
                    w.textChanged.connect(lambda _t: self._on_dxvkcfg_text())
                self._dxvkcfg_widgets[key] = w
                _kw = dxvk_cfg_unavailable(key)
                if _kw and not val:
                    w.setEnabled(False)
                    w.setToolTip(tr("Not supported here: ") + _kw)
                d = QLabel(tr(desc))
                d.setObjectName("cfgDesc")
                d.setWordWrap(True)
                d.setMinimumWidth(120)
                d.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)     # else the last lines are cut off
                grid.addWidget(lbl, r, 0)
                grid.addWidget(w, r, 1)
                grid.addWidget(d, r, 2)
                r += 1
            state["r"] = r

        pending = grouped_names(DXVK_KEY_GROUPS, DXVK_CONFIG_KEY_NAMES)

        def build_next():
            if gen != self._dxvkcfg_gen or not pending:
                return
            host.setUpdatesEnabled(False)
            add_group(*pending.pop(0))
            host.setUpdatesEnabled(True)
            if pending:
                QTimer.singleShot(0, build_next)

        # First two sections right away, the rest one section per event-loop turn
        # so the page appears immediately instead of after the whole build.
        for _ in range(2):
            if pending:
                add_group(*pending.pop(0))
        host.setUpdatesEnabled(True)
        self._control_layout.addWidget(host)
        if pending:
            QTimer.singleShot(0, build_next)

        hint = QLabel(tr("Other entries (any other dxvk.conf key, ; separated):"))
        hint.setStyleSheet(HINT_SS)
        self._control_layout.addWidget(hint)
        self._dxvkcfg_extra = QLineEdit("; ".join(extras))
        self._dxvkcfg_extra.setStyleSheet(_LINEEDIT_QSS)
        self._dxvkcfg_extra.setPlaceholderText(ev.placeholder)
        self._dxvkcfg_extra.textChanged.connect(lambda _t: self._on_dxvkcfg_text())
        self._control_layout.addWidget(self._dxvkcfg_extra)

    def _dxvkcfg_value(self) -> str:
        parts = []
        for key in DXVK_CONFIG_KEY_NAMES:
            w = self._dxvkcfg_widgets.get(key)
            if w is None:
                v = getattr(self, "_dxvkcfg_known", {}).get(key, "").strip()
            else:
                v = (w.currentText() if isinstance(w, QComboBox) else w.text()).strip()
            if v:
                parts.append(f"{key} = {v}")
        extra = self._dxvkcfg_extra.text().strip() if hasattr(self, "_dxvkcfg_extra") else ""
        parts += [p.strip() for p in extra.split(";") if p.strip()]
        return "; ".join(parts)

    def _on_dxvkcfg_text(self):
        """Text rows: debounce like other free-text fields."""
        v = self._dxvkcfg_value()
        self._update_value_badge(v)
        self._pending_value = v
        self._debounce_timer.start(200)

    def _on_vkd3d_flag_toggled(self):
        """Rebuild VKD3D_CONFIG value from current checkbox states."""
        if not hasattr(self, '_vkd3d_btns'):
            return
        active = [f for f, btn in self._vkd3d_btns.items() if btn.isChecked()]
        self._set_value(",".join(active + getattr(self, "_vkd3d_extra", [])))

    def _build_flags(self, ev: EnvVarDef, cur: str):
        """
        Toggleable multi-select flags (currently only DXVK_HUD uses this
        vtype): same checkable button-grid pattern as _build_vkd3d_config,
        just without per-flag descriptions since DXVK_HUD's flags
        (fps, memory, devinfo, ...) are self-explanatory single words.

        A couple of DXVK_HUD's options aren't simple on/off toggles though —
        "scale=N" takes a parameter — so anything containing "=" is pulled
        out of the button grid and left editable in a small text field
        underneath, and both are combined into the final comma-separated
        value.
        """
        plain_options = [o for o in ev.options if "=" not in o]
        param_options = [o for o in ev.options if "=" in o]

        active_tokens = [t.strip() for t in cur.replace(";", ",").split(",") if t.strip()] if cur else []
        active_plain = set(t for t in active_tokens if t in plain_options)
        # Anything active that isn't a plain toggle (a "scale=2", or some
        # unrecognized token) is preserved verbatim in the text field rather
        # than silently dropped.
        self._flag_extra_tokens = [t for t in active_tokens if t not in plain_options]

        self._flag_btns: Dict[str, QPushButton] = {}
        for opt in plain_options:
            btn = QPushButton(opt)
            btn.setCheckable(True)
            btn.setChecked(opt in active_plain)
            btn.toggled.connect(lambda checked, o=opt: self._on_flag_toggled(o, checked))
            self._flag_btns[opt] = btn
        self._control_layout.addWidget(option_flow(list(self._flag_btns.values()), self._control_widget, FLAG_BTN_SS))

        if param_options:
            hint = QLabel(tr("Also available (type manually, comma-separated): ") + ", ".join(param_options))
            hint.setStyleSheet(HINT_SS)
            hint.setWordWrap(True)
            self._control_layout.addWidget(hint)

        # Always shown: tokens without a button (e.g. 'warn+dll' in WINEDEBUG)
        # were kept in the value but invisible and uneditable.
        extra_edit = QLineEdit(",".join(self._flag_extra_tokens))
        extra_edit.setStyleSheet(_LINEEDIT_QSS)
        extra_edit.setPlaceholderText(tr("e.g. scale=2") if param_options else tr("other tokens, comma-separated"))
        extra_edit.textChanged.connect(self._on_extra_flags_changed)
        self._control_layout.addWidget(extra_edit)

    def _on_flag_toggled(self, opt: str, checked: bool):
        """Button click: commit immediately, same as VKD3D_CONFIG's flags.
        Checking a flag from the var's exclusive group (e.g. WINEDEBUG's
        -all / +all base levels) unchecks the rest of that group."""
        ev = self._current_ev
        if checked and ev and opt in ev.exclusive:
            for o in ev.exclusive:
                b = self._flag_btns.get(o)
                if o != opt and b is not None and b.isChecked():
                    b.blockSignals(True)
                    b.setChecked(False)
                    b.blockSignals(False)
        self._commit_flags()

    def _on_extra_flags_changed(self, text: str):
        """Free-text 'scale=N'-style field: debounce like other text fields."""
        self._flag_extra_tokens = [t.strip() for t in text.split(",") if t.strip()]
        combined = self._combined_flags_value()
        self._update_value_badge(combined.strip())
        self._pending_value = combined
        self._debounce_timer.start(200)

    def _combined_flags_value(self) -> str:
        active = [f for f, btn in self._flag_btns.items() if btn.isChecked()]
        return ",".join(active + self._flag_extra_tokens)

    def _commit_flags(self):
        self._set_value(self._combined_flags_value())

    def _build_text(self, ev: EnvVarDef, cur: str):
        """String / int: plain line edit."""
        edit = QLineEdit(cur)
        edit.setStyleSheet(_LINEEDIT_QSS)
        edit.setPlaceholderText(ev.placeholder or ev.default or "")
        if ev.vtype == "int":
            # Vars declared as "int" (FLM_TARGET_FPS, FLM_RT_PRIORITY, ...) only
            # ever hold a non-negative integer. A typo like "6o" is shown as a
            # warning and is not committed, so the layer never sees it.
            # String-typed vars (paths, CPU ranges) are not checked here.
            warn = QLabel()
            warn.setStyleSheet(f"color:{T['danger']}; font-size:12px;")
            self._value_check = watch(edit, check_int, warn)
        edit.textChanged.connect(self._on_text_changed)
        self._control_layout.addWidget(edit)
        if ev.vtype == "int":
            self._control_layout.addWidget(warn)

    # ── Setters ───────────────────────────────────────────────────────────────

    def _set_value(self, value: str):
        """Immediate commit: used by buttons (enum/vkd3d flags) which don't
        fire repeatedly the way keystrokes do, so no debounce needed here."""
        if not self._current_name:
            return
        # An immediate commit supersedes any pending debounced text: otherwise
        # e.g. a combo/flag click within 200 ms of typing was overwritten by
        # the timer firing with the older value.
        self._debounce_timer.stop()
        if self._list_widget:
            self._list_widget.set_value(self._current_name, value.strip())
        self.value_changed.emit(self._current_name, value.strip())
        self._update_value_badge(value.strip())

    def _update_value_badge(self, cur: str):
        """Cheap, local-only header refresh — safe to call on every keystroke."""
        if cur:
            self._value_label.setText(f"= {cur}")
            self._value_label.show()
            self._clear_btn.show()
        else:
            self._value_label.hide()
            self._clear_btn.hide()

    def _on_text_changed(self, value: str):
        """Handler for free-text fields (_build_text / _build_flags). Updates
        the header badge immediately, but defers the expensive propagation
        into the shared EnvVarsWidget (which re-colors ~65 sidebar items and
        triggers a statusbar/output-bar refresh) until typing pauses."""
        if self._value_check is None or self._value_check():      # an invalid entry is not in the launch string
            self._update_value_badge(value.strip())
            if self._list_widget and value.strip() != self._list_widget.get_value(self._current_name):
                self.pending_edit_changed.emit()
        elif self._list_widget:
            self._update_value_badge(self._list_widget.get_value(self._current_name))
        self._pending_value = value
        self._debounce_timer.start(200)

    def _commit_pending_value(self):
        if self._value_check is not None and not self._value_check():
            return                        # invalid: keep the last valid value, the warning stays visible
        self._set_value(self._pending_value)

    def commit_pending_edit(self):
        """Store what was typed within the debounce time, e.g. before a save or a close."""
        if self._debounce_timer.isActive():
            self._debounce_timer.stop()
            self._commit_pending_value()

    def discard_pending_edit(self):
        """Cancel any pending debounced keystroke without committing it.
        Call this before hiding/resetting the editor out from under the
        user (profile load, reset-all) so a stale edit can't land on the
        wrong var afterwards."""
        self._debounce_timer.stop()

    def _on_clear(self):
        if not self._current_name:
            return
        self._debounce_timer.stop()  # discard any pending unsaved keystroke
        if self._list_widget:
            self._list_widget.clear_value(self._current_name)
        self.value_changed.emit(self._current_name, "")
        self._value_label.hide()
        self._clear_btn.hide()
        self._build()   # rebuild control to reset input widget state
