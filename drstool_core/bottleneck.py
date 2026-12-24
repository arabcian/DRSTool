"""What held the frame rate back in a capture, from evidence in the capture itself.

The capture is cut into short windows and every window gets one of five results:

    vram          VRAM almost full while frames stuttered
    gpu           the GPU was fully busy
    limiter       frametimes lie flat at the configured limit (or at one steady value)
    gpu-idle      the GPU had time left and nothing visible limited the frame rate
    unclear       no sensor, or the rules disagree

An average CPU load hides a single busy core, so ``gpu-idle`` never claims a CPU limit.
MangoHud writes 0 for a sensor it cannot read; a column that is always 0 counts as missing.
The numbers below are starting values, meant to be tuned with real captures.
"""
from __future__ import annotations

import math
from collections import Counter
from statistics import median
from typing import Callable, Mapping, Optional, Sequence

GPU_FULL = 95.0            # % load from which the GPU is the limit
GPU_IDLE = 85.0            # % load below which it clearly is not
VRAM_FULL = 0.95           # share of the card's capacity
FLAT_BAND = 0.05           # a flat window keeps its frames within ±5 % of its median …
FLAT_SHARE = 0.85          # … for this share of the frames
CAP_BAND = 0.04            # distance of a window's median from the configured limit
WINDOW_MS = 2000.0
WINDOW_MIN = 20            # samples
MAJORITY = 0.60
MIN_STUTTERS = 3

CAP_KEYS = ('DXVK_FRAME_RATE', 'VKD3D_FRAME_RATE', 'FLM_TARGET_FPS')


def _positive(value) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def configured_caps(payload: Mapping) -> dict:
    """{setting: FPS} of the limiters a launch payload switches on."""
    env = payload.get('env') or {}
    caps = {key: _positive(env.get(key)) for key in CAP_KEYS}
    if str(env.get('FLM_MODE') or '').strip().lower() == 'off':
        caps.pop('FLM_TARGET_FPS')
    for item in str(env.get('DXVK_CONFIG') or '').split(';'):
        key, _, value = item.partition('=')
        if key.strip() in ('dxvk.maxFrameRate', 'dxgi.maxFrameRate', 'd3d9.maxFrameRate'):
            caps['DXVK_CONFIG'] = _positive(value)
    for item in str(env.get('MANGOHUD_CONFIG') or '').split(','):
        key, _, value = item.partition('=')
        if key.strip() == 'fps_limit':
            caps['MANGOHUD_CONFIG'] = _positive(value)
    if payload.get('gs_on'):
        caps['--framerate-limit'] = _positive((payload.get('gs_flags') or {}).get('--framerate-limit'))
    return {key: value for key, value in caps.items() if value}


def usable(samples: Optional[Sequence[float]]) -> bool:
    """False for a missing sensor, also when it was logged as a constant 0."""
    return any(v > 0 for v in samples or ())          # NaN compares False


def _windows(frames: Sequence[float]):
    start, total = 0, 0.0
    for i, frame in enumerate(frames, 1):
        total += frame
        if total >= WINDOW_MS and i - start >= WINDOW_MIN:
            yield start, i
            start, total = i, 0.0
    if len(frames) - start >= WINDOW_MIN:
        yield start, len(frames)


def _known(samples, start, end) -> list:
    return [v for v in samples[start:end] if math.isfinite(v)]


def analyse(frames: Sequence[float], gpu_load: Optional[Sequence[float]] = None,
            vram_gib: Optional[Sequence[float]] = None, *, vram_total_gib: Optional[float] = None,
            caps: Optional[Mapping[str, float]] = None) -> dict:
    """-> {code, confidence, reason, evidence, caps}; sensor lists run parallel to `frames`."""
    has_load, total = usable(gpu_load), _positive(vram_total_gib)
    has_vram = usable(vram_gib) and total is not None
    caps = dict(caps or {})
    evidence: dict = {'windows': 0, 'share': 0.0}

    def result(code, confidence, reason='', **more):
        return {'code': code, 'confidence': confidence, 'reason': reason,
                'evidence': {**evidence, **more}, 'caps': caps}

    if not has_load:
        return result('unclear', 'none', 'no-sensor')
    typical = median(frames)
    found: Counter = Counter()
    steady, loads = [], []
    stutters = stutters_full = 0
    for start, end in _windows(frames):
        part = frames[start:end]
        mid = median(part)
        load = _known(gpu_load, start, end)
        load = median(load) if load else None
        slow = sum(1 for f in part if f > 2 * typical)
        stutters += slow
        if load is not None:
            loads.append(load)
        if has_vram and max(_known(vram_gib, start, end), default=0) >= VRAM_FULL * total:
            stutters_full += slow
            if slow:
                found['vram'] += 1
                continue
        flat = sum(1 for f in part if abs(f - mid) <= FLAT_BAND * mid) >= FLAT_SHARE * len(part)
        at_cap = flat and any(abs(1000 / mid - cap) <= CAP_BAND * cap for cap in caps.values())
        if load is None or (at_cap and load >= GPU_FULL):       # no value, or both rules match
            found['unclear'] += 1
        elif load >= GPU_FULL:
            found['gpu'] += 1
        elif at_cap or (flat and load < GPU_IDLE):
            found['limiter'] += 1
            steady.append(mid)
        elif load < GPU_IDLE:
            found['gpu-idle'] += 1
        else:
            found['unclear'] += 1
    windows = sum(found.values())
    evidence['windows'] = windows
    if loads:
        evidence['gpu_load'] = median(loads)
    if has_vram:
        evidence.update(vram_peak_gib=max(v for v in vram_gib if math.isfinite(v)), vram_total_gib=total)
    if stutters:
        evidence.update(stutters=stutters, stutters_vram_full=stutters_full)
    if windows < 3:
        return result('unclear', 'none', 'too-short')
    if stutters >= MIN_STUTTERS and stutters_full >= MAJORITY * stutters:
        share = stutters_full / stutters
        return result('vram', 'high' if share >= 0.85 and stutters >= 10 else 'medium', share=found['vram'] / windows)
    code, count = found.most_common(1)[0]
    evidence['share'] = share = count / windows
    if code in ('unclear', 'vram') or share < MAJORITY:
        return result('unclear', 'none', 'mixed')
    confidence = 'high' if share >= 0.85 and windows >= 10 else 'medium'
    if code == 'limiter':
        fps = 1000 / median(steady)
        hit = [key for key, cap in caps.items() if abs(fps - cap) <= CAP_BAND * cap]
        if not hit:                     # flat, but no known limit: may be V-Sync or the game's own cap
            if max(steady) > 1.1 * min(steady):
                return result('unclear', 'none', 'mixed')
            confidence = 'medium'
        return result(code, confidence, steady_fps=fps, limiter=hit[0] if hit else '')
    return result(code, confidence)


def analyse_capture(data: Mapping, *, vram_total_gib: Optional[float] = None,
                    caps: Optional[Mapping[str, float]] = None) -> dict:
    """`data` is what frametime_csv.load_plot_capture / load_frametimes return."""
    sensors = data.get('sensors') or {}
    return analyse(data['ft'], sensors.get('GPU load %'), sensors.get('VRAM'),
                   vram_total_gib=vram_total_gib, caps=caps)


def describe(result: Mapping, tr: Callable[[str], str] = str) -> tuple:
    """(one sentence, [evidence lines])."""
    code, ev = result['code'], result['evidence']
    if code == 'gpu':
        text = tr('The GPU is the limit. Lower the resolution or DLSS mode, or graphics settings, for more FPS.')
    elif code == 'limiter' and ev.get('limiter'):
        text = tr('An FPS limiter holds the frame rate at {fps:.0f} FPS ({setting}).').format(
            fps=ev['steady_fps'], setting=ev['limiter'])
    elif code == 'limiter':
        text = tr('The frame rate is steady at {fps:.0f} FPS with GPU time to spare: V-Sync or a limit in the '
                  'game is likely.').format(fps=ev['steady_fps'])
    elif code == 'vram':
        text = tr('Stutters happen while VRAM is almost full. Lower the texture quality first.')
    elif code == 'gpu-idle':
        text = tr('The GPU is not fully used and no limiter is visible: the CPU or the game engine sets the pace. '
                  'Lower resolution will not help; frame generation or fewer CPU-heavy effects may.')
    else:
        text = {'no-sensor': tr('Unclear: the capture has no GPU load values.'),
                'too-short': tr('Unclear: the capture is too short.')}.get(
                    result['reason'], tr('Unclear: different parts of the capture point to different limits.'))
    lines = []
    if 'gpu_load' in ev:
        lines.append(tr('median GPU load {value:.0f}%').format(value=ev['gpu_load']))
    if 'vram_peak_gib' in ev:
        lines.append(tr('VRAM peak {used:.1f} of {total:.1f} GiB').format(
            used=ev['vram_peak_gib'], total=ev['vram_total_gib']))
    if code == 'vram':
        lines.append(tr('{count} of {total} stutters with VRAM almost full').format(
            count=ev['stutters_vram_full'], total=ev['stutters']))
    elif ev['share']:
        lines.append(tr('{share:.0f}% of {count} time windows agree').format(
            share=100 * ev['share'], count=ev['windows']))
    if result['confidence'] != 'none':
        lines.append(tr('high confidence') if result['confidence'] == 'high' else tr('medium confidence'))
    return text, lines


def related_setting(result: Mapping) -> Optional[dict]:
    """Where in DRSTool the next step is ({kind, key} for the editor), None when it is in the game."""
    code = result['code']
    if code == 'limiter':
        key = result['evidence'].get('limiter')
        if not key:
            return None
        return {'kind': 'gamescope', 'key': key} if key.startswith('--') else {'kind': 'env', 'key': key}
    if code == 'gpu':
        return {'kind': 'drs', 'key': '0x10AFB768'}        # DLSS-SR Mode
    if code == 'gpu-idle':
        return {'kind': 'drs', 'key': '0x104D6667'}        # DLSS-G Multi-Frame
    return None
