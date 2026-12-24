"""Dialog that copies OptiScaler into the game folder."""
import os
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _home  # noqa: E402,F401
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QWidget  # noqa: E402

from drstool_core import optiscaler, optiscaler_files as of  # noqa: E402
from drstool_gui import game_card_optiscaler as way_a, game_card_optiscaler_files as ui  # noqa: E402
from drstool_gui.game_card_advisor import AdvisorMixin  # noqa: E402
from drstool_gui.recovery_center_ui import RecoveryCenterWidget  # noqa: E402

app = QApplication.instance() or QApplication([])
PE = b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0\x64\x86" + bytes(100)


class FilesDialogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(os.path.realpath(tmp.name)) / "Game"
        self.top.mkdir()
        (self.top / "Game.exe").write_bytes(PE)
        env = {f"XDG_{k}_HOME": str(self.top.parent / k) for k in ("STATE", "CACHE", "DATA")}
        self.env = {"WINEDLLOVERRIDES": "winhttp=n,b"}
        self.asked = []

        def ask(_parent, title, text, details="", yes=""):
            self.asked.append((title, text, details))
            return True

        def apply(dialog):
            dialog.result_state = dialog._result()
            return QDialog.Accepted
        for patch in (mock.patch.dict(os.environ, env), mock.patch.object(ui, "toast"), mock.patch.object(ui, "_ask", ask),
                      mock.patch.object(ui.safe_archive, "can_extract_7z", lambda: True),
                      mock.patch.object(of, "newest", lambda: of.Release("1.0", "o.7z", "https://x", 5, "0" * 64)),
                      mock.patch.object(of, "fetch", lambda *a, **k: Path("/a.7z")), mock.patch.object(of, "unpack", self.unpack),
                      mock.patch("drstool_gui.dialogs.PlanDialog.exec", apply)):
            patch.start()
            self.addCleanup(patch.stop)

    @staticmethod
    def unpack(_archive, dest, **_kw):
        for name in ("OptiScaler.dll", "OptiScaler.ini", "libxess.dll"):
            (dest / name).write_bytes(PE)
        return dest

    def card(self, linked=True):
        card = type("Card", (way_a.OptiScalerMixin, AdvisorMixin, QWidget), {})()
        self.addCleanup(card.deleteLater)
        card.game = SimpleNamespace(key="steam:1", name="G", folders=[self.top], prefix=self.top)
        card.sm = mock.Mock()
        card.sm.get_profiles.side_effect = lambda: {"P": {"env_vars": dict(self.env)}} if linked else {}

        def save(_name, env):
            self.env = dict(env)
            return True
        card.sm.set_env.side_effect = save
        card.link = lambda: {"profile": "P"}
        return card

    @contextmanager
    def dialog(self, status=None, **kw):
        dialog = ui.OptiScalerFilesDialog(self.card(**kw), status or optiscaler.Status())
        try:
            self.wait(dialog)
            yield dialog
        finally:
            dialog.deleteLater()

    def wait(self, dialog):
        end = time.monotonic() + 20
        while dialog._job is not None and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.005)
        self.assertIsNone(dialog._job)
        for thread in ui.TASKS.running():
            thread.wait(5000)

    def test_install_and_remove(self):
        with self.dialog() as dialog:
            self.assertIn("GPL-3.0", dialog.text.text())
            self.assertIn(optiscaler.SOURCE, dialog.text.text())
            self.assertEqual((dialog.folder.currentData(), dialog.proxy.currentText()), (str(self.top), "dxgi.dll"))
            dialog.go.click()
            self.wait(dialog)
            self.assertEqual(self.asked[-1][2].splitlines(), ["OptiScaler.ini", "libxess.dll", "dxgi.dll"])
            self.assertTrue((self.top / "dxgi.dll").exists() and dialog.changed)
            self.assertEqual(self.env, {"WINEDLLOVERRIDES": "winhttp=n,b;dxgi=n,b"})
            self.assertEqual(dialog.own.in_profile, "P")
        with self.dialog(optiscaler.Status(reasons=[optiscaler.INSTALLED], folders=[str(self.top)])) as dialog:
            self.assertTrue(dialog.go.isEnabled() and dialog.to_profile.isHidden())
            dialog.go.click()                       # same version: nothing to do
            self.wait(dialog)
            self.assertTrue(dialog.state.text() and not dialog.changed)
            dialog.take_out.click()
            self.assertEqual([p.name for p in self.top.iterdir()], ["Game.exe"])
            self.assertEqual(self.env, {"WINEDLLOVERRIDES": "winhttp=n,b"})

    def test_saying_no_changes_nothing(self):
        with self.dialog() as dialog, mock.patch.object(ui, "_ask", return_value=False):
            dialog.go.click()
            self.wait(dialog)
            self.assertFalse(dialog.changed)
        self.assertEqual([p.name for p in self.top.iterdir()], ["Game.exe"])
        self.assertIsNone(of.installed("steam:1"))

    def test_closing_during_the_download_stops_it(self):
        def slow(*_a, cancelled=None, **_k):
            self.assertTrue(cancelled.wait(10))
            raise ui.DownloadCancelled()
        with self.dialog() as dialog, mock.patch.object(of, "fetch", slow):
            dialog.go.click()
            dialog.reject()
            self.wait(dialog)
        self.assertEqual([p.name for p in self.top.iterdir()], ["Game.exe"])

    def test_an_error_is_shown(self):
        with self.dialog() as dialog, mock.patch.object(of, "newest", side_effect=of.Unavailable("no checksum")):
            dialog.go.click()
            self.wait(dialog)
            self.assertEqual(dialog.state.text(), "no checksum")
            self.assertTrue(dialog.go.isEnabled())

    def test_blocked_games_have_no_way_to_install(self):
        for status in (optiscaler.Status(reasons=[optiscaler.ANTI_CHEAT], anti_cheat=["BattlEye"]), optiscaler.Status(enabled=True),
                       optiscaler.Status(reasons=[optiscaler.INSTALLED], folders=["/elsewhere"])):
            with self.dialog(status) as dialog:
                self.assertFalse(dialog.go.isEnabled())

    def test_without_a_profile_the_variable_is_named(self):
        with self.dialog(linked=False) as dialog:
            dialog.go.click()
            self.wait(dialog)
            self.assertIn("WINEDLLOVERRIDES=dxgi=n,b", dialog.text.text())
            self.assertTrue(dialog.to_profile.isHidden())

    def test_the_card_knows_a_fresh_installation(self):
        with self.dialog() as dialog:
            dialog.go.click()
            self.wait(dialog)
        card = self.card()
        card._info = {"dlls": {}, "optiscaler": {"build": "GE", "proton": True, "supported": True, "name": ""}}
        self.assertEqual(card._optiscaler_status().folders, [str(self.top)])

    def test_edited_settings_are_asked_about(self):
        with self.dialog() as dialog:
            dialog.go.click()
            self.wait(dialog)
            it = dialog.own
        (self.top / "OptiScaler.ini").write_text("[A]\nb=1\n")
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel):
            self.assertFalse(ui.remove_installation(None, it))
        self.assertTrue((self.top / "dxgi.dll").exists())
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.assertTrue(ui.remove_record(None, it.record))
        self.assertEqual([p.name for p in self.top.iterdir()], ["Game.exe"])

    def test_from_the_recovery_center(self):
        with self.dialog() as dialog:
            dialog.go.click()
            self.wait(dialog)
        widget = RecoveryCenterWidget()
        self.addCleanup(widget.deleteLater)
        widget.refresh()
        widget.table.selectRow([e["target"] for e in widget._entries].index("OptiScaler"))
        widget.open_tool()
        self.assertEqual([p.name for p in self.top.iterdir()], ["Game.exe"])
        self.assertNotIn("OptiScaler", [e["target"] for e in widget._entries])


if __name__ == "__main__":
    unittest.main()
