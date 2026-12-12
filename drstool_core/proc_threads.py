"""CPU statistics for one Linux process and its threads."""
import os
import time
from pathlib import Path


def _stat(path):
    # comm is in parentheses and can itself contain spaces and parentheses.
    text = path.read_text(encoding="utf-8", errors="replace")
    end = text.rindex(")")
    fields = text[end + 2:].split()
    return text[text.index("(") + 1:end], fields[0], int(fields[19]), int(fields[11]) + int(fields[12])


def snapshot(pid, proc_root=Path("/proc")):
    """Return process identity, monotonic timestamp and counters for live threads."""
    process = proc_root / str(pid)
    _, state, identity, _ = _stat(process / "stat")
    if state == "Z":
        raise ProcessLookupError(pid)
    threads = {}
    for task in (process / "task").iterdir():
        if task.name.isdecimal():
            try:
                name, state, start, ticks = _stat(task / "stat")
            except (FileNotFoundError, ProcessLookupError):
                continue
            if state != "Z":
                threads[int(task.name)] = (name, start, ticks)
    if _stat(process / "stat")[2] != identity:
        raise ProcessLookupError(pid)
    return identity, time.monotonic(), threads


def usage(previous, current):
    """Return (TID, name, CPU percent), where 100% is one logical CPU."""
    identity, before, old = previous
    new_identity, after, new = current
    if identity != new_identity:
        raise ProcessLookupError("PID was reused")
    elapsed_ticks = (after - before) * os.sysconf("SC_CLK_TCK")
    if elapsed_ticks <= 0:
        return []
    rows = [(tid, name, 100 * (ticks - old[tid][2]) / elapsed_ticks)
            for tid, (name, start, ticks) in new.items()
            if tid in old and old[tid][1] == start and ticks >= old[tid][2]]
    return sorted(rows, key=lambda row: (-row[2], row[0]))
