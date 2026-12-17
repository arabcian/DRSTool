"""Health report for the Tool Manager's saved (offline) Proton / Wine archives.

    $XDG_CACHE_HOME/drstool/tool-manager/offline/<tool>/<archive>/
        archive.json      version metadata, size, SHA-512, publisher verification
        archive.tar|zip   the archive
        installed.json    last time it was installed (written by the Tool Manager)

Every record is checked on its own, so one broken record never hides the
others. Deleting is separate and only touches the folders the user selected.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import time
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional

from . import file_transactions as tx

_TEXT_FIELDS = ('label', 'date', 'url', 'name', 'csum', 'ref')


def offline_root() -> Path:
    base = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache')
    return base / 'drstool' / 'tool-manager' / 'offline'


def mark_installed(archive_dir: Path) -> None:
    tx.atomic_write_json(Path(archive_dir) / 'installed.json', {'at': int(time.time())})


def _sha512(path: Path) -> str:
    h = hashlib.sha512()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _du(path: Path) -> int:
    total = 0
    for dp, _dn, fns in os.walk(path, followlinks=False):
        for f in fns:
            try:
                total += os.lstat(os.path.join(dp, f)).st_size
            except OSError:
                pass
    return total


def check_record(folder: Path, *, verify: bool = False) -> dict:
    """One saved archive folder -> {status: ok|unverified|bad, reasons, …}."""
    folder = Path(folder)
    rec = {'path': str(folder), 'label': '', 'date': '', 'bytes': _du(folder), 'size': 0,
           'publisher_verified': None, 'last_installed': None, 'saved_at': None,
           'status': 'bad', 'reasons': []}
    reasons = rec['reasons']
    if folder.name.startswith('.saving-'):
        reasons.append('interrupted save (staging folder)')
        return rec
    meta_path = folder / 'archive.json'
    try:
        st = meta_path.lstat()
        if not stat.S_ISREG(st.st_mode):
            raise ValueError('archive.json is not a regular file')
        rec['saved_at'] = st.st_mtime
        data = json.loads(meta_path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        reasons.append('archive.json missing')
        return rec
    except (OSError, ValueError) as ex:
        reasons.append(f'archive.json unreadable: {ex}')
        return rec
    version = data.get('version') if isinstance(data, dict) else None
    if not isinstance(version, dict):
        reasons.append('version metadata missing')
        return rec
    for k in _TEXT_FIELDS:
        v = version.get(k, '')
        if v is not None and not isinstance(v, str):
            reasons.append(f'version.{k} is {type(v).__name__}, expected text')
    if not isinstance(version.get('label'), str) or not version.get('label'):
        reasons.append('version.label missing')
    rec['label'] = str(version.get('label') or '')
    rec['date'] = version.get('date') if isinstance(version.get('date'), str) else ''
    size, digest, pv = data.get('size'), data.get('sha512'), data.get('publisher_verified')
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        reasons.append('size is not a whole number')
    else:
        rec['size'] = size
    if not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{128}', digest):
        reasons.append('sha512 is not a SHA-512 hex digest')
    if isinstance(pv, bool):
        rec['publisher_verified'] = pv
    else:
        reasons.append('publisher_verified is not true/false')
    name = version.get('name') if isinstance(version.get('name'), str) else ''
    archive = folder / ('archive.zip' if name.endswith('.zip') else 'archive.tar')
    try:
        ast = archive.lstat()
        if not stat.S_ISREG(ast.st_mode):
            reasons.append(f'{archive.name} is not a regular file')
        elif isinstance(size, int) and ast.st_size != size:
            reasons.append(f'{archive.name} is {ast.st_size} bytes, metadata says {size}')
    except OSError:
        reasons.append(f'{archive.name} missing')
    try:
        inst = json.loads((folder / 'installed.json').read_text(encoding='utf-8'))
        if isinstance(inst, dict) and isinstance(inst.get('at'), int):
            rec['last_installed'] = inst['at']
    except (OSError, ValueError):
        pass
    if reasons:
        return rec
    if verify:
        try:
            if _sha512(archive) != digest:
                reasons.append('SHA-512 mismatch: the archive is corrupt')
                return rec
        except OSError as ex:
            reasons.append(f'could not read archive: {ex}')
            return rec
        rec['status'] = 'ok'
    else:
        rec['status'] = 'unverified'
    return rec


def scan(root: Optional[Path] = None, *, tool_names: Mapping[str, str] = (),
         verify: bool = False) -> dict:
    """`tool_names`: {tool folder name (hash) -> tool name} for display."""
    root = Path(root) if root is not None else offline_root()
    names: Dict[str, str] = dict(tool_names or {})
    records: List[dict] = []
    try:
        tool_dirs = sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink())
    except OSError:
        tool_dirs = []
    for tool_dir in tool_dirs:
        try:
            subs = sorted(p for p in tool_dir.iterdir() if p.is_dir() and not p.is_symlink())
        except OSError:
            continue
        for sub in subs:
            rec = check_record(sub, verify=verify)
            rec['tool'] = names.get(tool_dir.name, '')
            rec['tool_dir'] = tool_dir.name
            records.append(rec)
    records.sort(key=lambda r: (r['tool'].casefold(), r['date'], r['label']), reverse=False)
    return {'root': str(root), 'records': records,
            'bytes': sum(r['bytes'] for r in records),
            'counts': {s: sum(r['status'] == s for r in records) for s in ('ok', 'unverified', 'bad')},
            'verified': verify}


def remove(selected: Iterable[Path], root: Optional[Path] = None) -> dict:
    """Delete only the selected archive folders, each strictly two levels below root."""
    root = (Path(root) if root is not None else offline_root()).resolve()
    removed, refused = [], []
    for p in selected:
        p = Path(p)
        try:
            if p.is_symlink() or not p.is_dir() or p.resolve().parent.parent != root:
                raise ValueError('not a saved archive folder')
            freed = _du(p)
            shutil.rmtree(p)
            removed.append({'path': str(p), 'bytes': freed})
        except (OSError, ValueError) as ex:
            refused.append({'path': str(p), 'error': str(ex)})
    return {'removed': removed, 'refused': refused,
            'freed_bytes': sum(r['bytes'] for r in removed)}
