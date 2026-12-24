"""Storage budget: how much space DRSTool's per-game data uses and how much of
it could be cleaned. Read-only: nothing here deletes anything.

Never counted as reclaimable:
  * the oldest sound DLL / prefix backup of a game (it holds the original files)
  * the newest sound backup (it undoes the last update)
  * unfinished transactions (``prepared`` / ``recovery-needed``) and backups
    whose journal cannot be read
  * the folder of a session that is still running
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from . import archive_health
from .dll_ops import _slug, backup_dir_name, backup_root
from .gpu_telemetry import telemetry_path
from .session_recorder import SessionStore

_SOUND = ('committed', 'restored')
_DONE_NOTHING = ('rolled-back',)


def _du(path: Path) -> int:
    try:
        if path.is_symlink():
            return 0
        if path.is_file():
            return path.stat().st_size
    except OSError:
        return 0
    total = 0
    for dp, _dn, fns in os.walk(path, followlinks=False):
        for f in fns:
            try:
                total += os.lstat(os.path.join(dp, f)).st_size
            except OSError:
                pass
    return total


def _journal_state(folder: Path, pattern: str) -> str:
    states = []
    for j in sorted(folder.glob(pattern)):
        try:
            data = json.loads(j.read_text(encoding='utf-8'))
            states.append(str(data.get('state') or 'committed'))
        except (OSError, ValueError, AttributeError):
            return 'unreadable'
    if not states:
        return 'unreadable'
    for bad in ('unreadable', 'recovery-needed', 'prepared'):
        if bad in states:
            return bad
    return 'rolled-back' if all(s in _DONE_NOTHING for s in states) else states[-1]


def classify_backups(backups: List[tuple]) -> List[dict]:
    """backups: [(path, state)] oldest first -> items with keep / reclaimable."""
    items = []
    sound = [i for i, (_p, s) in enumerate(backups) if s in _SOUND]
    first_sound = sound[0] if sound else None
    newest = sound[-1] if sound else None
    for i, (path, state) in enumerate(backups):
        if state in _DONE_NOTHING:
            keep, why = False, 'transaction rolled back; nothing to restore'
        elif state not in _SOUND:
            keep, why = True, f'unfinished or unreadable transaction ({state})'
        elif i == first_sound:
            keep, why = True, 'oldest sound backup (original files)'
        elif i == newest:
            keep, why = True, 'newest sound backup (undoes the last update)'
        else:
            keep, why = False, 'intermediate backup'
        items.append({'path': str(path), 'state': state, 'bytes': _du(path),
                      'keep': keep, 'reason': why})
    return items


def _dll_backups(root: Path) -> Dict[str, List[dict]]:
    by_game: Dict[str, List[tuple]] = {}
    try:
        game_dirs = [p for p in root.iterdir() if p.is_dir() and not p.is_symlink()]
    except OSError:
        return {}
    for gdir in game_dirs:
        for b in sorted(p for p in gdir.iterdir() if p.is_dir() and not p.is_symlink()):
            key = ''
            try:
                key = str(json.loads((b / 'manifest.json').read_text()).get('game_key') or '')
            except (OSError, ValueError, AttributeError):
                pass
            by_game.setdefault(key or f'?{gdir.name}', []).append((b, _journal_state(b, 'manifest.json')))
    return {k: classify_backups(v) for k, v in by_game.items()}


def _prefix_backups(prefix: Path) -> List[dict]:
    base = Path(prefix) / '.drstool-backup'
    try:
        stamps = sorted(p for p in base.iterdir() if p.is_dir() and not p.is_symlink())
    except OSError:
        return []
    backups = []
    for s in stamps:
        state = _journal_state(s, 'prefix-*.json')
        if state == 'unreadable' and not any(s.glob('prefix-*.json')):
            state = 'committed'           # legacy layout: copies without a journal
        backups.append((s, state))
    return classify_backups(backups)


def _bucket(items: List[dict]) -> dict:
    return {'bytes': sum(i['bytes'] for i in items),
            'reclaimable': sum(i['bytes'] for i in items if not i['keep']), 'items': items}


def budget(games: Iterable = (), *, dll_root: Optional[Path] = None,
           sessions: Optional[SessionStore] = None, links: Optional[dict] = None,
           log_dirs: Iterable[Path] = (), offline_root: Optional[Path] = None,
           game_key: str = '') -> dict:
    """links: {game key: game_links entry} (for recorded capture paths)."""
    games = list(games)
    names = {g.key: g.name for g in games}
    slug_to_key = {_slug(g.key): g.key for g in games}
    slug_to_key.update({backup_dir_name(g.key): g.key for g in games})
    per: Dict[str, Dict[str, dict]] = {}

    def add(key, cat, items):
        if items and (not game_key or key == game_key):
            # several session folders, or a legacy and a current backup folder, can belong to one game
            seen = per.setdefault(key, {}).get(cat, _bucket([]))['items']
            known = {i['path'] for i in seen}
            per[key][cat] = _bucket(seen + [i for i in items if i['path'] not in known])

    for key, items in _dll_backups(Path(dll_root) if dll_root else backup_root()).items():
        add(slug_to_key.get(key[1:], key) if key.startswith('?') else key, 'dll_backups', items)
    for g in games:
        if g.prefix is not None:
            add(g.key, 'prefix_backups', _prefix_backups(g.prefix))
    store = sessions or SessionStore()
    for entry in store.recent(game_key=game_key, limit=300):
        folder = store.directory / f"{entry['id']}.d"
        if folder.is_dir() and not folder.is_symlink():
            running = entry.get('status') in ('starting', 'running')
            add(entry.get('game_key') or '?unassigned', 'session_folders',
                [{'path': str(folder), 'bytes': _du(folder), 'keep': running,
                  'reason': 'session still running' if running else 'session outputs'}])
        telemetry = telemetry_path(store.directory, entry['id'])
        if telemetry.is_file() and not telemetry.is_symlink():
            running = entry.get('status') in ('starting', 'running')
            add(entry.get('game_key') or '?unassigned', 'session_folders',
                [{'path': str(telemetry), 'bytes': _du(telemetry), 'keep': running,
                  'reason': 'session still running' if running else 'GPU telemetry of a session'}])
    for key, meta in (links or {}).items():
        caps = []
        for run in (meta.get('perf') or []) if isinstance(meta, dict) else []:
            p = Path(str(run.get('path') or '')) if isinstance(run, dict) else None
            if p and p.is_absolute() and p.is_file() and str(p) not in {c['path'] for c in caps}:
                caps.append({'path': str(p), 'bytes': _du(p), 'keep': False,
                             'reason': 'capture already summarised in performance history'})
        add(key, 'captures', caps)
    appids = {g.key.split(':', 1)[1]: g.key for g in games if g.launcher == 'Steam'}
    for d in log_dirs:
        try:
            logs = list(Path(d).glob('steam-*.log'))
        except OSError:
            continue
        for p in logs:
            key = appids.get(p.stem[len('steam-'):], f'steam:{p.stem[len("steam-"):]}')
            per.setdefault(key, {})
            if not game_key or key == game_key:
                bucket = per[key].setdefault('logs', _bucket([]))
                bucket['items'].append({'path': str(p), 'bytes': _du(p), 'keep': False,
                                        'reason': 'Proton log'})
                bucket.update(_bucket(bucket['items']))
    result_games = []
    for key in sorted(per, key=lambda k: (names.get(k, k).casefold(), k)):
        if not per[key]:
            continue
        cats = per[key]
        result_games.append({'key': key, 'name': names.get(key, ''), 'categories': cats,
                             'bytes': sum(c['bytes'] for c in cats.values()),
                             'reclaimable': sum(c['reclaimable'] for c in cats.values())})
    shared = {}
    if not game_key:
        health = archive_health.scan(offline_root)
        shared['offline_archives'] = _bucket([
            {'path': r['path'], 'bytes': r['bytes'], 'keep': r['status'] != 'bad',
             'reason': 'saved archive' if r['status'] != 'bad' else '; '.join(r['reasons'])}
            for r in health['records']])
    total = sum(g['bytes'] for g in result_games) + sum(c['bytes'] for c in shared.values())
    reclaim = sum(g['reclaimable'] for g in result_games) + sum(c['reclaimable'] for c in shared.values())
    return {'games': result_games, 'shared': shared, 'bytes': total,
            'reclaimable': reclaim, 'read_only': True}
