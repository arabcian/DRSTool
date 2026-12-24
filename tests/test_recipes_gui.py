"""Built-in recipes on sample systems, the gallery, the editor and the import dialog."""
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _home  # noqa: E402,F401
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

from _recipe_systems import systems  # noqa: E402
from drstool_core import recipes as core  # noqa: E402
from drstool_core.i18n import TR, _turkish_catalog  # noqa: E402
from drstool_gui import recipe_ui as ui, recipes  # noqa: E402
from drstool_gui.state import empty_state  # noqa: E402

app = QApplication.instance() or QApplication([])
GOLDEN = Path(__file__).parent / "data" / "recipes_golden.json"


def env(key, value="1"):
    return {"kind": "env", "key": key, "value": value}


class BuiltinTests(unittest.TestCase):
    def test_same_operations_as_before_the_move_to_data(self):
        golden = json.loads(GOLDEN.read_text())
        for name, si in systems().items():
            got = {r.rid: {"ops": [[o["kind"], o["key"], o["value"]] for o in recipes.recipe_ops(r, si)],
                           "met": not recipes.recipe_requirement(r, si)} for r in recipes.RECIPES}
            self.assertEqual(got, golden[name], name)

    def test_nothing_is_left_out_and_all_texts_are_translated(self):
        known = TR.keys() | _turkish_catalog().keys()
        for r in recipes.RECIPES:
            self.assertEqual(recipes.recipe_plan(r)[1], [], r.rid)
            self.assertLessEqual({r.title, r.summary, r.details}, known, r.rid)

    def test_unknown_variable_is_named(self):
        ops = [env("DXVK_HDR"), env("NOT_A_VARIABLE")]
        for rid, kept in (("x", ["DXVK_HDR"]), ("user:x", ["DXVK_HDR", "NOT_A_VARIABLE"])):
            got, notes = recipes.recipe_plan(core.Recipe("x", rid, ops=ops))
            self.assertEqual([o["key"] for o in got], kept)
            self.assertIn("NOT_A_VARIABLE", notes[0])

    def test_gamescope_and_arch_changes_become_operations(self):
        cur = {**empty_state(), "arch": "GB200", "gs_on": True}
        self.assertEqual([o["kind"] for o in recipes.ops_from_diff(empty_state(), cur)], ["arch", "gs_on"])


class GalleryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patch in (mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp.name}),
                      mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
                      mock.patch.object(QMessageBox, "warning"), mock.patch.object(ui, "toast")):
            patch.start()
            self.addCleanup(patch.stop)
        self.store = recipes.user_store()

    def gallery(self, state=None):
        g = ui.RecipeGallery(state or empty_state())
        self.addCleanup(g.deleteLater)
        return g

    def test_duplicate_edit_share_import_delete(self):
        g = self.gallery()
        self.assertFalse(g._edit.isEnabled())
        g._duplicate()
        [mine] = self.store.load()
        self.assertEqual(g._current().rid, mine.rid)
        self.assertEqual(mine.when, {"min_gpu": "TU100"})
        self.assertIsNone(re.search(r"<\w", mine.details))
        self.assertTrue(g._edit.isEnabled())

        def edit(dialog):
            dialog._title.setText("Mine")
            dialog._table.selectRow(0)
            dialog._remove_rows()
            dialog._driver["driver_min"].setValue(580)
            dialog._on_save()
            return dialog.result()
        with mock.patch.object(ui.RecipeEditor, "exec", edit):
            g._edit_mine()
        [mine] = self.store.load()
        self.assertEqual((mine.title, mine.when, len(mine.ops)), ("Mine", {"min_gpu": "TU100", "driver_min": 580}, 2))
        g._copy_code()
        code = QApplication.clipboard().text()
        g._delete_mine()
        self.assertEqual(self.store.load(), [])

        def accept(dialog):
            dialog._accept()
            return dialog.result()
        with mock.patch.object(ui.RecipeImport, "exec", accept):
            g.import_recipe("look: " + code)
        self.assertEqual(core.to_dict(self.store.load()[0]), core.to_dict(mine))

    def test_export_and_open_file(self):
        g = self.gallery()
        path = Path(os.environ["XDG_CONFIG_HOME"]) / "r.json"
        with mock.patch.object(ui.QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            g._export()
        dialog = ui.RecipeImport(empty_state())
        self.addCleanup(dialog.deleteLater)
        with mock.patch.object(ui.QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            dialog._open_file()
        dialog._accept()
        self.assertEqual(dialog.result(), QDialog.Accepted)
        self.assertEqual(dialog.recipe.when, {"min_gpu": "TU100"})

    def test_flagged_variables_need_a_tick(self):
        code = core.encode(core.Recipe("t", details="<img src=x>", ops=[env("LD_PRELOAD", "/x.so"), env("DXVK_HDR")]))
        for tick, keys in ((False, ["DXVK_HDR"]), (True, ["LD_PRELOAD", "DXVK_HDR"])):
            dialog = ui.RecipeImport(empty_state(), code)
            self.addCleanup(dialog.deleteLater)
            self.assertFalse(dialog._flags.isHidden())
            self.assertNotIn("<img", dialog._content.text())
            dialog._flags.setChecked(tick)
            dialog._accept()
            self.assertEqual([o["key"] for o in dialog.recipe.ops], keys)

    def test_editor_refuses_what_could_not_be_read_back(self):
        editor = ui.RecipeEditor(core.Recipe("", ops=[env("DXVK_HDR")]))
        self.addCleanup(editor.deleteLater)
        editor._on_save()
        self.assertTrue(editor._problem.text())
        editor._title.setText("t")
        editor._ext.setText("not an extension!")
        editor._on_save()
        self.assertEqual(editor.result(), 0)
        editor._ext.clear()
        editor._on_save()
        self.assertEqual(editor.result(), QDialog.Accepted)

    def test_a_damaged_file_is_reported_and_kept(self):
        self.store.path.parent.mkdir(parents=True)
        self.store.path.write_text("{broken")
        g = self.gallery()
        self.assertFalse(g._file_error.isHidden())
        self.assertEqual(g._list.count(), 13)
        self.assertEqual(len(recipes.all_recipes()), 13)
        g._duplicate()
        QMessageBox.warning.assert_called_once()
        self.assertEqual(self.store.path.read_text(), "{broken")


if __name__ == "__main__":
    unittest.main()
