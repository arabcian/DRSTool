"""What DRSTool reads from and writes to one Lutris game config (no Qt).

Lutris keeps one YAML file per game. DRSTool owns some keys of its ``system`` section: the
native ``gamescope*`` keys, ``prefix_command`` and the variables in ``system.env``. This module

* reads such a file back into plain settings (``read_config``),
* turns settings into the keys to write (``split_settings``),
* merges them without touching anything else (``merge``) and
* writes the result with a backup (``write``) and an ownership record.

The ownership record says which values DRSTool wrote itself. Only those are removed when the
setting is dropped; values the user or Lutris put there stay.
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import shlex
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Mapping, Optional

from .file_transactions import atomic_write_json
from .fsutil import atomic_write
from .models import GamescopeFlagDef
from .run_target import is_live_command
from .yaml_merge import merge_lutris_yaml

MANGOHUD_KEY = "mangohud"                      # pseudo flag of the Gamescope builder
MANGOHUD_PREFIX = "mangohud --dlsym"
LGTUNE_WRAPPER = "/usr/local/bin/lutris-game-tune-wrapper"
LGTUNE_SESSION = "/usr/local/lib/lutris-game-tune/lgtune-session.py"

# Built from the DRS grid and the arch selector, so they never appear in the variable catalogue.
DERIVED_ENV = ("DXVK_NVAPI_DRS_SETTINGS", "DXVK_NVAPI_GPU_ARCH")
OUR_PREFIXES = ("FLM_", "DXVK_", "VKD3D_", "PROTON_", "NVPRESENT_")

# Gamescope CLI flag -> native Lutris key
FLAG_TO_KEY: Dict[str, str] = {
    "--framerate-limit": "gamescope_fps_limiter",
    "--sharpness":       "gamescope_fsr_sharpness",
}
FLAG_TO_BOOL_KEY: Dict[str, str] = {
    "--hdr-enabled":       "gamescope_hdr",
    "--force-grab-cursor": "gamescope_force_grab_cursor",
}
KEY_FROM_FLAG_PAIR: Dict[str, tuple] = {       # "WxH"
    "gamescope_output_res": ("--output-width", "--output-height"),
    "gamescope_game_res":   ("--nested-width", "--nested-height"),
}
_NATIVE_FLAGS = {*FLAG_TO_KEY, *FLAG_TO_BOOL_KEY, *(f for pair in KEY_FROM_FLAG_PAIR.values() for f in pair)}

BACKUP_KEEP = 20


class ForeignPrefixError(ValueError):
    """The game has its own command prefix, which Game Tune must not replace."""


class ConfigChanged(RuntimeError):
    """The file is not the one the change was computed from; nothing was written."""


def _same(text: str) -> str:
    return text


def _load(text: str):
    import yaml
    return yaml.load(text, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) or {}


def games_dir() -> Path:
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return data_home / "lutris" / "games"


# ── gamescope flags ─────────────────────────────────────────────────────────

def flag_lookup(flags: Iterable[GamescopeFlagDef]) -> Dict[str, GamescopeFlagDef]:
    """Long flag AND short flag -> definition, for parsing a raw CLI string."""
    table: Dict[str, GamescopeFlagDef] = {}
    for gf in flags:
        table[gf.flag] = gf
        if gf.short:
            table[gf.short] = gf
    return table


def parse_flags_string(raw: str, table: Mapping[str, GamescopeFlagDef]) -> Dict[str, str]:
    """Turn a gamescope_flags CLI string back into {long_flag: value}.

    Unknown tokens are skipped rather than guessed at: writing them back in
    a mangled form would be worse than dropping them, and the preview shows
    exactly what is about to be written either way.
    """
    out: Dict[str, str] = {}
    try:
        tokens = shlex.split(raw or "")
    except ValueError:
        return out
    i = 0
    while i < len(tokens):
        gf = table.get(tokens[i])
        i += 1
        if gf is None:
            continue
        if gf.kind == "toggle":
            out[gf.flag] = ""
        elif i < len(tokens) and not tokens[i].startswith("-"):
            out[gf.flag] = tokens[i]
            i += 1
    return out


# ── reading ─────────────────────────────────────────────────────────────────

@dataclass
class GameTune:
    nice: int = -10
    profile: str = ""
    polkit: bool = False

    def prefix(self) -> str:
        return (f"{LGTUNE_SESSION}{' --polkit' if self.polkit else ''} --nice {self.nice}"
                f"{' --profile ' + shlex.quote(self.profile) if self.profile else ''} --")


@dataclass
class LutrisSettings:
    """Plain settings found in a game config."""
    gamescope: bool = False
    flags: Dict[str, str] = field(default_factory=dict)       # with MANGOHUD_KEY when the prefix has it
    env: Dict[str, str] = field(default_factory=dict)         # without DERIVED_ENV
    drs: str = ""
    arch: str = ""
    tune: Optional[GameTune] = None
    tune_nice_found: bool = False
    gamescope_notes: List[str] = field(default_factory=list)
    tune_notes: List[str] = field(default_factory=list)


def _system(text: str) -> dict:
    data = _load(text)
    system = data.get("system") if isinstance(data, dict) else None
    return system if isinstance(system, dict) else {}


def read_config(text: str, table: Mapping[str, GamescopeFlagDef]) -> LutrisSettings:
    """Counterpart of split_settings(). Raises yaml.YAMLError for a file that is not YAML."""
    system = _system(text)
    out = LutrisSettings(gamescope=bool(system.get("gamescope", False)))
    for flag, key in FLAG_TO_KEY.items():
        val = system.get(key)
        if val not in (None, ""):
            out.flags[flag] = str(val)
    for flag, key in FLAG_TO_BOOL_KEY.items():
        if system.get(key):
            out.flags[flag] = ""
    for key, (flag_w, flag_h) in KEY_FROM_FLAG_PAIR.items():
        raw = str(system.get(key, "") or "").strip().lower()
        if not raw:
            continue
        parts = [p.strip() for p in raw.split("x")]
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            out.flags[flag_w], out.flags[flag_h] = parts
        else:
            out.gamescope_notes.append(f"{key}={raw!r} is not a WxH pair — skipped")
    raw_flags = str(system.get("gamescope_flags", "") or "")
    if raw_flags:
        parsed = parse_flags_string(raw_flags, table)
        out.flags.update(parsed)
        try:
            seen = {t for t in shlex.split(raw_flags) if t.startswith("-")}
        except ValueError:
            seen = set()
        unknown = {t for t in seen if t not in table or table[t].flag not in parsed}
        if unknown:
            out.gamescope_notes.append("gamescope_flags: unrecognised token(s) dropped: " + " ".join(sorted(unknown)))

    # A MangoHud prefix written by an earlier sync (alone, or behind Game Tune) is the pseudo flag.
    prefix = str(system.get("prefix_command", "") or "")
    if MANGOHUD_PREFIX in prefix:
        out.flags[MANGOHUD_KEY] = MANGOHUD_PREFIX

    env = system.get("env")
    env = env if isinstance(env, dict) else {}
    out.env = {str(k): str(v) for k, v in env.items() if str(k) not in DERIVED_ENV}
    drs, arch = (env.get(k) for k in DERIVED_ENV)
    out.drs = "" if drs is None else str(drs)
    out.arch = "" if arch is None else str(arch)

    if LGTUNE_WRAPPER in prefix or LGTUNE_SESSION in prefix:
        out.tune = GameTune()
        try:
            parts = shlex.split(prefix)
        except ValueError:
            parts = prefix.split()

        def after(word):
            i = parts.index(word) + 1 if word in parts else len(parts)
            return parts[i] if i < len(parts) else None
        out.tune.profile = after("--profile") or ""
        out.tune.polkit = "--polkit" in parts
        nice = after("--nice" if "--nice" in parts else "RUN")
        if nice is not None:
            try:
                out.tune.nice, out.tune_nice_found = int(nice), True
            except ValueError:
                out.tune_notes.append(f"prefix_command: could not read the nice value from {prefix!r}")
    return out


def unrecognised_env(text: str, managed: Iterable[str]) -> set:
    """Variables that carry one of our prefixes but are not ours — reported, never removed."""
    env = _system(text).get("env")
    if not isinstance(env, dict):
        return set()
    known = set(managed)
    return {str(k) for k in env if str(k).startswith(OUR_PREFIXES) and str(k) not in known}


# ── planning ────────────────────────────────────────────────────────────────

def split_settings(env: Mapping[str, str], *, gamescope: bool = False, flags: Optional[Mapping[str, str]] = None,
                   mangohud: bool = False, tune: Optional[GameTune] = None,
                   live: str = "", flag_defs: Iterable[GamescopeFlagDef] = (), tr: Callable[[str], str] = _same):
    """-> (system.* keys, system.env variables, warnings about incomplete input).

    `env` holds genuine variables only and passes straight through. Gamescope's CLI flags go to
    their native Lutris key where there is one, all others into the raw ``gamescope_flags`` string.
    """
    flags = flags or {}
    warnings: List[str] = []
    # Lutris builds the gamescope command itself from this switch. Written EITHER WAY: emitted
    # only when on, switching gamescope off left the old `gamescope: true` in the file.
    system: Dict[str, object] = {"gamescope": bool(gamescope)}
    for flag, key in FLAG_TO_KEY.items():
        if flags.get(flag):
            system[key] = str(flags[flag])
    if gamescope:
        for flag, key in FLAG_TO_BOOL_KEY.items():        # absent = explicit False, not "skip"
            system[key] = flag in flags
        # "WxH" needs both halves. A partial pair is reported, and the key is left out so that
        # a value written earlier is removed instead of disagreeing with the settings.
        for key, (flag_w, flag_h) in KEY_FROM_FLAG_PAIR.items():
            w_raw, h_raw = (str(flags.get(f, "")).strip() for f in (flag_w, flag_h))
            if not w_raw and not h_raw:
                continue
            try:
                w, h = int(w_raw), int(h_raw)
            except ValueError:
                warnings.append(
                    tr("{value_1}: needs both {value_2} and {value_3} (got {value_4}) — key will be removed "
                       "instead of written").format(
                        value_1=key, value_2=flag_w, value_3=flag_h,
                        value_4=f"{flag_w}={w_raw or '—'}, {flag_h}={h_raw or '—'}"))
                continue
            if w > 0 and h > 0:
                system[key] = f"{w}x{h}"
            else:
                warnings.append(
                    tr("{value_1}: {value_2} must both be > 0 (got {value_3}) — key will be removed "
                       "instead of written").format(value_1=key, value_2=f"{flag_w}/{flag_h}", value_3=f"{w}x{h}"))
        rest = [gf.flag if flags[gf.flag] == "" else f"{gf.flag} {shlex.quote(flags[gf.flag])}"
                for gf in flag_defs if gf.flag in flags and gf.flag not in _NATIVE_FLAGS]
        if rest:
            system["gamescope_flags"] = " ".join(rest)
    # Lutris puts prefix_command in front of the game, where `-- mangohud --dlsym` would be.
    # `live` (run_target.live_command) stands there too; the profile brings everything else itself.
    prefix = " ".join(p for p in (tune.prefix() if tune else "", live or (MANGOHUD_PREFIX if mangohud else "")) if p)
    if prefix:
        system["prefix_command"] = prefix
    return system, dict(env), warnings


def _is_our_prefix(value: str) -> bool:
    session = re.fullmatch(re.escape(LGTUNE_SESSION) + r"(?: --polkit)? --nice -[0-9]+"
                           r"(?: --profile [A-Za-z0-9][A-Za-z0-9._-]{0,63})? --"
                           r"(?: (.*))?", value)
    if session:
        return session.group(1) in (None, MANGOHUD_PREFIX) or is_live_command(session.group(1))
    legacy = re.fullmatch(re.escape(LGTUNE_WRAPPER) + r" RUN(?: -[0-9]+)?(?: --)?", value)
    return bool(legacy or value == MANGOHUD_PREFIX or is_live_command(value))


def merge(text: str, system: Mapping[str, object], env: Mapping[str, str], owned: Optional[dict] = None,
          *, tr: Callable[[str], str] = _same):
    """merge_lutris_yaml(), but refuses to replace a command prefix DRSTool did not write."""
    proposed = system.get("prefix_command")
    if proposed:
        existing = str(_system(text).get("prefix_command") or "")
        if existing and existing != proposed and not _is_our_prefix(existing):
            raise ForeignPrefixError(
                tr("Custom command prefix preserved; remove or integrate it explicitly before enabling Game Tune.")
                if LGTUNE_SESSION in str(proposed) else
                tr("Custom command prefix preserved; remove or integrate it explicitly before enabling MangoHud."))
    return merge_lutris_yaml(text, dict(system), dict(env), owned)


@dataclass
class Plan:
    """One computed write: nothing has been changed yet."""
    path: Path
    original: str
    text: str
    system: Dict[str, object]
    env: Dict[str, str]
    owned: dict
    sys_changed: set
    env_changed: set
    sys_removed: set
    env_removed: set

    @property
    def total(self) -> int:
        # A removal-only round is a real change, too.
        return len(self.sys_changed) + len(self.env_changed) + len(self.sys_removed) + len(self.env_removed)


def plan(path: Path, text: str, system: Mapping[str, object], env: Mapping[str, str],
         *, tr: Callable[[str], str] = _same) -> Plan:
    own = owned(path)
    new, *sets = merge(text, system, env, own, tr=tr)
    return Plan(Path(path), text, new, dict(system), dict(env), own, *sets)


# ── ownership ───────────────────────────────────────────────────────────────

def ownership_path(target: Path) -> Path:
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    digest = hashlib.sha256(str(target.resolve()).encode("utf-8")).hexdigest()
    return state / "drstool" / "lutris-ownership" / (digest + ".json")


def owned(target: Path) -> dict:
    try:
        state = json.loads(ownership_path(target).read_text(encoding="utf-8"))
        if state.get("target") == str(target.resolve()):
            return {"system": state.get("system", {}), "env": state.get("env", {})}
    except (OSError, ValueError, AttributeError):
        pass
    return {"system": {}, "env": {}}


def save_owned(target: Path, system: Mapping, env: Mapping, old: Mapping,
               sys_changed: set, env_changed: set) -> None:
    # Identical values initially written by a user must NOT become ours.
    atomic_write_json(ownership_path(target), {
        "target": str(target.resolve()),
        "system": {k: v for k, v in system.items() if k in old.get("system", {}) or k in sys_changed},
        "env": {k: str(v) for k, v in env.items() if k in old.get("env", {}) or k in env_changed}})


# ── writing ─────────────────────────────────────────────────────────────────

def prune_backups(target: Path, keep: int = BACKUP_KEEP) -> None:
    """Keep only the newest few timestamped .bak files of this game."""
    try:
        for p in sorted(target.parent.glob(glob.escape(target.name) + ".*.bak"))[:-keep]:
            p.unlink(missing_ok=True)
    except OSError:
        pass


def write(todo: Plan) -> tuple:
    """Write a plan. -> (target, backup, ownership error or None).

    Raises ConfigChanged, writing nothing, when the file differs from the one that was planned with.
    A failed ownership record does not undo the write: later updates then keep the values.
    """
    if todo.path.read_text(encoding="utf-8") != todo.original:
        raise ConfigChanged(str(todo.path))
    target = Path(os.path.realpath(todo.path))
    # Microseconds: two writes in the same second must not share a backup name.
    backup = target.with_name(f"{target.name}.{datetime.now():%Y%m%d-%H%M%S-%f}.bak")
    shutil.copy2(target, backup)
    atomic_write(target, todo.text)
    prune_backups(target)
    try:
        save_owned(target, todo.system, todo.env, todo.owned, todo.sys_changed, todo.env_changed)
    except OSError as ex:
        return target, backup, ex
    return target, backup, None
