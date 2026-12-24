"""Move many games from one Proton / Wine build to another in one undoable step (no Qt).

``plan`` reads the launcher files and computes the new contents; nothing is written.
``apply`` swaps all files in one journalled transaction, so either every game moves or none.
``undo`` puts the old files back unless something changed them since. ``recover`` finishes a
move that was interrupted by a crash or power cut: the files go back to their old contents.

What each launcher stores for a game:

    Steam    config/config.vdf   CompatToolMapping/<appid>/name   (internal tool name)
    Lutris   games/<id>.yml      wine.version                     (folder name)
    Heroic   GamesConfig/<id>.json  <id>.wineVersion              (name, type and the path of the binary)
    Bottles  bottle.yml          Runner                           (folder name)

The Wine prefix is never touched. A newer build may upgrade it on the next start, and moving the
game back does not undo that.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence

from . import file_transactions as tx, game_scan, launcher_paths
from .vdf_edit import STEAM_COMPAT_PATH, vdf_get_app_value, vdf_set_app_value
from .version_usage import mentions, tool_names

LAUNCHERS = ("Steam", "Lutris", "Heroic", "Bottles")
READY, BLOCKED = "ready", "blocked"
PREFIX_NOTE = ("The Wine prefix is not touched. A newer build may upgrade it on the next start, and moving the "
               "game back does not undo that.")
_KEEP = 20                                    # finished transactions kept


@dataclass(frozen=True)
class Build:
    name: str                                 # what the launcher stores
    path: Path
    kind: str                                 # "proton" | "wine"


@dataclass
class Item:
    key: str                                  # game key, or "steam:0" for Steam's default
    name: str
    launcher: str
    file: str
    field: str
    old: str
    new: str = ""
    status: str = READY
    reason: str = ""


@dataclass
class Plan:
    old: List[str]
    target: str
    items: List[Item] = field(default_factory=list)
    files: Dict[Path, tuple] = field(default_factory=dict)      # path -> (old bytes, new bytes)

    @property
    def ready(self) -> List[Item]:
        return [i for i in self.items if i.status == READY]

    @property
    def blocked(self) -> List[Item]:
        return [i for i in self.items if i.status == BLOCKED]

    def touches_steam(self) -> bool:
        return any(i.launcher == "Steam" for i in self.ready)

    def diff(self) -> str:
        out = []
        for path, (old, new) in self.files.items():
            out += difflib.unified_diff(old.decode("utf-8", "replace").splitlines(True),
                                        new.decode("utf-8", "replace").splitlines(True),
                                        str(path), f"{path} (new)", n=2)
        return "".join(line if line.endswith("\n") else line + "\n" for line in out)


# ── installed builds ────────────────────────────────────────────────────────

def _kind(folder: Path) -> str:
    if (folder / "proton").is_file():
        return "proton"
    return "wine" if (folder / "bin" / "wine").is_file() or (folder / "bin" / "wine64").is_file() else ""


def _builds_in(folder: Path) -> List[Build]:
    try:
        subs = sorted(p for p in folder.iterdir() if p.is_dir() and not p.name.startswith("."))
    except OSError:
        return []
    return [Build(p.name, p, kind) for p in subs if (kind := _kind(p))]


def _steam_custom(folder: Path) -> List[Build]:
    """compatibilitytools.d: Steam stores the internal name, which may differ from the folder."""
    try:
        subs = sorted(p for p in folder.iterdir() if (p / "compatibilitytool.vdf").is_file())
    except OSError:
        return []
    return [Build(tool_names(p)[-1], p, _kind(p) or "proton") for p in subs]


def _steam_official(root: Path) -> List[Build]:
    return [b for lib in launcher_paths.steam_libraries(root) for b in _builds_in(lib / "common")
            if b.kind == "proton" and b.path.name.lower().startswith("proton")]


def _lutris_data(base: Path, home: Path) -> Path:
    """Runners live in the data folder, also for configs in ~/.config/lutris."""
    if base == home / ".config/lutris":
        return game_scan._xdg("XDG_DATA_HOME", home / ".local/share", home) / "lutris"
    return base


def installed_builds(launcher: str, root: Path, home: Optional[Path] = None) -> List[Build]:
    """Builds the launcher that keeps its files in `root` can start."""
    home = Path(home) if home else Path.home()
    if launcher == "Steam":
        out = []
        for folder in (root / "compatibilitytools.d", Path("/usr/share/steam/compatibilitytools.d"),
                       Path("/usr/local/share/steam/compatibilitytools.d")):
            out += _steam_custom(folder)
        for b in _steam_official(root):
            name = launcher_paths.official_proton_name(b.path.name)
            if name:
                out.append(Build(name, b.path, b.kind))
        return out
    if launcher == "Bottles":
        return _builds_in(root.parent / "runners")
    steam = [b for r in launcher_paths.steam_roots(home)
             for b in [*_builds_in(r / "compatibilitytools.d"), *_steam_official(r)] if b.kind == "proton"]
    if launcher == "Lutris":
        data = _lutris_data(root, home)
        return [*_builds_in(data / "runners/wine"),
                *(b for b in _builds_in(data.parent / "Steam/compatibilitytools.d") if b.kind == "proton"), *steam]
    if launcher == "Heroic":
        return [*_builds_in(root / "tools/proton"), *_builds_in(root / "tools/wine"),
                *_builds_in(home / ".local/share/lutris/runners/wine"), *steam]
    return []


def all_builds(home: Optional[Path] = None) -> Dict[str, set]:
    """{folder name: launchers that have it} for every installed build."""
    out: Dict[str, set] = {}
    for launcher, root in launcher_roots(home):
        for b in installed_builds(launcher, root, home):
            out.setdefault(b.path.name, set()).add(launcher)
    return out


def launcher_roots(home: Optional[Path]) -> List[tuple]:
    return [*(("Steam", r) for r in launcher_paths.steam_roots(home)),
            *(("Lutris", r) for r in game_scan.lutris_dirs(home)),
            *(("Heroic", r) for r in launcher_paths.heroic_roots(home)),
            *(("Bottles", r) for r in launcher_paths.bottles_roots(home))]


def names_of(build: str, home: Optional[Path] = None) -> List[str]:
    """Every name launchers may have stored for `build` (a folder, a folder name or an internal name)."""
    if os.sep in build:
        return tool_names(Path(build).expanduser())
    names = [build]
    for launcher, root in launcher_roots(home):
        for b in installed_builds(launcher, root, home):
            if build in (b.name, b.path.name):
                names += [n for n in (b.path.name, b.name) if n not in names]
    return names


# ── editing one file ────────────────────────────────────────────────────────

def _yaml_scalar(text: str, path: Sequence[str]):
    """The scalar node at `path`, or None. Its marks give the exact place in the text."""
    import yaml
    node = yaml.compose(text, Loader=yaml.SafeLoader)
    for part in path:
        if not isinstance(node, yaml.MappingNode):
            return None
        node = next((v for k, v in node.value if k.value == part), None)
    return node if isinstance(node, yaml.ScalarNode) else None


def _yaml_replace(text: str, path: Sequence[str], value: str) -> str:
    """Replace one scalar and leave every other byte alone."""
    import yaml
    node = _yaml_scalar(text, path)
    if node is None:
        raise ValueError(f"{'.'.join(path)} not found")
    plain = yaml.safe_load(value) == value and "#" not in value and ": " not in value
    new = text[:node.start_mark.index] + (value if plain else json.dumps(value)) + text[node.end_mark.index:]
    want = yaml.safe_load(text)
    inner = want
    for part in path[:-1]:
        inner = inner[part]
    inner[path[-1]] = value
    if yaml.safe_load(new) != want:
        raise ValueError("self-check failed: the edited file does not read back as intended")
    return new


def _heroic_version(old: dict, build: Build) -> dict:
    """The wineVersion record Heroic itself would store for `build`."""
    keep = {k: v for k, v in old.items() if k not in ("bin", "name", "type", "lib", "lib32", "wineserver")}
    label = build.name
    if str(old.get("name") or "").startswith(("Proton - ", "Wine - ")):       # older Heroic releases
        label = f"{'Proton' if build.kind == 'proton' else 'Wine'} - {label}"
    if build.kind == "proton":
        return {**keep, "bin": str(build.path / "proton"), "name": label, "type": "proton"}
    binary = build.path / "bin" / ("wine" if (build.path / "bin/wine").is_file() else "wine64")
    extra = {key: str(p) if p.exists() else "" for key, p in (
        ("lib", build.path / "lib64"), ("lib32", build.path / "lib"), ("wineserver", build.path / "bin/wineserver"))}
    return {**keep, "bin": str(binary), "name": label, "type": "wine", **extra}


def _steam_edit(text, key, _old, build):
    new = vdf_set_app_value(text, STEAM_COMPAT_PATH, key, "name", build.name)
    if vdf_get_app_value(new, STEAM_COMPAT_PATH, key, "name") != build.name:
        raise ValueError("self-check failed: the edited file does not read back as intended")
    return new, build.name


def _lutris_edit(text, _key, _old, build):
    return _yaml_replace(text, ("wine", "version"), build.name), build.name


def _bottles_edit(text, _key, _old, build):
    return _yaml_replace(text, ("Runner",), build.name), build.name


def _heroic_edit(text, key, _old, build):
    data = json.loads(text)
    data[key]["wineVersion"] = _heroic_version(data[key]["wineVersion"], build)
    return json.dumps(data, indent=2, ensure_ascii=False), data[key]["wineVersion"]["name"]


def _heroic_value(text, key):
    data = json.loads(text)
    node = data.get(key) if isinstance(data, dict) else None
    version = node.get("wineVersion") if isinstance(node, dict) else None
    return str(version.get("name") or "") if isinstance(version, dict) else ""


def _yaml_value(*path):
    def read(text, _key):
        node = _yaml_scalar(text, path)
        return node.value if node is not None else ""
    return read


# launcher -> (config file below its root, label of the field, read(text, id), edit(text, id, old, build))
_FORMATS = {
    "Steam": (lambda root, key: root / "config/config.vdf", "CompatToolMapping/{id}/name",
              lambda text, key: vdf_get_app_value(text, STEAM_COMPAT_PATH, key, "name"), _steam_edit),
    "Lutris": (lambda root, key: root / "games" / f"{key}.yml", "wine.version",
               _yaml_value("wine", "version"), _lutris_edit),
    "Heroic": (lambda root, key: root / "GamesConfig" / f"{key}.json", "{id}.wineVersion",
               _heroic_value, _heroic_edit),
    "Bottles": (lambda root, key: root / key / "bottle.yml", "Runner", _yaml_value("Runner"), _bottles_edit),
}


# ── plan / apply / undo ─────────────────────────────────────────────────────

def plan(games: Iterable, old: Sequence[str], new: str, *, home: Optional[Path] = None,
         keys: Optional[Iterable[str]] = None) -> Plan:
    """Everything that would change if the games using `old` moved to the build `new`.

    `keys` limits the move to these games. A game whose launcher does not have `new` installed,
    or whose file cannot be edited safely, is listed as blocked with the reason.
    """
    old = [n for n in old if n]
    if not old or not new or new in old:
        raise ValueError("the old and the new build must be two different names")
    wanted = None if keys is None else set(keys)
    result = Plan(old, new)
    texts: Dict[Path, list] = {}                                  # path -> [original bytes, current text]
    found = [(g.launcher, g.key.split(":", 1)[1], g.name) for g in games if g.launcher in _FORMATS]
    found.append(("Steam", "0", "Steam default"))
    by_launcher: Dict[str, list] = {}
    for launcher, key, name in sorted(found, key=lambda g: (g[1] == "0", g[2].casefold(), g[1])):
        by_launcher.setdefault(launcher, []).append((key, name))
    for launcher, root in launcher_roots(home):
        config, label, read, edit = _FORMATS[launcher]
        build = None
        for key, name in by_launcher.get(launcher, ()):
            game_key = f"{launcher.lower()}:{key}"
            if wanted is not None and game_key not in wanted:
                continue
            path = Path(os.path.realpath(config(root, key)))
            if path not in texts:
                try:
                    raw = path.read_bytes()
                    texts[path] = [raw, raw.decode("utf-8")]
                except (OSError, ValueError):
                    texts[path] = [b"", ""]
            text = texts[path][1]
            if not any(n in text for n in old):       # skips parsing most of the library
                continue
            try:
                current = read(text, key)
            except Exception:                 # noqa: BLE001 - a file we cannot parse is not known to use the build
                continue
            if not mentions(current, old):
                continue
            if build is None:
                build = next((b for b in installed_builds(launcher, root, home) if new in (b.name, b.path.name)), False)
            item = Item(game_key, name, launcher, str(path), label.format(id=key), current)
            result.items.append(item)
            if not build:
                item.status, item.reason = BLOCKED, "the target build is not installed for this launcher"
                continue
            try:
                texts[path][1], item.new = edit(text, key, current, build)
            except (ValueError, KeyError, TypeError) as ex:
                item.status, item.reason = BLOCKED, str(ex)
    for path, (raw, text) in texts.items():
        if raw and text.encode("utf-8") != raw:
            result.files[path] = (raw, text.encode("utf-8"))
    return result


def state_dir() -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return base / "drstool" / "runner-migrations"


def _new_dir() -> Path:
    return Path(os.path.realpath(state_dir())) / f"{time.time_ns()}-{os.getpid()}"


def _journals(states: Sequence[str]) -> List[Path]:
    """Transaction folders in one of these states, newest first."""
    out = []
    try:
        folders = sorted((p for p in state_dir().iterdir() if p.is_dir()), reverse=True)
    except OSError:
        return []
    for folder in folders:
        try:
            if json.loads((folder / "transaction.json").read_text(encoding="utf-8")).get("state") in states:
                out.append(folder)
        except (OSError, ValueError, AttributeError):
            continue
    return out


def _set_state(folder: Path, state: str) -> None:
    file = folder / "transaction.json"
    data = json.loads(file.read_text(encoding="utf-8"))
    data["state"] = state
    tx.atomic_write_json(file, data)


def _prune() -> None:
    import shutil
    for folder in _journals(("committed", "restored", "rolled-back", "undo"))[_KEEP:]:
        shutil.rmtree(folder, ignore_errors=True)


def apply(todo: Plan, *, log: Callable[[str], None] = lambda _m: None) -> Path:
    """Write every file of the plan or none. -> transaction folder, for undo()."""
    if not todo.files:
        raise ValueError("nothing to change")
    folder = _new_dir()
    with tx.file_lock(folder.parent / "migrate"), tempfile.TemporaryDirectory(prefix="drstool-migrate-") as work:
        changes = []
        for n, (path, (old, new)) in enumerate(todo.files.items()):
            source = Path(os.path.realpath(work)) / f"{n:03d}-{path.name}"
            source.write_bytes(new)
            changes.append(tx.Change(path, source, source.name, todo.target, hashlib.sha256(old).hexdigest(),
                                     hashlib.sha256(new).hexdigest()))
        try:
            tx.apply(changes, folder, log=log)
        except tx.TransactionCommittedError:
            pass                              # all files are in place; recover() settles the journal
    _prune()
    return folder


def last_migration() -> Optional[Path]:
    return next(iter(_journals(("committed",))), None)


def targets(folder: Path) -> List[Path]:
    data = json.loads((folder / "transaction.json").read_text(encoding="utf-8"))
    return [Path(e["target"]) for e in data["entries"]]


def undo(folder: Path) -> int:
    """Put all files of a migration back. Raises, changing nothing, if one was edited since."""
    folder = Path(os.path.realpath(folder))
    data = json.loads((folder / "transaction.json").read_text(encoding="utf-8"))
    if data.get("state") not in ("committed", "prepared"):
        raise ValueError(f"this migration cannot be undone (state: {data.get('state')})")
    changes = [tx.Change(Path(e["target"]), folder / "files" / e["backup"], e["backup"], e.get("label", ""),
                         e["new_sha256"], e["old_sha256"]) for e in data["entries"]]
    back = _new_dir()
    with tx.file_lock(folder.parent / "migrate"):
        tx.apply(changes, back)
        _set_state(back, "undo")              # not offered as a migration of its own
        _set_state(folder, "restored")
    return len(changes)


def recover(*, steam_running: Callable[[], bool] = lambda: False) -> List[dict]:
    """Settle interrupted migrations. -> [{folder, restored, notes}] for those that were rolled back.

    While Steam runs, a transaction with config.vdf waits: Steam would overwrite the file on exit.
    """
    out = []
    if not state_dir().is_dir():
        return out
    lock = Path(os.path.realpath(state_dir())) / "migrate"
    try:
        with tx.file_lock(lock, blocking=False):
            for folder in _journals(("prepared",)):
                data = json.loads((folder / "transaction.json").read_text(encoding="utf-8"))
                entries = data.get("entries") or []
                if entries and all(e.get("state") == "applied" for e in entries):
                    _set_state(folder, "committed")            # only the final note was missing
                    continue
                if any(e["target"].endswith("config.vdf") for e in entries) and steam_running():
                    continue
                restored, notes = tx.restore(Path(os.path.realpath(folder)))
                if notes:
                    _set_state(folder, "recovery-needed")
                out.append({"folder": str(folder), "restored": restored, "notes": notes})
    except (BlockingIOError, OSError, ValueError, KeyError, TypeError):
        pass                                                  # another DRSTool is migrating right now
    return out
