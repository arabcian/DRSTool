"""Repeatable, Qt-independent frame-capture quality and A/B analysis.

No statistical significance is asserted for different scenes or capture sources.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import median, pstdev
from random import Random
from typing import Sequence
from .frame_statistics import RunTiming, metrics


@dataclass(frozen=True)
class CaptureSummary:
    frames: int
    duration_s: float
    average_fps: float
    one_percent_low_fps: float
    p99_ms: float
    median_ms: float
    stutters: int

    @classmethod
    def from_metrics(cls, frame_metrics: dict) -> CaptureSummary:
        return cls(**{k: frame_metrics[k] for k in cls.__dataclass_fields__})


def summarize(frames: Sequence[float]) -> CaptureSummary:
    if len(frames) < 10 or any(not math.isfinite(x) or x <= 0 for x in frames):
        raise ValueError('Capture requires >=10 finite, positive frametimes')
    return CaptureSummary.from_metrics(metrics(frames))


def compare(a: Sequence[float], b: Sequence[float], *, kind_a: str = '', kind_b: str = '',
            scene_confirmed: bool = False) -> dict:
    """Return descriptive differences; do not imply a controlled A/B test."""
    return compare_summaries(summarize(a), summarize(b), kind_a=kind_a, kind_b=kind_b,
                             scene_confirmed=scene_confirmed)


def compare_summaries(sa: CaptureSummary, sb: CaptureSummary, *, kind_a: str = '', kind_b: str = '',
                      scene_confirmed: bool = False) -> dict:
    """Compare A/B captures using their existing frame metrics."""
    warnings = []
    if max(sa.duration_s, sb.duration_s) / min(sa.duration_s, sb.duration_s) > 1.2:
        warnings.append('Capture durations differ by more than 20%')
    if kind_a and kind_b and kind_a != kind_b:
        warnings.append('Capture formats may represent different frame streams')
    if 'mangohud' in (kind_a, kind_b):
        warnings.append('MangoHud sampling cadence must be verified before treating samples as frames')
    if not scene_confirmed:
        warnings.append('Same game scene and matching test conditions are not confirmed')
    if min(sa.duration_s, sb.duration_s) < 30:
        warnings.append('Capture under 30s; longer repeatable captures recommended')
    return {
        'a': sa.__dict__, 'b': sb.__dict__,
        'fps_change_pct': (sb.average_fps / sa.average_fps - 1) * 100,
        'low_change_pct': (sb.one_percent_low_fps / sa.one_percent_low_fps - 1) * 100,
        'p99_change_pct': (sb.p99_ms / sa.p99_ms - 1) * 100,
        'warnings': warnings,
        'comparable': not warnings,
    }


def compare_repeats(a_runs: Sequence[Sequence[float]], b_runs: Sequence[Sequence[float]],
                    *, same_scene_confirmed: bool = False, kinds_a: Sequence[str] = (), kinds_b: Sequence[str] = ()) -> dict:
    """Compare 3+ independent repeated runs, using median FPS per group."""
    if len(a_runs) < 3 or len(b_runs) < 3:
        raise ValueError('At least three captures per configuration are required')
    return compare_repeat_summaries(
        [summarize(x) for x in a_runs], [summarize(x) for x in b_runs],
        same_scene_confirmed=same_scene_confirmed, kinds_a=kinds_a, kinds_b=kinds_b,
    )


def compare_repeat_summaries(a: Sequence[RunTiming | CaptureSummary], b: Sequence[RunTiming | CaptureSummary], *,
                             same_scene_confirmed: bool = False,
                             kinds_a: Sequence[str] = (), kinds_b: Sequence[str] = ()) -> dict:
    """Compare repeated runs using the metrics already calculated for each capture."""
    if len(a) < 3 or len(b) < 3:
        raise ValueError('At least three captures per configuration are required')
    am, bm = median(s.average_fps for s in a), median(s.average_fps for s in b)
    warnings = [s.quality_warning for s in (*a, *b)
                if isinstance(s, RunTiming) and s.quality_warning]
    sources = {s.measurement_source for s in (*a, *b)
               if isinstance(s, RunTiming) and s.measurement_source}
    if len(sources) > 1:
        warnings.append('FLM captures use different timing sources')
    if kinds_a or kinds_b:
        if len(kinds_a) != len(a) or len(kinds_b) != len(b) or len(set([*kinds_a, *kinds_b])) != 1:
            warnings.append('Capture formats may represent different frame streams')
        elif 'mangohud' in kinds_a:
            warnings.append('MangoHud sampling cadence must be verified before treating samples as frames')
    if not same_scene_confirmed:
        warnings.append('Identical scene and test conditions have not been confirmed')
    durations = [s.duration_s for group in (a, b) for s in group]
    if min(durations) < 30:
        warnings.append('At least one capture is shorter than 30 seconds')
    if max(durations) / min(durations) > 1.2:
        warnings.append('Capture durations differ by more than 20%')
    # Run-level variability, rather than per-frame variability, is what
    # determines whether repeated tests are consistent enough to compare.
    aframes = [s.average_fps for s in a]
    bframes = [s.average_fps for s in b]
    cv_a = 100 * pstdev(aframes) / (sum(aframes) / len(aframes))
    cv_b = 100 * pstdev(bframes) / (sum(bframes) / len(bframes))
    if max(cv_a, cv_b) > 5:
        warnings.append('Run-to-run FPS variability exceeds 5%; comparisons may be unreliable')
    # Deterministic, run-level bootstrap interval. Not a causal or formal
    # significance claim; captures are usually autocorrelated within a run.
    rng = Random(0)
    diffs = []
    for _ in range(1000):
        sampled_a = median(rng.choice(aframes) for _ in aframes)
        sampled_b = median(rng.choice(bframes) for _ in bframes)
        diffs.append((sampled_b / sampled_a - 1) * 100)
    diffs.sort()
    low, high = diffs[25], diffs[974]
    verdict = 'inconclusive'
    if not warnings:
        if low > 0:
            verdict = 'B appears faster (repeat-run evidence only)'
        elif high < 0:
            verdict = 'B appears slower (repeat-run evidence only)'
    return {'a_runs': len(a), 'b_runs': len(b), 'median_fps_a': am,
            'median_fps_b': bm, 'median_change_pct': (bm / am - 1) * 100,
            'run_cv_pct_a': cv_a, 'run_cv_pct_b': cv_b,
            'bootstrap_interval_pct': [low, high], 'verdict': verdict,
            'warnings': warnings, 'comparable': not warnings}
