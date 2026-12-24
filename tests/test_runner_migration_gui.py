"""Move games dialog and --migrate-runner on a small fake library."""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _home  # noqa: E402,F401 - fake HOME before drstool_gui is loaded

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from drstool_core import game_scan, runner_migration as rm  # noqa: E402
from drstool_core.i18n import TR, _turkish_catalog  # noqa: E402
from drstool_gui import cli, runner_migration_ui as ui  # noqa: E402

app = QApplication.instance() or QApplication([])


class MoveGamesTests(unittest.TestCase):
    def setUp(self):
        # A window of another test in this process can still write to HOME while the folder is deleted.
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.home = Path(os.path.realpath(tmp.name))
        self.lutris = self.home / "data/lutris"
        (self.lutris / "games").mkdir(parents=True)
        for build in ("Old", "New"):
            (self.lutris / "runners/wine" / build / "bin").mkdir(parents=True)
            (self.lutris / "runners/wine" / build / "bin/wine").touch()
        for game in ("a", "b"):
            (self.lutris / "games" / f"{game}.yml").write_text("wine:\n  version: Old\n")
        env = mock.patch.dict(os.environ, {"HOME": str(self.home), "XDG_DATA_HOME": str(self.home / "data"),
                                           "XDG_STATE_HOME": str(self.home / "state")})
        env.start()
        self.addCleanup(env.stop)
        games = [game_scan.GameEntry("Lutris", f"lutris:{g}", g.upper(), []) for g in ("a", "b")]
        scan = mock.patch.object(game_scan, "scan_all", return_value=game_scan.ScanResult(games, []))
        scan.start()
        self.addCleanup(scan.stop)

    def versions(self):
        return [(self.lutris / "games" / f"{g}.yml").read_text().split()[-1] for g in ("a", "b")]

    def dialog(self):
        dlg = ui.MigrateDialog([self.lutris / "runners/wine/Old"])
        self.addCleanup(dlg.deleteLater)
        self.assertTrue(dlg._scan.wait(5000))
        app.processEvents()
        return dlg

    def test_unticked_game_stays_and_undo_restores(self):
        dlg = self.dialog()
        self.assertEqual([dlg._target.itemData(i) for i in range(dlg._target.count())], ["New"])
        self.assertEqual(dlg._list.count(), 2)
        dlg._list.item(1).setCheckState(Qt.Unchecked)
        lines = []
        dlg.migrated.connect(lines.append)
        dlg._apply()
        self.assertEqual(self.versions(), ["New", "Old"])
        self.assertEqual(len(lines), 1)
        self.assertTrue(ui.undo_migration(rm.last_migration()))
        self.assertEqual(self.versions(), ["Old", "Old"])

    def test_blocked_game_cannot_be_ticked(self):
        with mock.patch.object(rm, "installed_builds", return_value=[]), \
                mock.patch.object(rm, "all_builds", return_value={"New": {"Steam"}}):
            dlg = self.dialog()
            self.assertFalse(dlg._list.item(0).flags() & Qt.ItemIsUserCheckable)
            self.assertFalse(dlg._go.isEnabled())

    def test_changed_file_is_reported_and_nothing_written(self):
        dlg = self.dialog()
        plan = dlg._plan
        with mock.patch.object(dlg, "_preview"), mock.patch.object(QMessageBox, "critical") as critical:
            (self.lutris / "games/b.yml").write_text("wine:\n  version: Mine\n")
            dlg._plan = plan
            dlg._apply()
        critical.assert_called_once()
        self.assertEqual(self.versions(), ["Old", "Mine"])

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            cli.cli_exec(["--migrate-runner", *argv])
        return stop.exception.code, out.getvalue(), err.getvalue()

    def test_command_line(self):
        code, out, _ = self.cli("Old", "New", "--dry-run")
        self.assertEqual((code, self.versions()), (0, ["Old", "Old"]))
        self.assertIn("+  version: New", out)
        with mock.patch.object(sys, "stdin", io.StringIO("")):
            self.assertEqual(self.cli("Old", "New")[0], 1)
        self.assertEqual(self.cli("Old", "New", "-y")[0], 0)
        self.assertEqual(self.versions(), ["New", "New"])
        self.assertEqual(self.cli("--undo", "-y")[0], 0)
        self.assertEqual(self.versions(), ["Old", "Old"])
        self.assertEqual(self.cli("--undo", "-y")[0], 1)
        self.assertEqual(self.cli("Old", "Missing", "-y")[0], 1)
        self.assertEqual(self.cli("Old")[0], 2)

    def test_core_texts_are_translated(self):
        known = TR.keys() | _turkish_catalog().keys()
        self.assertIn(rm.PREFIX_NOTE, known)
        self.assertIn("the target build is not installed for this launcher", known)


if __name__ == "__main__":
    unittest.main()
