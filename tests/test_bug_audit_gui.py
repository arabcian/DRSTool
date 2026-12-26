"""Regressions from the December 2026 bug audit: drstool_gui."""
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _home  # noqa: E402,F401 - fake HOME before drstool_gui (and with it QSettings) is loaded

from PySide6.QtCore import QSettings, QThread  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from drstool_core.game_scan import GameEntry  # noqa: E402
from drstool_gui import dll_manager, game_hints, live_process, toasts  # noqa: E402
from drstool_gui.app_dialogs import AppearanceDialog  # noqa: E402
from drstool_gui.base import APP_ID  # noqa: E402
from drstool_gui.dialogs import PlanDialog, ShareImportDialog  # noqa: E402
from drstool_gui.dxvk_conf import _strip_dxvk_block, merge_dxvk_conf  # noqa: E402
from drstool_gui.frametime import FrametimePlot  # noqa: E402
from drstool_gui.launch_import import apply_ops  # noqa: E402
from drstool_gui.overlay_builders import VkBasaltBuilder  # noqa: E402
from drstool_gui.profiles import ProfileManagerWidget  # noqa: E402
from drstool_gui.recipes import ops_from_diff  # noqa: E402
from drstool_gui.settings_manager import SettingsManager  # noqa: E402
from drstool_gui.upstream_drift import DriftAddDialog  # noqa: E402

APP = QApplication.instance() or QApplication([])


def state(settings=None, env=None):
    return {"arch": "", "settings": settings or {}, "env": env or {}, "gs_on": False, "gs_flags": {}}


class DxvkConfTests(unittest.TestCase):
    def test_block_stays_in_front_of_program_sections(self):
        old = "dxgi.maxFrameRate = 60\n\n[game.exe]\ndxgi.maxFrameRate = 30\n"
        new = merge_dxvk_conf(old, [("dxgi.maxFrameRate", "120")])
        self.assertLess(new.index("dxgi.maxFrameRate = 120"), new.index("[game.exe]"))
        self.assertIn("[game.exe]\ndxgi.maxFrameRate = 30\n", new)
        self.assertNotIn("= 60", new)
        self.assertEqual(merge_dxvk_conf(new, [("dxgi.maxFrameRate", "120")]), new)
        self.assertIn("[game.exe]", _strip_dxvk_block(new))


class LiveProcessTests(unittest.TestCase):
    def test_judged_by_program_not_by_arguments(self):
        game = live_process._is_game_process
        self.assertTrue(game(["Z:\\games\\Game.exe", "-dx12"], "/opt/wine/bin/wine64-preloader"))
        self.assertTrue(game(["python3", "/steam/proton", "run", "game.exe"], "/usr/bin/python3.12"))
        self.assertFalse(game(["kate", "/home/x/wine/notes.exe.txt"], "/usr/bin/kate"))


class RecipeTests(unittest.TestCase):
    def test_removed_drs_setting_becomes_an_operation(self):
        base, cur = state({"0x1": "0x2"}, {"A": "1"}), state()
        self.assertEqual(apply_ops(base, ops_from_diff(base, cur), False, False)["settings"], {})


class DialogTests(unittest.TestCase):
    def test_apply_right_after_typing_uses_the_new_text(self):
        dialog = PlanDialog(state(), "paste", text="PROTON_LOG=1 %command%")
        self.addCleanup(dialog.deleteLater)
        dialog._text.setPlainText("DXVK_ASYNC=1 %command%")
        dialog._on_apply()
        self.assertEqual(dialog._result()["env"], {"DXVK_ASYNC": "1"})

    def test_typed_share_name_survives_a_quick_save(self):
        manager = SettingsManager(read_only=True)
        dialog = ShareImportDialog(manager)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog._timer.isActive())

    def test_vkd3d_entry_can_choose_its_group(self):
        form = dict(name="flag_x", label="", target="vkd3d", cat="", type="", options=[], default="",
                    placeholder="", group="", desc="", ctx="", url="")
        dialog = DriftAddDialog([form])
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog._group.isEnabled())
        self.assertFalse(dialog._cat.isEnabled())

    def test_appearance_dialog_shows_what_was_saved(self):
        qs = QSettings(APP_ID, APP_ID)
        first = AppearanceDialog()
        self.addCleanup(first.deleteLater)
        try:
            first._restore.setChecked(False)
            first._density.setCurrentIndex(first._density.findData("spacious"))
            first._save(False)
            second = AppearanceDialog()
            self.addCleanup(second.deleteLater)
            self.assertFalse(second._restore.isChecked())
            self.assertEqual(second._density.currentData(), "spacious")
        finally:
            qs.remove("appearance")
            qs.sync()

    def test_vkbasalt_file_without_a_parameter_uses_the_default(self):
        builder = VkBasaltBuilder()
        self.addCleanup(builder.deleteLater)
        builder._params["casSharpness"][0].setValue(0.9)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "vkBasalt.conf")
            path.write_text("effects = cas\n")
            with mock.patch("drstool_gui.overlay_builders.QFileDialog.getOpenFileName", return_value=(str(path), "")):
                builder._load_file()
        self.assertAlmostEqual(builder._params["casSharpness"][0].value(), 0.4)


class PlotTests(unittest.TestCase):
    def test_run_b_alone_keeps_its_colour(self):
        plot = FrametimePlot()
        self.addCleanup(plot.deleteLater)
        plot.resize(400, 200)
        plot.set_series([("B", [16.0] * 50, 16.0, 800.0)], slots=[1])
        image = plot.grab().toImage()
        colours = {image.pixelColor(x, y).name() for x in range(46, 390) for y in range(8, 180)}
        self.assertIn("#5aa0ff", colours)
        self.assertNotIn("#76b900", colours)


class ToastTests(unittest.TestCase):
    def test_status_message_kind_does_not_depend_on_the_language(self):
        bar = toasts.ToastStatusBar()
        self.addCleanup(bar.deleteLater)
        with mock.patch.object(toasts, "toast") as shown:
            bar.showMessage("Böyle bir profil yok", 3000, "error")
        self.assertEqual(shown.call_args[0][1], "error")


class ProfileListTests(unittest.TestCase):
    def test_refused_profile_is_not_announced_as_loaded(self):
        manager = SettingsManager(read_only=True)
        manager._profiles = json.loads('{"Bad": 5}')
        widget = ProfileManagerWidget(manager)
        self.addCleanup(widget.deleteLater)
        loaded = []
        widget.profile_loaded.connect(loaded.append)
        widget._load("Bad")
        self.assertEqual(loaded, [])
        self.assertTrue(widget._summarize({"tags": 5})[0])


class HintTests(unittest.TestCase):
    """The newest request wins and an appid never lands on another game."""

    def test_queued_lookup_and_match_of_another_game(self):
        gate = threading.Event()
        asked = []

        def fetch(appid, _cache=True):
            asked.append(appid)
            gate.wait(5)
            return {"appid": appid, "errors": []}

        widget = game_hints.GameHintsWidget()
        self.addCleanup(widget.deleteLater)
        with mock.patch.object(game_hints, "fetch_game_hints", fetch):
            for appid in ("10", "20", "30"):
                widget._appid.setText(appid)
                widget._fetch(False)
            gate.set()
            for _ in range(500):
                APP.processEvents()
                if widget._info.get("appid") == "30":
                    break
                QThread.msleep(5)
            widget._worker.wait()
        self.assertEqual((asked, widget._info["appid"]), (["10", "30"], "30"))

        first, second = (GameEntry("Heroic", f"heroic:{n}", n) for n in "AB")
        widget._search_game, widget._game = first, second
        with mock.patch.object(widget, "_accept_appid") as accept:
            widget._matches_ready([{"id": "1", "name": "A", "score": 1.0}], "")
        accept.assert_not_called()


class SharedPrefixTests(unittest.TestCase):
    def test_component_is_written_once_per_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp)
            jobs = [(SimpleNamespace(game=GameEntry("Lutris", f"lutris:{n}", n, [], prefix)),
                     {"files": [], "prefix": ["dxvk"]}) for n in "AB"]
            worker = dll_manager._DllUpdateWorker(jobs, {"dxvk": {"tag_name": "v2"}})
            results = []
            worker.finished_ok.connect(lambda *a: results.append(a))
            with mock.patch.object(dll_manager, "apply_component_update", return_value=5) as update:
                worker.run()
            self.assertEqual(update.call_count, 1)
            self.assertEqual(results[0][:2], (5, 0))


class UndoTests(unittest.TestCase):
    def test_redo_never_drops_a_pending_edit(self):
        from drstool_gui.main_history import HistoryMixin
        window = mock.MagicMock()
        window._state_timer.isActive.return_value = True
        HistoryMixin.redo(window)
        window._settle_pending_edits.assert_called_once()


if __name__ == "__main__":
    unittest.main()
