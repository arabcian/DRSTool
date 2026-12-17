"""Trial profile writes: apply a profile to a launcher file for the next launch only.

Before the write the launcher file is copied into a private trial folder. When
the trial ends the original comes back, unless the user keeps the trial, and
only if the file still holds exactly what the trial wrote. Anything else that
changed the file in between (the launcher itself, the user, another tool) wins:
the file is left alone and the trial is marked ``conflict``.

    $XDG_STATE_HOME/drstool/trials/<id>/trial.json   state and checksums
    $XDG_STATE_HOME/drstool/trials/<id>/original     the file before the trial
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import List, Optional

from . import file_transactions as tx
from .fsutil import atomic_write

_ID = re.compile(r'^[0-9a-f]{32}$')
OPEN_STATES = ('prepared', 'active', 'conflict')


def trials_path() -> Path:
    base = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local' / 'state')
    return base / 'drstool' / 'trials'


class TrialStore:
    def __init__(self, directory: Optional[Path] = None):
        self.directory = Path(directory) if directory is not None else trials_path()

    def _dir(self, trial_id: str) -> Path:
        if not _ID.fullmatch(str(trial_id)):
            raise ValueError('invalid trial id')
        return self.directory / trial_id

    def _save(self, trial: dict) -> None:
        tx.atomic_write_json(self._dir(trial['id']) / 'trial.json', trial)

    def read(self, trial_id: str) -> dict:
        trial = json.loads((self._dir(trial_id) / 'trial.json').read_text(encoding='utf-8'))
        if not isinstance(trial, dict) or trial.get('id') != trial_id:
            raise ValueError('corrupt trial record')
        return trial

    def begin(self, target: Path, *, profile: str, game_key: str = '', launcher: str = '') -> dict:
        """Snapshot `target` before the trial write. Call `applied` after writing."""
        target = Path(target).absolute()
        tx.assert_safe_path(target, allow_missing=True)
        for t in self.open_trials():
            if t['target'] == str(target):
                raise RuntimeError(f'a trial for {target} is already open ({t["id"]}); end it first')
        trial_id = uuid.uuid4().hex
        folder = self._dir(trial_id)
        folder.mkdir(mode=0o700, parents=True)
        existed = target.is_file()
        if existed:
            data = target.read_bytes()
            atomic_write(folder / 'original', data)
        trial = {'id': trial_id, 'state': 'prepared', 'created': time.time(),
                 'target': str(target), 'profile': profile, 'game_key': game_key,
                 'launcher': launcher, 'existed': existed,
                 'original_sha256': tx.sha256(folder / 'original') if existed else '',
                 'trial_sha256': '', 'ended': None, 'note': ''}
        if existed and trial['original_sha256'] != tx.sha256(target):
            raise RuntimeError(f'{target} changed while it was being copied')
        self._save(trial)
        return trial

    def applied(self, trial: dict) -> dict:
        target = Path(trial['target'])
        trial['trial_sha256'] = tx.sha256(target) if target.is_file() else ''
        trial['state'] = 'active'
        self._save(trial)
        return trial

    def keep(self, trial_id: str) -> dict:
        trial = self.read(trial_id)
        trial.update(state='kept', ended=time.time(), note='kept permanently')
        (self._dir(trial_id) / 'original').unlink(missing_ok=True)
        self._save(trial)
        return trial

    def revert(self, trial_id: str) -> dict:
        """Put the original back if the file still holds the trial write."""
        trial = self.read(trial_id)
        if trial['state'] not in OPEN_STATES:
            return trial
        target = Path(trial['target'])
        tx.assert_safe_path(target, allow_missing=True)
        current = tx.sha256(target) if target.is_file() else ''
        if current == trial['original_sha256']:
            trial.update(state='reverted', ended=time.time(), note='file already holds the original')
        elif trial['state'] == 'active' and current == trial['trial_sha256']:
            original = self._dir(trial_id) / 'original'
            if trial['existed']:
                if not original.is_file() or tx.sha256(original) != trial['original_sha256']:
                    trial.update(state='conflict', note='saved original is missing or corrupt; file left alone')
                    self._save(trial)
                    return trial
                tx.atomic_copy(original, target)
            else:
                tx.safe_unlink(target)
            trial.update(state='reverted', ended=time.time(), note='original restored')
        else:
            trial.update(state='conflict',
                         note='file was changed outside the trial; it was left as it is')
        self._save(trial)
        return trial

    def all(self) -> List[dict]:
        out = []
        try:
            names = sorted(os.listdir(self.directory))
        except OSError:
            return []
        for name in names:
            if _ID.fullmatch(name):
                try:
                    out.append(self.read(name))
                except (OSError, ValueError):
                    continue
        return sorted(out, key=lambda t: t.get('created') or 0, reverse=True)

    def open_trials(self) -> List[dict]:
        return [t for t in self.all() if t.get('state') in OPEN_STATES]
