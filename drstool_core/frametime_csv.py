"""Shared Qt-free MangoHud and FLM capture parsing.

The analyzer GUI imports the same implementation as recorded CLI sessions.
"""

import csv
import io
import itertools
import math
import os
from array import array
from concurrent.futures import CancelledError
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, List, Optional, Sequence
from .frame_statistics import RunTiming, metrics, metrics_from_valid_frames, run_timing


@contextmanager
def _read_capture(path: str):
    # Streamed: a long MangoHud log can be 100 MB; only the first 12 lines are needed up front.
    with open(path, encoding="utf-8", errors="replace") as fh:
        head = [ln.rstrip("\r\n") for ln in itertools.islice(fh, 12)]
        yield head, fh


def _load(path: str, *, include_samples: bool) -> dict:
    with _read_capture(path) as (head, rest):
        return _parse_frametimes(path, head, rest, include_samples=include_samples)


def load_frametimes(path: str) -> dict:
    """Load samples, sensor data and display statistics for the analyser."""
    return _load(path, include_samples=True)


def load_frametime_metrics(path: str) -> tuple[str, dict]:
    """Return the capture format and frame metrics without collecting sensors."""
    data = _load(path, include_samples=False)
    return data["kind"], data["metrics"]


def capture_state(path) -> Optional[tuple]:
    """(device, inode, size, mtime_ns) of a capture file, or None if it is missing."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def load_session_metrics(path: str, before: Optional[tuple]) -> tuple[str, dict]:
    """Metrics of what a session wrote to `path`; `before` is capture_state() from launch.

    Unchanged file -> ValueError. Same file grown -> only the complete rows written
    since launch (with the original header lines). New or rewritten file -> all of it.
    """
    after = capture_state(path)
    if after is None:
        raise ValueError("capture file does not exist")
    if after == before:
        raise ValueError("capture did not change during the recorded session")
    if before is None or before[:2] != after[:2] or after[2] <= before[2] or before[2] == 0:
        return load_frametime_metrics(path)
    with open(path, "rb") as fh:
        raw_head = list(itertools.islice(fh, 12))
        head = [ln.decode("utf-8", "replace").rstrip("\r\n") for ln in raw_head]
        idx = _capture_header(head)[0]
        if sum(map(len, raw_head[:idx + 1])) > before[2]:
            return load_frametime_metrics(path)     # the header itself is new: all rows are
        fh.seek(before[2] - 1)
        if fh.read(1) != b"\n":
            fh.readline()                           # rest of a row begun before launch
        new = fh.read(max(0, after[2] - fh.tell()))
    new = new[:new.rfind(b"\n") + 1]               # complete rows only
    data = _parse_frametimes(path, head[:idx + 1], io.StringIO(new.decode("utf-8", "replace")),
                             include_samples=False)
    return data["kind"], data["metrics"]


def load_plot_capture(path: str, *, cancelled: Callable[[], bool] | None = None) -> dict:
    """Load compact samples for the graph and keep only the summaries of other data."""
    with _read_capture(path) as (head, rest):
        return _parse_frametimes(path, head, rest, for_plot=True, cancelled=cancelled)


def _cancellable_lines(lines, cancelled: Callable[[], bool]):
    while (first := next(lines, None)) is not None:
        if cancelled():
            raise CancelledError
        yield first
        yield from itertools.islice(lines, 1023)


def _capture_header(head: List[str]) -> tuple[int, str, list[str]]:
    for i, ln in enumerate(head):
        candidate = [x.strip().lower() for x in next(csv.reader([ln]))]
        if candidate and candidate[0] == "flip_ns" and "interval_ns" in candidate:
            return i, "flm", candidate
        if "frametime" in candidate:
            return i, "mangohud", candidate
    raise ValueError("not a MangoHud log (no 'frametime' column) or an FLM_CSV file")


def _capture_rows(body, column: int, divisor: float):
    count = 0
    for row in csv.reader(body):
        try:
            frame = float(row[column]) / divisor
        except (ValueError, IndexError):
            continue
        if math.isfinite(frame) and frame > 0:
            count += 1
            if count > 2_000_000:
                raise ValueError("capture exceeds 2 million samples; split it before analysis")
            yield frame, row
    if count < 10:
        raise ValueError("fewer than 10 valid samples in the log")


def load_run_timing(path: str) -> tuple[str, RunTiming]:
    """Read only the duration and average FPS needed for repeated comparisons."""
    with _read_capture(path) as (head, rest):
        hdr, kind, cols = _capture_header(head)
        body = itertools.chain(head[hdr + 1:], rest)
        rows = (_capture_rows(body, cols.index("interval_ns"), 1e6) if kind == "flm"
                else _capture_rows(body, cols.index("frametime"), 1.0))
        count = 0

        def frames():
            nonlocal count
            for frame, _ in rows:
                count += 1
                yield frame

        total = math.fsum(frames())
        return kind, run_timing(count, total)


def _parse_frametimes(path: str, head: List[str], rest, *,
                      include_samples: bool = True, for_plot: bool = False,
                      cancelled: Callable[[], bool] | None = None) -> dict:
    hdr, kind, cols = _capture_header(head)
    body = itertools.chain(head[hdr + 1:], rest)
    if cancelled is not None:
        body = _cancellable_lines(body, cancelled)
    ft = array("d") if for_plot else []
    extra = {}
    sensors: dict = {}
    peaks: dict = {}
    if kind == "mangohud":
        ix = cols.index("frametime")
        # GPU sensor columns MangoHud logs next to the frametime (sample cadence may differ from frame cadence)
        sx = {}
        if include_samples:
            sensor_columns = (("GPU load %", "gpu_load"), ("VRAM", "gpu_vram_used"), ("GPU temp °C", "gpu_temp"))
            sx = {label: cols.index(column) for label, column in sensor_columns if column in cols}
        sensors = {lab: array("d") if for_plot else [] for lab in sx if not for_plot or lab == "VRAM"}
        sensor_columns = tuple((lab, index, sensors.get(lab)) for lab, index in sx.items())
        for v, p in _capture_rows(body, ix, 1.0):
            ft.append(v)
            for label, index, samples in sensor_columns:
                try:
                    value = float(p[index])
                except (ValueError, IndexError):
                    value = math.nan
                if samples is not None:
                    samples.append(value)
                if for_plot and math.isfinite(value) and value > peaks.get(label, -math.inf):
                    peaks[label] = value
    else:
        ix = cols.index("interval_ns")
        ih = cols.index("is_hitch") if include_samples and "is_hitch" in cols else -1
        hit = 0
        for v, p in _capture_rows(body, ix, 1e6):
            ft.append(v)
            if 0 <= ih < len(p) and p[ih].strip() == "1":
                hit += 1
        extra["FLM hitches"] = hit
    if kind == 'mangohud':
        extra['Capture semantics'] = 'MangoHud samples; frame count, duration and FPS are estimates unless per-frame logging was used.'
    if not include_samples:
        return {"kind": kind, "metrics": metrics_from_valid_frames(ft)}
    if cancelled is not None and cancelled():
        raise CancelledError
    if not for_plot:
        peaks = {label: max((v for v in vals if math.isfinite(v)), default=None)
                 for label, vals in sensors.items()}
    srt = sorted(ft)
    if cancelled is not None and cancelled():
        raise CancelledError
    frame_metrics = metrics_from_valid_frames(ft, srt)
    data = {"name": Path(path).name, "ft": ft, "kind": kind, "extra": extra,
            "stats": _display_stats(frame_metrics), "sensors": sensors}
    if for_plot:
        scale_sample = srt[int(len(ft) * 0.999)]
        del srt
        data.update(metrics=frame_metrics, scale_sample=scale_sample,
                    total_ms=frame_metrics["duration_s"] * 1000)
    else:
        data["sorted"] = srt
    extra.update(_sensor_summary(ft, frame_metrics, peaks, sensors.get("VRAM", ())))
    return data


def _sensor_summary(ft: Sequence[float], frame_metrics: dict,
                    peaks: dict, vram_samples: Sequence[float]) -> dict:
    """Peaks of the logged GPU sensors and how many stutters happened with VRAM near its peak."""
    out = {f"max {label}": f"{peak:.0f}" for label, peak in peaks.items() if peak is not None}
    vram_peak = peaks.get("VRAM")
    if vram_peak is not None and frame_metrics["stutters"]:
        threshold = 2 * frame_metrics["median_ms"]
        near = sum(1 for frame, vram in zip(ft, vram_samples)
                   if frame > threshold and math.isfinite(vram) and vram >= 0.95 * vram_peak)
        out["stutters at ≥95% observed VRAM peak (not capacity)"] = f"{near}/{frame_metrics['stutters']}"
    return out


def frame_stats(ft: List[float], s: Optional[List[float]] = None) -> List[tuple]:
    """[(label, value, higher_is_better|None, fmt)]; `s` = ft already sorted (optional)."""
    return _display_stats(metrics(ft, s))


def _display_stats(m: dict) -> List[tuple]:
    return [("Frames", m['frames'], None, "{:.0f}"),
            ("Duration (s)", m['duration_s'], None, "{:.1f}"),
            ("Average FPS", m['average_fps'], True, "{:.1f}"),
            ("1% low FPS", m['one_percent_low_fps'], True, "{:.1f}"),
            ("0.1% low FPS", m['point_one_percent_low_fps'], True, "{:.1f}"),
            ("Median frametime (ms)", m['median_ms'], False, "{:.2f}"),
            ("p99 frametime (ms)", m['p99_ms'], False, "{:.2f}"),
            ("p99.9 frametime (ms)", m['p999_ms'], False, "{:.2f}"),
            ("Max frametime (ms)", m['max_ms'], False, "{:.1f}"),
            ("Frametime σ (ms)", m['sigma_ms'], False, "{:.2f}"),
            ("Stutters (> 2× median)", m['stutters'], False, "{:.0f}"),
            ("Hitches (> 50 ms)", m['hitches'], False, "{:.0f}")]
