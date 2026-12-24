"""The work the performance pass took out of the GUI thread must stay out, with the same results."""

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _home  # noqa: E402,F401 - keep the test run away from the real config

try:
    from PySide6.QtWidgets import QApplication, QLabel
except ImportError as exc:
    raise unittest.SkipTest("PySide6 not installed") from exc

from drstool_core import crash_triage  # noqa: E402
from drstool_gui import game_hints, history  # noqa: E402
from drstool_gui.app_dialogs import UXFilter  # noqa: E402
from drstool_gui.main_window import MainWindow  # noqa: E402
from drstool_gui.settings_manager import SettingsManager  # noqa: E402

APP = QApplication.instance() or QApplication([])


class SyncTabTests(unittest.TestCase):
    def setUp(self):
        self.win = MainWindow()
        self.addCleanup(self.win.deleteLater)

    def test_rarely_used_tabs_are_built_on_first_visit(self):
        w = self.win
        self.assertIn("History", w._sync_lazy)
        titles = [w._sync_tabs.tabBar().tabData(i) for i in range(w._sync_tabs.count())]
        self.assertEqual(titles, ["Launch line", "Lutris", "Steam", "Heroic", "Bottles", "dxvk.conf",
                                  "Shortcut", "Add to Steam", "History", "Import .nip"])
        for i, title in enumerate(titles):
            w._sync_tabs.setCurrentIndex(i)
            page = w._sync_tabs.widget(i)
            self.assertTrue(page.isAncestorOf(w.sync_page(title)) or page is w.sync_page(title), title)
        self.assertEqual(w._sync_lazy, {})

    def test_tab_restored_before_the_window_shows_is_built(self):
        self.assertFalse(self.win.isVisible())
        self.win._sync_tabs.setCurrentIndex(8)
        self.assertNotIn("History", self.win._sync_lazy)

    def test_profile_load_previews_the_lutris_merge_once(self):
        w = self.win
        w.settings_manager.save_profile("Perf load", {"DXVK_ASYNC": "1"})
        w.show()
        self.addCleanup(w.hide)
        w._switch_tab(w.TAB_PROFILES)
        w._sync_tabs.setCurrentIndex(1)
        APP.processEvents()
        lutris = w._lutris_sync_widget
        lutris._scan_timer.stop()       # the first scan's result must not replace the game set below
        if lutris._scan_worker is not None:
            lutris._scan_worker.wait()
            APP.processEvents()
        with mock.patch.object(lutris, "_collect_all_env", wraps=lutris._collect_all_env) as collect, \
                mock.patch.object(lutris, "_games", [mock.Mock(path=Path("/nonexistent.yml"))]), \
                mock.patch.object(lutris, "_current_yaml_text", "system: {}\n"):
            w.load_profile_by_name("Perf load")
            w._sync_timer.stop()        # the refresh 200 ms after an edit is not what is counted
            APP.processEvents()
            self.assertEqual(collect.call_count, 1)


class HistoryTests(unittest.TestCase):
    def test_snapshots_are_read_when_shown_and_parsed_once(self):
        sm = SettingsManager()
        folder = sm._history_dir()
        folder.mkdir(parents=True, exist_ok=True)
        good, bad = folder / "profiles-20260101-000001-0.json", folder / "profiles-20260101-000002-0.json"
        good.write_text(json.dumps({"One": {}, "Two": {}}))
        bad.write_text("{broken")
        self.addCleanup(good.unlink)
        self.addCleanup(bad.unlink)
        w = history.HistoryWidget(sm)
        self.addCleanup(w.deleteLater)
        self.assertEqual(w._snap_list.count(), 0)
        w.show()
        APP.processEvents()
        rows = [w._snap_list.item(i).text() for i in range(w._snap_list.count())]
        self.assertTrue(any("2 pro" in r for r in rows), rows)
        self.assertEqual(w._profile_count(bad), -1)
        self.assertEqual(w._cmp_a.count(), len(sm.get_profiles()) + 1)
        with mock.patch.object(history.profile_store, "parse", side_effect=AssertionError("parsed again")):
            self.assertEqual(w._profile_count(good), 2)


class ReportIndexTests(unittest.TestCase):
    BY_APP = {"42": [{"app": "42", "t": 5, "proton": "GE-Proton10-1", "os": "Gentoo ş\u2028", "envs": [["A", "1", "x"]]}],
              "7": [{"app": "7", "t": 1, "proton": "", "envs": []}]}

    def setUp(self):
        self.path = game_hints._index_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: self.path.unlink(missing_ok=True))

    def check(self):
        head = game_hints.load_env_index()
        self.assertEqual((head["dump"], head["kept"], head["games"]), ("d", 2, 2))
        self.assertNotIn("by_app", head)
        self.assertEqual(game_hints.reports_for_app("42")["items"], self.BY_APP["42"])
        self.assertEqual(game_hints.reports_for_app("42")["proton"], [("GE-Proton10-1", 1)])
        self.assertEqual(game_hints.reports_for_app("99")["items"], [])

    def test_index_round_trip_and_replacement(self):
        head = {"dump": "d", "built": 1.0, "scanned": 3, "kept": 2}
        game_hints._write_env_index(head, self.BY_APP)
        self.check()
        game_hints._write_env_index(dict(head, dump="e"), {"99": self.BY_APP["7"]})
        self.assertEqual(game_hints.load_env_index()["dump"], "e")
        self.assertEqual(game_hints.reports_for_app("99")["items"], self.BY_APP["7"])

    def test_index_of_an_older_version_is_converted(self):
        self.path.write_text(json.dumps({"v": 1, "dump": "d", "built": 1.0, "scanned": 3, "kept": 2,
                                         "by_app": self.BY_APP}, ensure_ascii=False), encoding="utf-8")
        self.check()
        self.assertEqual(len(self.path.read_bytes().split(b"\n")), 4)

    def test_missing_or_damaged_index(self):
        self.assertIsNone(game_hints.load_env_index())
        for junk in (b"", b"[1]", b'{"v":1}', b'{"v":2}\nno tab here\n', b"\xff"):
            self.path.write_bytes(junk)
            self.assertIsNone(game_hints.load_env_index(), junk)
            self.assertIsNone(game_hints.reports_for_app("42"), junk)


class FilterTests(unittest.TestCase):
    def test_ux_filter_still_handles_widgets_on_show(self):
        seen = []
        f = UXFilter(APP)
        self.addCleanup(f.deleteLater)
        self.addCleanup(APP.removeEventFilter, f)
        label = QLabel("x")
        self.addCleanup(label.deleteLater)
        with mock.patch.object(f, "_translate_control", side_effect=seen.append):
            label.show()
            APP.processEvents()
        self.assertEqual(seen.count(label), 1)


class TriageGateTests(unittest.TestCase):
    LINES = ["NVRM: Xid (PCI:0000:01:00): 69, Class Error", "kernel: Xid 79", "vk_error_device_lost",
             "DXGI_ERROR_DEVICE_HUNG", "the game Lost The Device", "Device Lost now", "NvAPI_D3D_SetReflexSync x FAILED",
             "NvAPI_D3D_SetReflexSync has failed", "setDynamicMFGParams failed", "device ok, nothing failed",
             "x vkd3d_config_flags_init_once: VKD3D_CONFIG='dxr,nodxr'.", "info:  DXVK: v2.7.1", "GameVersion: 1.2.3",
             "exe /opt/wine-ge-8/bin/wine", "/x/GE-PROTON10-1/FILES/lib", "Got 5 swapchain images",
             "Creating swapchain (3840 x 2160), BufferCount = 3", "Setting maximum latency of 2 frames", "return code: -5"]

    def test_gates_never_change_the_result(self):
        for lines in [[ln] for ln in self.LINES] + [self.LINES]:
            gated = crash_triage.triage(lines)
            with mock.patch.object(crash_triage, "_GATES", {}), \
                    mock.patch.object(crash_triage, "_FINGERPRINT_GATES",
                                      [(("",), k, rx) for k, rx in crash_triage._FINGERPRINT.items()]):
                self.assertEqual(gated, crash_triage.triage(lines), lines)
        self.assertEqual(set(crash_triage._GATES), {r["id"] for r in crash_triage.RULES} | set(crash_triage._FINGERPRINT))


if __name__ == "__main__":
    unittest.main()
