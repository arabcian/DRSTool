"""OptiScaler through Proton: can a game use it, and what stands in the way. Qt-free, read-only.

Proton-GE and Proton-CachyOS download and inject OptiScaler themselves when PROTON_USE_OPTISCALER
is set; no file in the game folder changes. DRSTool only sets the variable. OptiScaler puts its own
DLL into the game, so it is never offered for a game with anti-cheat.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, List, Mapping, Optional

from . import runner_migration

SOURCE = "https://github.com/optiscaler/OptiScaler"
USE, NAME = "PROTON_USE_OPTISCALER", "PROTON_OPTISCALER_NAME"
PROXIES = ("dxgi.dll", "d3d12.dll", "dbghelp.dll")      # what Proton can inject it as; first = default
_MAX_FILE = 4 << 20

# Reasons. BLOCKING ones rule it out, the others are only shown: a variable that the build does not
# read does nothing, and where a build keeps its OptiScaler code can change.
ANTI_CHEAT, INSTALLED, NOT_PROTON = BLOCKING = ("anti-cheat", "installed", "not-proton")
NOT_MENTIONED, BUILD_UNKNOWN, SCAN_INCOMPLETE, STREAMLINE = "not-mentioned", "build-unknown", "scan-incomplete", "streamline"


@dataclass
class Status:
    enabled: bool = False                       # the variable is on in the profile
    build: str = ""                             # the Proton build that was looked at
    reasons: List[str] = field(default_factory=list)
    anti_cheat: List[str] = field(default_factory=list)
    folders: List[str] = field(default_factory=list)    # where a manual installation was found
    name: str = ""                              # value for NAME when the default is taken, else ""

    @property
    def blocked(self) -> bool:
        return any(r in BLOCKING for r in self.reasons)


def supports(build: Path) -> Optional[bool]:
    """Does this Proton build read the variable? Its own scripts are searched; None = unreadable."""
    try:
        scripts = [build / "proton", *sorted((build / "protonfixes").rglob("*.py"))[:200]]
        texts = [p for p in scripts if p.is_file() and p.stat().st_size <= _MAX_FILE]
        if build / "proton" not in texts:
            return None
        return any(USE.encode() in p.read_bytes() for p in texts)
    except OSError:
        return None


def find_build(launcher: str, name: str, home: Optional[Path] = None) -> Optional[runner_migration.Build]:
    """The installed build a launcher calls `name`."""
    if not name:
        return None
    for kind, root in runner_migration.launcher_roots(home):
        if kind == launcher:
            for build in runner_migration.installed_builds(launcher, root, home):
                if name in (build.name, build.path.name):
                    return build
    return None


def _on(value) -> bool:
    return str(value or "").strip().lower() not in ("", "0", "false", "off", "no")


def _free_name(folders: Iterable[Path]) -> str:
    """Another proxy name if a folder with a game executable already has a dxgi.dll."""
    taken = set()
    for top in folders:
        for dll in PROXIES:
            pattern = re.sub(r"[a-z]", lambda m: f"[{m[0]}{m[0].upper()}]", dll)
            for depth in ("", "*/", "*/*/", "*/*/*/"):              # Unreal: Game/Binaries/Win64
                if any(any(hit.parent.glob("*.[eE][xX][eE]")) for hit in top.glob(depth + pattern)):
                    taken.add(dll)
                    break
    if PROXIES[0] not in taken:
        return ""
    return next((dll for dll in PROXIES if dll not in taken), "")


def look(game, runtime: Mapping[str, str], home: Optional[Path] = None) -> dict:
    """What the files say; reads folders. `runtime` is game_info.runtime_info()."""
    configured = runtime.get("configured") or ""
    name = configured if configured not in ("", "Steam default", "Lutris default") else runtime.get("last_used") or ""
    build = find_build(game.launcher, name, home)
    return {"build": name, "proton": game.prefix is not None and (build is None or build.kind == "proton"),
            "supported": supports(build.path) if build is not None else None, "name": _free_name(game.folders)}


def check(facts: Mapping, env: Mapping[str, str], *, anti_cheat: Iterable[str] = (),
          installed: Iterable[tuple] = (), scan_complete: bool = True) -> Status:
    """`facts` come from look(); the rest from the profile and game_scan.find_dlls()."""
    out = Status(_on(env.get(USE)), facts.get("build") or "", anti_cheat=list(dict.fromkeys(anti_cheat)),
                 folders=[str(folder) for folder, _version in installed])
    if out.anti_cheat:
        out.reasons.append(ANTI_CHEAT)
    elif not scan_complete:
        out.reasons.append(SCAN_INCOMPLETE)
    if out.folders:
        out.reasons.append(INSTALLED)
    if not facts.get("proton"):
        out.reasons.append(NOT_PROTON)
    elif facts.get("supported") is None:
        out.reasons.append(BUILD_UNKNOWN)
    elif not facts["supported"]:
        out.reasons.append(NOT_MENTIONED)
    if _on(env.get("PROTON_STREAMLINE_UPGRADE")):
        out.reasons.append(STREAMLINE)
    if not out.blocked and not env.get(NAME):
        out.name = facts.get("name") or ""
    return out


def changes(status: Status, on: bool, env: Mapping[str, str]) -> List[dict]:
    """Plan operations on a profile with these variables. Nothing to turn on when it is ruled out."""
    if not on:
        return [{"kind": "env_unset", "key": key, "value": None} for key in (USE, NAME) if key in env]
    if status.blocked:
        return []
    ops = [{"kind": "env", "key": USE, "value": "1"}]
    if status.name:
        ops.append({"kind": "env", "key": NAME, "value": status.name})
    return ops
