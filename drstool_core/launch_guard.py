"""Safe launch (``--guard``): a profile that crashes a game at start must not lock the user out.

``decide()`` is a pure function of the recorded sessions. Two fast crashes in a row with the same
settings make the next start use the last settings that worked, or none at all. Trying again takes
a changed profile (or the button on the game card). Qt-free.
"""
from __future__ import annotations

import hashlib
import json
import signal
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from .session_recorder import _write_private, sessions_path

FAST_SECONDS = 60.0                     # a crash later than this is not a crash "at start"
GOOD_SECONDS = 300.0                    # played this long and closed normally = these settings work
CRASHES = 2
SKIP_ENV = "DRSTOOL_NO_GUARD"           # "1": start normally, without looking at the past
MODE_ENV = "DRSTOOL_GUARD"              # set for a game that was started with other settings

PROFILE, KNOWN_GOOD, BARE = "profile", "known-good", "bare"
# Somebody ended the game (a window's close button gives a normal exit).
_ENDED = {signal.SIGHUP, signal.SIGINT, signal.SIGKILL, signal.SIGTERM}
_ENDED_CODES = {128 + s for s in _ENDED}


def _seconds(entry: dict) -> Optional[float]:
    try:
        return max(0.0, float(entry["ended_at"]) - float(entry["started_at"]))
    except (KeyError, TypeError, ValueError):
        return None


def is_fast_crash(entry: dict) -> bool:
    if entry.get("termination_requested"):
        return False
    status, seconds = entry.get("status"), _seconds(entry)
    if status == "launch_failed":
        return True
    if seconds is None or seconds >= FAST_SECONDS:
        return False
    return (status == "signaled" and entry.get("signal") not in _ENDED
            or status == "nonzero_exit" and entry.get("exit_code") not in _ENDED_CODES)


def is_good(entry: dict) -> bool:
    seconds = _seconds(entry)
    return entry.get("status") == "completed" and seconds is not None and seconds >= GOOD_SECONDS


def _mode(entry: dict) -> str:
    return (entry.get("guard") or {}).get("mode", PROFILE)


def _wanted(entry: dict) -> str:
    """Fingerprint of the settings the user asked for, whatever was used in the end."""
    return (entry.get("guard") or {}).get("wanted_fp") or entry.get("profile_fp") or ""


def _streak(history: list, mode: str) -> int:
    """Fast crashes in a row in this mode, newest first; starts in another mode do not count."""
    n = 0
    for entry in history:
        if _mode(entry) != mode:
            continue
        if not is_fast_crash(entry):
            break
        n += 1
    return n


@dataclass(frozen=True)
class Decision:
    mode: str = PROFILE
    crashes: int = 0                    # fast crashes in a row with the wanted settings

    @property
    def active(self) -> bool:
        return self.mode != PROFILE


def decide(history: Iterable[dict], fp: str, *, known_fp: str = "", since: float = 0.0) -> Decision:
    """How to start the game now.

    `history` = its sessions, newest first; `fp` = fingerprint of the wanted settings; `known_fp`
    = that of the last working copy ("" = none); `since` = when the user asked for a new attempt."""
    same = []
    for entry in history:
        if entry.get("status") in ("starting", "running"):
            continue
        if _wanted(entry) != fp or (entry.get("started_at") or 0) <= since:
            break                       # another version of the profile was used in between
        same.append(entry)
    crashes = _streak(same, PROFILE)
    if crashes < CRASHES:
        return Decision(PROFILE, crashes)
    # The copy is of no use when it holds the very settings that crash now, or crashes itself.
    if known_fp and known_fp != fp and _streak(same, KNOWN_GOOD) < CRASHES:
        return Decision(KNOWN_GOOD, crashes)
    return Decision(BARE, crashes)


def current(history: list, base_fp: str, *, known_fp: str = "", since: float = 0.0) -> Decision:
    """The state for the game card. `base_fp` is the saved profile alone; what the launch line adds
    to it is known from the last guarded start."""
    last = next((e for e in history if e.get("guard")), None)
    if last is None:
        return Decision()
    guard = last["guard"]
    fp = guard.get("wanted_fp", "") if guard.get("base_fp") == base_fp else base_fp
    return decide(history, fp, known_fp=known_fp, since=since)


# ── the last working settings ───────────────────────────────────────────────

class KnownGood:
    """One private file per game: a copy of the settings, which the session record never holds."""

    def __init__(self, directory: Optional[Path] = None):
        self.directory = Path(directory) if directory is not None else sessions_path().parent / "known-good"

    def _path(self, game_key: str) -> Path:
        return self.directory / f"{hashlib.sha256(game_key.encode()).hexdigest()[:32]}.json"

    def load(self, game_key: str) -> Optional[dict]:
        """{"fp", "name", "profile", "env", "saved_at"} or None (also for an unreadable file)."""
        path = self._path(game_key)
        try:
            if path.is_symlink():
                return None
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if (not isinstance(doc, dict) or doc.get("game_key") != game_key or not isinstance(doc.get("profile"), dict)
                or not isinstance(doc.get("env"), dict) or not isinstance(doc.get("fp"), str)):
            return None
        return doc

    def save(self, game_key: str, *, fp: str, name: str, profile: dict, env: dict, saved_at: float) -> None:
        _write_private(self._path(game_key), {"version": 1, "game_key": game_key, "fp": fp, "name": name,
                                              "profile": profile, "env": dict(env), "saved_at": saved_at})
