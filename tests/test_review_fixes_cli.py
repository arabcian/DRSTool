"""CLI regression tests for the 2026-12-17 review findings (needs PySide6, like the other cli tests)."""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _home  # noqa: E402,F401 - fake HOME before drstool_gui (and with it QSettings) is loaded

from drstool_core.session_recorder import SessionStore  # noqa: E402
from drstool_gui import cli  # noqa: E402


class RecordCaptureTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = Path(self._td.name)
        env = {'XDG_STATE_HOME': str(self.tmp / 'state'), 'XDG_CACHE_HOME': str(self.tmp / 'cache')}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.csv = self.tmp / 'flm.csv'
        self.csv.write_text('flip_ns,interval_ns,is_hitch\n'
                            + ''.join(f'{i * 10000000},10000000,0\n' for i in range(12)))

    def record(self, script):
        sm = mock.Mock()
        sm.get_profiles.return_value = {'P': {'env_vars': {}}}
        errs = io.StringIO()
        with mock.patch.object(cli, 'SettingsManager', return_value=sm), \
                mock.patch('drstool_gui.links.profile_fp', return_value='fp'), \
                contextlib.redirect_stderr(errs), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as stop:
                cli.cli_exec(['--record', 'P', '--game-key', 'steam:9', '--capture', str(self.csv),
                              '--', sys.executable, '-c', script])
        return stop.exception.code, errs.getvalue(), SessionStore().recent(game_key='steam:9')[0]

    def test_untouched_previous_capture_is_not_associated(self):
        code, err, session = self.record('pass')
        self.assertEqual(code, 0)
        self.assertNotIn('performance', session)
        self.assertIn('did not change', err)

    def test_rows_appended_by_the_session_are_associated(self):
        script = (f'open({str(self.csv)!r}, "a").write("".join('
                  f'f"{{i * 20000000}},20000000,0\\n" for i in range(12)))')
        code, err, session = self.record(script)
        self.assertEqual(code, 0, err)
        self.assertAlmostEqual(session['performance']['avg'], 50.0, places=3)


class LogFollowTests(unittest.TestCase):
    """Findings 07/08: the log viewer's first load and its tail share one byte position."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from drstool_gui import logs
        self.logs = logs
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.p = Path(self._td.name) / 'steam-1.log'
        self.lv = logs.LogViewerWidget()
        self.addCleanup(self.lv.deleteLater)
        self.lv._load = self.load_now          # synchronous, same code as the worker

    def load_now(self, path):
        lv = self.lv
        lv._clear_match()
        lv._path = path
        lv._gen += 1
        lv._loading = True
        th = self.logs._LogLoadThread(lv._gen, path, lv.MAX_READ)
        th.done.connect(lv._on_loaded)
        th.failed.connect(lv._on_load_failed)
        th.run()

    def test_line_split_by_first_load_stays_one_line(self):
        self.p.write_bytes('info: start\nerr:mod'.encode())
        self.load_now(self.p)
        self.assertEqual(self.lv._lines, ['info: start'])
        with self.p.open('ab') as f:
            f.write(b'ule:import_dll Library X missing\n')
        self.lv._tail()
        self.assertEqual(self.lv._lines, ['info: start', 'err:module:import_dll Library X missing'])
        self.assertEqual(self.lv._hits.get('import-dll'), 1)

    def test_multibyte_character_split_is_not_corrupted(self):
        raw = 'err: çalışma hatası\n'.encode()
        cut = raw.index('ç'.encode()) + 1                        # inside the two-byte "ç"
        self.p.write_bytes(raw[:cut])
        self.load_now(self.p)
        with self.p.open('ab') as f:
            f.write(raw[cut:])
        self.lv._tail()
        self.assertEqual(self.lv._lines, ['err: çalışma hatası'])

    def check_replaced(self, new_text):
        self.p.write_text('err: old one\nerr: old two\n')
        self.load_now(self.p)
        other = self.p.with_name('new.log')
        other.write_text(new_text)
        os.replace(other, self.p)                               # same name, different file
        self.lv._tail()
        self.assertEqual(self.lv._lines, new_text.splitlines())
        self.assertNotIn('old', self.lv._view.toPlainText())

    def test_replaced_by_shorter_file(self):
        self.check_replaced('err: new\n')

    def test_replaced_by_equal_size_file(self):
        self.check_replaced('err: NEW one\nerr: NEW two\n')

    def test_replaced_by_longer_file(self):
        self.check_replaced('err: new one\nerr: new two\nerr: new three\n')

    def test_rewritten_in_place_and_longer(self):
        self.p.write_text('err: old one\nerr: old two\n')
        self.load_now(self.p)
        self.p.write_text('err: new one\nerr: new two\nerr: new three\n')   # same inode, truncated
        self.lv._tail()
        self.assertEqual(self.lv._lines, ['err: new one', 'err: new two', 'err: new three'])

    def test_unreadable_new_file_does_not_show_old_text(self):
        self.p.write_text('err: old one\n')
        self.load_now(self.p)
        self.load_now(self.p.with_name('missing.log'))
        self.assertEqual(self.lv._lines, [])
        self.assertEqual(self.lv._view.toPlainText(), '')


if __name__ == '__main__':
    unittest.main()
