"""Qt-free tests for the review's feature ideas: restore preview, shared prefix map,
per-session folders, trial profile writes, tool usage before removal, offline archive
health, setting dependencies and the storage budget."""
import hashlib
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from drstool_core import (archive_health, catalog, file_transactions as tx, prefix_map,  # noqa: E402
                          restore_preview, session_artifacts, setting_dependencies, storage_budget,
                          version_usage)
from drstool_core.game_scan import GameEntry  # noqa: E402
from drstool_core.profile_trial import TrialStore  # noqa: E402
from drstool_core.session_recorder import SessionStore  # noqa: E402


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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


class RestorePreviewTests(_Tmp):
    def _backup(self):
        """Four targets updated through the real transaction code, then disturbed."""
        game = self.tmp / 'game'
        names = ('keep.dll', 'conflict.dll', 'original.dll', 'corrupt.dll')
        for n in names:
            self.write(f'game/{n}', b'old-' + n.encode())
        new = self.write('src/new.dll', b'new')
        added_src = self.write('src/added.dll', b'added')
        bdir = self.tmp / 'backup'
        changes = [tx.Change(game / n, new, f'{i:03d}-{n}', 'test') for i, n in enumerate(names)]
        changes.append(tx.Change(game / 'added.dll', added_src, '004-added.dll', 'test'))
        tx.apply(changes, bdir, journal_name='manifest.json')
        (game / 'conflict.dll').write_bytes(b'patched by the game')
        (game / 'original.dll').write_bytes(b'old-original.dll')
        (bdir / 'files' / '003-corrupt.dll').write_bytes(b'damaged')
        return game, bdir

    def test_preview_classifies_every_entry_without_writing(self):
        game, bdir = self._backup()
        before = {p.name: p.read_bytes() for p in game.iterdir()}
        plan = restore_preview.preview(bdir)
        actions = {Path(i.target).name: i.action for i in plan.items}
        self.assertEqual(actions, {'keep.dll': 'restore', 'conflict.dll': 'conflict',
                                   'original.dll': 'already-original', 'corrupt.dll': 'missing-backup',
                                   'added.dll': 'remove-added'})
        self.assertEqual({p.name: p.read_bytes() for p in game.iterdir()}, before)
        self.assertEqual(plan.token, restore_preview.preview(bdir).token)
        self.assertTrue(plan.as_dict()['read_only'])

    def test_execute_skips_conflicts_by_default(self):
        game, bdir = self._backup()
        result = restore_preview.execute(restore_preview.preview(bdir))
        self.assertTrue(result['complete'])
        self.assertEqual((game / 'keep.dll').read_bytes(), b'old-keep.dll')
        self.assertEqual((game / 'conflict.dll').read_bytes(), b'patched by the game')
        self.assertFalse((game / 'added.dll').exists())
        self.assertEqual((game / 'corrupt.dll').read_bytes(), b'new')
        self.assertIn('conflict', {s['action'] for s in result['skipped']})

    def test_target_changed_after_preview_stops_everything(self):
        game, bdir = self._backup()
        plan = restore_preview.preview(bdir)
        (game / 'added.dll').write_bytes(b'changed after preview')
        with self.assertRaises(restore_preview.PreviewStale):
            restore_preview.execute(plan)
        self.assertEqual((game / 'keep.dll').read_bytes(), b'new')     # nothing restored
        self.assertNotEqual(plan.token, restore_preview.preview(bdir).token)

    def test_included_conflict_is_saved_aside_first(self):
        game, bdir = self._backup()
        result = restore_preview.execute(restore_preview.preview(bdir), include_conflicts=True)
        self.assertEqual((game / 'conflict.dll').read_bytes(), b'old-conflict.dll')
        self.assertEqual(len(result['saved_aside']), 1)
        self.assertEqual(Path(result['saved_aside'][0]).read_bytes(), b'patched by the game')

    def test_moved_game_folder_and_bad_journal_name(self):
        game, bdir = self._backup()
        moved = self.tmp / 'moved'
        game.rename(moved)
        plan = restore_preview.preview(bdir)
        self.assertEqual({i.action for i in plan.items}, {'folder-missing'})
        plan = restore_preview.preview(bdir, folders=[moved])
        self.assertIn('restore', {i.action for i in plan.items})
        with self.assertRaises(ValueError):
            restore_preview.preview(bdir, journal='../manifest.json')


class PrefixMapTests(_Tmp):
    def _prefix(self, rel):
        p = self.tmp / rel
        (p / 'drive_c/windows').mkdir(parents=True)
        return p

    def test_groups_games_on_the_same_real_prefix(self):
        shared = self._prefix('shared')
        alone = self._prefix('alone')
        link = self.tmp / 'link'
        link.symlink_to(shared)
        games = [GameEntry('Lutris', 'lutris:a', 'A', prefix=shared),
                 GameEntry('Custom', f'custom:{link}', 'B', prefix=link),
                 GameEntry('Lutris', 'lutris:c', 'C', prefix=alone),
                 GameEntry('Steam', 'steam:1', 'Native')]
        groups = prefix_map.shared_prefixes(games)
        self.assertEqual(len(groups), 1)
        self.assertEqual([g['name'] for g in groups[0]['games']], ['A', 'B'])
        self.assertEqual(groups[0]['prefix'], str(shared.resolve()))
        self.assertEqual([g['key'] for g in prefix_map.other_games(games, games[0])], [games[1].key])
        self.assertEqual(prefix_map.other_games(games, games[2]), [])
        self.assertEqual(prefix_map.other_games(games, games[3]), [])
        self.assertEqual(len(prefix_map.affected_games(games, link)), 2)
        self.assertEqual(prefix_map.affected_games(games, self.tmp / 'missing'), [])


class SessionArtifactTests(_Tmp):
    def test_only_enabled_logs_are_redirected(self):
        folder = self.tmp / 's.d'
        env = {'FLM_CSV': '/var/tmp/run.csv', 'PROTON_LOG': '1', 'DXVK_LOG_PATH': 'none',
               'MANGOHUD_CONFIG': 'fps,output_folder=/old,log_duration=30', 'VKD3D_LOG_FILE': ''}
        over, original = session_artifacts.redirect_env(env, folder)
        self.assertEqual(over['FLM_CSV'], str(folder / 'run.csv'))
        self.assertEqual(over['PROTON_LOG_DIR'], str(folder))
        self.assertEqual(over['MANGOHUD_CONFIG'], f'fps,output_folder={folder},log_duration=30')
        self.assertNotIn('DXVK_LOG_PATH', over)
        self.assertNotIn('VKD3D_LOG_FILE', over)
        self.assertEqual(original['FLM_CSV'], '/var/tmp/run.csv')
        self.assertEqual(session_artifacts.redirect_env({'PROTON_LOG': '0', 'MANGOHUD': '1'}, folder),
                         ({}, {}))

    def test_folder_is_private_and_listing_ignores_links(self):
        store = SessionStore(self.tmp / 'sessions')
        sid = 'a' * 32
        folder = session_artifacts.create(store.directory, sid)
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        (folder / 'steam-42.log').write_text('log')
        (folder / 'run.csv').write_text('csv')
        (folder / 'link.log').symlink_to(folder / 'steam-42.log')
        kinds = {f['name']: f['kind'] for f in session_artifacts.list_artifacts(folder)}
        self.assertEqual(kinds, {'steam-42.log': 'proton-log', 'run.csv': 'frametime-csv'})
        self.assertEqual(session_artifacts.frametime_capture(folder, {'FLM_CSV': str(folder / 'run.csv')}),
                         str(folder / 'run.csv'))
        self.assertEqual(session_artifacts.frametime_capture(folder, {'FLM_CSV': '/elsewhere.csv'}), '')
        self.assertEqual(store.recent(), [])          # the .d folder is not a session record
        with self.assertRaises(ValueError):
            session_artifacts.artifacts_dir(store.directory, '../x')


class TrialTests(_Tmp):
    def setUp(self):
        super().setUp()
        self.store = TrialStore(self.tmp / 'trials')
        self.target = self.write('game.yml', 'original: 1\n')

    def _trial(self, text='trial: 1\n'):
        trial = self.store.begin(self.target, profile='P', game_key='lutris:game')
        self.target.write_text(text)
        return self.store.applied(trial)

    def test_revert_restores_the_original(self):
        trial = self._trial()
        with self.assertRaises(RuntimeError):            # one open trial per file
            self.store.begin(self.target, profile='Q')
        self.assertEqual([t['id'] for t in self.store.open_trials()], [trial['id']])
        done = self.store.revert(trial['id'])
        self.assertEqual(done['state'], 'reverted')
        self.assertEqual(self.target.read_text(), 'original: 1\n')
        self.assertEqual(self.store.revert(trial['id'])['state'], 'reverted')
        self.assertEqual(self.store.open_trials(), [])

    def test_external_change_is_preserved(self):
        trial = self._trial()
        self.target.write_text('lutris rewrote it\n')
        done = self.store.revert(trial['id'])
        self.assertEqual(done['state'], 'conflict')
        self.assertEqual(self.target.read_text(), 'lutris rewrote it\n')
        self.assertEqual(self.store.keep(trial['id'])['state'], 'kept')

    def test_keep_and_new_file(self):
        trial = self._trial()
        kept = self.store.keep(trial['id'])
        self.assertEqual((kept['state'], self.target.read_text()), ('kept', 'trial: 1\n'))
        self.assertFalse((self.store.directory / trial['id'] / 'original').exists())
        new = self.tmp / 'new.json'
        t = self.store.begin(new, profile='P')
        new.write_text('{}')
        self.store.applied(t)
        self.assertEqual(self.store.revert(t['id'])['state'], 'reverted')
        self.assertFalse(new.exists())

    def test_interrupted_trial_and_bad_id(self):
        trial = self.store.begin(self.target, profile='P')     # crashed before applied()
        self.assertEqual(self.store.revert(trial['id'])['state'], 'reverted')
        self.assertEqual(self.target.read_text(), 'original: 1\n')
        with self.assertRaises(ValueError):
            self.store.read('../../etc')


class VersionUsageTests(_Tmp):
    def test_mentions_matches_whole_names_only(self):
        names = ['GE-Proton9-2']
        self.assertTrue(version_usage.mentions('GE-Proton9-2', names))
        self.assertTrue(version_usage.mentions('Proton - GE-Proton9-2', names))
        self.assertTrue(version_usage.mentions('/x/compatibilitytools.d/GE-Proton9-2/proton', names))
        self.assertFalse(version_usage.mentions('GE-Proton9-20', names))
        self.assertFalse(version_usage.mentions('', names))

    def test_games_profiles_and_migration_preview(self):
        home = self.tmp
        tool = self.write('.local/share/Steam/compatibilitytools.d/GE-Proton9-2/compatibilitytool.vdf',
                          '"compatibilitytools"\n{\n "compat_tools"\n {\n  "GE-Proton9-2-internal"\n  {\n  }\n }\n}\n').parent
        self.assertEqual(version_usage.tool_names(tool), ['GE-Proton9-2', 'GE-Proton9-2-internal'])
        (home / '.local/share/Steam/steamapps').mkdir(parents=True)
        self.write('.local/share/Steam/config/config.vdf',
                   '"InstallConfigStore"\n{\n "Software"\n {\n  "Valve"\n  {\n   "Steam"\n   {\n'
                   '    "CompatToolMapping"\n    {\n     "10"\n     {\n      "name" "GE-Proton9-2-internal"\n'
                   '     }\n     "20"\n     {\n      "name" "proton_9"\n     }\n    }\n   }\n  }\n }\n}\n')
        self.write('.local/share/lutris/games/lg.yml', 'wine:\n  version: GE-Proton9-2\n')
        self.write('.config/heroic/GamesConfig/hg.json',
                   json.dumps({'hg': {'wineVersion': {'name': 'Proton - GE-Proton9-2', 'type': 'proton'}}}))
        games = [GameEntry('Steam', 'steam:10', 'Steam A'), GameEntry('Steam', 'steam:20', 'Steam B'),
                 GameEntry('Lutris', 'lutris:lg', 'Lutris G'), GameEntry('Heroic', 'heroic:hg', 'Heroic G')]
        profiles = {'P': {'env_vars': {'PROTONPATH': str(tool)}}, 'Q': {'env_vars': {'A': 'GE-Proton9-20'}}}
        with patch.dict(os.environ, {}, clear=False):
            for k in ('XDG_DATA_HOME', 'XDG_CONFIG_HOME'):
                os.environ.pop(k, None)
            report = version_usage.report(tool, games, profiles, alternative='GE-Proton10-1', home=home)
        self.assertEqual([g['key'] for g in report['games']], ['heroic:hg', 'lutris:lg', 'steam:10'])
        self.assertEqual(report['profiles'], [{'profile': 'P', 'where': 'env_vars.PROTONPATH',
                                               'value': str(tool)}])
        moves = {m['key']: m for m in report['migration_preview']}
        self.assertEqual(moves['heroic:hg']['new'], 'Proton - GE-Proton10-1')
        self.assertEqual(moves['lutris:lg']['field'], 'wine.version')
        self.assertTrue(moves['lutris:lg']['file'].endswith('lutris/games/lg.yml'))
        self.assertEqual(moves['steam:10']['field'], 'CompatToolMapping/10/name')


class ArchiveHealthTests(_Tmp):
    def _record(self, tool, key, data=b'archive-bytes', **meta):
        folder = self.tmp / 'offline' / tool / key
        folder.mkdir(parents=True)
        (folder / 'archive.tar').write_bytes(data)
        record = {'version': {'label': key, 'date': '2026-11-01', 'url': 'u', 'name': f'{key}.tar.gz',
                              'size': len(data), 'csum': '', 'ref': ''},
                  'size': len(data), 'sha512': hashlib.sha512(data).hexdigest(),
                  'publisher_verified': True}
        for k, v in meta.items():
            (record if k in record else record['version'])[k] = v
        (folder / 'archive.json').write_text(json.dumps(record))
        return folder

    def test_each_record_is_checked_on_its_own(self):
        good = self._record('t1', 'good')
        self._record('t1', 'nulldate', date=None)
        self._record('t1', 'intdate', date=5)
        self._record('t2', 'short', size=999)
        corrupt = self._record('t2', 'corrupt', data=b'abc', sha512='0' * 128)
        (self.tmp / 'offline/t2/.saving-x').mkdir()
        archive_health.mark_installed(good)
        report = archive_health.scan(self.tmp / 'offline', tool_names={'t1': 'GE-Proton'})
        by = {Path(r['path']).name: r for r in report['records']}
        self.assertEqual(by['good']['status'], 'unverified')
        self.assertEqual(by['good']['tool'], 'GE-Proton')
        self.assertIsInstance(by['good']['last_installed'], int)
        self.assertEqual(by['nulldate']['status'], 'unverified')
        self.assertEqual(by['intdate']['status'], 'bad')
        self.assertIn('version.date is int, expected text', by['intdate']['reasons'])
        self.assertEqual(by['short']['status'], 'bad')
        self.assertEqual(by['.saving-x']['status'], 'bad')
        self.assertEqual(by['corrupt']['status'], 'unverified')
        verified = archive_health.scan(self.tmp / 'offline', verify=True)
        vby = {Path(r['path']).name: r for r in verified['records']}
        self.assertEqual(vby['good']['status'], 'ok')
        self.assertEqual(vby['corrupt']['status'], 'bad')
        self.assertEqual(verified['counts']['ok'], 2)
        self.assertTrue(corrupt.is_dir())                 # scanning never deletes

    def test_remove_touches_only_selected_archive_folders(self):
        a = self._record('t1', 'a')
        b = self._record('t1', 'b')
        outside = self.tmp / 'outside'
        outside.mkdir()
        result = archive_health.remove([a, outside, self.tmp / 'offline' / 't1'], self.tmp / 'offline')
        self.assertFalse(a.exists())
        self.assertTrue(b.exists() and outside.exists())
        self.assertEqual(len(result['refused']), 2)
        self.assertGreater(result['freed_bytes'], 0)


class SettingDependencyTests(unittest.TestCase):
    explain = staticmethod(setting_dependencies.explain)

    def test_layer_switches(self):
        self.assertEqual(self.explain('FLM_TARGET_FPS', {'FLM_TARGET_FPS': '60'})['expected'], 'inactive')
        on = {'FLM_TARGET_FPS': '60', 'ENABLE_LAYER_cpu_flip_meter': '1'}
        self.assertEqual(self.explain('FLM_TARGET_FPS', on)['expected'], 'active')
        off = dict(on, DISABLE_LAYER_cpu_flip_meter='1')
        item = self.explain('FLM_TARGET_FPS', off)
        self.assertEqual(item['expected'], 'overridden')
        self.assertIn('DISABLE_LAYER_cpu_flip_meter=1 turns it off', item['reasons'])

    def test_parents_are_scoped(self):
        env = {'DXVK_HUD': 'fps', 'DXVK_NVAPI_LOG_LEVEL': 'info', 'PROTON_USE_WINED3D': '1'}
        self.assertEqual(self.explain('DXVK_HUD', env)['expected'], 'overridden')
        self.assertNotEqual(self.explain('DXVK_NVAPI_LOG_LEVEL', env)['expected'], 'overridden')
        env['PROTON_DISABLE_NVAPI'] = '1'
        self.assertEqual(self.explain('DXVK_NVAPI_LOG_LEVEL', env)['expected'], 'overridden')
        self.assertEqual(self.explain('DXVK_HUD', {'DXVK_HUD': 'fps', 'PROTON_USE_WINED3D': '0'})['expected'],
                         'active')

    def test_any_value_disablers_unknowns_and_versions(self):
        reflex = {'DXVK_NVAPI_VKREFLEX': '1', 'DISABLE_DXVK_NVAPI_VKREFLEX': '0'}
        self.assertEqual(self.explain('DXVK_NVAPI_VKREFLEX', reflex)['expected'], 'overridden')
        self.assertEqual(self.explain('MANGOHUD_CONFIG', {'MANGOHUD_CONFIG': 'fps'})['expected'], 'unknown')
        rate = self.explain('DXVK_FRAME_RATE', {'DXVK_FRAME_RATE': '60'})
        self.assertEqual(rate['expected'], 'unknown')
        self.assertTrue(any('3.0' in c for c in rate['conditions']))
        self.assertEqual(self.explain('PROTON_LOG_DIR', {})['expected'], 'not-set')
        self.assertEqual(self.explain('PROTON_LOG_DIR', {'PROTON_LOG_DIR': '/x'})['expected'], 'inactive')
        lsfg = self.explain('LSFGVK_MULTIPLIER', {'LSFGVK_MULTIPLIER': '2', 'LSFGVK_ENV': '1'})
        self.assertEqual(lsfg['expected'], 'active')
        self.assertEqual([d['var'] for d in lsfg['disabled_by']], ['DISABLE_LSFGVK'])
        names = [i['setting'] for i in setting_dependencies.explain_all(
            {'FLM_MODE': 'auto', 'DXVK_HUD': 'fps', 'PROTON_LOG_DIR': '/x'})]
        self.assertEqual(names, ['FLM_MODE', 'PROTON_LOG_DIR'])

    def test_rules_only_name_catalog_variables(self):
        known = {v.name for group in catalog.env_var_groups().values() for v in group}
        known.add('DXVK_NVAPI_DRS_SETTINGS')        # written by DRSTool itself: the rule for every DRS setting
        for rule in setting_dependencies.rules():
            for name in rule.get('names', ()):
                self.assertIn(name, known, rule['id'])
            for ref in (*rule.get('requires', ()), *rule.get('disabled_by', ())):
                self.assertIn(ref['var'], known, rule['id'])
            if rule.get('prefix'):
                self.assertTrue(any(n.startswith(rule['prefix']) for n in known), rule['id'])
            self.assertTrue(rule.get('evidence'), rule['id'])


class StorageBudgetTests(_Tmp):
    def _dll_backup(self, game_key, stamp, state, size=10):
        from drstool_core.dll_ops import _slug
        d = self.tmp / 'dll' / _slug(game_key) / stamp
        (d / 'files').mkdir(parents=True)
        (d / 'files' / 'x.dll').write_bytes(b'x' * size)
        (d / 'manifest.json').write_text(json.dumps({'state': state, 'game_key': game_key, 'entries': []}))
        return d

    def test_classify_keeps_originals_newest_and_unfinished(self):
        paths = [self.tmp / str(i) for i in range(5)]
        items = storage_budget.classify_backups(list(zip(paths, (
            'prepared', 'committed', 'committed', 'rolled-back', 'committed'))))
        self.assertEqual([i['keep'] for i in items], [True, True, False, False, True])

    def test_budget_per_game(self):
        for i, state in enumerate(('committed', 'committed', 'committed', 'recovery-needed')):
            self._dll_backup('steam:42', f'2026010{i}', state)
        sessions = SessionStore(self.tmp / 'sessions')
        entry = sessions.begin(profile='P', profile_fp='f', command=['/bin/true'], env={},
                               game_key='steam:42')
        sessions.finish(entry, returncode=0)
        (session_artifacts.create(sessions.directory, entry['id']) / 'run.csv').write_bytes(b'c' * 7)
        capture = self.write('captures/a.csv', b'z' * 5)
        logs = self.tmp / 'logs'
        logs.mkdir()
        (logs / 'steam-42.log').write_bytes(b'l' * 3)
        bad = self.tmp / 'offline/t/bad'
        bad.mkdir(parents=True)
        (bad / 'archive.json').write_text('{')
        game = GameEntry('Steam', 'steam:42', 'Game')
        result = storage_budget.budget([game], dll_root=self.tmp / 'dll', sessions=sessions,
                                       links={'steam:42': {'perf': [{'path': str(capture)}]}},
                                       log_dirs=[logs], offline_root=self.tmp / 'offline')
        self.assertEqual([g['key'] for g in result['games']], ['steam:42'])
        cats = result['games'][0]['categories']
        middle = storage_budget._du(self.tmp / 'dll' / 'steam-42' / '20260101')
        self.assertEqual(cats['dll_backups']['reclaimable'], middle)     # only the middle backup
        self.assertEqual(cats['session_folders']['reclaimable'], 7)
        self.assertEqual(cats['captures']['reclaimable'], 5)
        self.assertEqual(cats['logs']['reclaimable'], 3)
        self.assertEqual(result['shared']['offline_archives']['reclaimable'], 1)   # the broken record
        self.assertEqual(result['reclaimable'], middle + 7 + 5 + 3 + 1)
        self.assertTrue(all(p.exists() for p in (capture, logs / 'steam-42.log', bad)))
        only = storage_budget.budget([game], dll_root=self.tmp / 'dll', sessions=sessions,
                                     game_key='steam:7', offline_root=self.tmp / 'offline')
        self.assertEqual((only['games'], only['shared']), ([], {}))


if __name__ == '__main__':
    unittest.main()
