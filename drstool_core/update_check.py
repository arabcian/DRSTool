"""Which installed components have a newer release (no Qt).

The caller lists the components that are installed here and how to ask for their newest release.
This module runs the questions, compares, and remembers in $XDG_STATE_HOME/drstool/updates.json
when it last asked, what was found, which versions were announced and which ones the user skips.
Nothing is downloaded, and nothing here runs unless the user switched the check on.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence

from . import net
from .file_transactions import atomic_write_json, file_lock
from .version import VERSION

OFF, WEEKLY, MANUAL = MODES = ("off", "weekly", "manual")
WEEK = 7 * 86400
RETRY = 86400                                 # after a check in which every source failed
APP_ID = "app:drstool"
_APP_API = "https://api.github.com/repos/arabcian/DRSTool/releases/latest"


@dataclass(frozen=True)
class Release:
    version: str
    url: str = ""


@dataclass
class Component:
    id: str                                   # stable, e.g. "tool:GE-Proton"
    name: str
    installed: Sequence[str]
    fetch: Callable[[], Optional[Release]]    # newest release; None = there is none
    is_newer: Callable[[str, Sequence[str]], bool]
    page: str = ""                            # tool page that installs it


@dataclass
class Update:
    id: str
    name: str
    version: str
    installed: str = ""
    url: str = ""
    page: str = ""


@dataclass
class Result:
    updates: List[Update] = field(default_factory=list)
    asked: int = 0
    failed: List[str] = field(default_factory=list)


def version_key(text: str) -> tuple:
    """'v2026.12.24.1' -> (2026, 12, 24, 1); () when it does not start with a number."""
    m = re.match(r"v?(\d+(?:\.\d+)*)", str(text or "").strip())
    if not m:
        return ()
    parts = [int(p) for p in m.group(1).split(".")]
    while len(parts) > 1 and parts[-1] == 0:                # 310.5 is 310.5.0
        parts.pop()
    return tuple(parts)


def newer_number(latest: str, installed: Sequence[str]) -> bool:
    """`latest` is above every installed version. Unknown versions never count as old."""
    new, have = version_key(latest), [version_key(v) for v in installed]
    return bool(new and have and all(have) and new > max(have))


def not_installed(latest: str, installed: Sequence[str]) -> bool:
    """For builds whose names carry no order (GE-Proton10-1, CI run numbers)."""
    return bool(latest) and latest not in installed


def app_component(version: str = VERSION) -> Component:
    def fetch():
        try:
            with net.open_url(_APP_API, timeout=20, accept="application/vnd.github+json") as r:
                data = json.loads(r.read(4 << 20).decode("utf-8", "replace"))
        except urllib.error.HTTPError as ex:
            if ex.code == 404:                # no release published yet
                return None
            raise
        tag, url = data.get("tag_name"), str(data.get("html_url") or "")
        return Release(str(tag).lstrip("v"), url if url.startswith("https://github.com/") else "") if tag else None
    return Component(APP_ID, "DRSTool", [version], fetch, newer_number)


def check(components: Iterable[Component], cancelled: Callable[[], bool] = lambda: False) -> Result:
    """Ask every source once. A source that fails is noted and never stops the others."""
    out = Result()
    for c in components:
        if cancelled():
            break
        out.asked += 1
        try:
            latest = c.fetch()
            if latest is not None and c.is_newer(latest.version, c.installed):
                shown = max(c.installed, key=version_key, default="")
                out.updates.append(Update(c.id, c.name, latest.version, shown, latest.url, c.page))
        except Exception as ex:               # noqa: BLE001 - offline, rate limit, changed answer …
            out.failed.append(f"{c.name}: {ex}")
    return out


class UpdateStore:
    def __init__(self, path: Optional[Path] = None):
        state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
        self.path = Path(path) if path else state / "drstool" / "updates.json"

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data = data if isinstance(data, dict) else {}
        for key in ("announced", "skipped"):
            if not isinstance(data.get(key), dict):
                data[key] = {}
        if not isinstance(data.get("found"), list):
            data["found"] = []
        return data

    def _change(self, fn) -> None:
        with file_lock(self.path):
            data = self._read()
            fn(data)
            atomic_write_json(self.path, data)

    def due(self, mode: str, now: Optional[float] = None) -> bool:
        """Only the weekly mode ever asks by itself."""
        if mode != WEEKLY:
            return False
        now, data = time.time() if now is None else now, self._read()

        def passed(key, wait):
            last = data.get(key)
            # A time in the future means that the clock was set back.
            return not isinstance(last, (int, float)) or not 0 <= now - last < wait
        return passed("checked_at", WEEK) and passed("tried_at", RETRY)

    def save(self, result: Result, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        failed_all = bool(result.asked) and len(result.failed) >= result.asked

        def fn(data):
            data["tried_at"] = now
            if not failed_all:
                data["checked_at"] = now
                data["found"] = [vars(u) for u in result.updates]
        self._change(fn)

    def pending(self) -> List[Update]:
        """Found updates the user has not skipped."""
        data, out = self._read(), []
        for item in data["found"]:
            try:
                u = Update(**{k: str(v) for k, v in item.items()})
            except (TypeError, AttributeError):
                continue
            if u.id == APP_ID and not newer_number(u.version, [VERSION]):
                continue                      # DRSTool itself was updated since
            if data["skipped"].get(u.id) != u.version:
                out.append(u)
        return out

    def announce(self) -> List[Update]:
        """Pending updates that were not announced before; from now on they were."""
        data = self._read()
        fresh = [u for u in self.pending() if data["announced"].get(u.id) != u.version]
        if fresh:
            self._change(lambda d: d["announced"].update({u.id: u.version for u in fresh}))
        return fresh

    def skip(self, update: Update) -> None:
        self._change(lambda d: d["skipped"].update({update.id: update.version}))

    def installed(self, versions: Dict[str, str]) -> None:
        """{component id: version} was just installed: it is no news any more."""
        if any(versions.get(u.id) == u.version for u in self.pending()):
            self._change(lambda d: d.update(found=[f for f in d["found"]
                                                   if versions.get(f.get("id")) != f.get("version")]))
