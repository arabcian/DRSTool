"""The editor's unsaved state on disk, so that a crash, a logout or closing without a profile does
not lose it. One draft per user; the first DRSTool process that asks for it owns it."""
from __future__ import annotations

import fcntl
import json
import os
import time
from pathlib import Path

ENABLED = True                              # the tests switch it off: they open many windows in one home
_owned: dict[Path, int] = {}                # draft file -> descriptor that holds the lock


def path() -> Path:
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return state / "drstool" / "draft.json"


def _own(p: Path) -> bool:
    """The lock lives as long as the process, so a crash releases it by itself."""
    if p in _owned:
        return True
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p.with_suffix(".lock"), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return False                        # another window is open and keeps its own draft there
    _owned[p] = fd
    return True


def release() -> None:
    """Let the next process have it."""
    fd = _owned.pop(path(), None)
    if fd is not None:
        os.close(fd)


def load() -> dict | None:
    if not ENABLED:
        return None
    try:
        p = path()
        d = json.loads(p.read_text(encoding="utf-8")) if _own(p) else None
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and isinstance(d.get("state"), dict) else None


def save(profile: str | None, state: dict, paused: list) -> None:
    if not ENABLED:
        return
    p = path()
    try:
        if not _own(p):
            return
        tmp = p.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"profile": profile, "state": state, "paused": paused, "time": time.time()}, f)
        os.replace(tmp, p)                  # no fsync: this runs while the user edits
    except OSError:
        pass


def clear() -> None:
    if not ENABLED:
        return
    p = path()
    try:
        if _own(p):
            p.unlink(missing_ok=True)
    except OSError:
        pass
