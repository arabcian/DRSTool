"""Catalog updates: a newer catalog for this DRSTool, without a new DRSTool. Qt-free.

A package is one JSON file with a detached SSH signature next to it:

    {"drstool_catalog": 1, "date": "2026.12.24", "min_version": "2026.12.24",
     "files": {"env_vars.json": {"sha256": ..., "text": ...}, ...}}

`date` is the version of the DRSTool release it was made from. `drstool_core/catalog.py` reads
the newest installed package that is signed, whole, meant for this version and newer than the
built-in catalog; without one it reads the built-in catalog, which is never changed.
Only the files in FILES can come from a package. The log and crash rules cannot: they are regular
expressions, and a bad one could hang the program.

Packages are in $XDG_DATA_HOME/drstool/catalog/<date>/. DRSTOOL_BUILTIN_CATALOG=1 ignores them.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional

from . import catalog
from .version import VERSION, version_key

_log = logging.getLogger(__name__)

SCHEMA = 1
# The oldest DRSTool that can use a package made from this source. Raise it when a catalog file
# gets a field or a kind of value that older versions do not know.
MIN_VERSION = "2026.12.24"

# Public keys that may sign a package ("ssh-ed25519 AAAA…"). Empty = catalog updates are off.
# How to make one: docs/CATALOG_SIGNING.md
SIGNERS: tuple = (
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAHLHH3e+97lZmXsE+PaR1BTHUZjBz8jc/011ja1zCLM",      # added 2026-12-24
)
NAMESPACE = "drstool-catalog"
_IDENTITY = "drstool"

FILES = ("gpu_archs.json", "drs_settings.json", "env_vars.json", "gamescope_flags.json",
         "dxvk_config_keys.json", "vkd3d_config_descs.json", "whats_new.json", "recipes.json",
         "driver_notes.json", "compatibility_rules.json", "setting_dependencies.json", "translations_tr.json")
NAME = "drstool-catalog.json"
URL = f"https://github.com/arabcian/DRSTool/releases/latest/download/{NAME}"
MAX_BYTES = 16 << 20
MAX_SIGNATURE = 16 << 10
KEEP = 3                                    # installed packages, the one in use included


class CatalogError(ValueError):
    """The package cannot be used. The message is user-facing."""


@dataclass
class Package:
    date: str
    min_version: str
    raw: bytes = b""
    signature: bytes = b""
    _texts: Dict[str, str] = field(default_factory=dict)

    def read(self, name: str):
        return json.loads(self._texts[name])


# ── making ───────────────────────────────────────────────────────────────────

def build(date: str = VERSION, min_version: str = MIN_VERSION, folder: Path = catalog.DATA_DIR) -> bytes:
    """The package of a catalog folder, not signed yet."""
    files = {}
    for name in FILES:
        text = (folder / name).read_text(encoding="utf-8")
        files[name] = {"sha256": hashlib.sha256(text.encode()).hexdigest(), "text": text}
    doc = {"drstool_catalog": SCHEMA, "date": date, "min_version": min_version, "files": files}
    raw = json.dumps(doc, ensure_ascii=False, indent=0).encode()
    parse(raw, version=min_version)
    return raw


# ── checking ─────────────────────────────────────────────────────────────────

def verify(raw: bytes, signature: bytes, signers=None) -> None:
    """Raises CatalogError unless one of the keys in `signers` (default: SIGNERS) signed `raw`."""
    signers = SIGNERS if signers is None else signers
    if not signers:
        raise CatalogError("this DRSTool has no key to check catalog packages with")
    with tempfile.TemporaryDirectory(prefix="drstool-catalog-") as folder:
        keys, sig = Path(folder) / "signers", Path(folder) / "sig"
        keys.write_text("".join(f'{_IDENTITY} namespaces="{NAMESPACE}" {key}\n' for key in signers))
        sig.write_bytes(signature)
        # Not the environment of a game: an overlay's LD_PRELOAD has no place in here.
        env = {k: v for k, v in os.environ.items() if not k.startswith("LD_")}
        try:
            result = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", str(keys), "-I", _IDENTITY,
                                     "-n", NAMESPACE, "-s", str(sig)],
                                    input=raw, capture_output=True, timeout=10, env=env)
        except FileNotFoundError as ex:
            raise CatalogError("ssh-keygen (OpenSSH) is needed to check the signature") from ex
        except (OSError, subprocess.SubprocessError) as ex:
            raise CatalogError(f"the signature could not be checked: {ex}") from ex
    if result.returncode != 0:
        raise CatalogError("the package is not signed by DRSTool")


def parse(raw: bytes, version: str = VERSION) -> Package:
    """The content of a package that suits this DRSTool `version`; raises CatalogError."""
    try:
        doc = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_BYTES else None
    except (ValueError, RecursionError):
        doc = None
    if not isinstance(doc, dict) or type(doc.get("drstool_catalog")) is not int:
        raise CatalogError("this is not a catalog package")
    needs = doc.get("min_version")
    if doc["drstool_catalog"] != SCHEMA or not version_key(needs) or version_key(needs) > version_key(version):
        raise CatalogError(f"the package needs DRSTool {needs or '?'} or newer")
    date = doc.get("date")
    if not isinstance(date, str) or not re.fullmatch(r"\d{4}\.\d{1,2}\.\d{1,2}(\.\d{1,4})?", date):
        raise CatalogError("the package has no valid date")
    files, texts = doc.get("files"), {}
    for name in FILES:
        entry = files.get(name) if isinstance(files, dict) else None
        text = entry.get("text") if isinstance(entry, dict) else None
        if not isinstance(text, str) or hashlib.sha256(text.encode("utf-8", "replace")).hexdigest() != entry.get("sha256"):
            raise CatalogError(f"{name} is missing or damaged in the package")
        texts[name] = text
    package = Package(date, needs, raw, _texts=texts)
    try:
        wrong = catalog.problems(package.read) + _missing(package.read)
    except Exception as ex:                             # any shape a file should not have
        raise CatalogError(f"the package holds invalid data: {ex!r}") from ex
    if wrong:
        raise CatalogError("the package holds invalid data: " + "; ".join(wrong[:3]))
    return package


def _missing(read: Callable[[str], object]) -> List[str]:
    """Parts the program itself refers to and a package therefore has to keep."""
    out = []
    for name, keys in (("env_vars.json", lambda doc: doc), ("gpu_archs.json", lambda doc: [a["code"] for a in doc])):
        lost = set(keys(catalog.builtin(name))) - set(keys(read(name)))
        out += [f"{name}: {key} is missing" for key in sorted(lost)]
    return out


# ── installed packages ───────────────────────────────────────────────────────

def folder() -> Path:
    data = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(data) / "drstool" / "catalog"


def _installed() -> List[Path]:
    """Package folders, newest first."""
    try:
        found = [p for p in folder().iterdir() if version_key(p.name) and (p / NAME).is_file()]
    except OSError:
        return []
    return sorted(found, key=lambda p: version_key(p.name), reverse=True)


def _load(path: Path) -> Package:
    raw, signature = (path / NAME).read_bytes(), (path / f"{NAME}.sig").read_bytes()
    verify(raw, signature)
    package = parse(raw)
    if version_key(package.date) <= version_key(VERSION):
        raise CatalogError("the built-in catalog is as new or newer")
    package.signature = signature
    return package


def newest(problems: Optional[Dict[str, str]] = None) -> Optional[Package]:
    """The installed package to use, None = the built-in catalog. `problems` receives
    {folder name: reason} of the ones that were passed over."""
    if os.environ.get("DRSTOOL_BUILTIN_CATALOG") == "1" or not SIGNERS:
        return None
    for path in _installed():
        try:
            return _load(path)
        except (OSError, CatalogError) as ex:
            _log.info("catalog package %s is not used: %s", path.name, ex)
            if problems is not None:
                problems[path.name] = str(ex)
    return None


def install(package: Package) -> Path:
    """Add a package from `fetch`. It is used after a restart; the last KEEP stay installed."""
    root = folder()
    root.mkdir(parents=True, exist_ok=True)
    target = root / package.date
    with tempfile.TemporaryDirectory(prefix=".new-", dir=root) as tmp:
        new = Path(tmp) / "new"
        new.mkdir()
        (new / NAME).write_bytes(package.raw)
        (new / f"{NAME}.sig").write_bytes(package.signature)
        _load(new)                                      # what is on the disk now, as it will be read
        if target.exists():
            shutil.rmtree(target)
        new.rename(target)
    for old in _installed()[KEEP:]:
        shutil.rmtree(old, ignore_errors=True)
    return target


def rollback() -> Optional[str]:
    """Remove the newest package; its date, or None if there is none."""
    found = _installed()
    if not found:
        return None
    shutil.rmtree(found[0])
    return found[0].name


def fetch(open_url: Optional[Callable] = None) -> Package:
    """Download, check and read the package of the newest release. Nothing is installed.
    Raises CatalogError or OSError."""
    if not SIGNERS:
        verify(b"", b"")                                # says why
    if open_url is None:
        from .net import open_url

    def get(url, limit):
        with open_url(url, timeout=30) as answer:
            data = answer.read(limit + 1)
        if len(data) > limit:
            raise CatalogError("the package is too large")
        return data
    signature = get(f"{URL}.sig", MAX_SIGNATURE)
    raw = get(URL, MAX_BYTES)
    verify(raw, signature)
    package = parse(raw)
    package.signature = signature
    return package


def is_newer(package: Package, than: Optional[Package]) -> bool:
    return version_key(package.date) > max(version_key(VERSION), version_key(than.date) if than else ())


# ── what a package changes ───────────────────────────────────────────────────

_ENTRIES: Mapping[str, Callable] = {
    "env": lambda read: {v["name"]: v for group in read("env_vars.json").values() for v in group},
    "drs": lambda read: {s["id"].upper().replace("0X", "0x"): s for s in read("drs_settings.json")},
    "gamescope": lambda read: {f["flag"]: f for f in read("gamescope_flags.json")},
    "dxvk_config": lambda read: {k[0]: k for k in read("dxvk_config_keys.json")},
    "vkd3d_config": lambda read: read("vkd3d_config_descs.json"),
    "recipes": lambda read: {r["title"]: r for r in read("recipes.json")["recipes"]},
    "driver_notes": lambda read: {n["id"]: n for n in read("driver_notes.json")["notes"]},
    "compatibility": lambda read: read("compatibility_rules.json")["env"],
    "dependencies": lambda read: {r["id"]: r for r in read("setting_dependencies.json")["rules"]},
}


def compare(old: Callable[[str], object], new: Callable[[str], object]) -> Dict[str, Dict[str, List[str]]]:
    """{part: {"added": [...], "changed": [...], "removed": [...]}}, parts without a change left
    out. `old` and `new` are readers such as Package.read and catalog.read."""
    out = {}
    for part, entries in _ENTRIES.items():
        a, b = entries(old), entries(new)
        found = {"added": sorted(b.keys() - a.keys()), "changed": sorted(k for k in a.keys() & b.keys() if a[k] != b[k]),
                 "removed": sorted(a.keys() - b.keys())}
        if any(found.values()):
            out[part] = {k: v for k, v in found.items() if v}
    return out


def status() -> dict:
    problems: Dict[str, str] = {}
    package = newest(problems)
    return {"in_use": package.date if package else "built-in", "built_in": VERSION,
            "installed": [p.name for p in _installed()], "not_used": problems, "updates_possible": bool(SIGNERS)}
