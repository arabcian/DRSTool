"""After Play: did the settings written to the game reach its process? Qt-free, read-only.

``watch()`` finds the process of one game, compares its environment with the profile that was
written to it and looks at the libraries it loaded. A game that is not found, or cannot be read,
is "unverified"; that is never reported as a setting that did not arrive.
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Set

from . import live_process
from .launch_guard import MODE_ENV
from .live_process import PROC, mapped_components, read_proc_environ, read_proc_modules
from .provenance import inspect_environment
from .run_target import KEY_ENV

TIMEOUT, INTERVAL, STABLE, DLL_WAIT = 180.0, 2.0, 3, 15.0

# Started on the way to the game with the same environment; the game itself is a child of these.
_WRAPPERS = re.compile(
    r"python[\d.]*|bash|sh|dash|zsh|env|wine(64)?(-staging|-preloader|64-preloader)?|proton|umu-run|gamescope(-wl|reaper)?|"
    r"mangohud|gamemoderun|game-performance|srt-.*|pv-.*|bwrap|_v2-entry-point|steam|steam-launch-wrapper|steam-runtime-.*|"
    r"fossilize_replay|lutris(-wrapper)?|heroic|legendary|gogdl|nile|drstool|flatpak|systemd-.*|setsid|nice|ionice|taskset|strace")
# Launchers and Proton add their own entries to these: ours only has to be among them.
_LISTS = {"WINEDLLOVERRIDES": ";", "LD_PRELOAD": ":", "LD_LIBRARY_PATH": ":", "PATH": ":", "VK_INSTANCE_LAYERS": ":",
          "VK_ADD_LAYER_PATH": ":", "VK_LAYER_PATH": ":", "VKD3D_CONFIG": ",", "WINEDEBUG": ","}


@dataclass
class Check:
    status: str                                       # ok | problem | unverified
    reason: str = ""                                  # unverified: not-found | unreadable | guarded | cancelled
    pid: int = 0
    reached: List[str] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)
    changed: List[str] = field(default_factory=list)
    components: Optional[List[str]] = None            # None = the loaded libraries are unknown
    no_nvapi: bool = False                            # DRS settings arrived, but no NVAPI library is loaded

    def summary(self) -> dict:
        """What the game card remembers. Names only, no values."""
        return {"status": self.status, "reason": self.reason, "reached": len(self.reached),
                "missing": self.missing[:20], "changed": self.changed[:20], "no_nvapi": self.no_nvapi}


# ── comparing ───────────────────────────────────────────────────────────────

def _arrived(key: str, want: str, got: str) -> bool:
    if want == got or "$" in want or want.startswith("~"):      # expanded by the launcher's shell
        return True
    sep = _LISTS.get(key)
    if not sep:
        return False
    if key == "LD_PRELOAD":
        want, got = want.replace(" ", ":"), got.replace(" ", ":")
    return {x for x in want.split(sep) if x} <= set(got.split(sep))


def compare(expected: Mapping[str, str], observed: Mapping[str, str]) -> Check:
    out = Check("ok")
    for row in inspect_environment(expected, observed):
        key, want = row["key"], str(expected[row["key"]])
        if row["status"] == "absent":
            (out.missing if want else out.reached).append(key)
        elif row["status"] == "overridden" and not _arrived(key, want, str(observed[key])):
            out.changed.append(key)
        else:
            out.reached.append(key)
    if out.missing or out.changed:
        out.status = "problem"
    return out


# ── finding the process ─────────────────────────────────────────────────────

def pids(proc: str = PROC) -> Set[int]:
    try:
        return {int(n) for n in os.listdir(proc) if n.isdigit()}
    except OSError:
        return set()


def _same_path(a: str, b: Path) -> bool:
    return bool(a) and os.path.realpath(a) == os.path.realpath(b)


def _in_folders(argv: Sequence[str], exe: str, folders: Sequence[Path]) -> bool:
    paths = [exe]
    if argv:
        paths.append(re.sub(r"^[A-Za-z]:", "", argv[0]).replace("\\", "/"))
    return any(p == str(f) or p.startswith(f"{f}/") for f in folders for p in paths if p and str(f) != "/")


def match_rank(key: str, env: Mapping[str, str], argv: Sequence[str], exe: str, *,
               prefix: Optional[Path] = None, folders: Sequence[Path] = ()) -> int:
    """How surely a process belongs to the game: 5 (our own mark) … 1 (its folder), 0 = it does not."""
    mark = env.get(KEY_ENV)
    if mark:
        return 5 if mark == key else 0
    kind, _, ident = key.partition(":")
    if kind == "steam":
        ids = {env.get("SteamAppId"), env.get("SteamGameId")} - {None, "", "0"}
        if ids:
            return 4 if ident in ids else 0
    if kind == "heroic" and env.get("HEROIC_APP_NAME"):
        return 3 if env["HEROIC_APP_NAME"] == ident else 0
    inside = _in_folders(argv, exe, folders)
    if prefix is not None:
        compat = env.get("STEAM_COMPAT_DATA_PATH")
        if _same_path(env.get("WINEPREFIX", ""), prefix) or (compat and _same_path(f"{compat}/pfx", prefix)):
            return 2 if inside or not folders else 1        # a prefix can hold more than one game
    return 1 if inside else 0


@dataclass(frozen=True)
class Found:
    pid: int
    rank: int
    rss: int
    env: Optional[Mapping[str, str]]                  # None = the environment cannot be read


def find_process(key: str, *, prefix: Optional[Path] = None, folders: Sequence[Path] = (),
                 ignore: Set[int] = frozenset(), proc: str = PROC) -> Optional[Found]:
    """The game's process: the surest match, then a Windows program, then the one using most memory."""
    best, best_order, uid = None, None, os.getuid()
    for pid in pids(proc) - ignore - {os.getpid()}:
        base = f"{proc}/{pid}"
        try:
            if os.stat(base).st_uid != uid:
                continue
            with open(f"{base}/cmdline", "rb") as f:
                argv = f.read().rstrip(b"\0").decode("utf-8", "replace").split("\0")
            with open(f"{base}/statm") as f:
                rss = int(f.read().split()[1])
        except (OSError, ValueError, IndexError):
            continue
        name = re.split(r"[/\\]", argv[0])[-1].lower()
        if not name or _WRAPPERS.fullmatch(name) or any(n in name for n in live_process._WINE_NOISE):
            continue
        try:
            exe = os.readlink(f"{base}/exe")
        except OSError:
            exe = ""
        env: Optional[Dict[str, str]]
        try:
            env = read_proc_environ(pid, proc)
        except OSError:
            env = None
        rank = match_rank(key, env or {}, argv, exe, prefix=prefix, folders=folders)
        order = (rank, name.endswith(".exe"), rss)
        if rank and (best_order is None or order > best_order):
            best, best_order = Found(pid, rank, rss, env), order
    return best


# ── the whole check ─────────────────────────────────────────────────────────

def watch(key: str, expected: Mapping[str, str], *, prefix: Optional[Path] = None, folders: Sequence[Path] = (),
          ignore: Set[int] = frozenset(), proc: str = PROC, timeout: float = TIMEOUT, interval: float = INTERVAL,
          stable: int = STABLE, dll_wait: float = DLL_WAIT, cancelled: Callable[[], bool] = lambda: False,
          clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> Check:
    """Wait for the game and check it. `ignore` = processes that ran before Play."""
    end, last, seen = clock() + timeout, None, 0
    while True:
        if cancelled():
            return Check("unverified", "cancelled")
        found = find_process(key, prefix=prefix, folders=folders, ignore=ignore, proc=proc)
        if found is not None:
            seen = seen + 1 if last is not None and last.pid == found.pid else 1
            last = found
            if seen >= stable:
                break
        if clock() >= end:
            break
        sleep(interval)
    if last is None:
        return Check("unverified", "not-found")
    if last.env is None:
        return Check("unverified", "unreadable", last.pid)
    if last.env.get(MODE_ENV):
        return Check("unverified", "guarded", last.pid)  # safe launch replaced the settings on purpose
    result = compare(expected, last.env)
    result.pid = last.pid
    until = clock() + dll_wait                       # the game loads its graphics libraries a little later
    while clock() < until and not cancelled():
        sleep(min(interval, dll_wait))
    try:
        labels = [label for label, _path in mapped_components(read_proc_modules(last.pid, proc))]
    except OSError:
        return result                                # closed meanwhile: the environment is still valid
    result.components = list(dict.fromkeys(labels))
    # Only a hint: the game may load NVAPI later, or have no use for it.
    result.no_nvapi = "DXVK_NVAPI_DRS_SETTINGS" in result.reached and "dxvk-nvapi" not in result.components
    return result
