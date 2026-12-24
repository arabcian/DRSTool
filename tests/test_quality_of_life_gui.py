"""One-step save, unsaved edits kept, starting games, pins, palette, list menus and the filter keys."""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _home  # noqa: E402,F401 - keep the test run away from the real config

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMenu, QMessageBox
except ImportError as exc:
    raise unittest.SkipTest("PySide6 not installed") from exc

from drstool_core import draft  # noqa: E402
from drstool_core.game_scan import GameEntry  # noqa: E402
from drstool_gui import last_dir, main_games, output_bar, steam_process  # noqa: E402
from drstool_gui.favorites import FAVS  # noqa: E402
from drstool_gui.links import LINKS  # noqa: E402
from drstool_gui.main_window import MainWindow  # noqa: E402
from drstool_gui.palette import CommandPalette  # noqa: E402
from drstool_gui.theme import APPEARANCE  # noqa: E402

APP = QApplication.instance() or QApplication([])
GAMES = [GameEntry("Steam", "steam:620", "Portal 2"), GameEntry("Lutris", "lutris:3", "Gölge", launch_id="golge"),
         GameEntry("Bottles", "bottles:b", "Bottle")]


class Base(unittest.TestCase):
    def setUp(self):
        p = mock.patch("drstool_gui.game_card.GameCardWidget.reload")         # reads files, asks ProtonDB
        p.start()
        self.addCleanup(p.stop)
        self.win = self.window()
        self.sm = self.win.settings_manager

    def window(self):
        win = MainWindow()
        self.addCleanup(win.deleteLater)
        win._games_list._scanned = True              # no scan of this machine
        win._games_list.games = list(GAMES)
        win._games_list._by_key = {g.key: g for g in GAMES}
        win._games_list.refresh()
        return win

    def env(self, **env):
        st = self.win.capture_state()
        self.win.apply_state(dict(st, env=env), "edit")

    def profile(self, name="P", **env):
        self.env(**env)
        self.assertTrue(self.win._profiles_widget.save_as(name))
        self.addCleanup(self.sm.delete_profile, name)

    def answer(self, text=None, module=main_games):
        """Press the message box button that shows `text` (None = Cancel) without showing the box."""
        asked = []

        def run(box):
            asked.append(box.text())
            btn = next((b for b in box.buttons() if b.text() == text), None)
            patch = mock.patch.object(QMessageBox, "clickedButton", lambda _self: btn)
            patch.start()
            self.addCleanup(patch.stop)
            return 0
        p = mock.patch.object(module.QMessageBox, "exec", run)
        p.start()
        self.addCleanup(p.stop)
        return asked


class SaveTests(Base):
    def test_save_asks_nothing_and_can_be_taken_back(self):
        self.profile(DXVK_HUD="fps")
        self.env(DXVK_HUD="full")
        with mock.patch.object(output_bar, "toast") as toast, \
                mock.patch.object(QMessageBox, "exec", side_effect=AssertionError("asked")):
            self.win._shortcut_save()
            self.assertEqual(self.sm.get_profile("P")["env_vars"], {"DXVK_HUD": "full"})
            self.assertFalse(self.win._dirty)
            toast.call_args.args[3][1]()             # Undo
        self.assertEqual(self.sm.get_profile("P")["env_vars"], {"DXVK_HUD": "fps"})
        self.assertEqual(self.win.capture_state()["env"], {"DXVK_HUD": "full"})
        self.assertTrue(self.win._dirty)

    def test_first_edit_does_not_shrink_the_tabs(self):
        """The word "unsaved" pushed all tab titles out of a window they had just fitted in."""
        self.profile("A profile", A="1")
        chip, width = self.win._profile_chip, {}
        for short in (True, False):
            self.win._nav_short = short
            for dirty in (False, True):
                self.win._set_dirty(dirty)
                width[short, dirty] = chip.fontMetrics().horizontalAdvance(chip.text())
        self.assertLess(width[True, True] - width[True, False], 12)
        self.assertGreater(width[False, True] - width[False, False], 30)     # with room the word is there

    def test_undo_does_not_touch_a_newer_save(self):
        self.profile(A="1")
        self.env(A="2")
        with mock.patch.object(output_bar, "toast") as toast:
            self.win._shortcut_save()
            undo = toast.call_args.args[3][1]
            self.env(A="3")
            self.win._shortcut_save()
            undo()
        self.assertEqual(self.sm.get_profile("P")["env_vars"], {"A": "3"})

    def test_review_is_opt_in(self):
        self.profile(A="1")
        self.env(A="2")
        with mock.patch.dict(APPEARANCE, review_save=True), \
                mock.patch.object(QMessageBox, "exec", return_value=QMessageBox.Cancel) as asked:
            self.win._shortcut_save()
        self.assertEqual(asked.call_count, 1)
        self.assertEqual(self.sm.get_profile("P")["env_vars"], {"A": "1"})

    def test_save_without_a_profile_asks_for_a_name(self):
        self.assertTrue(self.win._output_bar._save_profile_btn.isEnabled())
        self.env(A="1")
        with mock.patch("drstool_gui.main_window.QInputDialog.getText", return_value=("New", True)):
            self.win._output_bar._save_profile_btn.click()
        self.addCleanup(self.sm.delete_profile, "New")
        self.assertEqual(self.sm.get_profile("New")["env_vars"], {"A": "1"})
        self.assertEqual(self.sm.get_current_profile(), "New")
        self.assertFalse(self.win._dirty)

    def test_save_as_on_a_games_card_suggests_its_name_and_offers_the_link(self):
        self.win._switch_tab(self.win.TAB_GAMES)
        self.win._games_list.select_key("steam:620")
        self.env(A="1")
        with mock.patch("drstool_gui.main_window.QInputDialog.getText", return_value=("Portal 2", True)) as ask, \
                mock.patch("drstool_gui.main_window.toast") as toast:
            self.win.save_profile_as()
        self.addCleanup(self.sm.delete_profile, "Portal 2")
        self.addCleanup(LINKS.assign, "steam:620", None)
        self.assertEqual(ask.call_args.kwargs["text"], "Portal 2")
        toast.call_args.args[3][1]()
        self.assertEqual(LINKS.get("steam:620")["profile"], "Portal 2")


class DraftTests(Base):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp.name}), mock.patch.object(draft, "ENABLED", True)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(draft.release)
        super().setUp()

    def test_edits_come_back_with_their_profile_and_pauses(self):
        self.profile(A="1")
        self.env(A="2", B="x")
        self.win.paused.pause(("Env", "C"), "3")
        self.win._write_draft()
        again = self.window()
        self.assertEqual(again.settings_manager.get_current_profile(), "P")
        self.assertEqual(again.capture_state()["env"], {"A": "2", "B": "x"})
        self.assertTrue(again._dirty)
        self.assertEqual(again.paused.get(("Env", "C")), "3")
        again._discard_draft()
        self.assertEqual(again.capture_state()["env"], {"A": "1"})
        self.assertFalse(again.paused)
        again._write_draft()
        self.assertIsNone(draft.load())

    def test_edits_without_a_profile_come_back(self):
        self.env(A="1")
        self.win.close()
        again = self.window()
        self.assertIsNone(again.settings_manager.get_current_profile())
        self.assertEqual(again.capture_state()["env"], {"A": "1"})
        again._discard_draft()
        self.assertEqual(again.capture_state()["env"], {})

    def test_answering_discard_on_close_drops_them(self):
        self.profile(A="1")
        self.env(A="2")
        self.win._write_draft()
        with mock.patch("drstool_gui.main_window.QMessageBox.question", return_value=QMessageBox.Discard):
            self.win.close()
        self.assertIsNone(draft.load())
        self.assertFalse(self.win._draft_timer.isActive())

    def test_the_restore_switch_turns_it_off(self):
        self.env(A="1")
        self.win._write_draft()
        with mock.patch.dict(APPEARANCE, restore=False):
            self.assertEqual(self.window().capture_state()["env"], {})


class PlayTests(Base):
    def setUp(self):
        super().setUp()
        self.started = []
        p = mock.patch.object(main_games, "start_detached", side_effect=lambda a: self.started.append(a) or True)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(LINKS.assign, "steam:620", None)

    def link(self):
        self.profile(A="1")
        LINKS.assign("steam:620", "P", name="Portal 2", launcher="Steam")

    def test_a_game_without_a_profile_starts_at_once(self):
        self.win.play_game(GAMES[0])
        self.assertEqual(self.started[0][-1], "steam://rungameid/620")

    def test_a_game_that_cannot_be_started_says_so(self):
        with mock.patch.object(main_games, "toast") as toast:
            self.win.play_game(GAMES[2])
        self.assertEqual(self.started, [])
        self.assertEqual(toast.call_args.args[1], "warn")

    def test_unwritten_changes_are_offered_first(self):
        self.link()
        target = {"kind": "steam", "path": "/x"}
        with mock.patch.object(main_games, "default_target", return_value=target), \
                mock.patch.object(self.win, "write_profile_to_games", return_value=[("Portal 2", True, "")]) as write:
            asked = self.answer(None)
            self.win.play_game(GAMES[0])                     # cancel
            self.assertEqual((len(asked), self.started, write.call_count), (1, [], 0))
            self.answer("Play without them")
            self.win.play_game(GAMES[0])
            self.assertEqual((len(self.started), write.call_count), (1, 0))
            self.env(A="2")
            self.answer("Save, write and play")
            self.win.play_game(GAMES[0])
            self.assertEqual((len(self.started), write.call_count), (2, 1))
            self.assertEqual(self.sm.get_profile("P")["env_vars"], {"A": "2"})
            write.return_value = [("Portal 2", False, "no")]
            self.answer("Write and play")
            self.win.play_game(GAMES[0])                     # not written: not started
            self.assertEqual(len(self.started), 2)

    def test_games_are_not_written_while_steam_stays_open(self):
        self.link()
        items = [("steam:620", "Portal 2", {"kind": "steam", "path": "/x"})]
        with mock.patch.object(main_games, "free_steam", return_value=""), \
                mock.patch.object(self.win, "_apply_target") as apply:
            self.assertEqual(self.win.write_profile_to_games("P", items, confirm=False), [])
        apply.assert_not_called()


class SteamTests(Base):
    def free(self, running, argv=("/bin/steam",), game=False, start=True):
        states = iter(running)
        last = running[-1]

        def wait(dlg):              # not exec() or qWait(): they would also delete every window that earlier tests left
            done = []
            dlg.finished.connect(done.append)
            for _ in range(400):
                if done:
                    return done[0]
                APP.processEvents()
                time.sleep(0.005)
            self.fail("the wait for Steam never ended")
        with mock.patch.object(steam_process, "steam_running", side_effect=lambda: next(states, last)), \
                mock.patch.object(steam_process, "launcher_argv", return_value=list(argv)), \
                mock.patch.object(steam_process, "steam_game_running", return_value=game), \
                mock.patch.object(steam_process._ClosingSteam, "exec", wait), \
                mock.patch.object(steam_process._ClosingSteam, "POLL_MS", 1), \
                mock.patch.object(steam_process._ClosingSteam, "SETTLE_MS", 1), \
                mock.patch.object(steam_process._ClosingSteam, "LIMIT_MS", 20), \
                mock.patch.object(steam_process.QMessageBox, "warning") as self.warned, \
                mock.patch.object(steam_process, "start_detached", return_value=start) as self.start:
            return steam_process.free_steam(self.win, "t", "r")

    def test_steam_is_closed_only_when_asked_and_awaited(self):
        self.assertEqual(self.free([False]), steam_process.FREE)
        self.answer(None, steam_process)
        self.assertEqual(self.free([True]), "")
        self.start.assert_not_called()
        self.answer("Close Steam and continue", steam_process)
        self.assertEqual(self.free([True, True, False]), steam_process.CLOSED)
        self.assertEqual(self.start.call_args.args[0], ["/bin/steam", "-shutdown"])
        self.assertEqual(self.free([True]), "")                 # never goes away
        self.warned.assert_called_once()

    def test_a_running_game_is_never_interrupted(self):
        self.assertEqual(self.free([True], game=True), "")
        self.start.assert_not_called()
        self.assertIn("game is running", self.warned.call_args.args[2])
        self.assertEqual(self.free([True], argv=("/bin/xdg-open",)), "")
        self.start.assert_not_called()


class ListTests(Base):
    def rows(self, lw):
        return [lw.item(i).data(Qt.UserRole) for i in range(lw.count()) if lw.item(i).data(Qt.UserRole)]

    def test_pinned_games_come_first(self):
        self.win._switch_tab(self.win.TAB_GAMES)
        self.win._games_list.select_key("bottles:b")
        self.addCleanup(lambda: FAVS.is_fav("game", "bottles:b") and FAVS.toggle("game", "bottles:b"))
        self.assertEqual(self.rows(self.win._games_list.list)[0], "steam:620")
        self.win._toggle_current_fav()
        rows = self.rows(self.win._games_list.list)
        self.assertEqual((rows[0], len(rows)), ("bottles:b", 3))
        self.win._toggle_current_fav()
        self.assertEqual(self.rows(self.win._games_list.list)[0], "steam:620")

    def test_filter_ignores_accents(self):
        self.win._games_list.set_filter("GOLGE")
        self.assertEqual(self.rows(self.win._games_list.list), ["lutris:3"])

    def test_item_menu_pauses_resumes_and_removes(self):
        self.env(DXVK_HUD="fps", PROTON_LOG="1")

        def act(key, start):
            m = QMenu()
            self.addCleanup(m.deleteLater)
            self.win._item_menu(m, "env", key)
            next(a for a in m.actions() if a.text().startswith(start)).trigger()
        act("DXVK_HUD", "Copy DXVK_HUD=")
        self.assertEqual(QApplication.clipboard().text(), "DXVK_HUD=fps")
        act("DXVK_HUD", "Pause")
        self.assertEqual(self.win.capture_state()["env"], {"PROTON_LOG": "1"})
        act("DXVK_HUD", "Resume")
        self.assertEqual(self.win.capture_state()["env"], {"DXVK_HUD": "fps", "PROTON_LOG": "1"})
        act("PROTON_LOG", "Remove from")
        self.assertEqual(self.win.capture_state()["env"], {"DXVK_HUD": "fps"})
        self.win.undo()
        self.assertEqual(self.win.capture_state()["env"], {"DXVK_HUD": "fps", "PROTON_LOG": "1"})

    def test_delete_key_removes_the_selected_entry(self):
        self.env(DXVK_HUD="fps")
        self.win.navigate_to({"kind": "env", "key": "DXVK_HUD"})
        self.win._remove_current()
        self.assertEqual(self.win.capture_state()["env"], {})

    def test_saved_value_is_offered_where_it_differs(self):
        self.profile(DXVK_HUD="fps")
        self.win.navigate_to({"kind": "env", "key": "DXVK_HUD"})
        btn = self.win._env_editor._saved_btn
        self.assertTrue(btn.isHidden())
        self.env(DXVK_HUD="full")
        self.assertFalse(btn.isHidden())
        self.assertIn("fps", btn.text())
        btn.click()
        self.assertEqual(self.win.capture_state()["env"], {"DXVK_HUD": "fps"})
        self.assertTrue(btn.isHidden())

    def test_enter_in_the_filter_opens_the_first_match(self):
        self.win.show()
        self.win._switch_tab(self.win.TAB_ENV)
        self.win._search.setText("hud dxvk")
        QTest.keyClick(self.win._search, Qt.Key_Return)          # before the filter's own delay is over
        self.assertEqual(self.win._env_editor._current_name, "DXVK_HUD")
        self.win.hide()


class PaletteTests(Base):
    def test_profiles_and_games_are_found_and_opened(self):
        self.profile("Quiet", A="1")
        items = self.win._palette_items()
        kinds = {(i["kind"], i["key"]) for i in items}
        self.assertIn(("profile", "Quiet"), kinds)
        self.assertIn(("game", "lutris:3"), kinds)
        dlg = CommandPalette(items, self.win, [])
        self.addCleanup(dlg.deleteLater)
        n = len(items)
        dlg.add_items(self.win._palette_games())                 # a late scan adds nothing twice
        self.assertEqual(len(dlg._items), n)
        self.win._games_list.set_filter("nothing")
        self.win.navigate_to({"kind": "game", "key": "lutris:3"})
        self.assertEqual(self.win._sidebar_stack.currentIndex(), self.win.TAB_GAMES)
        self.assertEqual(self.win._game_card.game.key, "lutris:3")
        self.sm.reset_everything()
        self.win.navigate_to({"kind": "profile", "key": "Quiet"})
        self.assertEqual(self.win.capture_state()["env"], {"A": "1"})


class LastDirTests(unittest.TestCase):
    def test_folder_is_remembered_per_kind_while_it_exists(self):
        with tempfile.TemporaryDirectory() as d:
            last_dir.keep_dir("t", f"{d}/a.json")
            self.assertEqual(last_dir.start_file("t", "b.json"), f"{d}/b.json")
            self.assertEqual(last_dir.start_dir("other"), str(Path.home()))
        self.assertEqual(last_dir.start_dir("t", Path("/x")), "/x")


if __name__ == "__main__":
    unittest.main()
