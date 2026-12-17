"""Headless CLI paths of the review's feature ideas (needs PySide6, like the other cli tests)."""
import contextlib
import io
import json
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

from drstool_core import file_transactions as tx  # noqa: E402
from drstool_core.profile_trial import TrialStore  # noqa: E402
from drstool_core.session_recorder import SessionStore  # noqa: E402
from drstool_gui import cli  # noqa: E402


class FeatureCliTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = Path(self._td.name)
        env = {'XDG_STATE_HOME': str(self.tmp / 'state'), 'XDG_CACHE_HOME': str(self.tmp / 'cache')}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_cli(self, argv, profiles=None):
        sm = mock.Mock()
        sm.get_profiles.return_value = profiles or {}
        out, errs = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, 'SettingsManager', return_value=sm), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(errs):
            with self.assertRaises(SystemExit) as stop:
                cli.cli_exec(argv)
        return stop.exception.code, out.getvalue(), errs.getvalue()

    def test_restore_preview_then_apply_with_token(self):
        target = self.tmp / 'game' / 'a.dll'
        target.parent.mkdir()
        target.write_bytes(b'old')
        new = self.tmp / 'new.dll'
        new.write_bytes(b'new')
        bdir = self.tmp / 'backup'
        tx.apply([tx.Change(target, new, '000-a.dll')], bdir, journal_name='manifest.json')
        code, out, _ = self.run_cli(['--restore-preview', str(bdir)])
        preview = json.loads(out)
        self.assertEqual((code, preview['counts']['restore']), (0, 1))
        self.assertEqual(target.read_bytes(), b'new')
        code, out, err = self.run_cli(['--restore-preview', str(bdir), '--apply', '--expect', 'wrong'])
        self.assertEqual((code, json.loads(out)['status']), (1, 'stale'))
        self.assertEqual(target.read_bytes(), b'new')
        code, out, _ = self.run_cli(['--restore-preview', str(bdir), '--apply', '--expect', preview['token']])
        self.assertEqual((code, json.loads(out)['restored']), (0, [str(target)]))
        self.assertEqual(target.read_bytes(), b'old')

    def test_trial_run_reverts_after_the_command(self):
        target = self.tmp / 'game.yml'
        target.write_text('original\n')
        store = TrialStore()
        trial = store.begin(target, profile='P')
        target.write_text('trial\n')
        store.applied(trial)
        code, out, _ = self.run_cli(['--trials'])
        self.assertEqual(json.loads(out)[0]['state'], 'active')
        code, out, _ = self.run_cli(['--trial-run', trial['id'], '--', sys.executable, '-c',
                                     f'import pathlib,sys; sys.exit(0 if pathlib.Path({str(target)!r}).read_text()=="trial\\n" else 9)'])
        self.assertEqual((code, json.loads(out)['state']), (0, 'reverted'))
        self.assertEqual(target.read_text(), 'original\n')
        code, _, err = self.run_cli(['--trial-end', 'not-an-id'])
        self.assertEqual(code, 2)

    def test_trial_end_keep_and_conflict_exit_code(self):
        target = self.tmp / 'game.yml'
        target.write_text('original\n')
        store = TrialStore()
        trial = store.applied(store.begin(target, profile='P'))
        target.write_text('edited by the launcher\n')
        code, out, _ = self.run_cli(['--trial-end', trial['id']])
        self.assertEqual((code, json.loads(out)['state']), (1, 'conflict'))
        code, out, _ = self.run_cli(['--trial-end', trial['id'], '--keep'])
        self.assertEqual((code, json.loads(out)['state']), (0, 'kept'))
        self.assertEqual(target.read_text(), 'edited by the launcher\n')

    def test_explain_setting_from_profile_and_env(self):
        profiles = {'Gaming': {'env_vars': {'FLM_TARGET_FPS': '60'}}}
        code, out, _ = self.run_cli(['--explain-setting', 'FLM_TARGET_FPS', '--profile', 'gam'], profiles)
        self.assertEqual((code, json.loads(out)['expected']), (0, 'inactive'))
        code, out, _ = self.run_cli(['--explain-setting', 'FLM_TARGET_FPS', '--profile', 'gam',
                                     '--env', 'ENABLE_LAYER_cpu_flip_meter=1'], profiles)
        self.assertEqual(json.loads(out)['expected'], 'active')

    def test_archive_health_reports_bad_records_with_exit_status(self):
        folder = self.tmp / 'cache/drstool/tool-manager/offline/tool/rec'
        folder.mkdir(parents=True)
        (folder / 'archive.json').write_text('{"version": {"label": "x", "date": 1}}')
        code, out, _ = self.run_cli(['--archive-health'])
        report = json.loads(out)
        self.assertEqual((code, report['counts']['bad']), (1, 1))
        code, out, _ = self.run_cli(['--archive-health', '--remove', str(folder)])
        self.assertEqual((code, len(json.loads(out)['removed'])), (0, 1))
        self.assertFalse(folder.exists())

    def test_record_session_folder_collects_the_runs_outputs(self):
        profiles = {'P': {'env_vars': {'FLM_CSV': str(self.tmp / 'elsewhere.csv'), 'PROTON_LOG': '1'}}}
        script = ('import os, pathlib; pathlib.Path(os.environ["FLM_CSV"]).write_text("x");'
                  'pathlib.Path(os.environ["PROTON_LOG_DIR"], "steam-7.log").write_text("log")')
        with mock.patch('drstool_gui.links.profile_fp', return_value='fp'):
            code, _, err = self.run_cli(['--record', 'P', '--session-folder', '--game-key', 'steam:7',
                                         '--', sys.executable, '-c', script], profiles)
        self.assertEqual(code, 0, err)
        self.assertFalse((self.tmp / 'elsewhere.csv').exists())
        session = SessionStore().recent(game_key='steam:7')[0]
        self.assertEqual(session['artifacts']['redirected'], ['FLM_CSV', 'PROTON_LOG_DIR'])
        code, out, _ = self.run_cli(['--session-files', session['id']])
        files = {f['name']: f['kind'] for f in json.loads(out)['files']}
        self.assertEqual(files, {'elsewhere.csv': 'frametime-csv', 'steam-7.log': 'proton-log'})

    def test_tool_removal_lists_games_using_the_build(self):
        from types import SimpleNamespace
        from drstool_core import game_scan
        from drstool_gui import tool_manager
        tool = self.tmp / 'GE-Proton9-2'
        tool.mkdir()
        game = game_scan.GameEntry('Lutris', 'lutris:g', 'G')
        res = game_scan.ScanResult(games=[game])
        info = {'configured': 'GE-Proton9-2', 'last_used': ''}
        with mock.patch.object(game_scan, 'scan_all', return_value=res), \
                mock.patch('drstool_core.game_info.runtime_info', return_value=info):
            users = tool_manager._tm_users([SimpleNamespace(path=tool)])
        self.assertEqual([u['key'] for u in users], ['lutris:g'])

    def test_help_lists_the_new_commands(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cli._cli_parse(['--help'])
        for flag in ('--restore-preview', '--prefix-map', '--trial-run', '--tool-usage',
                     '--archive-health', '--explain-setting', '--storage-budget', '--session-files'):
            self.assertIn(flag, out.getvalue())


if __name__ == '__main__':
    unittest.main()
