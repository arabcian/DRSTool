"""``drstool --run @game``: one launch line for every game. Qt-free.

The line names no profile. When the game starts, the game is recognised (an explicit
``--game-key``, else what Steam or Heroic put into the environment) and the profile linked to it in
game_links.json is used, so renaming or swapping the profile needs no new line.
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional

from . import appimage

AUTO = "@game"
KEY_ENV = "DRSTOOL_GAME_KEY"            # set for the game, so its process can be found later
_KEY_RE = re.compile(r"(steam|lutris|heroic|bottles|custom):[^\x00-\x1f]{1,4096}")
_LIVE_RE = re.compile(r"(?:'[^']*/(?:drstool|[^'/]+\.(?i:AppImage))'|[^\s']*?\bdrstool|/[^\s']+\.(?i:AppImage)) --run @game(?: --guard)?(?: --game-key (?:'[^']+'|[^\s']+))? --")


def valid_key(key: str) -> bool:
    return bool(_KEY_RE.fullmatch(key))


def candidate_keys(explicit: str, env: Mapping[str, str]) -> list[str]:
    """Game keys this launch can mean, most certain first."""
    if explicit:
        return [explicit]
    out = []
    for var in ("SteamAppId", "SteamGameId"):
        value = str(env.get(var, ""))
        if re.fullmatch(r"\d{1,12}", value) and value != "0" and f"steam:{value}" not in out:
            out.append(f"steam:{value}")
    heroic = str(env.get("HEROIC_APP_NAME", ""))
    if heroic and valid_key(f"heroic:{heroic}"):
        out.append(f"heroic:{heroic}")
    return out


@dataclass(frozen=True)
class RunTarget:
    key: str = ""                       # game key, "" = unknown
    profile: Optional[str] = None       # the profile to use
    problem: str = ""                   # "" | no-game | not-linked | missing
    wanted: str = ""                    # problem "missing": the name that is gone


def find(links: Mapping[str, dict], profiles: Mapping[str, object], *, explicit: str = "",
         env: Mapping[str, str]) -> RunTarget:
    """Which game is this, and which profile belongs to it? `links` is LinkStore.all()."""
    keys = candidate_keys(explicit, env)
    if not keys:
        return RunTarget(problem="no-game")
    # A game that another launcher started may carry both ids: the linked one is meant.
    key = next((k for k in keys if (links.get(k) or {}).get("profile")), keys[0])
    name = (links.get(key) or {}).get("profile")
    if not name:
        return RunTarget(key, problem="not-linked")
    if not isinstance(profiles.get(name), dict):
        return RunTarget(key, problem="missing", wanted=str(name))
    return RunTarget(key, name)


# ── the line itself ─────────────────────────────────────────────────────────

def _program() -> str:
    """`drstool`, or its full path when it is not in a folder every launcher has on its PATH.
    From an AppImage it is that file: the folder it is mounted on is gone after this run."""
    if appimage.path():
        return appimage.path()
    found = shutil.which("drstool")
    return "drstool" if not found or str(Path(found).parent) in ("/usr/bin", "/usr/local/bin", "/bin") else found


def live_unavailable(data_path) -> str:
    """Why a launcher whose files are at `data_path` cannot use the line: "" | sandbox | not-installed."""
    if re.search(r"/\.var/app/|/snap/", str(data_path or "")):
        return "sandbox"
    if appimage.path():                       # the line is recognised by this ending later
        return "" if appimage.path().lower().endswith(".appimage") else "renamed"
    return "" if shutil.which("drstool") else "not-installed"


def live_command(game_key: str = "", *, guard: bool = False) -> str:
    """Everything in front of the game command, ending in ``--``."""
    key = f" --game-key {shlex.quote(game_key)}" if game_key else ""
    return f"{program_line()} --run {AUTO}{' --guard' if guard else ''}{key} --"


def program_line() -> str:
    """The program as it is written into a launch line."""
    return shlex.quote(_program())


def mark(guard: bool = False) -> dict:
    """What a game link remembers about the line that was written."""
    program = _program()
    return {"mode": "live", **({"guard": True} if guard else {}), **({"program": program} if "/" in program else {})}


def missing_program(target: Mapping[str, object]) -> str:
    """The file the written line starts, if it is gone: an AppImage that was moved or deleted."""
    program = str((target or {}).get("program") or "") if (target or {}).get("mode") == "live" else ""
    return program if program.startswith("/") and not os.path.exists(program) else ""


def has_live_command(text: str) -> bool:
    return bool(_LIVE_RE.search(text or ""))


def is_live_command(text: str) -> bool:
    """`text` is exactly a line live_command() writes."""
    return bool(_LIVE_RE.fullmatch(text or ""))


def has_guard(text: str) -> bool:
    """The live line in `text` asks for a safe launch."""
    found = _LIVE_RE.search(text or "")
    return bool(found) and " --guard" in found.group(0)


def live_payload(line: str) -> dict:
    """Launch payload that sets nothing itself: writing it also clears what was written before."""
    return {"env": {}, "drs": {}, "arch": "", "gs_on": False, "gs_flags": {}, "mangohud": False,
            "gs_cmd": line, "live": line}


# ── telling the user ────────────────────────────────────────────────────────

def notify(title: str, text: str) -> None:
    """Desktop notification from a launch that has no window. Never fails and never waits long.
    The shell in between ends at once, so the game does not inherit a child process."""
    if not shutil.which("notify-send"):
        return
    env = {k: v for k, v in os.environ.items() if k not in ("LD_PRELOAD", "LD_LIBRARY_PATH")}
    try:
        subprocess.run(["sh", "-c", '"$@" >/dev/null 2>&1 &', "sh", "notify-send", "-a", "DRSTool", title, text],
                       env=env, timeout=2, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        pass
