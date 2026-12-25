"""One file with everything the user made in DRSTool, and the way back (no Qt).

The zip holds manifest.json (format, schema, SHA-256 of every member) and one member per section.
Paths below the home folder are written as "~". Links keep only which profile belongs to which game:
file paths and "written to the game" describe one machine and are left out.

Restoring is planned first (plan() reads, apply() writes). Every section is merged, replaced or
skipped:
    merge     adds what is missing here; what exists here stays as it is
    replace   what is here becomes what the backup has (dxvk files that only exist here stay)

apply() first saves the state it replaces, then changes all files or none.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Mapping, Optional

from . import file_transactions as tx, game_links, profile_store, recipes as recipe_core
from .share_code import expand, flag_env, redact
from .version import VERSION

FORMAT = "drstool-backup"
SCHEMA = 1
MERGE, REPLACE, SKIP = MODES = ("merge", "replace", "skip")
SECTIONS = ("profiles", "links", "catalog", "recipes", "dxvk", "flm", "favorites", "appearance")
# Shown to the user: what a backup does not hold.
LEFT_OUT = ("Caches and downloads", "Backups of game DLLs and Wine prefixes", "Recorded sessions and capture files",
            "The unsaved draft of the editor", "/etc/lutris-game-tune.conf", "Configuration files of the launchers")
FAVORITES = tuple(f"favorites/{k}" for k in ("drs", "env", "arch", "game"))
APPEARANCE = tuple(f"appearance/{k}" for k in (
    "theme", "accent", "look_accent", "density", "scale", "language", "restore_session", "animations", "review_save",
    "launch_check", "launch_check_ac"))

_MEMBERS = {"profiles": "profiles.json", "links": "game_links.json", "catalog": "user_catalog.json",
            "recipes": "recipes.json", "flm": "flm.conf", "favorites": "favorites.json", "appearance": "appearance.json"}
_CONF_NAME = re.compile(r"[^/\\\x00-\x1f.][^/\\\x00-\x1f]*\.conf")
_MAX_FILES, _MAX_BYTES = 5000, 64 << 20


class BackupError(ValueError):
    """Not a usable backup, or a file here that cannot be read. The message is for the user."""


def config_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "drstool"


def state_dir() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "drstool" / "full-backups"


# ── home folder ─────────────────────────────────────────────────────────────

def _map_text(value, fn):
    if isinstance(value, str):
        return fn(value)
    if isinstance(value, list):
        return [_map_text(v, fn) for v in value]
    if isinstance(value, dict):
        return {k: _map_text(v, fn) for k, v in value.items()}
    return value


def _map_key(key: str, fn) -> str:
    return fn(key) if key.startswith("custom:") else key       # the only game keys that are paths


def _hide_home(data: dict, home: str) -> dict:
    def fn(text):
        return "\n".join(redact(line, home) for line in text.split("\n"))
    out = {k: _map_text(v, fn) for k, v in data.items()}
    if "links" in out:
        out["links"] = {_map_key(k, fn): v for k, v in out["links"].items()}
    return out


def _conf_paths(text: str, fn) -> str:
    """Only values: a "~" in a comment is just text."""
    def line(raw):
        key, sep, value = raw.partition("=")
        return key + sep + fn(value) if sep and not raw.lstrip().startswith(("#", ";")) else raw
    return "".join(line(raw) for raw in text.splitlines(keepends=True))


def _own_home(data: dict, home: str) -> dict:
    """"~" -> this machine's home, in the places that hold paths."""
    def fn(text):
        return expand(text, home)
    out = dict(data)
    if "profiles" in out:
        out["profiles"] = {n: {k: _map_text(v, fn) if k in ("env_vars", "gamescope_flags") else v for k, v in p.items()}
                           if isinstance(p, dict) else p for n, p in out["profiles"].items()}
    if "links" in out:
        out["links"] = {_map_key(k, fn): v for k, v in out["links"].items()}
    if "recipes" in out:
        out["recipes"] = [dict(r, ops=[dict(o, value=_map_text(o.get("value"), fn)) if isinstance(o, dict) and "value" in o
                                       else o for o in r["ops"]]) if isinstance(r.get("ops"), list) else r
                          for r in out["recipes"]]
    if "catalog" in out:
        out["catalog"] = {k: [dict(e, default=_map_text(e["default"], fn)) if "default" in e else e for e in v]
                          for k, v in out["catalog"].items()}
    if "dxvk" in out:
        out["dxvk"] = {n: _conf_paths(t, fn) for n, t in out["dxvk"].items()}
    if "flm" in out:
        out["flm"] = _conf_paths(out["flm"], fn)
    if "favorites" in out:
        out["favorites"] = {k: [_map_key(x, fn) for x in v] for k, v in out["favorites"].items()}
    return out


# ── what is here now ────────────────────────────────────────────────────────

def _read_file(path: Path) -> Optional[bytes]:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as ex:
        raise BackupError(f"{path}: {ex.strerror or ex}") from ex


def _text(raw: bytes) -> str:
    return raw.decode("utf-8", "surrogateescape")


def _json(raw: bytes, what) -> dict:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError) as ex:
        raise BackupError(f"{what}: cannot be read ({ex})") from ex
    if not isinstance(data, dict):
        raise BackupError(f"{what}: cannot be read (no JSON object)")
    return data


def _profiles(raw: bytes, what) -> profile_store.ProfileFile:
    doc = profile_store.from_data(_json(raw, what))
    if doc.newer:
        raise BackupError(f"{what}: written by a newer DRSTool (format {doc.schema})")
    return doc


def _entries(value) -> List[dict]:
    return [e for e in value if isinstance(e, dict)] if isinstance(value, list) else []


def _recipes(doc: dict, what) -> List[dict]:
    if isinstance(doc.get("version"), int) and doc["version"] > recipe_core.VERSION:
        raise BackupError(f"{what}: written by a newer DRSTool (format {doc['version']})")
    return _entries(doc.get("recipes"))


def _catalog(data: dict) -> Dict[str, List[dict]]:
    return {k: _entries(v) for k, v in data.items() if isinstance(v, list) and _entries(v)}


def _links(data: dict, what) -> Dict[str, dict]:
    games = data.get("games")
    if not isinstance(games, dict) or any(not isinstance(v, dict) for v in games.values()):
        raise BackupError(f"{what}: no valid list of games")
    return games


def _bare_links(games: Mapping[str, dict]) -> Dict[str, dict]:
    return {k: {f: str(e.get(f) or "") for f in ("name", "launcher", "profile")}
            for k, e in sorted(games.items()) if e.get("profile")}


def _settings(settings: Mapping[str, object], keys: Iterable[str]) -> dict:
    """Known keys with usable values, spelled as text: QSettings returns text after a restart."""
    out = {}
    for key in keys:
        value = settings.get(key)
        if isinstance(value, bool):
            value = str(value).lower()
        if isinstance(value, (str, int, float)) and str(value):
            out[key] = str(value)
        elif isinstance(value, (list, tuple)) and value:
            out[key] = [str(v) for v in value]
    return out


def _favorites(settings: Mapping[str, object]) -> dict:
    return {k: [v] if isinstance(v, str) else v for k, v in _settings(settings, FAVORITES).items()}


def collect(settings: Mapping[str, object], home: Optional[Path] = None) -> dict:
    """The current state as {section: data}; sections without content are left out."""
    conf, out = config_dir(), {}
    raw = {name: _read_file(conf / member) for name, member in _MEMBERS.items()}
    if raw["profiles"]:
        out["profiles"] = _profiles(raw["profiles"], conf / "profiles.json").profiles
    if raw["links"]:
        out["links"] = _bare_links(_links(_json(raw["links"], conf / "game_links.json"), conf / "game_links.json"))
    if raw["catalog"]:
        out["catalog"] = _catalog(_json(raw["catalog"], conf / "user_catalog.json"))
    if raw["recipes"]:
        out["recipes"] = _recipes(_json(raw["recipes"], conf / "recipes.json"), conf / "recipes.json")
    if raw["flm"]:
        out["flm"] = _text(raw["flm"])
    files = sorted(p for p in (conf / "dxvk").glob("*.conf") if _CONF_NAME.fullmatch(p.name) and p.is_file())
    out["dxvk"] = {p.name: _text(_read_file(p) or b"") for p in files}
    out["favorites"] = _favorites(settings)
    out["appearance"] = _settings(settings, (k for k in APPEARANCE))
    return _hide_home({k: out[k] for k in SECTIONS if out.get(k)}, str(home or Path.home()))


# ── the file ────────────────────────────────────────────────────────────────

def _dump(obj) -> bytes:
    return (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8", "surrogatepass")


def _members(data: Mapping[str, object]) -> Dict[str, bytes]:
    out = {}
    for section, value in data.items():
        if section == "dxvk":
            out.update({f"dxvk/{n}": t.encode("utf-8", "surrogateescape") for n, t in value.items()})
        elif section == "flm":
            out["flm.conf"] = value.encode("utf-8", "surrogateescape")
        elif section == "profiles":
            out["profiles.json"] = profile_store.dump(profile_store.ProfileFile(value)).encode("utf-8")
        else:
            out[_MEMBERS[section]] = _dump({"games": value} if section == "links" else
                                           {"version": recipe_core.VERSION, "recipes": value} if section == "recipes" else value)
    return out


def write(path: Path, data: Mapping[str, object]) -> None:
    """Save a backup. The file is readable only by its owner: values may hold access tokens."""
    members = _members(data)
    manifest = {"format": FORMAT, "schema": SCHEMA, "drstool": VERSION,
                "created": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                "files": {n: hashlib.sha256(b).hexdigest() for n, b in members.items()}}
    path = Path(os.path.realpath(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".drstool-backup-", dir=path.parent)          # mode 0600
    try:
        with os.fdopen(fd, "wb") as f:
            with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
                for name, content in {"manifest.json": _dump(manifest), **members}.items():
                    z.writestr(name, content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _unzip(path: Path) -> Dict[str, bytes]:
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            names = [i.filename for i in infos]
            if len(infos) > _MAX_FILES or sum(i.file_size for i in infos) > _MAX_BYTES:
                raise BackupError("the file is too large for a DRSTool backup")
            if len(set(names)) != len(names):
                raise BackupError("the file lists a name twice")
            allowed = {"manifest.json", *_MEMBERS.values()}
            for name in names:
                if name not in allowed and not (name.startswith("dxvk/") and _CONF_NAME.fullmatch(name[5:])):
                    raise BackupError(f"unexpected file in the backup: {name[:80]!r}")
            return {i.filename: z.read(i) for i in infos}     # zipfile stops at the listed size
    except (OSError, zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, ValueError) as ex:
        if isinstance(ex, BackupError):
            raise
        raise BackupError(f"not a readable backup: {ex}") from ex
    except Exception as ex:                   # zlib.error and other damage inside a member
        raise BackupError(f"the backup is damaged: {ex}") from ex


def read(path: Path) -> dict:
    """{section: data} of a backup file. Everything is checked before anything is returned."""
    members = _unzip(Path(path))
    manifest = _json(members.pop("manifest.json", b""), "manifest.json")
    if manifest.get("format") != FORMAT:
        raise BackupError("this is not a DRSTool backup")
    if not isinstance(manifest.get("schema"), int) or manifest["schema"] > SCHEMA:
        raise BackupError("the backup was made by a newer DRSTool")
    digests = manifest.get("files")
    if not isinstance(digests, dict) or set(digests) != set(members):
        raise BackupError("the backup is incomplete")
    for name, content in members.items():
        if hashlib.sha256(content).hexdigest() != digests[name]:
            raise BackupError(f"{name} is damaged (wrong checksum)")
    out = {}
    if "profiles.json" in members:
        out["profiles"] = _profiles(members["profiles.json"], "profiles.json").profiles
    if "game_links.json" in members:
        out["links"] = _bare_links(_links(_json(members["game_links.json"], "game_links.json"), "game_links.json"))
    if "user_catalog.json" in members:
        out["catalog"] = _catalog(_json(members["user_catalog.json"], "user_catalog.json"))
    if "recipes.json" in members:
        out["recipes"] = _recipes(_json(members["recipes.json"], "recipes.json"), "recipes.json")
    out["dxvk"] = {n[5:]: _text(b) for n, b in sorted(members.items()) if n.startswith("dxvk/")}
    if "flm.conf" in members:
        out["flm"] = _text(members["flm.conf"])
    if "favorites.json" in members:
        out["favorites"] = _favorites(_json(members["favorites.json"], "favorites.json"))
    if "appearance.json" in members:
        values = _settings(_json(members["appearance.json"], "appearance.json"), APPEARANCE)
        out["appearance"] = {k: v for k, v in values.items() if isinstance(v, str)}
    return {k: out[k] for k in SECTIONS if out.get(k)}


def flagged(data: Mapping[str, object]) -> Dict[str, List[str]]:
    """{profile or recipe: variables that load libraries, programs or shell code}, as for share codes."""
    out = {}
    for name, p in (data.get("profiles") or {}).items():
        env = p.get("env_vars") if isinstance(p, dict) else None
        if isinstance(env, dict) and (bad := flag_env({str(k): str(v) for k, v in env.items()})):
            out[name] = sorted(bad)
    for r in data.get("recipes") or []:
        env = {str(o.get("key")): str(o.get("value")) for o in _entries(r.get("ops")) if o.get("kind") == "env"}
        if bad := flag_env(env):
            out[str(r.get("title") or "")] = sorted({*out.get(str(r.get("title") or ""), ()), *bad})
    return out


def _without_flagged(data: dict) -> dict:
    out = dict(data)
    if "profiles" in out:
        out["profiles"] = {n: dict(p, env_vars={k: v for k, v in p["env_vars"].items() if not flag_env({str(k): str(v)})})
                           if isinstance(p, dict) and isinstance(p.get("env_vars"), dict) else p
                           for n, p in out["profiles"].items()}
    if "recipes" in out:
        out["recipes"] = [dict(r, ops=[o for o in _entries(r.get("ops")) if not (
            o.get("kind") == "env" and flag_env({str(o.get("key")): str(o.get("value"))}))]) for r in out["recipes"]]
    return out


# ── restore ─────────────────────────────────────────────────────────────────

@dataclass
class Count:
    added: int = 0
    changed: int = 0
    removed: int = 0

    def __bool__(self):
        return bool(self.added or self.changed or self.removed)


@dataclass
class Plan:
    files: Dict[Path, tuple] = field(default_factory=dict)        # path -> (bytes now or None, new bytes)
    settings: Dict[str, object] = field(default_factory=dict)     # settings key -> new value (None = remove)
    counts: Dict[str, Count] = field(default_factory=dict)        # section -> what changes
    held_back: List[str] = field(default_factory=list)            # profiles whose base is different here

    def __bool__(self):
        return bool(self.files or self.settings)


def _combine(now: dict, new: dict, mode: str) -> tuple:
    """-> (result, Count) for a mapping of named things."""
    if mode == MERGE:
        result = {**now, **{k: v for k, v in new.items() if k not in now}}
    else:
        result = dict(new)
    return result, Count(sum(k not in now for k in result), sum(k in now and now[k] != v for k, v in result.items()),
                         sum(k not in result for k in now))


def _identity(entry: dict) -> str:
    return str(next((entry[k] for k in ("id", "key", "flag", "name") if entry.get(k)), json.dumps(entry, sort_keys=True)))


def _combine_links(now: Dict[str, dict], new: Dict[str, dict], mode: str) -> tuple:
    """Only the link changes: captures and the ProtonDB number of a game stay."""
    out, count = json.loads(json.dumps(now)), Count()
    for key, e in new.items():
        have = out.setdefault(key, {})
        old = have.get("profile")
        if old == e["profile"] or (old and mode == MERGE):
            continue
        have.update(profile=e["profile"], fp="")               # linked, not written here yet
        for f in ("name", "launcher"):
            if e.get(f) and not have.get(f):
                have[f] = e[f]
        count.changed += bool(old)
        count.added += not old
    if mode == REPLACE:
        for key in [k for k, e in out.items() if e.get("profile") and k not in new]:
            for f in ("profile",) if game_links.is_live(out[key]) else game_links._LINK_FIELDS:
                out[key].pop(f, None)
            if not set(out[key]) - {"name", "launcher"}:
                del out[key]
            count.removed += 1
    return out, count


def plan(data: Mapping[str, object], modes: Mapping[str, str], settings: Mapping[str, object], *,
         home: Optional[Path] = None, keep_flagged: bool = True) -> Plan:
    """What restoring would change. `modes` {section: mode}; a section that is not named is skipped."""
    if unknown := [m for m in modes.values() if m not in MODES] + [s for s in modes if s not in SECTIONS]:
        raise ValueError(f"unknown section or mode: {unknown[0]}")
    data = _own_home(dict(data) if keep_flagged else _without_flagged(dict(data)), str(home or Path.home()))
    conf, out = config_dir(), Plan()

    def put(path: Path, old: Optional[bytes], new: bytes):
        if old != new:
            out.files[Path(os.path.realpath(path))] = (old, new)

    for section in (s for s in SECTIONS if s in data and modes.get(s, SKIP) != SKIP):
        new, mode, count = data[section], modes[section], Count()
        path = conf / _MEMBERS.get(section, "dxvk")
        if section in ("favorites", "appearance"):
            keys = FAVORITES if section == "favorites" else APPEARANCE
            now = _favorites(settings) if section == "favorites" else _settings(settings, keys)
            for key in keys:
                a, b = now.get(key), new.get(key)
                if mode == MERGE:
                    b = [*(a or []), *(x for x in b or [] if x not in (a or []))] or None if section == "favorites" else a or b
                if a != b:
                    out.settings[key] = b
                    count.added += a is None
                    count.changed += a is not None and b is not None
                    count.removed += b is None
        elif section == "dxvk":
            now = {n: _read_file(path / n) for n in new}
            for name, text in new.items():
                raw = text.encode("utf-8", "surrogateescape")
                if now[name] is None or (mode == REPLACE and now[name] != raw):
                    put(path / name, now[name], raw)
                    count.added += now[name] is None
                    count.changed += now[name] is not None
        elif section == "flm":
            old, raw = _read_file(path), new.encode("utf-8", "surrogateescape")
            if old is None or (mode == REPLACE and old != raw):
                put(path, old, raw)
                count = Count(added=old is None, changed=old is not None)
        else:
            old = _read_file(path)
            # An unreadable file here may be replaced (it is kept in the restore's folder), not merged.
            readable = old if mode == MERGE or section == "links" else _if_readable(section, old, path)
            if section == "profiles":
                doc = _profiles(readable, path) if readable else profile_store.ProfileFile({})
                if mode == MERGE:
                    out.held_back = [n for n in new if n not in doc.profiles and _other_base(doc.profiles, new, n)]
                    new = {n: p for n, p in new.items() if n not in out.held_back}
                result, count = _combine(doc.profiles, new, mode)
                text = profile_store.dump(profile_store.ProfileFile(result, meta=doc.meta)).encode("utf-8")
            elif section == "links":
                now = _links(_json(old, path), path) if old else {}
                result, count = _combine_links(now, new, mode)
                text = _dump({"version": game_links.STORE_VERSION, "games": result})
            elif section == "recipes":
                now = _recipes(_json(readable, path), path) if readable else []
                result, count = _combine({str(r.get("title")): r for r in now}, {str(r.get("title")): r for r in new}, mode)
                text = _dump({"version": recipe_core.VERSION, "recipes": list(result.values())})
            else:
                doc = _json(readable, path) if readable else {"version": 1}
                now = _catalog(doc)
                for key in {**now, **new}:
                    part, n = _combine({_identity(e): e for e in now.get(key, [])},
                                       {_identity(e): e for e in new.get(key, [])}, mode)
                    doc[key] = list(part.values())
                    count = Count(count.added + n.added, count.changed + n.changed, count.removed + n.removed)
                text = _dump(doc)
            if count:
                put(path, old, text)
        out.counts[section] = count
    return out


def _other_base(now: dict, new: dict, name: str) -> bool:
    """A layered profile stores only its differences: on another base it would be another profile."""
    seen = set()
    while name not in seen:
        seen.add(name)
        base = new[name].get("base") if isinstance(new.get(name), dict) else None
        if not base:
            return False
        if base in now and now[base] != new.get(base):
            return True
        name = base
    return False


def _if_readable(section: str, raw: Optional[bytes], path: Path) -> Optional[bytes]:
    try:
        if raw:
            _json(raw, path)
        return raw
    except BackupError:
        return None


def _new_dir() -> Path:
    return Path(os.path.realpath(state_dir())) / f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 10**9:09d}"


def apply(todo: Plan, settings: Mapping[str, object], save_settings: Callable[[Dict[str, object]], None]) -> Path:
    """Write the plan. -> folder with the state before: files/ and transaction.json, and before.zip
    to restore from. Raises, with every file unchanged, when a file changed since plan()."""
    folder = _new_dir()
    folder.mkdir(parents=True, mode=0o700)
    try:
        write(folder / "before.zip", collect(settings))
    except BackupError:
        pass                                  # a damaged file here; its bytes are kept in files/
    with tx.file_lock(folder.parent / "restore"), tempfile.TemporaryDirectory(prefix="drstool-restore-") as work:
        changes = []
        for n, (path, (old, new)) in enumerate(todo.files.items()):
            source = Path(os.path.realpath(work)) / f"{n:03d}-{path.name}"
            source.write_bytes(new)
            path.parent.mkdir(parents=True, exist_ok=True)
            changes.append(tx.Change(path, source, source.name, "restore",
                                     hashlib.sha256(old).hexdigest() if old is not None else "",
                                     hashlib.sha256(new).hexdigest()))
        try:
            tx.apply(changes, folder)
        except tx.TransactionCommittedError:
            pass                              # all files are in place; recover() settles the journal
    if todo.settings:
        save_settings(todo.settings)
    return folder


def recover() -> List[dict]:
    """Put back the files of a restore that was cut off. -> [{folder, notes}]"""
    out = []
    root = Path(os.path.realpath(state_dir()))
    if not root.is_dir():
        return out
    try:
        with tx.file_lock(root / "restore", blocking=False):
            for journal in sorted(root.glob("*/transaction.json")):
                data = json.loads(journal.read_text(encoding="utf-8"))
                if data.get("state") != "prepared":
                    continue
                if data.get("entries") and all(e.get("state") == "applied" for e in data["entries"]):
                    tx.atomic_write_json(journal, {**data, "state": "committed"})
                    continue
                _n, notes = tx.restore(journal.parent)
                if notes:
                    tx.atomic_write_json(journal, {**data, "state": "recovery-needed"})
                out.append({"folder": str(journal.parent), "notes": notes})
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass                                  # another DRSTool is restoring right now
    return out
