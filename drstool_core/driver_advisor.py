"""What the installed NVIDIA driver version means for a configuration.

The notes in data/driver_notes.json come from NVIDIA's release notes: a variable
the driver does not read yet, or a known problem a later version fixes. A note
applies when ``from`` <= driver < ``below`` and the settings it names are in use.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Iterable, List, Mapping

_DATA = Path(__file__).resolve().parent / 'data' / 'driver_notes.json'
_PROC = Path('/proc/driver/nvidia/version')
_OFF = {'', '0', 'false', 'no', 'off', 'none'}


@lru_cache(maxsize=1)
def notes() -> List[dict]:
    data = json.loads(_DATA.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or data.get('schema') != 1 or not isinstance(data.get('notes'), list):
        raise ValueError('invalid driver note catalog')
    return data['notes']


@lru_cache(maxsize=None)
def parse_version(text: str) -> tuple:
    """'615.71.09' -> (615, 71, 9); () when the text is not a driver version."""
    match = re.fullmatch(r'\s*(\d{3,4})(?:\.(\d+))?(?:\.(\d+))?\s*', str(text or ''))
    return tuple(int(x or 0) for x in match.groups()) if match else ()


def installed_driver(path: Path = _PROC) -> str:
    """Version of the loaded NVIDIA kernel module, '' when there is none."""
    try:
        match = re.search(r'NVRM version:.*?\s(\d+\.\d+(?:\.\d+)?)\s', path.read_text(errors='replace'))
    except OSError:
        return ''
    return match.group(1) if match else ''


def _used(env: Mapping[str, str], drs: Mapping[str, str]) -> set:
    used = {f'env:{k}' for k, v in env.items() if str(v).strip().lower() not in _OFF}
    used |= {f'vkd3d:{t.strip()}' for t in re.split('[,;]', str(env.get('VKD3D_CONFIG') or ''))}
    for key, value in drs.items():
        try:
            if int(str(value), 0):
                used.add(f'drs:0x{int(str(key), 16):08X}')
        except ValueError:
            pass
    return used


def evaluate(driver: str, env: Mapping[str, str] | None = None, drs: Mapping[str, str] | None = None,
             *, general: bool = False) -> List[dict]:
    """Notes that apply to `driver` with these settings. `general` adds the ones that
    concern the driver itself, whatever is configured."""
    version = parse_version(driver)
    if not version:
        return []
    used = _used(env or {}, drs or {})
    out = []
    for note in notes():
        if version >= parse_version(note['below']) or version < parse_version(note.get('from', '100')):
            continue
        if note.get('general'):
            hits: Iterable[str] = ()
            if not general:
                continue
        else:
            need, some = note.get('all', ()), note.get('any', ())
            if not used.issuperset(need) or (some and not used.intersection(some)):
                continue
            hits = [k for k in (*need, *some) if k in used]
        out.append({'id': note['id'], 'sev': note['sev'], 'fixed_in': note['below'], 'msg': note['msg'],
                    'involved': ['VKD3D_CONFIG' if k.startswith('vkd3d:') else k.split(':', 1)[1] for k in hits]})
    return out
