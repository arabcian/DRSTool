"""Regression tests for the 2026-12-17 review findings (01-13); Qt-free except where skipped without PySide6."""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from drstool_core import dll_ops, file_transactions as tx  # noqa: E402


class _Tmp(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.addCleanup(self._td.cleanup)

    def write(self, rel, data=b'x'):
        p = self.tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data if isinstance(data, bytes) else data.encode())
        return p


class Finding01RollbackOwnership(_Tmp):
    """Rollback must only undo targets this transaction actually swapped."""

    def _changes(self):
        a = self.write('game/a.dll', b'old-a')
        b = self.tmp / 'game' / 'b.dll'                  # does not exist yet
        new = self.write('src/new.dll', b'new')
        return a, b, [tx.Change(a, new, '000-a.dll'), tx.Change(b, new, '001-b.dll')]

    def test_file_created_by_another_writer_survives_rollback(self):
        a, b, changes = self._changes()

        def other_writer(_msg):          # runs right after A was written
            if not b.exists():
                b.write_bytes(b'new')    # same content the transaction would write
        with self.assertRaises(RuntimeError):
            tx.apply(changes, self.tmp / 'bk', log=other_writer)
        self.assertEqual(a.read_bytes(), b'old-a')
        self.assertEqual(b.read_bytes(), b'new')         # not ours: kept
        journal = json.loads((self.tmp / 'bk' / 'transaction.json').read_text())
        self.assertEqual(journal['state'], 'rolled-back')
        self.assertEqual([e['state'] for e in journal['entries']], ['rolled-back', 'not-applied'])
        self.assertEqual(tx.restore(self.tmp / 'bk'), (0, []))
        self.assertTrue(b.exists())                      # restore does not delete it either

    def test_failed_check_after_the_swap_is_rolled_back(self):
        a, b, changes = self._changes()
        real = tx.atomic_copy

        def corrupting_copy(src, dst):
            real(src, dst)
            if 'drstool-stage-' in str(src):             # only the forward write
                with open(dst, 'r+b') as f:              # same inode, wrong content
                    f.write(b'XX')
        with mock.patch.object(tx, 'atomic_copy', corrupting_copy), self.assertRaises(RuntimeError):
            tx.apply(changes[:1], self.tmp / 'bk')
        self.assertEqual(a.read_bytes(), b'old-a')
        journal = json.loads((self.tmp / 'bk' / 'transaction.json').read_text())
        self.assertEqual(journal['state'], 'rolled-back')

    def test_error_before_the_swap_touches_nothing(self):
        a, b, changes = self._changes()
        with mock.patch.object(tx, 'atomic_copy', side_effect=OSError('disk full')), \
                self.assertRaises(OSError):
            tx.apply(changes[:1], self.tmp / 'bk')
        self.assertEqual(a.read_bytes(), b'old-a')
        journal = json.loads((self.tmp / 'bk' / 'transaction.json').read_text())
        self.assertEqual((journal['state'], journal['entries'][0]['state']), ('rolled-back', 'not-applied'))

    def test_unclear_swap_is_left_for_recovery(self):
        a, b, changes = self._changes()
        real = tx.atomic_copy

        def swap_then_fail(src, dst):
            real(src, dst)
            raise OSError('fsync of the folder failed')
        with mock.patch.object(tx, 'atomic_copy', swap_then_fail), self.assertRaises(OSError):
            tx.apply(changes[:1], self.tmp / 'bk')
        self.assertEqual(a.read_bytes(), b'new')            # ownership unclear: left as it is
        journal = json.loads((self.tmp / 'bk' / 'transaction.json').read_text())
        self.assertEqual((journal['state'], journal['entries'][0]['state']),
                         ('recovery-needed', 'recovery-needed'))


class Finding02BackupFolders(_Tmp):
    A, B = 'custom:/games/A B', 'custom:/games/A-B'

    def _backup(self, folder, stamp, key):
        d = self.tmp / folder / stamp
        d.mkdir(parents=True)
        m = {'state': 'committed', 'entries': []}
        if key:
            m['game_key'] = key
        (d / 'manifest.json').write_text(json.dumps(m))
        return d

    def test_similar_keys_get_their_own_folder(self):
        self.assertEqual(dll_ops._slug(self.A), dll_ops._slug(self.B))
        self.assertNotEqual(dll_ops.backup_dir_name(self.A), dll_ops.backup_dir_name(self.B))
        long_a, long_b = 'custom:/' + 'x' * 100 + '/one', 'custom:/' + 'x' * 100 + '/two'
        self.assertNotEqual(dll_ops.backup_dir_name(long_a), dll_ops.backup_dir_name(long_b))

    def test_shared_legacy_folder_is_split_by_manifest_owner(self):
        legacy = dll_ops._slug(self.A)
        own = [self._backup(legacy, f'202601{i:02d}-000000', self.A) for i in range(1, 12)]
        other = self._backup(legacy, '20260115-000000', self.B)
        unknown = self._backup(legacy, '20260120-000000', None)
        self.assertEqual(len(dll_ops.list_backups(self.A, self.tmp)), 11)
        self.assertEqual([p for p, _ in dll_ops.list_backups(self.B, self.tmp)], [other])
        self.assertEqual([p for p, _ in dll_ops.unassigned_backups(self.A, self.tmp)], [unknown])
        dll_ops.prune(self.A, self.tmp)
        self.assertTrue(other.exists() and unknown.exists())
        self.assertTrue(own[0].exists() and own[-1].exists())    # oldest and newest kept
        self.assertEqual(len(dll_ops.list_backups(self.A, self.tmp)), dll_ops.KEEP_BACKUPS)


class Finding03LegacyPrefixRestore(_Tmp):
    """Legacy prefix backups (added.json, no journal) only touch DLLs that still
    hold what the update installed according to the provenance manifest."""

    def setUp(self):
        super().setUp()
        from tests.test_audit_regressions import GuiLogicRegressions
        self.env = GuiLogicRegressions.environment()
        self.pfx = self.tmp / 'pfx'
        self.s32 = self.pfx / 'drive_c/windows/system32'
        self.s32.mkdir(parents=True)
        self.bk = self.pfx / '.drstool-backup/20260101-000000'
        self.bk.mkdir(parents=True)

    def legacy(self, installed: dict, added=None, originals=None):
        man = {'dxvk': {'version': '2.0', 'files': {
            k: hashlib.sha256(v).hexdigest() for k, v in installed.items()}}}
        (self.pfx / '.drstool-doctor.json').write_text(json.dumps(man))
        if added is not None:
            (self.bk / 'added.json').write_text(added if isinstance(added, str) else json.dumps(added))
        for rel, data in (originals or {}).items():
            self.write(self.bk.relative_to(self.tmp) / rel, data)

    def restore(self):
        return self.env['restore_prefix_backup'](self.pfx)

    def test_later_updated_added_dll_is_kept(self):
        x = self.s32 / 'x.dll'
        x.write_bytes(b'newer game update')
        self.legacy({'system32/x.dll': b'installed'}, added=['system32/x.dll'])
        with self.assertRaises(self.env['PrefixRestoreError']) as cm:
            self.restore()
        self.assertEqual(cm.exception.restored, 0)
        self.assertEqual(x.read_bytes(), b'newer game update')
        self.assertTrue(self.bk.is_dir())

    def test_changed_replaced_dll_is_not_overwritten(self):
        d = self.s32 / 'd3d11.dll'
        d.write_bytes(b'newer')
        self.legacy({'system32/d3d11.dll': b'installed'}, originals={'system32/d3d11.dll': b'orig'})
        with self.assertRaises(self.env['PrefixRestoreError']):
            self.restore()
        self.assertEqual(d.read_bytes(), b'newer')

    def test_no_recorded_digest_stops_automatic_changes(self):
        x = self.s32 / 'x.dll'
        x.write_bytes(b'installed')
        self.legacy({}, added=['system32/x.dll'])
        with self.assertRaises(self.env['PrefixRestoreError']):
            self.restore()
        self.assertTrue(x.exists())

    def test_unchanged_files_are_restored_and_backup_removed(self):
        (self.s32 / 'x.dll').write_bytes(b'installed-x')
        (self.s32 / 'd3d11.dll').write_bytes(b'installed-d')
        self.legacy({'system32/x.dll': b'installed-x', 'system32/d3d11.dll': b'installed-d'},
                    added=['system32/x.dll'], originals={'system32/d3d11.dll': b'orig'})
        n, stamp = self.restore()
        self.assertEqual((n, stamp), (2, '20260101-000000'))
        self.assertFalse((self.s32 / 'x.dll').exists())
        self.assertEqual((self.s32 / 'd3d11.dll').read_bytes(), b'orig')
        self.assertFalse(self.bk.exists())

    def test_corrupt_added_json_is_partial_and_retryable(self):
        x = self.s32 / 'x.dll'
        x.write_bytes(b'installed')
        self.legacy({'system32/x.dll': b'installed'}, added='[broken')
        with self.assertRaises(self.env['PrefixRestoreError']) as cm:
            self.restore()
        self.assertTrue(any('added.json' in note for note in cm.exception.notes))
        self.assertTrue(self.bk.is_dir() and x.exists())
        (self.bk / 'added.json').write_text(json.dumps(['system32/x.dll']))   # user fixes it
        self.assertEqual(self.restore()[0], 1)
        self.assertFalse(x.exists())

    def test_failed_unlink_is_partial_and_retryable(self):
        x = self.s32 / 'x.dll'
        x.write_bytes(b'installed')
        (self.s32 / 'd3d11.dll').write_bytes(b'installed-d')
        self.legacy({'system32/x.dll': b'installed', 'system32/d3d11.dll': b'installed-d'},
                    added=['system32/x.dll'], originals={'system32/d3d11.dll': b'orig'})
        with mock.patch.object(tx, 'safe_unlink', side_effect=PermissionError('denied')):
            with self.assertRaises(self.env['PrefixRestoreError']) as cm:
                self.restore()
        self.assertEqual(cm.exception.restored, 1)
        self.assertTrue(self.bk.is_dir() and x.exists())
        self.assertEqual(self.restore()[0], 2)            # d3d11 already restored, x removed now
        self.assertFalse(x.exists() or self.bk.exists())


class Finding04LutrisSameInstallation(_Tmp):
    """Scanner, prefix and Wine runner all come from the same Lutris installation."""

    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.home = self.tmp / 'home'
        data, config = self.home / '.local/share/lutris', self.home / '.config/lutris'
        self.data_yml = self.install(data, 'new')
        self.config_yml = self.install(config, 'old')
        for build in ('new-build', 'old-build'):
            for binary in ('wine', 'wineserver'):
                self.write(f'home/.local/share/lutris/runners/wine/{build}/bin/{binary}').chmod(0o700)

    def install(self, base, tag):
        pfx = self.home / f'prefix-{tag}'
        (pfx / 'drive_c/windows').mkdir(parents=True, exist_ok=True)
        yml = base / 'games/x.yml'
        yml.parent.mkdir(parents=True)
        yml.write_text(f'game:\n  prefix: {pfx}\nwine:\n  version: {tag}-build\n')
        return yml

    def scanned(self):
        from drstool_core import game_scan
        game = next(g for g in game_scan.scan_lutris(self.home) if g.key == 'lutris:x')
        self.assertEqual(game.prefix, self.home / 'prefix-new')
        self.assertEqual(game.config_path, self.data_yml)
        return game

    def test_runner_comes_from_the_scanned_yaml(self):
        from drstool_core import winetricks
        label, runner, _choices, conflict = winetricks.lutris_runners(self.scanned(), self.home)
        self.assertEqual((label, conflict), ('new-build', []))
        self.assertIn('/new-build/', runner.wine)

    def test_changed_yaml_stops_automatic_selection(self):
        from drstool_core import winetricks
        game = self.scanned()
        self.data_yml.write_text(f'game:\n  prefix: {self.home / "prefix-old"}\nwine:\n  version: new-build\n')
        _label, runner, choices, conflict = winetricks.lutris_runners(game, self.home)
        self.assertIsNone(runner)
        self.assertEqual(conflict, [self.home / 'prefix-new', self.home / 'prefix-old'])
        self.assertTrue(choices)

    def test_entry_without_config_path_reports_both_files(self):
        from types import SimpleNamespace

        from drstool_core import winetricks
        game = SimpleNamespace(launcher='Lutris', key='lutris:x', prefix=None)
        _label, runner, _choices, conflict = winetricks.lutris_runners(game, self.home)
        self.assertIsNone(runner)
        self.assertEqual(sorted(conflict), sorted([self.data_yml, self.config_yml]))


class Finding05SupervisorKeepsWatching(_Tmp):
    """A record that cannot be written never leaves the started child unwatched."""

    def run_with_failing(self, stages):
        import signal

        from drstool_core.session_recorder import SessionStore, supervise
        store = SessionStore(self.tmp / 'sessions')
        entry = store.begin(profile='P', profile_fp='0' * 12, command=[sys.executable], env={})
        calls = {'n': 0}
        real = store.write

        def write(e):
            calls['n'] += 1
            stage = 'finish' if e.get('ended_at') else ('start' if calls['n'] == 1 else 'update')
            if stage in stages:
                raise OSError(28, 'No space left on device')
            real(e)
        store.write = write
        handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
        warnings = []
        rc, final = supervise(store, entry,
                              [sys.executable, '-c', 'import time,sys; time.sleep(0.3); sys.exit(5)'],
                              dict(os.environ), update_interval=0.05, warn=warnings.append)
        self.assertEqual(rc, 5)                                      # the real exit code
        self.assertEqual(final['exit_code'], 5)
        with self.assertRaises(ChildProcessError):                   # the child was reaped
            os.waitpid(final['pid'], os.WNOHANG)
        self.assertEqual(handlers, {sig: signal.getsignal(sig) for sig in handlers})
        self.assertEqual(len(warnings), 1)
        return final

    def test_first_write_failure(self):
        final = self.run_with_failing({'start'})
        self.assertTrue(final['write_errors'][0].startswith('start:'))

    def test_periodic_write_failure(self):
        final = self.run_with_failing({'update'})
        self.assertTrue(final['write_errors'][0].startswith('update:'))

    def test_final_write_failure(self):
        final = self.run_with_failing({'finish'})
        self.assertEqual([e.split(':')[0] for e in final['write_errors']], ['finish'])


class Finding06CaptureBelongsToSession(_Tmp):
    """Only what a session wrote to its capture file is counted for it."""

    HEAD = 'flip_ns,interval_ns,is_hitch\n'

    @staticmethod
    def rows(n, interval_ms):
        return ''.join(f'{i * interval_ms * 1000000},{interval_ms * 1000000},0\n' for i in range(n))

    def test_unchanged_file_is_rejected(self):
        from drstool_core.frametime_csv import capture_state, load_session_metrics
        p = self.write('flm.csv', self.HEAD + self.rows(12, 10))
        before = capture_state(p)
        with self.assertRaises(ValueError):
            load_session_metrics(str(p), before)

    def test_appended_rows_only(self):
        from drstool_core.frametime_csv import capture_state, load_session_metrics
        p = self.write('flm.csv', self.HEAD + self.rows(50, 10))        # 100 FPS, old session
        before = capture_state(p)
        with open(p, 'a') as fh:
            fh.write(self.rows(50, 20) + '123,20000000')                # 50 FPS + a partial row
        kind, metrics = load_session_metrics(str(p), before)
        self.assertEqual(kind, 'flm')
        self.assertAlmostEqual(metrics['average_fps'], 50.0, places=3)

    def test_new_and_rewritten_files_are_read_whole(self):
        from drstool_core.frametime_csv import capture_state, load_session_metrics
        p = self.tmp / 'flm.csv'
        self.assertIsNone(capture_state(p))
        p.write_text(self.HEAD + self.rows(50, 20))
        self.assertAlmostEqual(load_session_metrics(str(p), None)[1]['average_fps'], 50.0, places=3)
        before = capture_state(p)
        repl = self.write('other.csv', self.HEAD + self.rows(50, 10))
        os.replace(repl, p)                                             # same path, new file
        self.assertAlmostEqual(load_session_metrics(str(p), before)[1]['average_fps'], 100.0, places=3)


class Finding09SavedArchiveRecords(_Tmp):
    """One malformed offline-archive record never hides the other saved archives."""

    def setUp(self):
        super().setUp()
        try:
            from drstool_gui import tool_manager
        except ImportError:
            self.skipTest('PySide6 required')
        self.tm = tool_manager
        patcher = mock.patch.object(tool_manager, '_tm_cache_dir', return_value=self.tmp / 'cache')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tool = tool_manager.TMTool('t', 'T', 'wine', '', '', 'github')
        self.root = tool_manager._tm_offline_tool_dir(self.tool)

    def record(self, folder, label, date, **extra):
        d = self.root / folder
        d.mkdir(parents=True)
        (d / 'archive.tar').write_bytes(b'abc')
        meta = {'version': {'label': label, 'date': date, 'name': 'x.tar.gz', **extra},
                'size': 3, 'sha512': 'a' * 128, 'publisher_verified': False}
        (d / 'archive.json').write_text(json.dumps(meta))

    def test_null_date_and_bad_record(self):
        self.record('a', 'GE-1', '2026-01-01')
        self.record('b', 'GE-2', None)
        self.record('c', 'GE-3', 20260101)                    # wrong type
        self.record('d', 'GE-4', '2026-02-01', surprise=1)      # unknown field
        invalid = []
        saved = self.tm._tm_saved_versions(self.tool, invalid)
        self.assertEqual([s.version.label for s in saved], ['GE-1', 'GE-2'])
        self.assertEqual(saved[1].version.date, '')
        self.assertEqual(sorted(f for f, _ in invalid), ['c', 'd'])
        self.assertIn('version.date', dict(invalid)['c'])


class Finding11ThresholdBoundary(unittest.TestCase):
    """An exact 8 % drop of the 1 % low crosses the threshold; 7.99 % does not."""

    @staticmethod
    def runs(fp, low1, stutters, start):
        return [{'profile': 'p', 'fp': fp, 'avg': 100.0, 'low1': low1, 'p99': 14.0,
                 'stutters': stutters, 'dur': 60.0, 'mtime': start + i, 'kind': 'flm',
                 'scene': 'bench', 'driver': '1', 'proton': '1', 'dxvk': '1', 'vkd3d': '1'}
                for i in range(3)]

    def compare(self, after, stutters_after=0):
        from drstool_core.performance_history import trend_report
        cmp = trend_report(self.runs('a', 100.0, 0, 100) + self.runs('b', after, stutters_after, 200))
        self.assertTrue(cmp['comparison']['comparable'], cmp['comparison']['warnings'])
        return cmp['comparison']

    def test_boundary(self):
        self.assertNotIn('low1', self.compare(92.01)['regressed_metrics'])     # 7.99 %
        self.assertIn('low1', self.compare(92.0)['regressed_metrics'])         # 8 %
        self.assertIn('low1', self.compare(91.99)['regressed_metrics'])        # 8.01 %

    def test_stutters_from_zero_report_the_absolute_increase(self):
        change = self.compare(100.0, stutters_after=100)['changes']['stutters']
        self.assertIsNone(change['pct'])
        self.assertEqual(change['abs'], 100)


if __name__ == '__main__':
    unittest.main()
