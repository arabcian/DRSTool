"""The update check in the window: no request unless it was switched on, one notice, skip."""
import os
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _home  # noqa: E402,F401 - fake HOME before drstool_gui is loaded

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from drstool_core import update_check as uc  # noqa: E402
from drstool_gui import tool_manager as tm, update_notice as un  # noqa: E402
from drstool_gui.app_dialogs import AppearanceDialog  # noqa: E402
from drstool_gui.base import APP_ID  # noqa: E402
from drstool_gui.main_window import MainWindow  # noqa: E402

app = QApplication.instance() or QApplication([])

CACHY10, CACHY10_NEW = "cachyos-10.0-20260228-slr", "cachyos-10.0-20260312-slr"
CACHY11, CACHY11_NEW = "cachyos-11.0-20260429-slr", "cachyos-11.0-20260601-slr"


def _build(tool: str, version: str) -> tm.TMInstalled:
    return tm.TMInstalled(Path("/x") / version, "proton", tool, version)


class UpdateNoticeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patch in (mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp.name}),
                      mock.patch.object(urllib.request, "urlopen", side_effect=OSError("offline"))):
            started = patch.start()
            self.addCleanup(patch.stop)
        self.urlopen = started
        self.settings = QSettings(APP_ID, APP_ID)
        self.settings.remove("updates/mode")
        self.addCleanup(self.settings.remove, "updates/mode")
        self.window = MainWindow()
        self.addCleanup(self.window.deleteLater)
        self.notifier = self.window._updates

    def finish(self):
        self.assertTrue(self.notifier._thread.wait(20000))
        app.processEvents()

    def test_default_and_manual_mode_send_nothing_by_themselves(self):
        self.assertEqual(un.update_mode(), "off")
        for mode in (None, "off", "manual"):
            if mode:
                self.settings.setValue("updates/mode", mode)
            self.assertFalse(self.notifier.check_if_due())
        self.settings.setValue("updates/mode", "off")
        self.assertFalse(self.notifier.check_now())
        self.assertIsNone(self.notifier._thread)
        self.urlopen.assert_not_called()

    def test_offline_weekly_check_shows_nothing(self):
        self.settings.setValue("updates/mode", "weekly")
        with mock.patch.object(un, "toast") as toast, mock.patch.object(un.UpdatesDialog, "exec") as dialog:
            self.assertTrue(self.notifier.check_if_due())
            self.finish()
        self.urlopen.assert_called()
        toast.assert_not_called()
        dialog.assert_not_called()
        self.assertFalse(self.notifier.check_if_due())

    def test_one_notice_for_several_updates_and_only_once(self):
        result = uc.Result([uc.Update("tool:A", "A", "2", "1", page="Tool Manager"), uc.Update("ngx:dlss", "D", "3", "2")], 2)
        with mock.patch.object(un, "toast") as toast:
            self.notifier._done(result, manual=False)
            self.notifier._done(result, manual=False)
        toast.assert_called_once()
        dlg = un.UpdatesDialog(self.window)
        skip = [b for b in dlg.findChildren(QPushButton) if b.accessibleName().endswith("A 2")]
        skip[0].click()
        self.assertEqual([u.id for u in uc.UpdateStore().pending()], ["ngx:dlss"])

    def test_only_installed_tools_are_asked(self):
        installed = [tm.TMInstalled(Path("/x/GE-Proton9-1"), "proton", "GE-Proton", "GE-Proton9-1"),
                     tm.TMInstalled(Path("/x/mine"), "proton", "", "mine")]
        with mock.patch.object(tm, "tm_discover", return_value=[object()]), \
                mock.patch.object(tm, "tm_scan", return_value=installed), \
                mock.patch.object(tm, "tm_versions", return_value=[tm.TMVer("GE-Proton10-2")]) as ask:
            components = un._tool_components()
            result = uc.check(components)
        self.assertEqual([(u.id, u.version) for u in result.updates], [("tool:GE-Proton:new-major", "GE-Proton10-2")])
        ask.assert_called_once()

    def test_each_installed_major_is_checked_on_its_own(self):
        installed = [_build("Proton-CachyOS", CACHY10), _build("Proton-CachyOS", CACHY11)]
        with mock.patch.object(tm, "tm_discover", return_value=[object()]), \
                mock.patch.object(tm, "tm_scan", return_value=installed), \
                mock.patch.object(tm, "tm_versions", return_value=[tm.TMVer(CACHY11_NEW), tm.TMVer(CACHY11),
                                                                   tm.TMVer(CACHY10_NEW), tm.TMVer(CACHY10)]) as ask:
            result = uc.check(un._tool_components())
        self.assertEqual([(u.id, u.installed, u.version) for u in result.updates],
                         [("tool:Proton-CachyOS:10", CACHY10, CACHY10_NEW),
                          ("tool:Proton-CachyOS:11", CACHY11, CACHY11_NEW)])
        ask.assert_called_once()

    def _table(self, installed, releases):
        """(widget, {installed label: status text}) after "Check for updates" answered with `releases`."""
        tool = tm.TM_BY_NAME["Proton-CachyOS"]
        widget = tm.ToolManagerWidget()
        self.addCleanup(widget.deleteLater)
        with mock.patch.object(widget, "_launcher", return_value=tm.TMLauncher("custom", "Custom", Path("/x"))), \
                mock.patch.object(tm, "tm_scan", return_value=[_build(tool.name, v) for v in installed]):
            widget._refresh()
        widget._on_latest({(tool.name, *key): v for key, v in
                           tm.tm_newest(tool, [tm.TMVer(v) for v in releases]).items()})
        return widget, {e.version: widget._table.item(r, 5).text() for r, e in enumerate(widget._rows)}

    def test_table_offers_each_major_its_own_update(self):
        # 10.x published after 11.x, so it heads the release list
        widget, status = self._table([CACHY10, CACHY11], [CACHY10_NEW, CACHY11_NEW, CACHY11, CACHY10])
        self.assertIn(CACHY10_NEW, status[CACHY10])
        self.assertIn(CACHY11_NEW, status[CACHY11])
        self.assertEqual([widget._update_for(e).label for e in widget._rows], [CACHY10_NEW, CACHY11_NEW])

    def test_a_new_release_of_one_major_leaves_the_other_alone(self):
        widget, status = self._table([CACHY10, CACHY11], [CACHY11_NEW, CACHY11, CACHY10])
        self.assertEqual(status[CACHY10], "up to date")
        self.assertIsNone(widget._update_for(widget._rows[0]))
        self.assertEqual(widget._update_for(widget._rows[1]).label, CACHY11_NEW)

    def test_a_major_that_is_not_installed_is_named_but_is_no_update(self):
        widget, status = self._table([CACHY10], [CACHY11, CACHY10])
        self.assertEqual(status[CACHY10], f"up to date · new major version: {CACHY11}")
        self.assertIsNone(widget._update_for(widget._rows[0]))

    def test_tools_without_majors_keep_one_line(self):
        self.assertEqual([tm.tm_line(tm.TM_BY_NAME[name], label) for name, label in (
            ("GE-Proton", "GE-Proton10-34"), ("Proton-CachyOS", CACHY11), ("DXVK", "v2.7.1"),
            ("Kron4ek Wine-Builds Vanilla", "11.0 (wow64)"), ("Proton-Tkg", "17000000000"),
            ("Luxtorpeda", "v71"), ("SteamTinkerLaunch", "v12.12"), ("GE-Proton", "20260101"))],
            [10, 11, 2, 11, None, None, None, None])

    def test_setting_is_saved_from_the_appearance_dialog(self):
        dlg = AppearanceDialog(self.window)
        self.assertEqual(dlg._updates.currentData(), "off")
        dlg._updates.setCurrentIndex(dlg._updates.findData("weekly"))
        dlg._save(False)
        self.assertEqual(un.update_mode(), "weekly")


if __name__ == "__main__":
    unittest.main()
