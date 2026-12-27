"""Shortcut sheet, Appearance dialog, accessibility labelling."""

import logging
import re
import sys

from PySide6.QtCore import QObject, QProcess, QSettings, Qt
from PySide6.QtGui import QColor, QIcon, QPixmap, QShowEvent
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QAbstractSlider, QAbstractSpinBox, QCheckBox, QColorDialog,
    QComboBox, QDialog, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QSpinBox, QTabBar, QTextEdit, QVBoxLayout, QWidget,
)

from .base import APP_ID
from .i18n import caps, tr, current_language
from drstool_core import appimage
from drstool_core.i18n import translate
from drstool_core.update_check import MANUAL, OFF, WEEKLY
from .theme import _load_appearance, accent_hex, ACCENT_PRESETS, APPEARANCE, btn_ss, horizon_palette, LOOKS, T
from .widgets import NavTab

_log = logging.getLogger(__name__)


# ----------------------------------------------------------------------------
# Keyboard shortcut sheet (F1) — the single list of what the program binds
# ----------------------------------------------------------------------------

SHORTCUT_SHEET = [
    ("Navigate", [
        ("Ctrl+K", "Search everything: settings, variables, games, profiles, tools, actions"),
        ("Ctrl+E", "Active settings: everything in the launch string"),
        ("Ctrl+F", "Filter the current list"),
        ("Enter  /  ↓", "In the filter: open the first match, go into the list"),
        ("Esc", "Clear the filter"),
        ("Ctrl+1 … 7", "Switch the page"),
        ("F1  /  Ctrl+/", "This sheet"),
        ("Ctrl+,", "Appearance (theme, accent, density, scale)"),
        ("F8", "Show or hide the launch string"),
        ("F9", "Show or hide the side list"),
        ("Tab / Shift+Tab", "Move between controls"),
    ]),
    ("Edit", [
        ("Ctrl+Z", "Undo"),
        ("Ctrl+Shift+Z  /  Ctrl+Y", "Redo"),
        ("Ctrl+D", "Add or remove the selected entry as a favorite, or pin the game"),
        ("Del", "Remove the selected entry from the launch string"),
        ("Ctrl+R", "Recipes"),
        ("Ctrl+Shift+V", "Import a launch line or a DRSTOOL1: share code"),
    ]),
    ("Profile & output", [
        ("Ctrl+P", "Switch profiles"),
        ("Ctrl+S", "Save the current profile"),
        ("Ctrl+Shift+S", "Save as a new profile"),
        ("F5", "Games page: start the game"),
        ("Ctrl+Shift+C", "Copy the launch string"),
    ]),
]


class ShortcutsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Keyboard shortcuts"))
        self.setModal(True)
        self.setMinimumWidth(640)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(6)
        for sec, rows in SHORTCUT_SHEET:
            h = QLabel(caps(tr(sec)))
            h.setStyleSheet(f"color:{T['muted']};font-size:10px;font-weight:700;letter-spacing:1.2px;"
                            "margin-top:8px;")
            lay.addWidget(h)
            grid = QGridLayout()
            grid.setHorizontalSpacing(16)
            grid.setVerticalSpacing(5)
            grid.setColumnMinimumWidth(0, 180)         # the same in every section
            for r, (keys, what) in enumerate(rows):
                k = QLabel(tr(keys))
                k.setStyleSheet(f"background:{T['sunken']};border:1px solid {T['border_hi']};border-radius:5px;"
                                f"padding:2px 8px;font-family:{T['mono']};font-size:11px;color:{T['text']};")
                k.setAlignment(Qt.AlignCenter)
                d = QLabel(tr(what))
                d.setStyleSheet(f"color:{T['text2']};font-size:12px;")
                grid.addWidget(k, r, 0, Qt.AlignLeft)
                grid.addWidget(d, r, 1)
            grid.setColumnStretch(1, 1)
            lay.addLayout(grid)
        close = QPushButton(tr("Close"))
        close.setStyleSheet(btn_ss("default", "md"))
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        lay.addSpacing(8)
        lay.addLayout(row)


# ----------------------------------------------------------------------------
# Appearance dialog
# ----------------------------------------------------------------------------

THEME_NAMES = {"dark": "Dark", "light": "Light", "horizon": "Horizon", "titanium": "Titanium"}


class AppearanceDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Appearance"))
        self.setModal(True)
        self.setMinimumWidth(460)
        self.restart_requested = False
        self.needs_restart = False
        ap = _load_appearance()             # as saved; APPEARANCE is what this run started with
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(12)
        title = QLabel(tr("Appearance"))
        title.setStyleSheet(f"color:{T['text']};font-size:16px;font-weight:700;")
        lay.addWidget(title)
        form = QFormLayout()
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(10)
        self._theme = QComboBox()
        for key, label in THEME_NAMES.items():
            self._theme.addItem(tr(label), key)
        self._accent = QComboBox()
        self._look_accent = QComboBox()          # Horizon and Titanium start with their own colour
        self._look_accent.addItem(tr("The theme's own"), "")
        for key, col in ACCENT_PRESETS.items():
            for combo in (self._accent, self._look_accent):
                combo.addItem(self._swatch(col), tr(key.capitalize()), key)
        self._density = QComboBox()
        for k, lbl in (("compact", "Compact"), ("default", "Default"), ("spacious", "Spacious")):
            self._density.addItem(tr(lbl), k)
        self._scale = QSpinBox()
        self._scale.setRange(70, 200)
        self._scale.setSingleStep(5)
        self._scale.setSuffix(" %")
        for combo, key in ((self._accent, "accent"), (self._look_accent, "look_accent")):
            if ap[key].startswith("#"):
                self._show_custom_accent(combo, ap[key])
        for combo, key in ((self._theme, "theme"), (self._accent, "accent"),
                           (self._look_accent, "look_accent"), (self._density, "density")):
            combo.setCurrentIndex(max(0, combo.findData(ap[key])))
        self._scale.setValue(ap["scale"])
        self._language = QComboBox()
        for code, label in (("auto", "Automatic"), ("en", "English"), ("tr", "Turkish")):
            self._language.addItem(tr(label), code)
        self._language.setCurrentIndex(max(0, self._language.findData(
            str(QSettings(APP_ID, APP_ID).value('appearance/language', 'auto')))))
        form.addRow(tr("Language"), self._language)
        form.addRow(tr("Theme"), self._theme)
        accent_row, look_accent_row = self._accent_row(self._accent), self._accent_row(self._look_accent)
        form.addRow(tr("Accent colour"), accent_row)
        form.addRow(tr("Accent colour"), look_accent_row)

        def show_accent(_index=0):
            look = self._theme.currentData() in LOOKS
            form.setRowVisible(accent_row, not look)
            form.setRowVisible(look_accent_row, look)
            # Show the actual rendered accent, not a saturated input swatch.
            for i in range(self._look_accent.count()):
                raw = accent_hex(self._look_accent.itemData(i)) or LOOKS.get(
                    self._theme.currentData(), {}).get("accent", "")
                if raw:
                    shown = horizon_palette(raw)["accent"] if self._theme.currentData() == "horizon" else raw
                    self._look_accent.setItemIcon(i, self._swatch(shown))


        self._theme.currentIndexChanged.connect(show_accent)
        show_accent()
        form.addRow(tr("List density"), self._density)
        form.addRow(tr("UI scale"), self._scale)
        lay.addLayout(form)
        self._restore = QCheckBox(tr("Restore the last profile, selections and unsaved edits on start"))
        self._restore.setChecked(ap["restore"])
        lay.addWidget(self._restore)
        self._animations = QCheckBox(tr("Animations (sliding tab marker, page fade, notifications)"))
        self._animations.setChecked(ap["animations"])
        lay.addWidget(self._animations)
        self._review = QCheckBox(tr("Show the changes and ask before overwriting a profile"))
        self._review.setChecked(ap["review_save"])
        lay.addWidget(self._review)
        updates = QHBoxLayout()
        label = QLabel(tr("Look for new versions"))
        self._updates = QComboBox()
        for code, text in ((OFF, "Never"), (WEEKLY, "Once a week"), (MANUAL, "Only when I ask")):
            self._updates.addItem(tr(text), code)
        self._updates.setCurrentIndex(max(0, self._updates.findData(str(QSettings(APP_ID, APP_ID).value("updates/mode", OFF)))))
        self._updates.setToolTip(tr("Asks GitHub, GitLab, Codeberg and NVIDIA for the newest version of what is installed here: "
                                    "DRSTool, Proton, Wine, DXVK and DLSS builds. Nothing is downloaded."))
        label.setBuddy(self._updates)
        updates.addWidget(label)
        updates.addWidget(self._updates, 1)
        lay.addLayout(updates)
        self._check = QCheckBox(tr("After Play, check whether the settings reached the game"))
        self._check.setChecked(ap["launch_check"])
        lay.addWidget(self._check)
        self._check_ac = QCheckBox(tr("… also for games with anti-cheat (reads the running game's process)"))
        self._check_ac.setChecked(ap["launch_check_ac"])
        self._check_ac.setEnabled(ap["launch_check"])
        self._check.toggled.connect(self._check_ac.setEnabled)
        lay.addWidget(self._check_ac)
        note = QLabel(tr("Theme, accent, density and scale are read at start-up, so they apply after a restart. "
                      "The accent also colours “ok” states, which are green by default."))
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{T['muted']};font-size:11px;")
        lay.addWidget(note)
        row = QHBoxLayout()
        reset = QPushButton(tr("Reset"))
        reset.setStyleSheet(btn_ss("ghost", "md"))
        reset.clicked.connect(self._reset)
        cancel = QPushButton(tr("Cancel"))
        cancel.setStyleSheet(btn_ss("default", "md"))
        cancel.clicked.connect(self.reject)
        save = QPushButton(tr("Save"))
        save.setStyleSheet(btn_ss("default", "md"))
        save.clicked.connect(lambda: self._save(False))
        both = QPushButton(tr("Save && restart"))
        both.setStyleSheet(btn_ss("primary", "md"))
        both.clicked.connect(lambda: self._save(True))
        row.addWidget(reset)
        row.addStretch(1)
        for b in (cancel, save, both):
            row.addWidget(b)
        lay.addLayout(row)

    @staticmethod
    def _swatch(color: str) -> QIcon:
        pm = QPixmap(14, 14)
        pm.fill(QColor(color))
        return QIcon(pm)

    def _accent_row(self, combo: QComboBox) -> QHBoxLayout:
        """The list of ready colours and the button that opens the colour picker."""
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(combo, 1)
        pick = QPushButton(tr("Pick a colour…"))
        pick.setStyleSheet(btn_ss("default", "md"))
        pick.setToolTip(tr("Any colour. One that is too dark or too bright to read is adjusted to the theme."))
        pick.clicked.connect(lambda: self._pick_accent(combo))
        row.addWidget(pick)
        return row

    def _pick_accent(self, combo: QComboBox):
        now = accent_hex(combo.currentData()) or LOOKS.get(self._theme.currentData(), {}).get("accent", "")
        color = QColorDialog.getColor(QColor(now), self, tr("Accent colour"))
        if color.isValid():
            self._show_custom_accent(combo, color.name())

    def _show_custom_accent(self, combo: QComboBox, color: str):
        """Select a colour of one's own; the list holds one of them, at its end."""
        at = combo.findData(color)
        if at < 0:
            if str(combo.itemData(combo.count() - 1)).startswith("#"):
                combo.removeItem(combo.count() - 1)
            shown = (horizon_palette(color)["accent"]
                     if combo is self._look_accent and self._theme.currentData() == "horizon" else color)
            combo.addItem(self._swatch(shown), tr("Own colour {value_1}").format(value_1=color.upper()), color)
            at = combo.count() - 1
        combo.setCurrentIndex(at)

    def _reset(self):
        self._theme.setCurrentIndex(self._theme.findData("dark"))
        self._accent.setCurrentIndex(self._accent.findData("green"))
        self._look_accent.setCurrentIndex(0)
        self._density.setCurrentIndex(self._density.findData("default"))
        self._scale.setValue(100)
        self._language.setCurrentIndex(self._language.findData("auto"))
        self._restore.setChecked(True)
        self._animations.setChecked(True)
        self._review.setChecked(False)
        self._updates.setCurrentIndex(self._updates.findData(OFF))
        self._check.setChecked(True)
        self._check_ac.setChecked(False)

    def _save(self, restart: bool):
        ap = APPEARANCE
        new = {"theme": self._theme.currentData(), "accent": self._accent.currentData(),
               "look_accent": self._look_accent.currentData(),
               "density": self._density.currentData(), "scale": self._scale.value()}
        qs = QSettings(APP_ID, APP_ID)
        new_language = self._language.currentData()
        self.needs_restart = any(new[k] != ap[k] for k in new) or (
            str(qs.value('appearance/language', 'auto')) != new_language)
        try:
            qs = QSettings(APP_ID, APP_ID)
            for k, v in new.items():
                qs.setValue(f"appearance/{k}", v)
            qs.setValue("appearance/restore_session", self._restore.isChecked())
            qs.setValue("appearance/animations", self._animations.isChecked())
            qs.setValue("appearance/review_save", self._review.isChecked())
            qs.setValue("appearance/launch_check", self._check.isChecked())
            qs.setValue("appearance/launch_check_ac", self._check_ac.isChecked())
            qs.setValue("appearance/language", new_language)
            qs.setValue("updates/mode", self._updates.currentData())
            qs.sync()
        except Exception:
            _log.debug("ignored error", exc_info=True)
        ap["animations"] = self._animations.isChecked()          # read live, no restart needed
        ap["review_save"] = self._review.isChecked()
        ap["launch_check"] = self._check.isChecked()
        ap["launch_check_ac"] = self._check_ac.isChecked()
        self.restart_requested = restart and self.needs_restart
        self.accept()


def _spawn_restart():
    """Start a fresh copy of this program once the current one has exited."""
    argv = [appimage.path()] + sys.argv[1:] if appimage.path() else list(
        getattr(sys, "orig_argv", None) or [sys.executable] + sys.argv)
    QProcess.startDetached("/bin/sh", ["-c", 'sleep 0.7; exec "$@"', "sh"] + argv)


# ----------------------------------------------------------------------------
# Accessible names (one application-wide event filter)
# ----------------------------------------------------------------------------

def _a11y_label(w: QWidget):
    tip = w.toolTip() or ""
    name = ""
    if isinstance(w, NavTab):
        name = w._title.text()
    elif isinstance(w, QAbstractButton):
        name = re.sub(r"&", "", w.text() or "").strip()
        if name and not any(c.isalnum() for c in name):
            name = ""                                   # glyph-only button: use the tooltip
    elif isinstance(w, QLineEdit):
        name = w.placeholderText()
    elif isinstance(w, QGroupBox):
        name = w.title()
    if not name and w.parentWidget() is not None:
        # Buddy labels are siblings: a recursive search here ran once per newly
        # shown control over the whole subtree (quadratic on the big tool pages).
        for lbl in w.parentWidget().findChildren(QLabel, options=Qt.FindDirectChildrenOnly):
            if lbl.buddy() is w and lbl.text():
                name = re.sub(r"<[^>]+>|&", "", lbl.text()).strip()
                break
    if not name and tip:
        name = re.sub(r"<[^>]+>", "", tip).split("\n", 1)[0]
    if name:
        w.setAccessibleName(name[:120])
    if tip and not w.accessibleDescription():
        w.setAccessibleDescription(re.sub(r"<[^>]+>", "", tip)[:300])


class UXFilter(QObject):
    """Names unlabeled controls (accessible names) when they are first shown.
    The Tab focus ring was removed: the option grids cannot be browsed with the arrow keys,
    and the ring also wrapped the big list / editor panels in a stray green box."""
    _A11Y = (QAbstractButton, QLineEdit, QComboBox, QAbstractSpinBox, QAbstractSlider,
             QAbstractItemView, QPlainTextEdit, QTextEdit, QTabBar, QGroupBox)

    def __init__(self, app):
        super().__init__(app)
        self._language = current_language()
        app.installEventFilter(self)

    def _translate_control(self, w: QWidget):
        """Translate known static UI chrome, including lazily constructed pages.

        Never translate list data, user-provided profile names, dynamic status
        contents, tab IDs (used for routing), or environment/technical values.
        The exact-match catalog makes this idempotent across repeated shows.
        """
        if isinstance(w, QHeaderView) and w.orientation() == Qt.Horizontal:
            w.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)      # over the cells; QSS cannot set it
        if self._language != 'tr':
            return
        def mapped(source):
            return translate(source, self._language)
        if isinstance(w, QLabel) and w.textFormat() != Qt.RichText:
            old = w.text()
            new = mapped(old)
            if new != old:
                w.setText(new)
        elif isinstance(w, QGroupBox):
            old = w.title()
            new = mapped(old)
            if new != old:
                w.setTitle(new)
        elif isinstance(w, QAbstractButton) and not isinstance(w, NavTab):
            old = w.text()
            new = mapped(old)
            if new != old:
                w.setText(new)
        elif isinstance(w, QLineEdit):
            old = w.placeholderText()
            new = mapped(old)
            if new != old:
                w.setPlaceholderText(new)
        tip = w.toolTip()
        if tip:
            new = mapped(tip)
            if new != tip:
                w.setToolTip(new)

    def label_tree(self, root: QWidget):
        """Name the controls that already exist, once. Installing the filter before the window
        is built made ~62,000 Python eventFilter calls (~0.5 s) during construction."""
        for w in root.findChildren(QWidget):
            self._translate_control(w)
            if isinstance(w, self._A11Y) and not w.property("_a11y"):
                w.setProperty("_a11y", True)
                if not w.accessibleName():
                    _a11y_label(w)

    def eventFilter(self, obj, ev):           # noqa: N802
        # Python runs this for every event of the whole application. Comparing the wrapper's class
        # costs a quarter of ev.type() == QEvent.Show, which builds an enum member each time.
        if type(ev) is not QShowEvent:
            return False
        try:
            if isinstance(obj, QWidget):
                self._translate_control(obj)
                if isinstance(obj, self._A11Y) and not obj.property("_a11y"):
                    obj.setProperty("_a11y", True)
                    if not obj.accessibleName():
                        _a11y_label(obj)
        except Exception:
            _log.debug("ignored error", exc_info=True)
        return False


def _qbool(v) -> bool:
    return str(v).lower() in ("true", "1", "yes")
