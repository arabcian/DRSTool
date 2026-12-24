"""Catalog update dialog and the --catalog-* commands."""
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
import _home  # noqa: E402,F401
from PySide6.QtWidgets import QApplication  # noqa: E402

from drstool_core import catalog_package as cp  # noqa: E402
from drstool_gui import catalog_update_ui as ui, cli  # noqa: E402
from test_catalog_package import NEW, add_variable, edited  # noqa: E402

app = QApplication.instance() or QApplication([])


class CatalogUpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        raw = edited(cp.build(NEW), "env_vars.json", add_variable)
        for patch in (mock.patch.dict(os.environ, {"XDG_DATA_HOME": tmp.name}), mock.patch.object(cp, "SIGNERS", ("k",)),
                      mock.patch.object(cp, "verify"), mock.patch.object(ui, "toast"),
                      mock.patch.object(cp, "fetch", lambda: cp.Package(NEW, "2026.12.24", raw, b"s", cp.parse(raw)._texts))):
            patch.start()
            self.addCleanup(patch.stop)

    def dialog(self):
        d = ui.CatalogUpdateDialog()
        self.addCleanup(d.deleteLater)
        return d

    def check(self, d):
        d._start()
        self.assertTrue(d._worker.wait(5000))
        app.processEvents()

    def test_check_install_go_back(self):
        d = self.dialog()
        self.assertFalse(d._install.isEnabled() or d._back.isEnabled())
        self.check(d)
        self.assertIn("PROTON_FROM_PACKAGE", d._changes.toPlainText())
        self.assertEqual(cp.status()["installed"], [])
        d._install.click()
        self.assertIn(NEW, d._used.text())
        self.assertEqual(cp.status()["in_use"], NEW)
        self.check(d)
        self.assertFalse(d._install.isEnabled())
        d._back.click()
        self.assertEqual(cp.status()["in_use"], "built-in")
        self.assertFalse(d._back.isEnabled())

    def test_failed_check(self):
        with mock.patch.object(cp, "fetch", side_effect=OSError("offline")):
            d = self.dialog()
            self.check(d)
        self.assertIn("offline", d._status.text())
        self.assertTrue(d._check.isEnabled())
        self.assertFalse(d._install.isEnabled())

    def test_without_a_key(self):
        with mock.patch.object(cp, "SIGNERS", ()):
            d = self.dialog()
        self.assertFalse(d._check.isEnabled())
        self.assertTrue(d._status.text())

    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli._features_cli(list(argv))
        return rc, json.loads(out.getvalue())

    def test_commands(self):
        rc, got = self.run_cli("--catalog-update", "--dry-run")
        self.assertEqual((rc, got["installed"], got["changes"]), (0, False, {"env": {"added": ["PROTON_FROM_PACKAGE"]}}))
        self.assertEqual(self.run_cli("--catalog-status")[1]["installed"], [])
        self.assertTrue(self.run_cli("--catalog-update")[1]["installed"])
        self.assertEqual(self.run_cli("--catalog-update")[1]["in_use"], NEW)        # nothing newer
        self.assertEqual(self.run_cli("--catalog-rollback")[1]["removed"], NEW)
        self.assertEqual(self.run_cli("--catalog-rollback")[0], 1)
        err = io.StringIO()
        with mock.patch.object(cp, "fetch", side_effect=cp.CatalogError("not signed")), contextlib.redirect_stderr(err):
            self.assertEqual(cli._features_cli(["--catalog-update"]), 2)
        self.assertIn("not signed", err.getvalue())


if __name__ == "__main__":
    unittest.main()
