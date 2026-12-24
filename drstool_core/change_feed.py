"""What changed on this machine since the user last looked (no Qt).

Each source reports facts: "the driver is 615.71", "Cool Game last ran with GE-Proton10-1". compare()
holds them against $XDG_STATE_HOME/drstool/last_seen.json and keeps a list of open changes there until
the user has seen them.

Rules:
  * the first report of a source is its starting point and never a change;
  * a value that could not be read is unknown, not changed, and a game that is not found is not gone;
  * a change that is undone disappears by itself.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Mapping, Optional

from . import dll_ops, driver_advisor, game_info, game_links, modernize
from . import file_transactions as tx

SCHEMA = 1
DRIVER, RUNNER, DLL, BEHIND, STALE, UPDATE = KINDS = ("driver", "runner", "dll", "behind", "stale", "update")
# These report a state that is a problem as long as it is reported. The others report a value.
CONDITIONS = frozenset((DLL, BEHIND, STALE, UPDATE))


@dataclass(frozen=True)
class Fact:
    id: str                                   # stable: "runner:steam:42:last"
    kind: str
    subject: str                              # what the user knows it by
    value: str                                # "" = could not be read
    data: Mapping[str, object] = field(default_factory=dict)      # for the text and the fix button


@dataclass(frozen=True)
class Change:
    id: str
    kind: str
    subject: str
    old: str
    new: str
    noticed: float
    data: Mapping[str, object]


class NewerState(ValueError):
    """last_seen.json was written by a newer DRSTool; it is left alone."""


# ── sources ─────────────────────────────────────────────────────────────────

def driver_facts(version: str, profiles: Mapping[str, dict]) -> List[Fact]:
    """The driver, with the release notes that concern it or a saved profile."""
    found = {n["id"]: n["msg"] for n in driver_advisor.evaluate(version, general=True)}
    for p in profiles.values():
        if isinstance(p, dict):
            env, drs = (v if isinstance(v, dict) else {} for v in (p.get("env_vars"), p.get("settings")))
            found.update((n["id"], n["msg"]) for n in driver_advisor.evaluate(version, env, drs))
    return [Fact("driver", DRIVER, "NVIDIA", version, {"notes": list(found.values())})]


def runner_facts(games: Iterable, home: Optional[Path] = None,
                 cancelled: Callable[[], bool] = lambda: False) -> List[Fact]:
    """The build that last ran each game or, where no prefix records it, the one set in the launcher.
    The two have their own ids: a first start is not a change of version."""
    out = []
    for g in games:
        if cancelled():
            break
        try:
            last = game_info._prefix_proton_version(g.prefix) if g.prefix_manager == "Proton" else ""
            info = {} if last or g.launcher == "Steam" else game_info.runtime_info(g, home)
        except Exception:                     # noqa: BLE001 - one unreadable game config
            continue
        last = last or info.get("last_used", "")
        value = last or info.get("configured", "")
        if value:
            out.append(Fact(f"runner:{g.key}:{'last' if last else 'set'}", RUNNER, g.name, value, {"game": g.key}))
    return out


def dll_facts(hashes: Dict[str, list], root: Optional[Path] = None,
              cancelled: Callable[[], bool] = lambda: False) -> List[Fact]:
    """DLLs DRSTool put into games that something else replaced since. A DLL that is back to a content
    DRSTool installed or saved is no news. `hashes` {path: [size, mtime_ns, sha256]} is reused and
    updated, so a DLL is read once per version."""
    installed: Dict[str, tuple] = {}
    known: Dict[str, set] = {}
    for path in sorted((root or dll_ops.backup_root()).glob("*/*/manifest.json"), key=lambda p: p.parent.name):
        try:
            m = json.loads(path.read_text(encoding="utf-8"))
            entries = [e for e in m["entries"] if e.get("state") not in tx.NOT_WRITTEN and e.get("new_sha256")]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        for e in entries:
            target = str(e.get("target") or "")
            known.setdefault(target, set()).update(d for d in (e.get("old_sha256"), e["new_sha256"]) if d)
            installed[target] = (str(m.get("game_key") or ""), str(m.get("game") or ""))
    out, used = [], {}
    for target, (key, game) in installed.items():
        if cancelled():
            return []
        value = ""
        try:
            st = os.stat(target)
            stamp = [st.st_size, st.st_mtime_ns]
            cached = hashes.get(target)
            if not (isinstance(cached, list) and cached[:2] == stamp and len(cached) == 3):
                cached = [*stamp, tx.sha256(Path(target))]
            used[target] = cached
            value = cached[2]
        except OSError:
            pass                              # game removed, disk not mounted: unknown
        if value not in known[target]:
            out.append(Fact(f"dll:{target}", DLL, game, value, {"game": key, "file": target}))
    hashes.clear()
    hashes.update(used)
    return out


def behind_facts(links: Mapping[str, dict], fingerprints: Mapping[str, str]) -> List[Fact]:
    """Games that were written from an older version of their profile. `fingerprints` {profile: fp now}."""
    out = []
    for key, ln in links.items():
        prof = str(ln.get("profile") or "")
        fp = fingerprints.get(prof)
        if fp and ln.get("fp") and ln.get("applied_at") and ln["fp"] != fp and not game_links.is_live(ln):
            out.append(Fact(f"behind:{key}", BEHIND, str(ln.get("name") or key), fp, {"game": key, "profile": prof}))
    return out


def stale_facts(profiles: Mapping[str, dict]) -> List[Fact]:
    """Profiles with settings that current releases no longer read."""
    out = []
    for name, p in profiles.items():
        env = p.get("env_vars") if isinstance(p, dict) else None
        todo = modernize.steps(env) if isinstance(env, dict) else []
        if todo:
            out.append(Fact(f"stale:{name}", STALE, name, ",".join(sorted({s["code"] for s in todo})),
                            {"names": sorted({s["name"] for s in todo})}))
    return out


def update_facts(updates: Iterable) -> List[Fact]:
    """update_check.UpdateStore.pending()"""
    return [Fact(f"update:{u.id}", UPDATE, u.name, u.version,
                 {"installed": u.installed, "page": u.page, "url": u.url}) for u in updates]


# ── state ───────────────────────────────────────────────────────────────────

class ChangeFeed:
    def __init__(self, path: Optional[Path] = None):
        state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
        self.path = Path(path) if path else state / "drstool" / "last_seen.json"

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}                         # missing or damaged: start over with a new baseline
        data = data if isinstance(data, dict) else {}
        if isinstance(data.get("schema"), int) and data["schema"] > SCHEMA:
            raise NewerState(str(self.path))
        data["schema"] = SCHEMA
        for key, kind in (("known", list), ("hidden", list), ("seen", dict), ("open", dict), ("hashes", dict)):
            if not isinstance(data.get(key), kind):
                data[key] = kind()
        data["open"] = {i: c for i, c in data["open"].items() if isinstance(c, dict) and c.get("kind") in KINDS}
        return data

    def _change(self, fn) -> None:
        with tx.file_lock(self.path):
            data = self._read()
            before = json.dumps(data, sort_keys=True)
            fn(data)
            if json.dumps(data, sort_keys=True) != before or not self.path.exists():
                tx.atomic_write_json(self.path, data)

    def hashes(self) -> Dict[str, list]:
        return self._read()["hashes"]

    def compare(self, facts: Mapping[str, Iterable[Fact]], *, hashes: Optional[dict] = None,
                now: Optional[float] = None) -> None:
        """{kind: its facts}. A kind that is left out was not looked at and stays as it is."""
        now = time.time() if now is None else now

        def fn(data):
            for kind, found in facts.items():
                _compare_kind(data, kind, list(found), now)
            if hashes is not None:
                data["hashes"] = hashes
        self._change(fn)

    def changes(self) -> List[Change]:
        """Open changes of the kinds that are not hidden, newest first."""
        data = self._read()
        out = [Change(i, c["kind"], str(c.get("subject") or ""), str(c.get("old") or ""), str(c.get("new") or ""),
                      float(c.get("noticed") or 0), c.get("data") if isinstance(c.get("data"), dict) else {})
               for i, c in data["open"].items() if c["kind"] not in data["hidden"]]
        return sorted(out, key=lambda c: (-c.noticed, KINDS.index(c.kind), c.subject.casefold()))

    def seen(self, changes: Iterable[Change]) -> None:
        def fn(data):
            for c in changes:
                if (data["open"].get(c.id) or {}).get("new") == c.new:       # not changed again meanwhile
                    data["seen"][c.id] = c.new
                    del data["open"][c.id]
        self._change(fn)

    def hidden(self) -> List[str]:
        return [k for k in KINDS if k in self._read()["hidden"]]

    def hide(self, kind: str, on: bool = True) -> None:
        def fn(data):
            data["hidden"] = [k for k in data["hidden"] if k != kind] + ([kind] if on else [])
        self._change(fn)


def _compare_kind(data: dict, kind: str, found: List[Fact], now: float) -> None:
    seen, opened = data["seen"], data["open"]
    first = kind not in data["known"]
    if first:
        data["known"].append(kind)
    for f in found:
        if not f.value:
            continue
        before = seen.get(f.id)
        if first or (before is None and kind not in CONDITIONS):
            seen[f.id] = f.value              # a new game is not a changed game
        elif before == f.value:
            opened.pop(f.id, None)
        else:
            old = opened.get(f.id) or {}
            opened[f.id] = {"kind": kind, "subject": f.subject, "old": before or "", "new": f.value,
                            "noticed": old["noticed"] if old.get("new") == f.value and "noticed" in old else now,
                            "data": dict(f.data)}
    if kind in CONDITIONS:                    # what is no longer reported is over
        reported = {f.id for f in found}
        for store in (seen, opened):
            for i in [i for i in store if i.startswith(kind + ":") and i not in reported]:
                del store[i]
