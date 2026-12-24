"""Recipe gallery: apply, write, change, share and import recipes."""

import html
import re
from dataclasses import replace
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from drstool_core import recipes as core
from drstool_core.fsutil import atomic_write
from drstool_core.recipes import Recipe
from drstool_core.share_code import MAX_JSON_BYTES, ShareCodeError

from .catalog_data import GPU_ARCHS
from .dialogs import _html_esc, _PRIMARY_BTN_SS, _STATUS_STYLE
from .i18n import tr
from .launch_import import op_label, op_status
from .recipes import (
    condition_text, ops_from_diff, RECIPES, recipe_coverage, recipe_plan, recipe_requirement, recipe_text,
    user_store,
)
from .state import copy_state, empty_state, state_from_profile
from .theme import caption, T
from .toasts import toast
from .tool_ui import _tool_btn
from .widgets import _COMBO_QSS, _LINEEDIT_QSS, _MONO_BOX_QSS, _pack2_table_ss, _pack2_title

_FILE_FILTER = "DRSTool recipe (*.json)"


def _free_title(title: str, taken) -> str:
    name, i = title, 2
    while name in taken:
        name, i = f"{title} ({i})", i + 1
    return name


def _as_own(r: Recipe) -> Recipe:
    """The recipe in the form of a user's own: built-in texts translated and without HTML."""
    title, summary = recipe_text(r)
    return replace(r, title=title, summary=summary,
                   details=r.details if r.mine else html.unescape(re.sub(r"<[^>]+>", "", tr(r.details))))


def _ops_html(ops: List[dict], cur: dict, flagged: Optional[dict] = None) -> str:
    rows = []
    for o in ops:
        name, shown, _desc = op_label(o)
        text, color = _STATUS_STYLE[op_status(o, cur)]
        why = (flagged or {}).get(o["key"]) if o["kind"] == "env" else None
        rows.append(f'<span style="color:{T["text"]}">{_html_esc(name)}</span> = '
                    f'<span style="color:{T["accent"]}">{_html_esc(shown)}</span> '
                    f'<span style="color:{T[color]}">({tr(text)})</span>'
                    + (f' <span style="color:{T["warn"]}">⚠ {_html_esc(tr(why))}</span>' if why else ""))
    return "<br>".join(rows) or "—"


class RecipeGallery(QDialog):
    def __init__(self, cur_state: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Recipes"))
        self.resize(940, 600)
        self._cur = copy_state(cur_state)
        self._store = user_store()
        self._mine: List[Recipe] = []
        self.chosen: Optional[Recipe] = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        lay.addWidget(_pack2_title(
            "Recipes", "Curated bundles of settings for common goals. Each one opens a preview with a "
            "lint forecast before anything changes. Recipes of your own can be edited and shared."))
        self._file_error = QLabel()
        self._file_error.setWordWrap(True)
        self._file_error.setStyleSheet(f"color:{T['danger']};")
        lay.addWidget(self._file_error)
        body = QHBoxLayout()
        self._list = QListWidget()
        self._list.setStyleSheet(
            f"QListWidget{{background:{T['bg']};border:1px solid {T['border']};border-radius:5px;outline:none;}}"
            f"QListWidget::item{{padding:7px 8px;color:{T['text2']};border-bottom:1px solid {T['border']};}}"
            f"QListWidget::item:selected{{background:rgba(118,185,0,0.18);color:{T['text']};}}")
        self._list.setFixedWidth(330)
        self._list.currentItemChanged.connect(self._show)
        self._list.itemDoubleClicked.connect(lambda _i: self._choose())
        body.addWidget(self._list)
        right = QVBoxLayout()
        self._title = QLabel()
        self._title.setTextFormat(Qt.PlainText)
        self._title.setStyleSheet(f"color:{T['text']}; font-size:16px; font-weight:700;")
        self._req = QLabel()
        self._req.setWordWrap(True)
        self._body = QLabel()
        self._body.setWordWrap(True)
        self._body.setTextFormat(Qt.RichText)
        self._body.setStyleSheet(f"color:{T['text2']}; font-size:13px;")
        self._items = QLabel()
        self._items.setWordWrap(True)
        self._items.setTextFormat(Qt.RichText)
        self._items.setStyleSheet(f"font-family:{T['mono']}; font-size:12px; background:{T['surface']};"
                                  f"border:1px solid {T['border']}; border-radius:4px; padding:8px;")
        self._notes = QLabel()
        self._notes.setWordWrap(True)
        self._notes.setTextFormat(Qt.PlainText)
        self._notes.setStyleSheet(f"color:{T['warn']}; font-size:12px;")
        for w in (self._title, self._req, self._body, self._items, self._notes):
            right.addWidget(w)
        right.addStretch(1)

        row = QHBoxLayout()
        self._edit = _tool_btn(tr("Edit…"))
        self._edit.clicked.connect(self._edit_mine)
        copy = _tool_btn(tr("Duplicate"))
        copy.setToolTip(tr("Copy this recipe to one of your own that you can change"))
        copy.clicked.connect(self._duplicate)
        self._delete = _tool_btn(tr("Delete"))
        self._delete.clicked.connect(self._delete_mine)
        share = _tool_btn(tr("Share"))
        menu = QMenu(share)
        menu.addAction(tr("Copy share code"), self._copy_code)
        menu.addAction(tr("Export to a file…"), self._export)
        share.setMenu(menu)
        for w in (self._edit, copy, self._delete, share):
            row.addWidget(w)
        row.addStretch(1)
        right.addLayout(row)

        row = QHBoxLayout()
        mine = _tool_btn(tr("Save editor changes as recipe…"))
        mine.setToolTip(tr("What the editor changes compared with the loaded profile becomes a recipe of your own "
                        "(stored in ~/.config/drstool/recipes.json)"))
        mine.clicked.connect(self._save_mine)
        row.addWidget(mine)
        imp = _tool_btn(tr("Import…"))
        imp.setToolTip(tr("Add a recipe from a share code or a file"))
        imp.clicked.connect(lambda: self.import_recipe())
        row.addWidget(imp)
        row.addStretch(1)
        close = _tool_btn(tr("Close"))
        close.clicked.connect(self.reject)
        row.addWidget(close)
        self._go = QPushButton(tr("Preview && apply…"))
        self._go.setStyleSheet(_PRIMARY_BTN_SS)
        self._go.clicked.connect(self._choose)
        row.addWidget(self._go)
        right.addLayout(row)
        body.addLayout(right, 1)
        lay.addLayout(body, 1)
        self._reload()

    # -- list ------------------------------------------------------------------
    def _reload(self, select: str = ""):
        """Read the user's file again and select the recipe with this id (default: the first)."""
        self._mine = []
        error = ""
        try:
            self._mine = self._store.load()
        except core.RecipeFileError as ex:
            error = tr("Your own recipes cannot be used: {error}").format(error=ex)
        self._file_error.setText(error)
        self._file_error.setVisible(bool(error))
        self._list.clear()
        row = 0
        for r in RECIPES + self._mine:
            done, _total, full = recipe_coverage(r, self._cur)
            why = recipe_requirement(r)
            mark = "✔ " if full else "◐ " if done else "   "
            tags = ([tr("mine")] if r.mine else []) + r.tags
            li = QListWidgetItem(f"{mark}{recipe_text(r)[0]}\n      {' · '.join(tags)}" + ("   ⚠" if why else ""))
            li.setData(Qt.UserRole, r)
            if why:
                li.setForeground(QColor(T["muted"]))
            if r.rid == select:
                row = self._list.count()
            self._list.addItem(li)
        self._list.setCurrentRow(row)

    def _current(self) -> Optional[Recipe]:
        item = self._list.currentItem()
        return item.data(Qt.UserRole) if item else None

    def _show(self, *_args):
        r = self._current()
        if r is None:
            return
        self._edit.setEnabled(r.mine)
        self._delete.setEnabled(r.mine)
        title, summary = recipe_text(r)
        self._title.setText(title)
        why = recipe_requirement(r)
        if why:
            self._req.setText(tr('⚠ {value_1} — you can still apply it (e.g. for another PC).').format(value_1=why))
            self._req.setStyleSheet(f"color:{T['warn']}; font-size:12px;")
        else:
            self._req.setText(tr("✔ Requirements met (or not detectable here)"))
            self._req.setStyleSheet(f"color:{T['accent']}; font-size:12px;")
        details = _html_esc(r.details).replace("\n", "<br>") if r.mine else tr(r.details)
        self._body.setText(f"<p>{_html_esc(summary)}</p><p>{details}</p>")
        ops, notes = recipe_plan(r)
        self._items.setText(_ops_html(ops, self._cur))
        self._notes.setText("\n".join("▲ " + n for n in notes))
        self._notes.setVisible(bool(notes))

    def _choose(self):
        self.chosen = self._current()
        if self.chosen:
            self.accept()

    # -- the user's own ----------------------------------------------------------
    def _write(self, change) -> bool:
        """Run a change of the user's file; a file that cannot be changed is reported."""
        try:
            change()
        except (OSError, ValueError) as ex:
            QMessageBox.warning(self, tr("Recipes"), tr("Nothing was saved: {error}").format(error=ex))
            return False
        return True

    def _save(self, recipe: Recipe, replaces: str = "") -> bool:
        """Save and select; asks before another recipe with this title is replaced."""
        if recipe.title != replaces and any(r.title == recipe.title for r in self._mine) and QMessageBox.question(
                self, tr("Recipes"), tr('Replace your recipe "{title}"?').format(title=recipe.title),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return False
        saved = []
        if not self._write(lambda: saved.append(self._store.save(recipe, replaces))):
            return False
        self._reload(saved[0].rid)
        return True

    def _save_mine(self):
        sm = getattr(self.parent(), "settings_manager", None)
        name = sm.get_current_profile() if sm else None
        base = state_from_profile(sm.get_profiles().get(name)) if name else empty_state()
        ops = ops_from_diff(base, self._cur)
        if not ops:
            QMessageBox.information(self, tr("Recipes"), tr("The editor has no changes against ")
                                    + (f"“{name}”." if name else tr("an empty configuration.")))
            return
        summary = (tr("Saved from the editor, relative to “{name}”").format(name=name) if name
                   else tr("Saved from the editor."))
        self._open_editor(Recipe("", summary=summary, ops=ops))

    def _edit_mine(self):
        r = self._current()
        if r is not None and r.mine:
            self._open_editor(r, r.title)

    def _open_editor(self, recipe: Recipe, replaces: str = ""):
        editor = RecipeEditor(recipe, self)
        while editor.exec() == QDialog.Accepted:        # stays open while the title is refused
            if self._save(editor.recipe(), replaces):
                return

    def _duplicate(self):
        r = self._current()
        if r is None:
            return
        own = _as_own(r)
        self._save(replace(own, title=_free_title(own.title, {m.title for m in self._mine})))

    def _delete_mine(self):
        r = self._current()
        if r is None or not r.mine or QMessageBox.question(
                self, tr("Recipes"), tr('Delete your recipe "{title}"?').format(title=r.title),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        if self._write(lambda: self._store.delete(r.title)):
            self._reload()

    # -- sharing -------------------------------------------------------------------
    def _shared(self, form) -> str:
        """The current recipe as code or file text; "" if there is nothing to share."""
        try:
            return form(_as_own(self._current()), home=str(Path.home()))
        except ShareCodeError as ex:
            toast(tr('Nothing to share: {value_1}').format(value_1=ex), "warn")
            return ""

    def _copy_code(self):
        code = self._shared(core.encode)
        if code:
            QApplication.clipboard().setText(code)
            toast(tr("Copied the recipe code ({count} characters)").format(count=len(code)), "ok")

    def _export(self):
        text = self._shared(core.to_file)
        if not text:
            return
        name = re.sub(r"[^\w.-]+", "-", recipe_text(self._current())[0]).strip("-") or "recipe"
        path, _ = QFileDialog.getSaveFileName(self, tr("Export recipe"), str(Path.home() / f"{name}.json"), _FILE_FILTER)
        if path and self._write(lambda: atomic_write(Path(path), text)):
            toast(tr("Saved {path}").format(path=path), "ok")

    def import_recipe(self, text: str = ""):
        dialog = RecipeImport(self._cur, text, self)
        if dialog.exec() == QDialog.Accepted and dialog.recipe is not None:
            self._save(dialog.recipe)


class RecipeEditor(QDialog):
    """Title, texts, conditions and operations of one of the user's recipes."""

    def __init__(self, recipe: Recipe, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Edit recipe"))
        self.resize(720, 640)
        self._recipe = recipe
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self._title = QLineEdit(recipe.title)
        self._tags = QLineEdit(", ".join(recipe.tags))
        self._tags.setPlaceholderText(tr("separated by commas"))
        self._summary = QLineEdit(recipe.summary)
        for w in (self._title, self._tags, self._summary):
            w.setStyleSheet(_LINEEDIT_QSS)
        self._details = QPlainTextEdit(recipe.details)
        self._details.setFixedHeight(90)
        form.addRow(tr("Title"), self._title)
        form.addRow(tr("Summary"), self._summary)
        form.addRow(tr("Details"), self._details)
        form.addRow(tr("Tags"), self._tags)
        lay.addLayout(form)

        lay.addWidget(caption(tr("Needs")))
        needs = QFormLayout()
        when = recipe.when
        self._gpu = QComboBox()
        self._gpu.setStyleSheet(_COMBO_QSS)
        self._gpu.addItem(tr("any GPU"), None)
        for arch in GPU_ARCHS:
            self._gpu.addItem(condition_text("min_gpu", arch.code), arch.code)
        self._gpu.setCurrentIndex(max(0, self._gpu.findData(when.get("min_gpu"))))
        needs.addRow(tr("GPU"), self._gpu)
        drivers = QHBoxLayout()
        self._driver = {}
        for name, label in (("driver_min", tr("from")), ("driver_max", tr("to"))):
            box = QSpinBox()
            box.setRange(0, 99999)
            box.setSpecialValueText(tr("any"))
            box.setValue(when.get(name, 0))
            self._driver[name] = box
            drivers.addWidget(QLabel(label))
            drivers.addWidget(box)
        drivers.addStretch(1)
        needs.addRow(tr("NVIDIA driver"), drivers)
        self._ext = QLineEdit(when.get("vulkan_ext", ""))
        self._ext.setPlaceholderText("VK_NV_low_latency2")
        self._ext.setStyleSheet(_LINEEDIT_QSS)
        needs.addRow(tr("Vulkan extension"), self._ext)
        checks = QHBoxLayout()
        self._yes = {}
        for name in ("wayland", "two_gpus", "ntsync"):
            box = QCheckBox(condition_text(name, True))
            box.setChecked(name in when)
            self._yes[name] = box
            checks.addWidget(box)
        checks.addStretch(1)
        needs.addRow("", checks)
        lay.addLayout(needs)

        lay.addWidget(caption(tr("Settings (double-click a value to change it)")))
        self._table = QTableWidget(0, 2)
        self._table.setHorizontalHeaderLabels([tr("Item"), tr("Value")])
        self._table.setStyleSheet(_pack2_table_ss())
        self._table.verticalHeader().hide()
        self._table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self._table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        for op in recipe.ops:
            row = self._table.rowCount()
            self._table.insertRow(row)
            name = QTableWidgetItem(op_label({"value": None, **op})[0])
            name.setData(Qt.UserRole, op)
            name.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            fixed = op["kind"] in (*core.UNSET_KINDS, "gs_on")
            value = QTableWidgetItem(tr("remove") if op["kind"] in core.UNSET_KINDS else str(op["value"]))
            if fixed:
                value.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            if op.get("if"):
                name.setToolTip(", ".join(condition_text(n, v) for n, v in op["if"].items()))
            self._table.setItem(row, 0, name)
            self._table.setItem(row, 1, value)
        lay.addWidget(self._table, 1)
        self._gs_replace = QCheckBox(tr("Replace existing gamescope flags"))
        self._gs_replace.setChecked(recipe.gs_replace)
        lay.addWidget(self._gs_replace)
        self._problem = QLabel()
        self._problem.setWordWrap(True)
        self._problem.setStyleSheet(f"color:{T['danger']};")
        lay.addWidget(self._problem)

        row = QHBoxLayout()
        remove = _tool_btn(tr("Remove selected settings"))
        remove.clicked.connect(self._remove_rows)
        row.addWidget(remove)
        row.addStretch(1)
        cancel = _tool_btn(tr("Cancel"))
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        save = QPushButton(tr("Save"))
        save.setStyleSheet(_PRIMARY_BTN_SS)
        save.setDefault(True)
        save.clicked.connect(self._on_save)
        row.addWidget(save)
        lay.addLayout(row)

    def _remove_rows(self):
        for row in sorted({i.row() for i in self._table.selectedIndexes()}, reverse=True):
            self._table.removeRow(row)

    def recipe(self) -> Recipe:
        when = {"min_gpu": self._gpu.currentData(), "vulkan_ext": self._ext.text().strip(),
                **{name: box.value() for name, box in self._driver.items()},
                **{name: box.isChecked() for name, box in self._yes.items()}}
        ops = []
        for row in range(self._table.rowCount()):
            op = dict(self._table.item(row, 0).data(Qt.UserRole))
            if op["kind"] not in core.UNSET_KINDS:
                op["value"] = self._table.item(row, 1).text().strip()
            ops.append(op)
        return Recipe(self._title.text().strip(), summary=self._summary.text().strip(),
                      details=self._details.toPlainText().strip(),
                      tags=[t.strip() for t in self._tags.text().split(",") if t.strip()],
                      when={k: v for k, v in when.items() if v}, ops=ops, gs_replace=self._gs_replace.isChecked())

    def _on_save(self):
        """Close only if the recipe can be read back whole."""
        wanted = self.recipe()
        got = core.parse(core.to_dict(wanted), mine=True)
        if got is None:
            self._problem.setText(tr("Give the recipe a title."))
        elif got.notes:
            self._problem.setText("\n".join(got.notes))
        elif not got.ops:
            self._problem.setText(tr("The recipe has no settings."))
        else:
            self.accept()


class RecipeImport(QDialog):
    """Look at a shared recipe, then keep it. Flagged variables stay out unless ticked."""

    def __init__(self, cur_state: dict, text: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Import recipe"))
        self.resize(760, 560)
        self._cur = cur_state
        self._shared: Optional[core.SharedRecipe] = None
        self.recipe: Optional[Recipe] = None
        lay = QVBoxLayout(self)
        lay.addWidget(_pack2_title("Import recipe", "Paste a DRSTOOLR1: code or open an exported file. "
                                   "Importing only adds it to your recipes; no setting changes."))
        self._text = QPlainTextEdit()
        self._text.setPlaceholderText("DRSTOOLR1:eNq…")
        self._text.setStyleSheet(_MONO_BOX_QSS)
        self._text.setFixedHeight(84)
        lay.addWidget(self._text)
        row = QHBoxLayout()
        paste = _tool_btn(tr("Paste from clipboard"))
        paste.clicked.connect(lambda: self._text.setPlainText(QApplication.clipboard().text()))
        row.addWidget(paste)
        opener = _tool_btn(tr("Open file…"))
        opener.clicked.connect(self._open_file)
        row.addWidget(opener)
        row.addStretch(1)
        lay.addLayout(row)
        self._state = QLabel()
        self._state.setWordWrap(True)
        self._state.setTextFormat(Qt.PlainText)
        lay.addWidget(self._state)
        self._content = QLabel()
        self._content.setWordWrap(True)
        self._content.setTextFormat(Qt.RichText)
        self._content.setStyleSheet(f"color:{T['text2']};")
        lay.addWidget(self._content)
        self._flags = QCheckBox()
        self._flags.setStyleSheet(f"color:{T['warn']};")
        lay.addWidget(self._flags)
        lay.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = _tool_btn(tr("Cancel"))
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        self._add = QPushButton(tr("Add to my recipes"))
        self._add.setStyleSheet(_PRIMARY_BTN_SS)
        self._add.clicked.connect(self._accept)
        row.addWidget(self._add)
        lay.addLayout(row)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._decode)
        self._text.setPlainText(text)
        self._text.textChanged.connect(self._timer.start)
        self._decode()

    def _open_file(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Import recipe"), str(Path.home()), _FILE_FILTER)
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                self._text.setPlainText(f.read(MAX_JSON_BYTES + 1))
        except (OSError, ValueError) as ex:
            self._state.setText(f"✖ {ex}")

    def _decode(self):
        self._shared, error = None, ""
        text = self._text.toPlainText().strip()
        try:
            self._shared = core.decode(text, home=str(Path.home())) if text else None
        except ShareCodeError as ex:
            error = "✖ " + str(ex)
        shared = self._shared
        self._add.setEnabled(shared is not None)
        self._flags.setChecked(False)
        self._flags.setVisible(bool(shared and shared.flagged))
        self._content.setText("")
        self._state.setText(error)
        if shared is None:
            return
        r = shared.recipe
        ops, notes = recipe_plan(replace(r, ops=[{**o, "if": {}} for o in r.ops]))      # all of them
        self._state.setText("\n".join("▲ " + n for n in notes))
        needs = ", ".join(condition_text(n, v) for n, v in r.when.items())
        self._content.setText(
            f"<h3>{_html_esc(r.title)}</h3><p>{_html_esc(r.summary)}</p><p>{_html_esc(r.details)}</p>"
            + (f"<p>{_html_esc(tr('Needs {what}').format(what=needs))}</p>" if needs else "")
            + f"<p>{_ops_html(ops, self._cur, shared.flagged)}</p>")
        self._flags.setText(tr('Also import {value_1} flagged variable(s): ').format(value_1=len(shared.flagged))
                            + ", ".join(sorted(shared.flagged)) + tr(" — only if you trust the sender"))

    def _accept(self):
        if self._timer.isActive():                  # the shown content belongs to the previous text
            self._timer.stop()
            self._decode()
        if self._shared is None:
            return
        recipe = self._shared.recipe if self._flags.isChecked() else self._shared.without_flagged()
        if not recipe.ops:
            self._state.setText(tr("Nothing is left without the flagged variables."))
            return
        self.recipe = recipe
        self.accept()
