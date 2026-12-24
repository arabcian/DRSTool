"""OptiScaler copied into a game's folder, for Proton / Wine builds that do not inject it. Qt-free.

Only the newest release of the official repository is used, and only if GitHub states its SHA-256.
Files are added, never replaced: where the game has its own copy of a file, that copy stays. Each
installation is a file_transactions journal plus an install.json, so it can be taken back completely,
also after a crash in the middle. OptiScaler loads as a proxy DLL (dxgi.dll, …), which Wine only uses
with a matching WINEDLLOVERRIDES entry in the profile.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Mapping, Optional, Tuple

from . import file_transactions as tx, game_scan, http_download, net, safe_archive
from .optiscaler import ANTI_CHEAT, INSTALLED, Status

LATEST = "https://api.github.com/repos/optiscaler/OptiScaler/releases/latest"
_DOWNLOADS = "https://github.com/optiscaler/optiscaler/releases/download/"
LICENSE = "GPL-3.0"
PROXIES = ("dxgi.dll", "winmm.dll", "d3d12.dll", "dbghelp.dll", "version.dll", "wininet.dll", "winhttp.dll")
MODE = "n,b"
KEY = "WINEDLLOVERRIDES"
_MAX_ARCHIVE = 400 << 20
_MAX_UNPACKED = 2 << 30
_SKIP = (".sh", ".bat", ".cmd", ".ps1", ".reg", ".exe")          # setup scripts; DRSTool does their work
_LOGS = ("optiscaler.log", "fakenvapi.log", "dlssg_to_fsr3.log")   # written by OptiScaler while the game runs

# Reasons of blockers() that optiscaler.py does not have.
NOT_WINDOWS, PROTON_WAY = "not-windows", "proton-way"


class Unavailable(RuntimeError):
    """There is no release that can be verified and used."""


# ── release ─────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Release:
    version: str
    name: str
    url: str
    size: int
    sha256: str


def parse_release(data: Mapping) -> Release:
    """The 7z of a stable release with a stated SHA-256. Raises Unavailable."""
    tag = data.get("tag_name") if isinstance(data, Mapping) else None
    if not isinstance(tag, str) or data.get("draft") or data.get("prerelease"):
        raise Unavailable("GitHub names no stable OptiScaler release")
    for asset in data.get("assets") or []:
        name, url, digest = (str(asset.get(k) or "") for k in ("name", "browser_download_url", "digest"))
        if not re.fullmatch(r"optiscaler[A-Za-z0-9_.+-]*\.7z", name, re.I):
            continue
        size = asset.get("size")
        if (url.lower().startswith(_DOWNLOADS) and re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest)
                and isinstance(size, int) and 0 < size <= _MAX_ARCHIVE):
            return Release(tag.lstrip("vV"), name, url, size, digest[7:].lower())
    raise Unavailable(f"OptiScaler {tag} has no 7z file with a checksum")


def newest() -> Release:
    with net.open_url(LATEST, timeout=20, accept="application/vnd.github+json") as response:
        return parse_release(json.loads(response.read(8 << 20).decode("utf-8", "replace")))


def cache_dir() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "drstool" / "optiscaler"


def fetch(release: Release, *, cancelled: Optional[threading.Event] = None,
          progress: Callable[[int, int], None] = lambda _have, _all: None) -> Path:
    """The verified archive, from the cache if it is there. Older archives are dropped."""
    folder = cache_dir()
    folder.mkdir(parents=True, exist_ok=True)
    done = folder / release.name
    if done.is_file() and done.stat().st_size == release.size and tx.sha256(done) == release.sha256:
        return done
    part = folder / f"{release.name}.part"
    http_download.download(release.url, part, release.size, cancelled or threading.Event(), progress,
                           user_agent=net.USER_AGENT)
    if part.stat().st_size != release.size or tx.sha256(part) != release.sha256:
        part.unlink()
        raise Unavailable(f"{release.name}: the downloaded file does not match the checksum on GitHub")
    os.replace(part, done)
    for old in folder.iterdir():
        if old != done and old.is_file() and not old.is_symlink():
            old.unlink(missing_ok=True)
    return done


@contextmanager
def workspace() -> Iterator[Path]:
    """A folder to unpack into (a few hundred MB, so not in /tmp)."""
    base = cache_dir()
    base.mkdir(parents=True, exist_ok=True)
    for old in base.glob("unpack-*"):            # left by a run that was killed
        if old.is_dir() and not old.is_symlink() and time.time() - old.stat().st_mtime > 86400:
            shutil.rmtree(old, ignore_errors=True)
    with tempfile.TemporaryDirectory(prefix="unpack-", dir=os.path.realpath(base)) as work:
        yield Path(work)


def unpack(archive: Path, dest: Path, *, cancel=None) -> Path:
    """-> the folder with OptiScaler.dll."""
    safe_archive.extract_7z(archive, dest, cancel=cancel)
    tops = [dest, *(p for p in dest.iterdir() if p.is_dir())]
    root = next((p for p in tops if (p / "OptiScaler.dll").is_file() and (p / "OptiScaler.ini").is_file()), None)
    if root is None or not _is_x64(root / "OptiScaler.dll"):
        raise Unavailable("the archive does not look like an OptiScaler release")
    return root


# ── where ───────────────────────────────────────────────────────────────────

_NOT_THE_GAME = re.compile(r"unins|setup|install|redist|vcredist|vc_|dxweb|dotnet|crash|report|launcher|helper|"
                           r"prereq|touchup|activation|cleanup|cef|webview|subprocess|anticheat|battleye|benchmark", re.I)


def _is_x64(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            head = f.read(64)
            if len(head) < 64 or head[:2] != b"MZ":
                return False
            f.seek(int.from_bytes(head[60:64], "little"))
            pe = f.read(6)
        return pe[:4] == b"PE\0\0" and pe[4:6] == b"\x64\x86"
    except (OSError, ValueError, OverflowError):
        return False


def exe_folders(game, *, max_entries: int = 60_000) -> List[Tuple[Path, str]]:
    """Folders with a 64-bit game program, the most likely first: [(folder, program)].

    Unreal games have a small starter at the top and the game in <Project>/Binaries/Win64.
    """
    found: Dict[Path, Tuple[tuple, str]] = {}
    count = 0
    for top in game.folders:
        for dp, dns, fns in os.walk(top, followlinks=False):
            count += len(dns) + len(fns)
            if count > max_entries:
                break
            here = Path(dp)
            parts = [p.lower() for p in here.relative_to(top).parts]
            dns[:] = sorted(d for d in dns if d.lower() not in game_scan._SKIP_DIRS and len(parts) < 8
                            and not (here.name.lower() == "drive_c" and d.lower() == "windows"))
            if "engine" in parts:
                continue                                     # Unreal's own tools
            names = {f.lower() for f in fns}
            for f in fns:
                path = here / f
                if not f.lower().endswith(".exe") or _NOT_THE_GAME.search(f) or path.is_symlink() or not _is_x64(path):
                    continue
                shipping = bool(re.search(r"-(win64|wingdk)-shipping\.exe$", f, re.I))
                unreal = parts[-2:] in (["binaries", "win64"], ["binaries", "wingdk"])
                upscaler = any(n.startswith(("nvngx_dlss", "libxess", "amd_fidelityfx", "ffx_")) for n in names)
                rank = (shipping, unreal, upscaler, path.stat().st_size)
                if here not in found or rank > found[here][0]:
                    found[here] = (rank, f)
    return [(folder, exe) for folder, (_rank, exe) in sorted(found.items(), key=lambda kv: kv[1][0], reverse=True)]


def inside_game(game, folder: Path) -> bool:
    real = Path(os.path.realpath(folder))
    return any(real.is_relative_to(os.path.realpath(top)) for top in game.folders)


def _existing(folder: Path, name: str) -> Optional[Path]:
    """The entry Windows would mean by `name`; it does not see upper and lower case."""
    exact = folder / name
    if os.path.lexists(exact):
        return exact
    try:
        return next((p for p in folder.iterdir() if p.name.lower() == name.lower()), None)
    except OSError:
        return None


def free_names(folder: Path) -> List[str]:
    return [name for name in PROXIES if _existing(folder, name) is None]


def blockers(status: Status, game, *, own: bool = False) -> List[str]:
    """Why files must not be copied. `status` comes from optiscaler.check(); `own` = DRSTool installed them."""
    out = [r for r in (ANTI_CHEAT, INSTALLED) if r in status.reasons and not (own and r == INSTALLED)]
    if game.prefix is None:
        out.append(NOT_WINDOWS)
    if status.enabled:
        out.append(PROTON_WAY)
    return out


# ── WINEDLLOVERRIDES ────────────────────────────────────────────────────────

def _stem(name: str) -> str:
    return re.sub(r"\.dll$", "", name.strip().lower())


def override_mode(value: str, proxy: str) -> Optional[str]:
    """The load order `value` sets for the DLL; None if it does not name it. The last entry wins."""
    mode = None
    for part in (value or "").split(";"):
        names, sep, order = part.partition("=")
        if sep and _stem(proxy) in map(_stem, names.split(",")):
            mode = order.strip()
    return mode


def set_override(value: str, proxy: str, mode: Optional[str]) -> str:
    """`value` with this load order for the DLL (None = without the DLL); all other entries stay."""
    out = []
    for part in (value or "").split(";"):
        names, sep, order = part.partition("=")
        if sep and _stem(proxy) in map(_stem, names.split(",")):
            rest = [n.strip() for n in names.split(",") if n.strip() and _stem(n) != _stem(proxy)]
            part = f"{','.join(rest)}={order}" if rest else ""
        if part.strip():
            out.append(part.strip())
    if mode is not None:
        out.append(f"{_stem(proxy)}={mode}")
    return ";".join(out)


def loads_native(value: str, proxy: str) -> bool:
    return (override_mode(value, proxy) or "").lower().replace("native", "n").startswith("n")


def override_ops(env: Mapping[str, str], proxy: str, mode: Optional[str]) -> List[dict]:
    """Plan operations for the linked profile."""
    old = env.get(KEY, "")
    new = set_override(old, proxy, mode)
    if new == old:
        return []
    return [{"kind": "env", "key": KEY, "value": new} if new else {"kind": "env_unset", "key": KEY, "value": None}]


# ── installed copies ────────────────────────────────────────────────────────

def state_dir() -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return Path(os.path.realpath(base / "drstool" / "optiscaler"))


def _settings_dir(game_key: str) -> Path:
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return Path(os.path.realpath(base / "drstool" / "optiscaler")) / hashlib.sha256(game_key.encode()).hexdigest()[:16]


@dataclass
class Installed:
    record: Path                    # folder of the journal
    game_key: str
    game: str
    folder: Path
    version: str
    proxy: str
    dirs: List[str] = field(default_factory=list)       # subfolders that were made for it
    logs: List[str] = field(default_factory=list)       # log names that were free at the time
    before: Optional[str] = None    # load order the profile had for the proxy
    in_profile: str = ""            # profile that got the override
    complete: bool = True           # False: the installation was interrupted


def read_record(record: Path) -> Installed:
    data = json.loads((record / "install.json").read_text(encoding="utf-8"))
    try:
        state = json.loads((record / "transaction.json").read_text(encoding="utf-8")).get("state")
    except (OSError, ValueError, AttributeError):
        state = ""
    try:
        return Installed(record, str(data["game_key"]), str(data["game"]), Path(data["folder"]), str(data["version"]),
                         str(data["proxy"]), [str(d) for d in data["dirs"]], [str(d) for d in data["logs"]],
                         data.get("before"), str(data.get("in_profile") or ""), state == "committed")
    except (KeyError, TypeError) as ex:
        raise ValueError(f"unreadable installation record: {record}") from ex


def installed(game_key: str) -> Optional[Installed]:
    """What DRSTool put into this game, also after an interrupted installation."""
    try:
        records = sorted((p for p in state_dir().iterdir() if p.is_dir()), reverse=True)
    except OSError:
        return None
    for record in records:
        try:
            found = read_record(record)
        except (OSError, ValueError):
            continue
        if found.game_key == game_key:
            return found
    return None


def _save(it: Installed) -> None:
    tx.atomic_write_json(it.record / "install.json", {
        "game_key": it.game_key, "game": it.game, "folder": str(it.folder), "version": it.version, "proxy": it.proxy,
        "dirs": it.dirs, "logs": it.logs, "before": it.before, "in_profile": it.in_profile})


def note_override(it: Installed, profile: str, before: Optional[str]) -> None:
    """Remember what the profile said before, for the removal."""
    it.in_profile, it.before = profile, before
    _save(it)


# ── install ─────────────────────────────────────────────────────────────────

@dataclass
class Plan:
    game_key: str
    game: str
    folder: Path
    version: str
    proxy: str
    files: List[Tuple[Path, Path]]                       # (source, target); the proxy DLL is last
    kept: List[str] = field(default_factory=list)        # files the game has itself
    dirs: List[Path] = field(default_factory=list)       # to be made, parents first

    @property
    def size(self) -> int:
        return sum(source.stat().st_size for source, _target in self.files)


def merge_ini(new: str, old: str) -> str:
    """The new file with the values that were changed in the old one ("auto" is OptiScaler's default)."""
    def entries(text):
        section = ""
        for n, line in enumerate(text.splitlines()):
            head = re.fullmatch(r"\s*\[([^\]]+)\]\s*", line)
            if head:
                section = head[1].strip().lower()
            elif "=" in line and not line.lstrip().startswith((";", "#")):
                key, _sep, value = line.partition("=")
                yield n, (section, key.strip().lower()), key, value.strip()
    values = {where: value for _n, where, _key, value in entries(old) if value.lower() != "auto"}
    lines = new.splitlines()
    for n, where, key, _value in entries(new):
        if where in values:
            lines[n] = f"{key}={values[where]}"
    return "\n".join(lines) + "\n"


def _use_saved_settings(root: Path, game_key: str) -> None:
    for name in ("OptiScaler.ini", "fakenvapi.ini"):
        saved, fresh = _settings_dir(game_key) / name, root / name
        if saved.is_file() and fresh.is_file():
            fresh.write_text(merge_ini(fresh.read_text(encoding="utf-8", errors="replace"),
                                       saved.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")


def plan(game, root: Path, folder: Path, version: str, proxy: str, *, replaces: Optional[Installed] = None) -> Plan:
    """What an installation adds; writes nothing to the game. Raises ValueError with the reason if it must not happen.

    `replaces` is an older installation that will be removed first: its files do not count as the game's.
    """
    folder = Path(os.path.realpath(folder))
    if not folder.is_dir() or not inside_game(game, folder):
        raise ValueError("the folder is not inside the game's folders")
    if game.prefix is None:
        raise ValueError("the game does not run with Proton or Wine")
    found = game_scan.find_dlls(game)
    if found.anti_cheat:
        raise ValueError("anti-cheat found: " + ", ".join(found.anti_cheat))
    if proxy not in PROXIES:
        raise ValueError(f"not a name OptiScaler can use: {proxy}")
    ours = {e["target"] for e in _entries(replaces.record)} if replaces else set()

    def taken(path: Optional[Path]) -> bool:
        return path is not None and str(path) not in ours

    if taken(_existing(folder, "OptiScaler.ini")) or any(
            Path(os.path.realpath(d)) != (replaces.folder if replaces else None) for d, _v in found.optiscaler):
        raise ValueError("OptiScaler is already in the game")
    if taken(_existing(folder, proxy)):
        raise ValueError(f"the game folder already has a {proxy}")
    out = Plan(game.key, game.name, folder, version, proxy, [])
    old_dirs = {folder / d for d in replaces.dirs} if replaces else set()
    last = None
    for source in sorted(p for p in root.rglob("*") if p.is_file()):
        relative = source.relative_to(root)
        if source.suffix.lower() in _SKIP or source.name.startswith("!!"):
            continue
        parent = folder
        for part in relative.parts[:-1]:
            step = _existing(parent, part)
            if step is not None and (step.is_symlink() or not step.is_dir()):
                raise ValueError(f"in the way: {step}")
            parent = step or parent / part
            if (step is None or step in old_dirs) and parent not in out.dirs:
                out.dirs.append(parent)
        if str(relative) == "OptiScaler.dll":
            last = (source, folder / proxy)
        elif taken(_existing(parent, source.name)):
            out.kept.append(str((parent / source.name).relative_to(folder)))
        else:
            out.files.append((source, parent / source.name))
    if last is None:
        raise ValueError("OptiScaler.dll is missing")
    out.files.append(last)                   # until this one is there, nothing gets loaded
    return out


def install(todo: Plan, *, log: Callable[[str], None] = lambda _m: None) -> Installed:
    """Add all files of the plan or none."""
    if shutil.disk_usage(todo.folder).free < todo.size + (64 << 20):
        raise OSError(f"not enough free space in {todo.folder}")
    record = state_dir() / f"{time.time_ns()}-{os.getpid()}"
    with tx.file_lock(state_dir() / "install"):
        if installed(todo.game_key) is not None:
            raise ValueError("OptiScaler is already in the game")
        record.mkdir(parents=True)
        it = Installed(record, todo.game_key, todo.game, todo.folder, todo.version, todo.proxy,
                       [str(d.relative_to(todo.folder)) for d in todo.dirs],
                       [n for n in _LOGS if _existing(todo.folder, n) is None])
        _save(it)                            # first: from here on an interrupted run can be cleaned up
        try:
            _use_saved_settings(todo.files[-1][0].parent, todo.game_key)
            for folder in todo.dirs:
                folder.mkdir()
            tx.apply([tx.Change(target, source, f"{n:03d}", f"OptiScaler {todo.version}", "")
                      for n, (source, target) in enumerate(todo.files)], record, log=log)
        except tx.TransactionCommittedError:
            pass                             # every file is there; the removal works from the same journal
        except BaseException:
            _take_back(it)
            raise
    return it


# ── remove ──────────────────────────────────────────────────────────────────

def _entries(record: Path) -> List[dict]:
    try:
        return json.loads((record / "transaction.json").read_text(encoding="utf-8"))["entries"]
    except FileNotFoundError:
        return []                            # interrupted before the first file


def changed_settings(it: Installed) -> List[Path]:
    """Settings files the user edited after the installation."""
    out = []
    for e in _entries(it.record):
        target = Path(e["target"])
        if target.suffix.lower() == ".ini" and target.is_file() and not target.is_symlink() \
                and tx.sha256(target) != e["new_sha256"]:
            out.append(target)
    return out


def _take_back(it: Installed) -> List[str]:
    """Remove every file and folder that is still as it was added. -> files left because they are different now."""
    left = []
    if it.folder.is_dir():
        entries = _entries(it.record)
        gone = [e for e in entries if not Path(e["target"]).parent.is_dir()]
        if entries:
            if gone:                         # e.g. the game was reinstalled meanwhile
                journal = json.loads((it.record / "transaction.json").read_text(encoding="utf-8"))
                for e in journal["entries"]:
                    if any(e["target"] == g["target"] for g in gone):
                        e["state"] = "not-applied"
                tx.atomic_write_json(it.record / "transaction.json", journal)
            tx.restore(it.record)
        for e in entries:
            target = Path(e["target"])
            if e in gone or e.get("state") in tx.NOT_WRITTEN or not os.path.lexists(target):
                continue
            if target.is_file() and not target.is_symlink() and tx.sha256(target) == e["new_sha256"]:
                raise OSError(f"could not be removed: {target}")
            left.append(str(target))
        for name in it.logs:
            log = _existing(it.folder, name)
            if log is not None and log.is_file() and not log.is_symlink():
                tx.safe_unlink(log)
        if not it.complete:                  # a copy that was cut off leaves its temporary file
            for folder in {Path(e["target"]).parent for e in entries if e not in gone}:
                for rest in folder.glob(".drstool-*.tmp"):
                    if re.fullmatch(r"\.drstool-[0-9a-f]{32}\.tmp", rest.name) and rest.is_file() and not rest.is_symlink():
                        tx.safe_unlink(rest)
        for name in reversed(it.dirs):
            try:
                (it.folder / name).rmdir()
            except OSError:
                pass                         # already gone, or something else is in it
    shutil.rmtree(it.record)
    return left


def remove(it: Installed, *, keep_settings: bool) -> List[str]:
    """Take the installation out of the game. -> files that were left because something else changed them.

    Edited settings never stay in the game folder; with keep_settings the next installation gets them.
    """
    with tx.file_lock(state_dir() / "install"):
        if not keep_settings:
            shutil.rmtree(_settings_dir(it.game_key), ignore_errors=True)
        for ini in changed_settings(it):
            if keep_settings:
                saved = _settings_dir(it.game_key)
                saved.mkdir(parents=True, exist_ok=True)
                tx.atomic_copy(ini, saved / ini.name)
            tx.safe_unlink(ini)
        return _take_back(it)


def replace(old: Installed, todo: Plan, *, log: Callable[[str], None] = lambda _m: None) -> Installed:
    """Update: the old files out, the new ones in; settings and the profile note stay."""
    remove(old, keep_settings=True)
    new = install(todo, log=log)
    if old.in_profile and old.proxy == new.proxy:
        note_override(new, old.in_profile, old.before)
    return new


def prepare(game, folder: Path, release: Release, proxy: str, work: Path, *, replaces: Optional[Installed] = None,
            cancelled: Optional[threading.Event] = None,
            progress: Callable[[int, int], None] = lambda _have, _all: None) -> Plan:
    """Download, verify, unpack into `work` and plan."""
    archive = fetch(release, cancelled=cancelled, progress=progress)
    root = unpack(archive, Path(tempfile.mkdtemp(prefix="files-", dir=work)), cancel=cancelled)
    return plan(game, root, folder, release.version, proxy, replaces=replaces)
