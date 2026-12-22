"""Finds settings that current releases no longer read and proposes the replacement.

Every step is a plain change of environment variables, computed on top of the
previous one, so the steps can be shown, applied one by one or all together.
A setting that a fork chosen in the same profile still reads is left alone.
"""
from __future__ import annotations

from typing import List, Mapping

# VKD3D_CONFIG flags and DXVK_CONFIG keys that no current release or known fork reads
_VKD3D_GONE = ('descriptor_heap', 'no_clear_uav_sync', 'legacy_structurizer')
_DXVK_GONE = ('d3d8.batching', 'ddraw.forcepow2textures')


def _on(env: Mapping[str, str], name: str) -> bool:
    return str(env.get(name) or '').strip().lower() not in ('', '0', 'false', 'no', 'off')


def _tokens(value: str) -> List[str]:
    return [t.strip() for t in str(value or '').replace(';', ',').split(',') if t.strip()]


def _pairs(value: str) -> List[str]:
    return [p.strip() for p in str(value or '').split(';') if p.strip()]


def _key(pair: str) -> str:
    return pair.partition('=')[0].strip().lower()


def steps(env: Mapping[str, str]) -> List[dict]:
    """[{code, name, set: {VAR: value or None}, reason}]; None removes the variable."""
    env = {k: str(v) for k, v in env.items()}
    out: List[dict] = []

    def step(code, name, reason, **changes):
        changes = {k: v or None for k, v in changes.items()}
        out.append({'code': code, 'name': name, 'set': changes, 'reason': reason})
        for key, value in changes.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value

    dxvk_fork = _on(env, 'PROTON_DXVK_LOWLATENCY') or _on(env, 'PROTON_DXVK_SAREK')

    if _on(env, 'PROTON_DXVK_LLASYNC'):
        changes = {'PROTON_DXVK_LLASYNC': None}
        if 'PROTON_DXVK_LOWLATENCY' not in env:
            changes['PROTON_DXVK_LOWLATENCY'] = '1'
        step('old-llasync', 'PROTON_DXVK_LLASYNC',
             'PROTON_DXVK_LLASYNC was removed from Proton-CachyOS; PROTON_DXVK_LOWLATENCY is its successor.', **changes)
        dxvk_fork = True
    if 'PROTON_FSR4_RDNA3_UPGRADE' in env:
        changes = {'PROTON_FSR4_RDNA3_UPGRADE': None}
        if _on(env, 'PROTON_FSR4_RDNA3_UPGRADE') and 'PROTON_FSR4_UPGRADE' not in env:
            changes['PROTON_FSR4_UPGRADE'] = env['PROTON_FSR4_RDNA3_UPGRADE']
        step('old-fsr4-rdna3', 'PROTON_FSR4_RDNA3_UPGRADE',
             'PROTON_FSR4_RDNA3_UPGRADE is obsolete; PROTON_FSR4_UPGRADE replaces it.', **changes)

    if env.get('PROTON_VKD3D_HEAP'):
        changes = {'PROTON_VKD3D_HEAP': None}
        flags = _tokens(env.get('VKD3D_CONFIG', ''))
        if not _on(env, 'PROTON_VKD3D_HEAP') and 'no_descriptor_heap' not in flags:
            changes['VKD3D_CONFIG'] = ','.join([*flags, 'no_descriptor_heap'])
        step('old-vkd3d-heap', 'PROTON_VKD3D_HEAP',
             'PROTON_VKD3D_HEAP is no longer read: vkd3d-proton 3.2 uses the descriptor heap by default, '
             'and VKD3D_CONFIG=no_descriptor_heap turns it off.', **changes)
    flags = _tokens(env.get('VKD3D_CONFIG', ''))
    kept = [f for f in flags if f not in _VKD3D_GONE]
    if kept != flags:
        step('old-vkd3d-flags', 'VKD3D_CONFIG',
             'VKD3D_CONFIG has flags that vkd3d-proton 3.2 removed (descriptor_heap, no_clear_uav_sync, '
             'legacy_structurizer). Keep them only for vkd3d-proton 3.1 or older.', VKD3D_CONFIG=','.join(kept))

    pairs = _pairs(env.get('DXVK_CONFIG', ''))
    kept = [p for p in pairs if _key(p) not in _DXVK_GONE]
    if kept != pairs and not dxvk_fork:
        step('old-dxvk-keys', 'DXVK_CONFIG',
             'DXVK_CONFIG has keys that no current DXVK reads (d3d8.batching, ddraw.forcePOW2Textures).',
             DXVK_CONFIG='; '.join(kept))
        pairs = kept
    low = {_key(p): p.partition('=')[2].strip() for p in pairs}
    if 'dxvk.disablenvlowlatency2' in low and not dxvk_fork:
        new = {'true': 'False', 'false': 'True'}.get(low['dxvk.disablenvlowlatency2'].lower(), 'Auto')
        rest = [p for p in pairs if _key(p) != 'dxvk.disablenvlowlatency2']
        if 'dxvk.enablenvlowlatency2' not in low:
            rest.append(f'dxvk.enableNvLowLatency2 = {new}')
        step('old-dxvk-ll2', 'DXVK_CONFIG',
             'DXVK 3.2 replaced dxvk.disableNvLowLatency2 with dxvk.enableNvLowLatency2 (opposite meaning).',
             DXVK_CONFIG='; '.join(rest))
        pairs = rest
    if _on(env, 'DXVK_FRAME_RATE') and not dxvk_fork:
        rest = list(pairs)
        if 'dxvk.maxframerate' not in low:
            rest.append(f"dxvk.maxFrameRate = {env['DXVK_FRAME_RATE'].strip()}")
        step('old-frame-rate', 'DXVK_FRAME_RATE',
             'DXVK 3 no longer reads DXVK_FRAME_RATE; the limit now belongs in DXVK_CONFIG as dxvk.maxFrameRate.',
             DXVK_FRAME_RATE=None, DXVK_CONFIG='; '.join(rest))
    return out


def apply(env: Mapping[str, str], todo: List[dict]) -> dict:
    result = dict(env)
    for item in todo:
        for key, value in item['set'].items():
            if value is None:
                result.pop(key, None)
            else:
                result[key] = value
    return result
