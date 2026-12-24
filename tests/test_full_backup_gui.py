"""Full backup in the window and on the command line, and the profile folder."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _home  # noqa: E402,F401 - fake HOME before drstool_gui is loaded

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from drstool_core import full_backup as fb, profile_mirror as pm  # noqa: E402
from drstool_gui import cli, full_backup_ui as ui  # noqa: E402
from drstool_gui.base import APP_ID  # noqa: E402
from drstool_gui.favorites import FAVS  # noqa: E402
from drstool_gui.main_window import MainWindow  # noqa: E402

app = QApplication.instance() or QApplication([])


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(os.path.realpath(tmp.name))
        patch = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp.name + "/conf", "XDG_STATE_HOME": tmp.name + "/state"})
        patch.start()
        self.addCleanup(patch.stop)
        self.settings = QSettings(APP_ID, APP_ID)
        for key in ("favorites/env", "appearance/density", "backup/mirror_dir"):
            self.settings.remove(key)
            self.addCleanup(self.settings.remove, key)
        FAVS.reload()

    def profiles(self, value):
        path = fb.config_dir() / "profiles.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))

    def saved(self):
        data = json.loads((fb.config_dir() / "profiles.json").read_text())
        data.pop("$drstool", None)
        return data

    def make_backup(self):
        self.profiles({"P": {"settings": {}, "env_vars": {"DXVK_HUD": "fps", "LD_PRELOAD": "x.so"}}})
        self.settings.setValue("favorites/env", ["DXVK_HUD"])
        self.settings.setValue("appearance/density", "compact")
        fb.write(self.dir / "b.zip", fb.collect(ui.read_settings()))
        self.profiles({"Own": {}})
        for key in ("favorites/env", "appearance/density"):
            self.settings.remove(key)
        return self.dir / "b.zip"


class CliTests(Case):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            cli.cli_exec(list(argv))
        return stop.exception.code, out.getvalue(), err.getvalue()

    def test_backup_and_restore(self):
        path = str(self.make_backup())
        self.assertEqual(self.run_cli("--backup", path)[0], 0)           # an older backup may be replaced
        other = self.dir / "photo.zip"
        other.write_text("mine")
        self.assertEqual(self.run_cli("--backup", str(other))[0], 2)
        self.assertEqual(other.read_text(), "mine")
        path = str(self.make_backup())
        code, out, err = self.run_cli("--restore-backup", path, "--dry-run")
        self.assertEqual((code, self.saved()), (0, {"Own": {}}))
        self.assertIn("profiles [merge]", out)
        self.assertIn("LD_PRELOAD", err)
        with mock.patch.object(sys, "stdin", io.StringIO("")):
            self.assertEqual(self.run_cli("--restore-backup", path)[0], 1)
        self.assertEqual(self.run_cli("--restore-backup", path, "--part", "x=y")[0], 2)
        code, _out, _err = self.run_cli("--restore-backup", path, "-y", "--mode", "replace", "--part", "appearance=skip",
                                        "--drop-flagged")
        self.assertEqual((code, list(self.saved()), self.saved()["P"]["env_vars"]), (0, ["P"], {"DXVK_HUD": "fps"}))
        self.settings.sync()
        self.assertEqual((ui.read_settings().get("favorites/env"), self.settings.value("appearance/density")), (
            ["DXVK_HUD"], None))


class WindowTests(Case):
    def window(self):
        w = MainWindow()
        self.addCleanup(w.deleteLater)
        return w

    def test_restore_dialog(self):
        data = fb.read(self.make_backup())
        w = self.window()
        dlg = ui.RestoreDialog(w, data)
        self.assertEqual(set(dlg._modes), {"profiles", "favorites", "appearance"})
        self.assertFalse(dlg._keep.isHidden())
        dlg._modes["appearance"].setCurrentIndex(2)
        with mock.patch.object(ui, "toast"):
            dlg._restore()
        self.assertEqual(list(w.settings_manager.get_profiles()), ["Own", "P"])
        self.assertTrue(FAVS.is_fav("env", "DXVK_HUD"))
        self.assertFalse(self.settings.contains("appearance/density"))

    def test_profile_folder(self):
        self.profiles({"P": {"env_vars": {"A": "1"}}, "Q": {"env_vars": {}}})
        folder = self.dir / "mirror"
        folder.mkdir()
        w = self.window()
        w._mirror.set_folder(str(folder))
        self.assertEqual({p.name for p in folder.iterdir()}, {pm.file_name("P"), pm.file_name("Q")})
        file = folder / pm.file_name("P")
        file.write_text(file.read_text().replace('"1"', '"2"'))
        (folder / pm.file_name("Q")).unlink()
        w._mirror.sync()
        self.assertIn("mirror", w._ext_banner._rows)
        self.assertEqual(w.settings_manager.get_profile("P")["env_vars"], {"A": "1"})
        found = pm.Mirror(folder).incoming(w.settings_manager.get_raw_profiles())
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Ok), mock.patch.object(ui, "toast"):
            w._mirror._take(found)
        w._mirror.sync()
        self.assertEqual(self.saved(), {"P": {"env_vars": {"A": "2"}}})
        self.assertNotIn("mirror", w._ext_banner._rows)
        file.write_text("<<<<")
        w._mirror.sync()
        self.assertIn("mirror", w._ext_banner._rows)
        w._mirror.sync(overwrite=True)
        self.assertIn('"2"', file.read_text())
        w._mirror.set_folder("")
        self.assertEqual(w._mirror._watch.directories(), [])


if __name__ == "__main__":
    unittest.main()
