"""Connected displays: refresh rate, VRR range and HDR, each value with its source.

Two read-only sources are combined:

* ``edid``     what the display reports about itself (/sys/class/drm/*/edid)
* ``desktop``  the mode that is active now, from KDE's ``kscreen-doctor --json``

A value nobody reports stays None with the source ``unknown``. The VRR range is only the limit the
display names; it does not prove that VRR is switched on. ``vrr_policy`` holds what the desktop says.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable, List, Mapping, Optional

DRM = Path('/sys/class/drm')
_HEADER = b'\x00\xff\xff\xff\xff\xff\xff\x00'
FIELDS = ('width', 'height', 'refresh_hz', 'refresh_max_hz', 'vrr_min', 'vrr_max', 'hdr', 'hdr_max_nits',
          'hdr_on', 'vrr_policy')
# CTA-861 mode numbers of the fast 16:9 modes, which HDMI displays list instead of a detailed timing.
_VIC = {16: (1920, 1080, 60.0), 63: (1920, 1080, 120.0), 97: (3840, 2160, 60.0), 117: (3840, 2160, 100.0),
        118: (3840, 2160, 120.0)}
_VRR_POLICY = {0: 'never', 1: 'always', 2: 'automatic'}


def _timing(block: bytes) -> Optional[tuple]:
    """(width, height, Hz) of an 18-byte detailed timing."""
    clock = int.from_bytes(block[0:2], 'little') * 10_000
    width, h_blank = block[2] | (block[4] & 0xF0) << 4, block[3] | (block[4] & 0x0F) << 8
    height, v_blank = block[5] | (block[7] & 0xF0) << 4, block[6] | (block[7] & 0x0F) << 8
    total = (width + h_blank) * (height + v_blank)
    if not clock or not width or not height:
        return None
    if block[17] & 0x80:                       # interlaced: `height` is one field
        height *= 2
    return width, height, clock / total


def _cta(block: bytes, out: dict, timings: list) -> None:
    """CTA-861 extension: HDR metadata, HDMI and FreeSync VRR ranges, more timings."""
    end = block[2]
    pos = 4
    while pos < min(end, 127):
        tag, length = block[pos] >> 5, block[pos] & 0x1F
        data = block[pos + 1:pos + 1 + length]
        pos += 1 + length
        if len(data) < length or pos > 127:
            break
        if tag == 2 or (tag == 7 and data[:1] == b'\x0e'):          # numbered modes; bit 7 marks native ones
            timings.extend(_VIC[v] for v in (b & 0x7F if 129 <= b <= 192 else b for b in data) if v in _VIC)
        elif tag == 7 and length >= 3 and data[0] == 6:              # HDR static metadata
            out['hdr'] = bool(data[1] & 0x0C)                      # PQ or HLG
            if length >= 4 and data[3]:
                out['hdr_max_nits'] = round(50 * 2 ** (data[3] / 32))
        elif (tag == 3 and data[:3] == b'\xd8\x5d\xc4') or (tag == 7 and data[:1] == b'\x79'):
            body = data[3:]                                        # HDMI Forum block: the bytes line up in both forms
            if len(body) >= 7:
                low, high = body[5] & 0x3F, (body[5] & 0xC0) << 2 | body[6]
                if low:
                    out['ranges'].append((low, high or None))
        elif tag == 3 and data[:3] == b'\x1a\x00\x00' and length >= 7:     # AMD FreeSync
            if data[5] and data[6] > data[5]:
                out['ranges'].append((data[5], data[6]))
    if end >= 4:
        for at in range(end, 127 - 17, 18):
            timing = _timing(block[at:at + 18])
            if timing is None:
                break
            timings.append(timing)


def _displayid(block: bytes, out: dict, timings: list) -> None:
    """DisplayID extension: detailed timings and the Adaptive-Sync range."""
    size = block[2]
    pos, end = 5, min(5 + size, 126)
    while pos + 3 <= end:
        tag, revision, length = block[pos], block[pos + 1], block[pos + 2]
        data = block[pos + 3:pos + 3 + length]
        pos += 3 + length
        if len(data) < length or (not tag and not length):
            break
        if tag in (0x03, 0x22):                                    # detailed timings, types 1 and 7
            unit = 10_000 if tag == 0x03 else 1000
            for at in range(0, len(data) - 19, 20):
                d = data[at:at + 20]
                clock = (int.from_bytes(d[0:3], 'little') + 1) * unit
                w, hb, h, vb = (int.from_bytes(d[i:i + 2], 'little') + 1 for i in (4, 6, 12, 14))
                timings.append((w, h, clock / ((w + hb) * (h + vb))))
        elif tag == 0x2B:                                          # Adaptive-Sync
            step = 6 + (revision >> 4 & 7)
            for at in range(0, len(data) - 5, step):
                d = data[at:at + 6]
                high = (d[3] | (d[4] & 3) << 8) + 1
                if d[2] and high > d[2]:
                    out['ranges'].append((d[2], high))


def parse_edid(raw: bytes) -> dict:
    """What the display says about itself; {} for an empty, short or damaged EDID."""
    if len(raw) < 128 or raw[:8] != _HEADER or sum(raw[:128]) & 0xFF:
        return {}
    code = int.from_bytes(raw[8:10], 'big')
    out: dict = {'manufacturer': ''.join(chr(64 + (code >> s & 31)) for s in (10, 5, 0)), 'ranges': []}
    timings: List[tuple] = []
    monitor_range = None
    for at in (54, 72, 90, 108):
        block = raw[at:at + 18]
        if block[0] or block[1]:
            timing = _timing(block)
            if timing:
                timings.append(timing)
        elif block[3] == 0xFC:
            out['name'] = block[5:].split(b'\n')[0].decode('ascii', 'replace').strip()
        elif block[3] == 0xFD:
            monitor_range = (block[5] + (255 if block[4] & 3 == 3 else 0), block[6] + (255 if block[4] & 2 else 0))
    if timings:
        out['width'], out['height'], preferred = timings[0]
        for x, y in zip(raw[38:54:2], raw[39:54:2]):               # standard timings
            if (x, y) != (1, 1) and x:
                w = (x + 31) * 8
                num, den = ((16, 10), (4, 3), (5, 4), (16, 9))[y >> 6]
                timings.append((w, w * den // num, (y & 63) + 60.0))
    for start in range(128, len(raw) - 127, 128):
        block = raw[start:start + 128]
        if sum(block) & 0xFF:
            continue
        if block[0] == 0x02:
            _cta(block, out, timings)
        elif block[0] == 0x70:
            _displayid(block, out, timings)
    ranges = out.pop('ranges')
    # The plain monitor range is a VRR range only when the display calls itself "continuous
    # frequency" (EDID 1.4); otherwise it is just the span of its fixed modes.
    if not ranges and monitor_range and raw[19] >= 4 and raw[24] & 1:
        ranges = [monitor_range]
    ranges = [(low, high) for low, high in ranges if high is None or 0 < low < high]
    if ranges:
        out['vrr_min'] = min(low for low, _high in ranges)
        highs = [high for _low, high in ranges if high]
        if highs:
            out['vrr_max'] = max(highs)
    if 'width' in out:
        same = [hz for w, h, hz in timings if (w, h) == (out['width'], out['height'])]
        out['refresh_max_hz'] = round(max(same), 2)
    return out


def parse_kscreen(text: str) -> List[dict]:
    """Active outputs of `kscreen-doctor --json`; [] for anything else."""
    try:
        outputs = json.loads(text[text.index('{'):])['outputs']
        out = []
        for o in outputs:
            if not o.get('connected') or not o.get('enabled', True):
                continue
            entry = {'connector': str(o.get('name') or '')}
            mode = next((m for m in o.get('modes') or [] if m.get('id') == o.get('currentModeId')), None)
            if mode:
                entry.update(width=int(mode['size']['width']), height=int(mode['size']['height']),
                             refresh_hz=round(float(mode['refreshRate']), 2))
            if isinstance(o.get('hdr'), bool):
                entry['hdr_on'] = o['hdr']
            if o.get('vrrPolicy') in _VRR_POLICY:
                entry['vrr_policy'] = _VRR_POLICY[o['vrrPolicy']]
            out.append(entry)
        return out
    except (ValueError, KeyError, TypeError, AttributeError):
        return []


def read_kscreen(runner: Callable = subprocess.run) -> List[dict]:
    if runner is subprocess.run and not shutil.which('kscreen-doctor'):
        return []
    try:
        result = runner(['kscreen-doctor', '--json'], capture_output=True, text=True, errors='replace',
                        timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_kscreen(result.stdout or '')


def read_drm(root: Path = DRM) -> List[dict]:
    """[{connector, edid}] of the connected outputs; `edid` is {} when it is not readable."""
    found = []
    try:
        folders = sorted(root.glob('card*-*'))
    except OSError:
        return []
    for folder in folders:
        try:
            if (folder / 'status').read_text().strip() != 'connected':
                continue
        except OSError:
            continue
        try:
            raw = (folder / 'edid').read_bytes()
        except OSError:
            raw = b''
        connector = re.sub(r'^card\d+-', '', folder.name)
        if not connector.startswith('Writeback'):
            found.append({'connector': connector, 'edid': parse_edid(raw)})
    return found


def combine(drm: List[dict], desktop: List[dict]) -> List[dict]:
    """One entry per display: every field of FIELDS, and `source` naming where each came from."""
    names = {d['connector'] for d in drm} & {d['connector'] for d in desktop}
    if not names and len(drm) == len(desktop) == 1:       # X11 may number the only output differently
        desktop = [{**desktop[0], 'connector': drm[0]['connector']}]
    by_name = {d['connector']: d for d in desktop}
    entries = [(d['connector'], d['edid'], by_name.pop(d['connector'], {})) for d in drm]
    entries += [(name, {}, d) for name, d in by_name.items()]
    out = []
    for connector, edid, active in entries:
        entry = {'connector': connector, 'name': edid.get('name') or edid.get('manufacturer') or '', 'source': {}}
        for field in FIELDS:
            value, source = active.get(field), 'desktop'
            if value is None:
                value, source = edid.get(field), 'edid'
            entry[field] = value
            entry['source'][field] = source if value is not None else 'unknown'
        out.append(entry)
    return out


def detect(root: Path = DRM, runner: Callable = subprocess.run) -> List[dict]:
    return combine(read_drm(root), read_kscreen(runner))


def title(display: Mapping) -> str:
    return f"{display['connector']} · {display['name']}" if display['name'] else display['connector']


def choose(displays: List[dict], wanted: str = '') -> dict:
    """The display to use. With several, one has to be named: ValueError lists them."""
    if wanted:
        hits = [d for d in displays if wanted.casefold() in (d['connector'].casefold(), d['name'].casefold())]
        if len(hits) == 1:
            return hits[0]
        raise ValueError(f'no display "{wanted}"; found: ' + ', '.join(map(title, displays)))
    if not displays:
        raise ValueError('no connected display found')
    if len(displays) > 1:
        raise ValueError('several displays, name one: ' + ', '.join(map(title, displays)))
    return displays[0]


def refresh(display: Mapping) -> tuple:
    """(Hz, source) to assume: the active mode, else the fastest one the display offers at its size."""
    if display['refresh_hz'] is not None:
        return display['refresh_hz'], display['source']['refresh_hz']
    return display['refresh_max_hz'], display['source']['refresh_max_hz']


def cap_below_refresh(hz: float, vrr_min: float, vrr_max: float) -> Optional[int]:
    """A starting FPS limit just below the refresh rate that keeps the frame rate inside the VRR
    range (refresh - refresh²/3600, the usual rule); None for a range that cannot hold one."""
    if not (0 < vrr_min < vrr_max and hz > 0):            # also False for NaN
        return None
    top = min(hz, vrr_max)
    cap = int(top - top * top / 3600)
    return cap if cap > vrr_min else None


def suggested_cap(display: Mapping) -> Optional[int]:
    """cap_below_refresh() of a detected display; None when its VRR range is not known."""
    hz = refresh(display)[0]
    if not hz or display['vrr_min'] is None or display['vrr_max'] is None:
        return None
    return cap_below_refresh(hz, display['vrr_min'], display['vrr_max'])
