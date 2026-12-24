"""Shared Qt-free MangoHud and FLM capture parsing.

The analyzer GUI imports the same implementation as recorded CLI sessions.
"""

import csv
import hashlib
import io
import itertools
import math
import os
import stat as stat_module
from array import array
from concurrent.futures import CancelledError
from contextlib import contextmanager
from dataclasses import replace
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


def _prefix_digest(fh, size: int) -> bytes:
    """Fingerprint the actual bytes, not just the length/inode of a mutable log."""
    fh.seek(0)
    h = hashlib.blake2b(digest_size=16)
    remaining = size
    while remaining:
        chunk = fh.read(min(remaining, 1024 * 1024))
        if not chunk:
            raise ValueError("capture changed while checking its previous content")
        h.update(chunk)
        remaining -= len(chunk)
    return h.digest()


def capture_state(path) -> Optional[tuple]:
    """File identity, size, mtime and prefix content at session launch."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as fh:
            st = os.fstat(fh.fileno())
            if not stat_module.S_ISREG(st.st_mode):
                return None
            digest = _prefix_digest(fh, st.st_size)
            return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, digest
    except (OSError, ValueError):
        return None


def _complete_session_metrics(path, fh):
    fh.seek(0)
    lines = (ln.decode("utf-8", "replace") for ln in fh if ln.endswith(b"\n"))
    head = [ln.rstrip("\r\n") for ln in itertools.islice(lines, 12)]
    data = _parse_frametimes(path, head, lines, include_samples=False)
    return data["kind"], data["metrics"]


def load_session_metrics(path: str, before: Optional[tuple]) -> tuple[str, dict]:
    """Use only appended rows if the old prefix is byte-for-byte unchanged.

    New FLM captures carry a process-launch ID in each row, so a new launch
    rewriting the same path is distinguishable even with identical timings.
    Legacy logs with a byte-identical prefix cannot prove rewrite vs append.
    """
    try:
        stream = open(path, "rb")
    except FileNotFoundError as exc:
        raise ValueError("capture file does not exist") from exc
    with stream as fh:
        stat = os.fstat(fh.fileno())
        after = stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns
        same_file = before is not None and before[:2] == after[:2]
        same_prefix = (same_file and len(before) >= 5 and 0 < before[2] <= after[2]
                       and _prefix_digest(fh, before[2]) == before[4])
        if same_prefix and before[2] == after[2]:
            raise ValueError("capture did not change during the recorded session")
        if same_file and not before[2] and not after[2]:
            raise ValueError("capture did not change during the recorded session")
        if not same_prefix:
            return _complete_session_metrics(path, fh)
        fh.seek(0)
        raw_head = list(itertools.islice(fh, 12))
        head = [ln.decode("utf-8", "replace").rstrip("\r\n") for ln in raw_head]
        idx = _capture_header(head)[0]
        if sum(map(len, raw_head[:idx + 1])) > before[2]:
            return _complete_session_metrics(path, fh)
        fh.seek(before[2] - 1)
        if fh.read(1) != b"\n":
            fh.readline()
        new = fh.read(max(0, after[2] - fh.tell()))
    new = new[:new.rfind(b"\n") + 1]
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
        try:
            candidate = [x.strip().lower() for x in next(csv.reader([ln]))]
        except csv.Error:              # an over-long field: not a header line
            continue
        if candidate and candidate[0] == "flip_ns" and "interval_ns" in candidate:
            return i, "flm", candidate
        if "frametime" in candidate:
            return i, "mangohud", candidate
    raise ValueError("not a MangoHud log (no 'frametime' column) or an FLM_CSV file")


def _csv_rows(body):
    try:
        yield from csv.reader(body)
    except csv.Error as ex:            # callers handle ValueError for every unreadable capture
        raise ValueError(f"malformed CSV: {ex}") from ex


def _capture_rows(body, column: int, divisor: float, *, event_index=-1, on_event=None):
    count = 0
    for row in _csv_rows(body):
        if event_index >= 0 and len(row) > event_index and row[event_index] != "frame":
            if on_event is not None:
                on_event(row)
            continue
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
    """Read duration/FPS and FLM quality without allocating frame samples."""
    with _read_capture(path) as (head, rest):
        hdr, kind, cols = _capture_header(head)
        body = itertools.chain(head[hdr + 1:], rest)
        event_i = cols.index("event") if kind == "flm" and "event" in cols else -1
        count = submitted = 0
        discontinuous = False
        sources, sessions = set(), set()
        indices = {name: i for i, name in enumerate(cols)}

        def val(row, name, default=""):
            index = indices.get(name, -1)
            return row[index].strip() if 0 <= index < len(row) else default

        def identity(row):
            if source := val(row, "source"):
                sources.add(source)
            if session := val(row, "session_id"):
                sessions.add(session)

        def on_event(row):
            nonlocal submitted, discontinuous
            identity(row)
            if val(row, "event") == "summary":
                try:
                    submitted += max(0, int(val(row, "slot")))
                except ValueError:
                    discontinuous = True
            else:
                discontinuous = True

        rows = (_capture_rows(body, cols.index("interval_ns"), 1e6,
                              event_index=event_i, on_event=on_event) if kind == "flm"
                else _capture_rows(body, cols.index("frametime"), 1.0))

        def frames():
            nonlocal count
            for frame, row in rows:
                count += 1
                if event_i >= 0:
                    identity(row)
                yield frame

        total = math.fsum(frames())
        timing = run_timing(count, total)
        if event_i >= 0:
            warning = (discontinuous or not submitted or not 0.90 <= count / submitted <= 1
                       or len(sources) != 1 or len(sessions) != 1)
            timing = replace(timing, quality_warning=(f"{Path(path).name}: FLM measurement incomplete or discontinuous"
                             if warning else ""), measurement_source=",".join(sorted(sources)))
        return kind, timing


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
            # Column names as written by MangoHud's src/logging.cpp; older versions have fewer of them.
            sensor_columns = (("GPU load %", "gpu_load"), ("VRAM", "gpu_vram_used"), ("GPU temp °C", "gpu_temp"),
                              ("CPU load %", "cpu_load"), ("GPU clock MHz", "gpu_core_clock"),
                              ("GPU power W", "gpu_power"))
            sx = {label: cols.index(column) for label, column in sensor_columns if column in cols}
        sensors = {lab: array("d") if for_plot else [] for lab in sx
                   if not for_plot or lab in ("VRAM", "GPU load %")}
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
        indices = {name: i for i, name in enumerate(cols)}
        event_i = indices.get("event", -1)
        quality = dict(valid_intervals=0, long_gaps=0, gap_ms=0.0, discontinuities=0,
                       immediate=0, dropped=0, held_frames=0, wait_ms=0.0,
                       estimated_generated=0, estimated_unknown=0, unknown_origin=0, verified_generated=0,
                       sources=[], session_ids=[], submitted=0, summary_rows=0)
        sources, sessions = set(), set()
        hit = 0

        def val(row, name, default=""):
            i = indices.get(name, -1)
            return row[i].strip() if 0 <= i < len(row) else default

        def number(row, name):
            try:
                v = float(val(row, name))
                return max(0.0, v) if math.isfinite(v) else 0.0
            except ValueError:
                return 0.0

        def identity(row):
            if source := val(row, "source"):
                sources.add(source)
            if session := val(row, "session_id"):
                sessions.add(session)

        def on_event(row):
            identity(row)
            event = val(row, "event")
            if event == "summary":
                quality["submitted"] += int(number(row, "slot"))
                quality["summary_rows"] += 1
                return
            if event == "loss_total":
                quality["dropped"] += int(number(row, "lost"))
                return
            quality["discontinuities"] += 1
            if event == "long_gap":
                quality["long_gaps"] += 1
                quality["gap_ms"] += number(row, "interval_ns") / 1e6
            elif event == "immediate":
                quality["immediate"] += 1

        for v, row in _capture_rows(body, ix, 1e6, event_index=event_i, on_event=on_event):
            ft.append(v)
            hit += val(row, "is_hitch") == "1"
            if event_i >= 0:
                identity(row)
                quality["valid_intervals"] += 1
                quality["estimated_generated"] += val(row, "estimated_fake") == "1"
                quality["estimated_unknown"] += val(row, "estimated_fake") not in ("0", "1")
                # Individual origin is unknown, even when the multiplier is configured.
                quality["unknown_origin"] += val(row, "is_fake") not in ("0", "1")
                quality["verified_generated"] += val(row, "is_fake") == "1"
                quality["held_frames"] += val(row, "held") == "1"
                quality["wait_ms"] += number(row, "wait_ns") / 1e6
        extra["FLM hitches"] = hit
        if event_i >= 0:
            quality["sources"] = sorted(sources)
            quality["session_ids"] = sorted(sessions)
            quality["intervals_per_submission"] = (quality["valid_intervals"] / quality["submitted"]
                if quality["submitted"] and quality["valid_intervals"] <= quality["submitted"] else None)
            coverage = quality["intervals_per_submission"]
            quality["incomplete"] = (quality["discontinuities"] > 0 or quality["dropped"] > 0
                                     or coverage is None or coverage < 0.90
                                     or len(sources) != 1 or len(sessions) != 1)
            extra.update({"FLM measurement source": ", ".join(quality["sources"]) or "unknown",
                          "FLM valid intervals": quality["valid_intervals"],
                          "FLM long gaps": quality["long_gaps"],
                          "FLM gap duration (ms)": round(quality["gap_ms"], 2),
                          "FLM discontinuities": quality["discontinuities"],
                          "FLM immediately completed waits": quality["immediate"],
                          "FLM dropped submissions/records": quality["dropped"],
                          "FLM held frames": quality["held_frames"],
                          "FLM estimated generated frames": quality["estimated_generated"],
                          "FLM frames of unknown origin": quality["unknown_origin"]})
            if quality["intervals_per_submission"] is not None:
                extra["FLM intervals / submissions"] = f'{quality["intervals_per_submission"]:.1%}'
            if len(sessions) > 1:
                extra["FLM mixed sessions"] = len(sessions)
            if quality["incomplete"]:
                extra["FLM measurement quality"] = "incomplete or discontinuous; do not treat as a controlled benchmark"
        else:
            extra["FLM measurement semantics"] = "Legacy capture; generated-frame flags are estimates."
    if kind == 'mangohud':
        extra['Capture semantics'] = 'MangoHud samples; frame count, duration and FPS are estimates unless per-frame logging was used.'
    if not include_samples:
        result = metrics_from_valid_frames(ft)
        if kind == "flm" and event_i >= 0:
            result["flm_quality"] = quality
        return {"kind": kind, "metrics": result}
    if cancelled is not None and cancelled():
        raise CancelledError
    if not for_plot:
        peaks = {label: max((v for v in vals if math.isfinite(v)), default=None)
                 for label, vals in sensors.items()}
    srt = sorted(ft)
    if cancelled is not None and cancelled():
        raise CancelledError
    frame_metrics = metrics_from_valid_frames(ft, srt)
    if kind == "flm" and event_i >= 0:
        frame_metrics["flm_quality"] = quality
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
    out = {f"max {label}": f"{peak:.0f}" for label, peak in peaks.items()
           if peak}                    # MangoHud logs 0 for a sensor it cannot read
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
