"""Per-session output folder for ``drstool --record --session-folder``.

Logs that the launch already enables (FLM CSV / log, Proton, DXVK, vkd3d-proton,
dxvk-nvapi, MangoHud ``output_folder`` …) are pointed into
``<sessions>/<session id>.d/`` so one run's outputs can be opened together.
Nothing is enabled that the profile did not enable: only the location moves.
"""
from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path
from typing import Dict, List, Tuple

from .session_recorder import _ID_RE, _private_directory

# Variables that name a log FILE (only the folder is replaced, the file name stays)
_FILE_VARS = ('FLM_CSV', 'FLM_LOG_FILE', 'VKD3D_LOG_FILE', 'NVPRESENT_LOG_FILE',
              'LSFGVK_LOG_FILE', 'VKBASALT_LOG_FILE')
# Variables that name a log FOLDER
_DIR_VARS = ('DXVK_LOG_PATH', 'DXVK_NVAPI_LOG_PATH')


def artifacts_dir(sessions_dir: Path, session_id: str) -> Path:
    if not _ID_RE.fullmatch(session_id):
        raise ValueError('invalid session id')
    return Path(sessions_dir) / f'{session_id}.d'


def create(sessions_dir: Path, session_id: str) -> Path:
    folder = artifacts_dir(sessions_dir, session_id)
    _private_directory(folder)
    return folder


def redirect_env(env: Dict[str, str], folder: Path) -> Tuple[Dict[str, str], Dict[str, str]]:
    """-> (overrides to add to the environment, {variable: original value})."""
    folder = Path(folder)
    overrides, original = {}, {}
    for var in _FILE_VARS:
        value = str(env.get(var) or '')
        if value:
            name = Path(value).name or f'{var.lower()}.log'
            overrides[var], original[var] = str(folder / name), value
    for var in _DIR_VARS:
        value = str(env.get(var) or '')
        if value and value.lower() != 'none':
            overrides[var], original[var] = str(folder), value
    proton_log = str(env.get('PROTON_LOG') or '')
    if proton_log and proton_log != '0':
        overrides['PROTON_LOG_DIR'] = str(folder)
        original['PROTON_LOG_DIR'] = str(env.get('PROTON_LOG_DIR') or '')
    mango = str(env.get('MANGOHUD_CONFIG') or '')
    parts = mango.split(',') if mango else []
    if any(p.strip().startswith('output_folder=') for p in parts):
        overrides['MANGOHUD_CONFIG'] = ','.join(
            f'output_folder={folder}' if p.strip().startswith('output_folder=') else p for p in parts)
        original['MANGOHUD_CONFIG'] = mango
    return overrides, original


def _kind(name: str) -> str:
    low = name.lower()
    if low.startswith('steam-') and low.endswith('.log'):
        return 'proton-log'
    if low.endswith(('_d3d8.log', '_d3d9.log', '_d3d10.log', '_d3d10core.log', '_d3d11.log', '_dxgi.log')):
        return 'dxvk-log'
    if 'nvapi' in low:
        return 'nvapi-log'
    if 'vkd3d' in low or low.endswith(('_d3d12.log', '_d3d12core.log')):
        return 'vkd3d-log'
    if low.endswith('.csv'):
        return 'frametime-csv'
    return 'log' if low.endswith('.log') else 'other'


def list_artifacts(folder: Path, *, limit: int = 200) -> List[dict]:
    """Regular files directly in the session folder (symlinks are ignored)."""
    out = []
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    for name in names[:limit]:
        path = Path(folder) / name
        try:
            st = path.lstat()
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            out.append({'name': name, 'path': str(path), 'kind': _kind(name),
                        'bytes': st.st_size, 'modified': st.st_mtime})
    return out


def frametime_capture(folder: Path, overrides: Dict[str, str]) -> str:
    """The FLM CSV this session wrote into its folder, '' if none."""
    path = overrides.get('FLM_CSV')
    if path and Path(path).parent == Path(folder) and Path(path).is_file():
        return path
    return ''


def open_folder(folder: Path) -> None:
    subprocess.Popen(['xdg-open', str(folder)], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
