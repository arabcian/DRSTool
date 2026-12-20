"""Restore dry-run: show what a backup restore would do before anything is written.

Works on DRSTool's journal format (DLL Manager ``manifest.json`` and prefix
``prefix-*.json`` journals). Every entry is classified against the file that is
on disk now:

    restore          target holds the version DRSTool installed; put the backup back
    not-written      the update never wrote this target (rolled back or not reached)
    remove-added     DRSTool added the file (there was no original); delete it
    already-original target already holds the original content
    conflict         target was changed by something else since the update
    missing-backup   backup file is gone or does not match its recorded checksum
    unsafe           target path is a symlink or otherwise not safe to touch
    folder-missing   the target's folder no longer exists

``execute`` only performs ``restore`` / ``remove-added``. Conflicts are skipped
unless explicitly included; then the conflicting file is copied aside first.
If any target changed between preview and execution, nothing is written.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Sequence

from . import file_transactions as tx

ACTIONS = ('restore', 'remove-added', 'not-written', 'already-original', 'conflict',
           'missing-backup', 'unsafe', 'folder-missing')
WRITES = ('restore', 'remove-added')


class PreviewStale(RuntimeError):
    """A target changed after the preview; nothing was written."""


@dataclass
class Item:
    target: str
    action: str
    reason: str = ''
    label: str = ''
    backup: str = ''              # path of the backup copy ('' = file was added)
    current_sha256: str = ''      # '' = target does not exist
    original_sha256: str = ''
    installed_sha256: str = ''
    current_identity: list = field(default_factory=list)   # [dev, ino, size, mtime_ns] or []


@dataclass
class Preview:
    backup_dir: str
    journal: str
    items: List[Item]
    token: str = ''

    @property
    def counts(self) -> dict:
        out = {a: 0 for a in ACTIONS}
        for item in self.items:
            out[item.action] += 1
        return out

    def as_dict(self) -> dict:
        return {'backup_dir': self.backup_dir, 'journal': self.journal, 'token': self.token,
                'counts': self.counts, 'items': [asdict(i) for i in self.items],
                'read_only': True}


def _identity(path: Path) -> list:
    try:
        st = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:
        return []
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]


def _relocate(target: Path, folders: Sequence[Path]) -> Optional[Path]:
    from .dll_ops import _relocate as relocate
    return relocate(target, folders)


def _classify(entry: dict, backup_dir: Path, folders: Sequence[Path]) -> Item:
    try:
        target = Path(str(entry['target']))
        original = str(entry.get('old_sha256') or '')
        installed = str(entry.get('new_sha256') or '')
    except (KeyError, TypeError, AttributeError):
        return Item('', 'unsafe', 'malformed journal entry')
    label = str(entry.get('label') or '')
    name = Path(str(entry.get('backup') or '')).name
    bfile = backup_dir / 'files' / name if name else None
    item = Item(str(target), 'restore', label=label, backup=str(bfile or ''),
                original_sha256=original, installed_sha256=installed)
    if not target.parent.is_dir():
        moved = _relocate(target, folders)
        if moved is None:
            item.action, item.reason = 'folder-missing', 'game folder not found (moved or renamed?)'
            return item
        item.target, target = str(moved), moved
        item.reason = 'game folder moved; using the current folder'
    try:
        tx.assert_safe_path(target, allow_missing=True)
        item.current_identity = _identity(target)
        item.current_sha256 = tx.sha256(target) if target.is_file() else ''
    except (OSError, ValueError) as ex:
        item.action, item.reason = 'unsafe', str(ex)
        return item
    if entry.get('state') in tx.NOT_WRITTEN:
        item.action, item.reason = 'not-written', 'the update never wrote this file; left as it is'
        return item
    if item.current_sha256 == original:
        item.action, item.reason = 'already-original', 'target already holds the original'
        return item
    if not installed or item.current_sha256 != installed:
        item.action = 'conflict'
        item.reason = ('changed by something else since the update' if installed
                       else 'no recorded installed checksum (interrupted or legacy record)')
        return item
    if not original:
        item.action, item.reason = 'remove-added', 'file was added by the update; it will be removed'
        return item
    try:
        ok = bfile is not None and bfile.is_file() and tx.sha256(bfile) == original
    except OSError:
        ok = False
    if not ok:
        item.action, item.reason = 'missing-backup', 'backup copy is missing or corrupt'
    return item


def _token(items: Sequence[Item]) -> str:
    blob = json.dumps([[i.target, i.action, i.current_sha256, i.current_identity] for i in items])
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


def preview(backup_dir: Path, *, journal: str = 'manifest.json',
            folders: Sequence[Path] = ()) -> Preview:
    """Read-only classification of every journal entry, newest change first."""
    backup_dir = Path(backup_dir)
    if Path(journal).name != journal:
        raise ValueError('journal must be a file name inside the backup folder')
    data = json.loads((backup_dir / journal).read_text(encoding='utf-8'))
    entries = data.get('entries') if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise ValueError('journal has no entries list')
    items = [_classify(e if isinstance(e, dict) else {}, backup_dir, folders)
             for e in reversed(entries)]
    result = Preview(str(backup_dir), journal, items)
    result.token = _token(items)
    return result


def execute(plan: Preview, *, include_conflicts: bool = False,
            log: Callable[[str], None] = lambda _m: None) -> dict:
    """Carry out a preview. Raises PreviewStale (writing nothing) when any
    target differs from what the preview saw."""
    for item in plan.items:
        if not item.target:
            continue
        path = Path(item.target)
        try:
            same = (_identity(path) == item.current_identity and
                    (tx.sha256(path) if path.is_file() else '') == item.current_sha256)
        except OSError:
            same = False
        if not same:
            raise PreviewStale(f'{path} changed after the preview; nothing was restored')
    done, skipped, failed, saved_aside = [], [], [], []
    aside = Path(plan.backup_dir) / 'conflicts' / time.strftime('%Y%m%d-%H%M%S')
    for n, item in enumerate(plan.items):
        path = Path(item.target)
        action = item.action
        if action == 'conflict' and include_conflicts and item.backup and item.current_sha256:
            action = 'restore-conflict'
        if action not in WRITES and action != 'restore-conflict':
            skipped.append({'target': item.target, 'action': item.action, 'reason': item.reason})
            continue
        try:
            if action == 'restore-conflict':
                bfile = Path(item.backup)
                if not bfile.is_file() or tx.sha256(bfile) != item.original_sha256:
                    raise RuntimeError('backup copy is missing or corrupt')
                aside.mkdir(parents=True, exist_ok=True)
                keep = aside / f'{n:03d}-{path.name}'
                shutil.copy2(path, keep)
                if tx.sha256(keep) != item.current_sha256:
                    raise RuntimeError('could not save the current file aside')
                saved_aside.append(str(keep))
            # Last check right before the write (time-of-check vs. time-of-use).
            if (tx.sha256(path) if path.is_file() else '') != item.current_sha256:
                raise RuntimeError('changed during restore')
            if action == 'remove-added':
                tx.safe_unlink(path)
            else:
                tx.atomic_copy(Path(item.backup), path)
            if (tx.sha256(path) if path.is_file() else '') != item.original_sha256:
                raise RuntimeError('restore checksum mismatch')
            done.append(item.target)
            log(f'  ↺ {path}')
        except (OSError, ValueError, RuntimeError) as ex:
            failed.append({'target': item.target, 'error': str(ex)})
    return {'restored': done, 'skipped': skipped, 'failed': failed,
            'saved_aside': saved_aside, 'complete': not failed}
