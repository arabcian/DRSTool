"""DLL Manager: per-game DLSS / Streamline / DXVK / vkd3d-proton / dxvk-nvapi versions and updates.
"""

import logging
import bisect
import hashlib as _hashlib
from heapq import merge
from itertools import groupby, islice
import json
import os
import re
import shutil
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import QSettings, QStandardPaths, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from drstool_core import safe_archive, file_transactions as tx
from drstool_core import net
from drstool_core.catalog import DATA_DIR
from drstool_core.textmatch import matches, words
from drstool_core.version_cache import VersionCache

from .i18n import tr
from .base import _CORE_ERR, _proc_running, APP_ID, dll_ops, game_scan, pe_version, user_cache_dir
from .ngx import (
    _ngx_accent, _NgxWorker, ngx_human, ngx_is_sl, ngx_target_name, ngx_title, ngx_ver_str,
    NgxBuild, NgxCancelled, NgxClient, ngx_cache_valid,
)
from .tasks import _NAV, TASKS
from .theme import btn_ss, caption, T
from .toasts import toast
from .tool_ui import _tool_btn
from .widgets import (
    _COMBO_QSS, _desc_label, _LINEEDIT_QSS, _MONO_BOX_QSS, _pack2_table_ss, _pack2_title,
    _title_label, ElidedLabel, FlowLayout, set_progress,
)

_log = logging.getLogger(__name__)


# ============================================================================
# Prefix doctor: DXVK / vkd3d-proton / dxvk-nvapi inside a Wine prefix
# ============================================================================


# markers are matched as bytes against the DLL contents
PD_COMPONENTS = [{**c, "markers": [m.encode() for m in c["markers"]]}
                 for c in json.loads((DATA_DIR / "pd_components.json").read_text(encoding="utf-8"))]
_PD_UA = "DRSTool-prefix-doctor"
_PD_MANIFEST = ".drstool-doctor.json"
_PD_ADDED = "added.json"        # in a prefix backup: files the update created (no original to put back)


def _vtuple(s: str) -> tuple:
    m = re.search(r"(\d+(?:\.\d+)+)", s or "")
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def _vcmp(a: tuple, b: tuple) -> int:
    n = max(len(a), len(b), 3)
    a2, b2 = a + (0,) * (n - len(a)), b + (0,) * (n - len(b))
    return (a2 > b2) - (a2 < b2)


_DLL_SCAN_CHUNK = 1024 * 1024
_DLL_SCAN_MAX_BYTES = 80 * 1024 * 1024
_VERSION_MARKER_DISTANCE = 4096
_DLL_SCAN_RULES = 1             # raise it when _scan_dll_version() can give another answer for the same file
_DLL_VERSIONS = VersionCache(f"{_DLL_SCAN_RULES}:" + _hashlib.sha256(
    json.dumps([[c["id"], c["repo"], c["ver_prefix_required"], [m.decode() for m in c["markers"]]]
                for c in PD_COMPONENTS]).encode()).hexdigest()[:16])


def _dll_versions_file() -> Path:
    return user_cache_dir() / "dll-versions.json"


def scan_dll_version(path: Path, comp: dict) -> Optional[str]:
    """Version of a component's DLL; an unchanged file is not searched again (thread-safe)."""
    try:
        st = path.stat()
    except OSError:
        return _scan_dll_version(path, comp)
    _DLL_VERSIONS.load(_dll_versions_file())
    known, version = _DLL_VERSIONS.get(path, comp["id"], st)
    if not known:
        version = _scan_dll_version(path, comp)
        _DLL_VERSIONS.put(path, comp["id"], st, version)
    return version


def save_dll_versions() -> None:
    """Call from the worker that scanned, not from the GUI thread."""
    _DLL_VERSIONS.save(_dll_versions_file())


def _find_dll_marker(stream, size: int, markers: list[bytes]) -> int:
    """Find the earliest marker with bounded reads, including across chunk edges."""
    if not markers:
        return -1
    overlap = max(0, max(map(len, markers)) - 1)
    offset, tail = 0, b""
    while True:
        chunk = stream.read(min(_DLL_SCAN_CHUNK, size))
        size -= len(chunk)
        data = tail + chunk
        first = min((pos for marker in markers if (pos := data.find(marker)) >= 0), default=-1)
        # An earlier, longer marker could start in the tail and finish in the next block.
        completed = max(0, len(data) - overlap)
        if first >= 0 and (first < completed or not chunk or size == 0):
            return offset + first
        if not chunk or size == 0:
            return -1
        tail = data[completed:]
        offset += completed


def _version_near_first_marker(stream, size: int, anchor: int, vpre: bytes) -> str | None:
    start = max(0, anchor - _VERSION_MARKER_DISTANCE)
    left = max(0, start - 1)  # Keep the byte used by the regex lookbehind.
    stream.seek(left)
    end = min(size, anchor + _VERSION_MARKER_DISTANCE + 256)
    data = stream.read(end - left)
    pat = re.compile(rb"(?<![\w.])(" + vpre + rb"\d+\.\d+(?:\.\d+)?(?:-\d+-g[0-9a-f]{6,})?[+\w\-]{0,12})\x00")
    # Only hits < 4096 bytes from the marker are accepted below, so scan just that window
    # (+256 slack for the match length) instead of the whole multi-MB DLL.
    candidates = ((abs(left + m.start() - anchor), m.group(1).decode("ascii", "replace"))
                  for m in pat.finditer(data, start - left))
    best = min(candidates, default=None)
    return best[1] if best and best[0] < _VERSION_MARKER_DISTANCE else None


def _scan_dll_version(path: Path, comp: dict) -> Optional[str]:
    """Find a component's version. None means unmatched and an empty string means unknown."""
    vpre = rb"v" if comp["ver_prefix_required"] else rb"v?"
    try:
        with path.open("rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            if size > _DLL_SCAN_MAX_BYTES:
                return ""
            anchor = _find_dll_marker(stream, size, comp["markers"])
            if anchor < 0:
                # DXVK 3.0+ d3d10core.dll can be a marker-less shim forwarding to d3d11.dll.
                if comp["id"] == "dxvk" and path.stem.lower() == "d3d10core":
                    stream.seek(0)
                    if b"Wine builtin DLL" not in stream.read(1024):
                        stream.seek(0)
                        if _find_dll_marker(stream, size, [b"D3D11CoreCreateDevice"]) >= 0:
                            return ""
                return None
            version = _version_near_first_marker(stream, size, anchor, vpre)
            if version:
                return version
            stream.seek(0)
            data = stream.read(size)
    except OSError:
        return None
    return _scan_dll_version_fallback(data, comp, vpre)


def _scan_dll_version_fallback(data: bytes, comp: dict, vpre: bytes) -> str:
    # The first marker hit is often an unrelated string far from the version (e.g. a "DXVK_..."
    # env name in dxvk-nvapi), so also try the version string nearest to ANY marker hit.
    # Speed matters here: Python's re holds the GIL, so a slow pass over a 7 MB DXVK DLL froze the
    # UI. A leading lookbehind defeats re's literal prefix scan (~180 ms vs ~4 ms per DLL), so the
    # "not preceded by [\w.]" check is done by hand on each hit instead.
    offsets = merge(*((m.start() for m in re.finditer(re.escape(marker), data))
                      for marker in comp["markers"]))
    marks = [offset for offset, _ in islice(groupby(offsets), 4000)]
    if not marks:  # The file can be modified in place between reads.
        return ""

    def clean_start(i: int) -> bool:
        return i == 0 or not (chr(data[i - 1]).isalnum() or data[i - 1] in b"_.")

    def dist(i: int) -> int:
        k = bisect.bisect_left(marks, i)
        return min(abs(i - marks[j]) for j in (k - 1, k) if 0 <= j < len(marks))

    def pick(hits, limit):
        best = None
        for m in hits:
            if not clean_start(m.start(1)):
                continue
            d = dist(m.start(1))
            if d <= limit and (best is None or d < best[0]):
                best = (d, m.group(1).decode("ascii", "replace"))
        return best[1] if best else None
    fast = re.compile(rb"(" + vpre + rb"\d+\.\d+(?:\.\d+)?(?:-\d+-g[0-9a-f]{6,})?[+\w\-]{0,12})\x00")
    v = pick(fast.finditer(data), 4096)
    if v:
        return v
    if comp["ver_prefix_required"]:
        # Release-tarball builds (Gentoo, Arch, ...) have no git tag, so meson's vcs_tag falls
        # back to the bare project version: "DXVK: \0" "3.1.1" without the leading "v".
        # Only hits within 128 bytes of a marker count, so scan just those windows.
        bare = re.compile(rb"(\d+\.\d+\.\d+)\x00")
        hits, end = [], -1
        for mp in marks:
            lo, hi = max(mp - 128, end), mp + 128 + 32
            if lo < hi:
                hits.extend(bare.finditer(data, lo, hi))   # overlap is fine: duplicates, no gaps
            end = max(end, mp + 128)
        v = pick(hits, 128)
        if v:
            return v
    # Last resort: the source directory baked into assert/log paths ("../dxvk-3.1.1/src/...").
    # Literal-first pattern + manual separator check: a leading [/\\] class made re crawl.
    for m in re.finditer(re.escape(comp["repo"].split("/")[1].encode()) + rb"-v?(\d+\.\d+(?:\.\d+)?)[/\\]", data):
        if m.start() > 0 and data[m.start() - 1] in b"/\\":
            return m.group(1).decode("ascii")
    m = re.search(rb"F\x00i\x00l\x00e\x00V\x00e\x00r\x00s\x00i\x00o\x00n\x00\x00\x00((?:[0-9A-Za-z.\-+_]\x00)+)", data)
    if m:
        v = m.group(1).decode("utf-16-le", "replace")
        if re.match(r"\d+\.\d+", v) and not v.startswith(("0.0", "1.0.0.0")):
            return v
    return ""


def _sha256(p: Path) -> str:
    h = _hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def prefix_sysdirs(prefix: Path):
    win = prefix / "drive_c" / "windows"
    s32, s64 = win / "system32", win / "syswow64"
    return win.is_dir(), s32, (s64 if s64.is_dir() else None)


def read_prefix_manifest(prefix: Path) -> dict:
    """Load the doctor manifest once, including when several components share a prefix."""
    try:
        data = json.loads((prefix / _PD_MANIFEST).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def detect_installed(prefix: Path, comp: dict, *, manifest_data: Optional[dict] = None) -> dict:
    """-> {"state": none|ok|mixed|unknown, "version": str, "source": manifest|scan, "files": [...]}"""
    ok, s32, s64 = prefix_sysdirs(prefix)
    files = []
    for d, tag in ((s32, "system32"), (s64, "syswow64")):
        if d is None:
            continue
        for dll in comp["dlls"]:
            p = d / f"{dll}.dll"
            if p.is_file():
                files.append((f"{tag}/{dll}.dll", p))
    if manifest_data is None:
        manifest_data = read_prefix_manifest(prefix)
    manifest = manifest_data.get(comp["id"], {})
    if not isinstance(manifest, dict):
        manifest = {}
    res = {"state": "none", "version": "", "source": "", "files": [r for r, _ in files]}
    if not files:
        return res
    # A provenance record is authoritative only if it covers every present
    # component DLL. Checking just the intersection falsely reports an
    # unrelated/partly overwritten installation as healthy.
    mf = manifest.get("files") or {}
    if isinstance(mf, dict) and mf:
        if (set(mf) == {rel for rel, _ in files}
                and all(isinstance(mf[rel], str) and _sha256(p) == mf[rel]
                        for rel, p in files)):
            res.update(state="ok", version=manifest.get("version", ""), source="manifest")
        else:
            res.update(state="mixed", version=manifest.get("version", "") or "?",
                       source="manifest-incomplete")
        return res
    versions, other = set(), 0
    for rel, p in files:
        v = scan_dll_version(p, comp)
        if v is None:
            other += 1
        else:
            versions.add(v)
    if not versions:
        res["state"] = "none"                          # only Wine builtins present
        return res
    real = {v for v in versions if v}
    if len(real) > 1 or (other and real):
        res.update(state="mixed", version=" / ".join(sorted(real)) or "?", source="scan")
    elif real:
        res.update(state="ok", version=next(iter(real)), source="scan")
    else:
        res.update(state="unknown", version="?", source="scan")
    return res


def _gh_release(repo: str) -> dict:
    with net.open_url(f"https://api.github.com/repos/{repo}/releases/latest", timeout=20,
                      accept="application/vnd.github+json", ua=_PD_UA) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _pick_asset(rel: dict, comp: dict) -> Optional[dict]:
    pat = re.compile(comp["asset_re"])
    assets = [a for a in rel.get("assets", []) if pat.match(a.get("name", ""))]
    if not assets:
        return None
    assets.sort(key=lambda a: (a["name"].endswith(".zst"), a["name"]))   # prefer .gz
    return assets[0]


def _extract_archive(path: Path, dest: Path):
    # Never use external `tar -xf`: in .tar.zst it wrote paths to disk before
    # the old post-extraction symlink validation could run.
    safe_archive.extract_tar(path, dest, allow_internal_links=False)


def _cache_dir() -> Path:
    d = Path(os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")) / "drstool" / "prefix-doctor"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cached_release_archive(cache: Path, asset: dict, log) -> Path:
    """Download or reuse an artifact only after checking size and known SHA-256."""
    name = asset.get('name', '')
    if not name or Path(name).name != name or not re.fullmatch(r'[A-Za-z0-9_.+\-]+', name):
        raise RuntimeError(f'unsafe release asset name: {name!r}')
    arch = cache / name
    meta_path = cache / f'{name}.drstool.json'
    size = int(asset.get('size', 0))
    url = asset.get('browser_download_url', '')
    if not isinstance(url, str) or not url.startswith('https://'):
        raise RuntimeError('release asset is missing a secure download URL')
    upstream = asset.get('digest') or ''
    expected = upstream[7:].lower() if re.fullmatch(r'sha256:[0-9a-fA-F]{64}', upstream) else ''
    try:
        saved = json.loads(meta_path.read_text())
    except (OSError, ValueError):
        saved = {}
    pinned = saved.get('sha256', '') if saved.get('url') == url else ''
    good = arch.is_file() and (not size or arch.stat().st_size == size)
    if good:
        h = _sha256(arch)
        good = bool(expected or pinned) and h == (expected or pinned)
    if not good:
        log(f'  downloading {name} …')
        tmp = cache / f'.{name}.{uuid.uuid4().hex}.part'
        try:
            req = urllib.request.Request(url, headers={'User-Agent': _PD_UA})
            with urllib.request.urlopen(req, timeout=60) as response, tmp.open('wb') as stream:
                if not (getattr(response, 'url', None) or url).startswith('https://'):
                    raise RuntimeError('release asset redirected to a non-HTTPS URL')
                shutil.copyfileobj(response, stream, 1 << 20)
            if size and tmp.stat().st_size != size:
                raise RuntimeError('release asset size mismatch')
            h = _sha256(tmp)
            if expected and h != expected:
                raise RuntimeError('release asset SHA-256 mismatch')
            os.replace(tmp, arch)
        finally:
            tmp.unlink(missing_ok=True)
    tx.atomic_write_json(meta_path, {'url': url, 'sha256': h,
                                     'verified_upstream': bool(expected),
                                     'checked_at': int(time.time()), 'size': arch.stat().st_size})
    return arch


def apply_component_update(prefix: Path, comp: dict, rel: dict, backup_root: Path, log) -> int:
    if not isinstance(rel, dict):
        raise RuntimeError('release metadata unavailable')
    asset = _pick_asset(rel, comp)
    if asset is None:
        raise RuntimeError(f"no matching release asset for {comp['name']}")
    tag = re.sub(r"[^A-Za-z0-9._+-]", "_", str(rel.get('tag_name') or 'latest')).lstrip('.') or 'latest'
    cache = _cache_dir() / tag
    cache.mkdir(parents=True, exist_ok=True)
    arch = _cached_release_archive(cache, asset, log)
    work = Path(tempfile.mkdtemp(prefix='pd-', dir=str(cache)))
    try:
        _extract_archive(arch, work)
        tops = [p for p in work.iterdir() if p.is_dir()]
        root = tops[0] if len(tops) == 1 else work
        ok, s32, s64 = prefix_sysdirs(prefix)
        if not ok:
            raise RuntimeError('not a Wine prefix (drive_c/windows missing)')
        jobs = []
        if s64 is not None:
            jobs.extend([(root / comp['d64'], s32, 'system32', 0x8664),
                         (root / comp['d32'], s64, 'syswow64', 0x14c)])
        else:
            jobs.append((root / comp['d32'], s32, 'system32', 0x14c))
        changes = []
        for src, dst, sub, machine in jobs:
            if not src.is_dir():
                continue
            for dll in comp['dlls']:
                f = src / f'{dll}.dll'
                if not f.is_file():
                    continue
                if not dll_ops._is_pe(f, machine):
                    raise RuntimeError(f'invalid or wrong-architecture DLL: {f}')
                target = dst / f.name
                tx.assert_safe_path(target, allow_missing=True)
                if target.is_file():
                    installed_machine = dll_ops._pe_machine(target)
                    if installed_machine != machine:
                        raise RuntimeError(f'unknown or wrong-architecture prefix DLL: {target}')
                changes.append(tx.Change(target, f, f'{sub}/{f.name}', f'{comp["name"]} {rel.get("tag_name", "")}'))
        if not changes:
            raise RuntimeError('archive contained no installable component DLLs')
        try:
            tx.apply(changes, backup_root, log=log,
                     journal_name=f'prefix-{comp["id"]}.json')
        except tx.TransactionCommittedError as ex:
            log(f"  ⚠ DLLs committed, final journal update failed: {ex}")
        # The provenance manifest is only updated AFTER every DLL has been committed.
        mpath = prefix / _PD_MANIFEST
        try:
            man = json.loads(mpath.read_text())
        except (OSError, ValueError):
            man = {}
        if not isinstance(man, dict):
            man = {}
        man[comp['id']] = {'version': str(rel.get('tag_name', '')).lstrip('v'),
                           'files': {f'{Path(c.backup_name)}': _sha256(c.target) for c in changes},
                           'updated': datetime.now().isoformat(timespec='seconds')}
        try:
            tx.atomic_write_json(mpath, man)
        except (OSError, RuntimeError, ValueError) as ex:
            # tx.apply already committed and has a self-sufficient journal.
            # Never count the operation as failed/rolled back in the GUI.
            log(f"  ⚠ {len(changes)} DLLs installed; provenance manifest update failed: {ex}; "
                f"backup retained at {backup_root}")
        return len(changes)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ============================================================================
# DLL Manager — one page for every game on the system:
#   * DLSS SR / RR / FG and Streamline DLLs inside the game folders
#     (builds from NVIDIA's NGX servers, see NgxClient)
#   * DXVK / vkd3d-proton / dxvk-nvapi inside the game's Wine prefix
#     (GitHub releases, see PD_COMPONENTS / apply_component_update)
# Replaces the former "DLSS Updater" and "Prefix Doctor" pages. Game discovery
# and the file swapping live in drstool_core (game_scan / dll_ops).
# ============================================================================


_DLLM_NGX = ("dlss", "dlssd", "dlssg", "sl_sdk_0")
_DLLM_PFX = ("dxvk", "vkd3d", "nvapi")
DLLM_COLS = [("dlss", "DLSS SR"), ("dlssd", "DLSS RR"), ("dlssg", "DLSS FG"), ("sl_sdk_0", "Streamline"),
             ("dxvk", "DXVK"), ("vkd3d", "vkd3d"), ("nvapi", "nvapi")]
_DLLM_PD = {c["id"]: c for c in PD_COMPONENTS}


class PrefixRestoreError(RuntimeError):
    """A partial restore: safe backups remain intact and can be retried."""

    def __init__(self, backup: Path, restored: int, notes: list[str]):
        self.backup, self.restored, self.notes = backup, restored, notes
        super().__init__(f"{restored} file(s) restored; backup retained at {backup}; "
                         + "; ".join(notes))


def prefix_backup_contents(backup: Path) -> List[str]:
    """Display DLLs from current transaction journals and legacy backup layouts."""
    files: set[str] = set()
    for journal in backup.glob('prefix-*.json'):
        try:
            data = json.loads(journal.read_text(encoding='utf-8'))
            for entry in data.get('entries', []):
                target = Path(str(entry.get('target', '')))
                if target.suffix.lower() == '.dll':
                    files.add(f'{target.parent.name}/{target.name}')
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    for base in (backup, backup / 'files'):
        for sub in ('system32', 'syswow64'):
            files.update(f'{sub}/{f.name}' for f in (base / sub).glob('*.dll'))
    return sorted(files)


def restore_prefix_backup(prefix: Path) -> tuple:
    """Copy the newest .drstool-backup/<stamp> DLLs back into the prefix. -> (files, stamp)."""
    bdir = prefix / ".drstool-backup"
    stamps = sorted(x for x in bdir.iterdir() if x.is_dir()) if bdir.is_dir() else []
    if not stamps:
        raise FileNotFoundError("no DLL backups in this prefix")
    last = stamps[-1]
    journals = sorted(last.glob('prefix-*.json'))
    if journals:
        n, problems = 0, []
        for journal in reversed(journals):
            count, notes = tx.restore(last, journal_name=journal.name)
            n += count
            problems.extend(notes)
        if problems:
            # Preserve the backup so the user can resolve external edits.
            if n:
                (prefix / _PD_MANIFEST).unlink(missing_ok=True)
            raise PrefixRestoreError(last, n, problems)
        shutil.rmtree(last)
        # The manifest stores the last applied versions; after restoration a
        # rescan discovers the actual DLLs rather than trusting stale metadata.
        (prefix / _PD_MANIFEST).unlink(missing_ok=True)
        return n, last.name
    # Legacy layout (no transaction journal): only touch a DLL that still holds
    # what the update installed, as recorded in the provenance manifest. Anything
    # else was changed afterwards (or never recorded) and is left in place.
    win = prefix / "drive_c" / "windows"
    installed: dict = {}
    for comp in read_prefix_manifest(prefix).values():
        files = comp.get("files") if isinstance(comp, dict) else None
        if isinstance(files, dict):
            installed.update({str(k): v for k, v in files.items() if isinstance(v, str)})
    n, notes = 0, []

    def _current(rel: str, dst: Path):
        """-> None if dst may be replaced/removed, else a note why not."""
        try:
            digest = _sha256(dst)
        except OSError as ex:
            return f"{rel}: cannot read current file ({ex})"
        if installed.get(rel) == digest:
            return None
        return (f"{rel}: changed after the update or its installed version was not recorded; "
                "left in place")

    for sub in ("system32", "syswow64"):
        for f in (last / sub).glob("*.dll") if (last / sub).is_dir() else []:
            rel, dst = f"{sub}/{f.name}", win / sub / f.name
            try:
                if dst.exists() or dst.is_symlink():
                    if not dst.is_symlink() and _sha256(dst) == _sha256(f):
                        n += 1                   # already restored (an earlier partial run)
                        continue
                    why = _current(rel, dst)
                    if why:
                        notes.append(why)
                        continue
                # The legacy format also needs the newer symlink/dirfd protections.
                tx.atomic_copy(f, dst)
                n += 1
            except OSError as ex:
                notes.append(f"{rel}: {ex}")
    added: list = []
    apath = last / _PD_ADDED
    if apath.exists():                          # files that update created: there was no original
        try:
            added = json.loads(apath.read_text())
            if not isinstance(added, list):
                raise ValueError("not a list")
        except (OSError, ValueError) as ex:
            notes.append(f"{_PD_ADDED} unreadable ({ex}); files the update created were not removed")
            added = []
    for rel in added:
        sub, _, name = str(rel).partition("/")
        if sub in ("system32", "syswow64") and name and "/" not in name and name != "..":
            dst = win / sub / name
            if not (dst.exists() or dst.is_symlink()):
                continue
            why = _current(f"{sub}/{name}", dst)
            if why:
                notes.append(why)
                continue
            try:
                tx.safe_unlink(dst)
                n += 1
            except OSError as ex:
                notes.append(f"{sub}/{name}: could not remove ({ex})")
    if notes:
        # Keep the backup and the manifest (its digests decide the retry).
        raise PrefixRestoreError(last, n, notes)
    try:
        (prefix / _PD_MANIFEST).unlink()
    except OSError:
        pass
    shutil.rmtree(last, ignore_errors=True)    # restored -> the next restore goes one step further back
    return n, last.name


def dllm_cache_dir(b: "NgxBuild") -> Path:
    return user_cache_dir() / "dll-manager" / "ngx" / b.feature / b.version


@dataclass
class DllGameState:
    game: object                                  # game_scan.GameEntry
    dlls: object                                  # game_scan.GameDlls
    prefix: Dict[str, dict] = field(default_factory=dict)   # comp id -> detect_installed()


def dllm_prefix_updatable(st: DllGameState) -> bool:
    g = st.game
    # Steam/Proton and Bottles own their runtime components. DRSTool does not
    # overwrite their DLLs implicitly; users can manage these in the launcher.
    return g.prefix is not None and g.prefix_manager not in ("Proton", "Bottles")


def dllm_plan(st: DllGameState, targets: Dict[str, object], install_missing: bool = False) -> dict:
    """What updating this game to `targets` would touch.
    targets: NGX feature -> NgxBuild, prefix component id -> GitHub release dict.
    -> {"files": [(FoundDll, NgxBuild)], "prefix": [component id]}"""
    files = []
    for kind in _DLLM_NGX:
        b = targets.get(kind)
        if b is None:
            continue
        tv = pe_version.parse_version(b.version)
        for d in st.dlls.of(kind):
            # Unknown versions require an explicit manual decision; normal
            # "update" never silently downgrades a newer DLL.
            if d.version and tv and pe_version.compare(d.version, tv) < 0:
                files.append((d, b))
    prefix = []
    if dllm_prefix_updatable(st):
        for cid in _DLLM_PFX:
            rel = targets.get(cid)
            if not rel or _pick_asset(rel, _DLLM_PD[cid]) is None:
                continue
            inst = st.prefix.get(cid) or {"state": "none", "version": ""}
            if inst["state"] == "none":
                if install_missing:
                    prefix.append(cid)
                continue
            have, latest = _vtuple(inst.get("version", "")), _vtuple(rel.get("tag_name", ""))
            dev = bool(re.search(r"-\d+-g[0-9a-f]+", inst.get("version", "")))
            # Mixed/unknown installations are not safe automatic upgrades.
            if inst["state"] == "ok" and have and latest and _vcmp(have, latest) < 0 and not dev:
                prefix.append(cid)
    return {"files": files, "prefix": prefix}


def dllm_cell(st: DllGameState, cid: str, targets: Dict[str, object]) -> tuple:
    """-> (text, state) with state one of none | ok | old | managed | unknown."""
    if cid in _DLLM_NGX:
        found = st.dlls.of(cid)
        if not found:
            return "—", "none"
        vers = sorted({d.version_str for d in found})
        txt = " / ".join(vers) + (f"  ×{len(found)}" if len(found) > 1 else "")
        b = targets.get(cid)
        if b is None:
            return txt, "unknown"
        tv = pe_version.parse_version(b.version)
        if not tv or any(not d.version for d in found):
            return txt, "unknown"
        old = any(pe_version.compare(d.version, tv) < 0 for d in found)
        return txt, ("old" if old else "ok")
    g = st.game
    if g.prefix is None:
        return "—", "none"
    if not dllm_prefix_updatable(st):
        return st.game.prefix_manager, "managed"
    inst = st.prefix.get(cid)
    if not inst or inst["state"] == "none":
        return "—", "none"
    if inst["state"] == "mixed":
        return tr("mixed"), "unknown"
    if inst["state"] == "unknown":
        return "?", "unknown"
    rel = targets.get(cid)
    if not rel:
        return inst["version"], "unknown"
    return inst["version"], ("old" if cid in dllm_plan(st, {cid: rel})["prefix"] else "ok")


class _DllScanWorker(QThread):
    game_ready = Signal(object)          # DllGameState
    progress = Signal(float, str)
    done = Signal(int, int, bool, object) # scanned, total, cancelled, [errors]

    def __init__(self, custom: List[str], only: Optional[list] = None, parent=None,
                 force_full: bool = False):
        super().__init__(parent)
        self._custom, self._only = list(custom), only
        self._force_full = force_full
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def run(self):
        errors: List[str] = []
        if self._force_full:
            _DLL_VERSIONS.clear()
        if self._only is None:
            self.progress.emit(0.0, "finding games …")
            res = game_scan.scan_all(custom=self._custom)
            games, errors = res.games, list(res.errors)
        else:
            games = list(self._only)
        n = len(games)
        scanned = 0
        # Many games share one prefix (every Lutris game on ~/.wine): inspect it once per scan
        # instead of re-reading and re-hashing the same DLLs for each game.
        seen_pfx: Dict[tuple, dict] = {}
        manifests: Dict[str, dict] = {}
        for i, g in enumerate(games):
            if self._cancel.is_set():
                break
            self.progress.emit(i / max(1, n), g.name)
            try:
                dlls = game_scan.find_dlls(g, force_rescan=self._force_full)
            except Exception as ex:                       # noqa: BLE001 - one game must not stop the scan
                errors.append(f"{g.name}: {ex}")
                dlls = game_scan.GameDlls()
            pref: Dict[str, dict] = {}
            if g.prefix is not None and g.prefix_manager != "Proton":
                prefix_key = str(g.prefix)
                if prefix_key not in manifests:
                    manifests[prefix_key] = read_prefix_manifest(g.prefix)
                for c in PD_COMPONENTS:
                    try:
                        k = (prefix_key, c["id"])
                        if k not in seen_pfx:
                            seen_pfx[k] = detect_installed(
                                g.prefix, c, manifest_data=manifests[prefix_key])
                        pref[c["id"]] = seen_pfx[k]
                    except Exception as ex:               # noqa: BLE001
                        errors.append(f"{g.name} ({c['name']}): {ex}")
            scanned += 1
            self.game_ready.emit(DllGameState(g, dlls, pref))
        save_dll_versions()
        cancelled = self._cancel.is_set()
        if not cancelled:
            self.progress.emit(1.0, "")
        self.done.emit(scanned, n, cancelled, errors)


class _DllOnlineWorker(QThread):
    log = Signal(str, str)
    progress = Signal(float, str)
    ready = Signal(object, object)       # [NgxBuild], {component id: release}

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def run(self):
        builds, rels = [], {}
        self.progress.emit(0.1, "NGX servers …")
        try:
            builds = NgxClient(lambda lvl, msg: self.log.emit(lvl, msg), self._cancel).discover()
        except NgxCancelled:
            self.log.emit("warn", "cancelled")
        except Exception as ex:                           # noqa: BLE001
            self.log.emit("err", f"NGX: {ex}")
        for i, c in enumerate(PD_COMPONENTS):
            if self._cancel.is_set():
                break
            self.progress.emit(0.6 + 0.13 * i, f"GitHub: {c['name']} …")
            try:
                rels[c["id"]] = _gh_release(c["repo"])
            except Exception as ex:                       # noqa: BLE001
                self.log.emit("err", f"GitHub {c['repo']}: {ex}")
        self.progress.emit(1.0, "")
        self.ready.emit(builds, rels)


class _DllUpdateWorker(QThread):
    log = Signal(str, str)
    progress = Signal(float, str)
    finished_ok = Signal(int, int, object)   # files replaced, failures, [GameEntry] touched

    def __init__(self, jobs: list, rels: dict, parent=None):
        super().__init__(parent)
        self._jobs, self._rels = jobs, rels
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def run(self):
        client = NgxClient(lambda lvl, msg: self.log.emit(lvl, msg), self._cancel)
        replaced = failed = 0
        touched = []
        # 1) every NGX build once, into the cache
        needed = {}
        for _st, plan in self._jobs:
            for _d, b in plan["files"]:
                needed[(b.feature, b.vid)] = b
        src_dirs: Dict[tuple, Path] = {}
        for i, b in enumerate(needed.values()):
            if self._cancel.is_set():
                break
            d = dllm_cache_dir(b)
            have = ngx_cache_valid(b, d)
            label = f"{ngx_title(b.feature)} {b.version}"
            if have:
                self.log.emit("info", f"cached: {label}")
                src_dirs[(b.feature, b.vid)] = d
                continue
            self.log.emit("info", f"↓ {label} ({ngx_human(b.size)})")
            self.progress.emit(i / max(1, len(needed)) * 0.5, f"downloading {label}")
            try:
                _names, digest, verified = client.download(b, d)
                src_dirs[(b.feature, b.vid)] = d
                self.log.emit("ok", f"✓ {label}  [sha256 {digest[:16]}… "
                                    f"{'verified' if verified else 'no sidecar, size-checked'}]")
            except NgxCancelled:
                break
            except Exception as ex:                       # noqa: BLE001
                failed += 1
                self.log.emit("err", f"✗ {label}: {ex}")
        # 2) game by game
        n = len(self._jobs)
        prefixes_done = set()                   # games can share a prefix: once per component is enough
        for gi, (st, plan) in enumerate(self._jobs):
            if self._cancel.is_set():
                self.log.emit("warn", "cancelled")
                break
            g = st.game
            self.progress.emit(0.5 + gi / max(1, n) * 0.5, g.name)
            self.log.emit("info", f"── {g.name}  [{g.launcher}]")
            pairs = []
            for d, b in plan["files"]:
                src_dir = src_dirs.get((b.feature, b.vid))
                if src_dir is None:
                    self.log.emit("warn", f"  – {d.path.name}: {ngx_title(b.feature)} {b.version} not downloaded")
                    continue
                if d.kind == game_scan.SL_FEATURE:
                    avail = {p.name.lower(): p for p in src_dir.glob("*.dll")}
                    for f in d.group:
                        src = avail.get(f.name.lower())
                        if src is not None:
                            pairs.append((f, src, f"Streamline {b.version}"))
                        else:
                            self.log.emit("warn", f"  – {f.name}: not part of Streamline {b.version}, left as is")
                else:
                    pairs.append((d.path, src_dir / ngx_target_name(b.feature), f"{ngx_title(b.feature)} {b.version}"))
            if pairs:
                try:
                    res = dll_ops.replace_files(g.key, g.name, pairs, lambda m: self.log.emit("info", m))
                    replaced += len(res.replaced)
                    if res.status == "committed_metadata_error":
                        self.log.emit("warn", f"  ⚠ Files updated, backup metadata incomplete: {res.detail}")
                    failed += sum(1 for _p, why in res.skipped if why != "already this version")
                    if res.backup_dir is not None:
                        self.log.emit("info", f"  backup: {res.backup_dir}")
                except Exception as ex:                   # noqa: BLE001
                    failed += 1
                    self.log.emit("err", f"  ✗ {ex}")
            if plan["prefix"]:
                backup = g.prefix / ".drstool-backup" / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + "-" + uuid.uuid4().hex[:6])
                for cid in plan["prefix"]:
                    if (os.path.realpath(g.prefix), cid) in prefixes_done:
                        self.log.emit("info", "  " + tr("{value_1}: already updated in this shared prefix").format(
                            value_1=_DLLM_PD[cid]["name"]))
                        continue
                    comp, rel = _DLLM_PD[cid], self._rels.get(cid)
                    self.log.emit("info", f"  {comp['name']} → {rel.get('tag_name', '?') if rel else '?'}")
                    try:
                        cnt = apply_component_update(g.prefix, comp, rel, backup,
                                                     lambda m: self.log.emit("info", "  " + m.strip()))
                        replaced += cnt
                        prefixes_done.add((os.path.realpath(g.prefix), cid))
                        self.log.emit("ok", f"  ✓ {cnt} file(s) in the prefix")
                    except Exception as ex:               # noqa: BLE001
                        failed += 1
                        self.log.emit("err", f"  ✗ {comp['name']}: {ex}")
            touched.append(g)
        self.progress.emit(1.0, "")
        self.finished_ok.emit(replaced, failed, touched)


class DllRestoreDialog(QDialog):
    """Backups of one game: DLLs swapped in the game folder and DLLs replaced in its prefix."""

    def __init__(self, st: DllGameState, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr('Restore — {value_1}').format(value_1=st.game.name))
        self.resize(720, 420)
        self._st = st
        self.restored = False
        lay = QVBoxLayout(self)
        lay.addWidget(_pack2_title(tr('Restore — {value_1}').format(value_1=st.game.name),
                                   "Pick a backup. A file the game has replaced since then (an update) is "
                                   "left alone."))
        self._list = QTreeWidget()
        self._list.setHeaderLabels([tr("Backup"), tr("Contents")])
        self._list.setStyleSheet(_pack2_table_ss())
        self._list.setRootIsDecorated(False)
        self._list.header().setSectionResizeMode(1, QHeaderView.Stretch)
        lay.addWidget(self._list, 1)
        for bdir, m in dll_ops.list_backups(st.game.key):
            labels = sorted({e.get("label", "?") for e in m.get("entries", [])})
            it = QTreeWidgetItem([tr('game folder · {value_1}').format(value_1=bdir.name), ", ".join(labels) or "(empty)"])
            it.setData(0, Qt.UserRole, ("dll", bdir))
            self._list.addTopLevelItem(it)
        for bdir, m in dll_ops.unassigned_backups(st.game.key):     # interrupted, owner unknown
            labels = sorted({e.get("label", "?") for e in m.get("entries", [])})
            it = QTreeWidgetItem([tr('needs review · {value_1}').format(value_1=bdir.name),
                                  ", ".join(labels) or "(empty)"])
            it.setToolTip(0, tr("An interrupted update that did not record which game it belongs to. "
                                "Restoring only touches files that still hold the version it installed."))
            it.setData(0, Qt.UserRole, ("dll", bdir))
            self._list.addTopLevelItem(it)
        pb = st.game.prefix / ".drstool-backup" if st.game.prefix is not None else None
        if pb is not None and pb.is_dir():
            stamps = sorted((x for x in pb.iterdir() if x.is_dir()), reverse=True)
            if stamps:
                files = prefix_backup_contents(stamps[0])
                it = QTreeWidgetItem([tr('prefix · {value_1}').format(value_1=stamps[0].name),
                                      ", ".join(files)[:300] or "(no DLL entries)"])
                it.setData(0, Qt.UserRole, ("prefix", st.game.prefix))
                it.setToolTip(0, "The newest prefix backup; restoring it makes the one before it the newest.")
                self._list.addTopLevelItem(it)
        if self._list.topLevelItemCount():
            self._list.setCurrentItem(self._list.topLevelItem(0))
        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setStyleSheet(_MONO_BOX_QSS)
        self._log.setFixedHeight(110)
        lay.addWidget(self._log)
        row = QHBoxLayout()
        row.addStretch(1)
        close = _tool_btn(tr("Close"))
        close.clicked.connect(self.accept)
        row.addWidget(close)
        self._go = QPushButton(tr("Restore selected"))
        self._go.setStyleSheet(btn_ss("primary"))
        self._go.setEnabled(self._list.topLevelItemCount() > 0)
        self._go.clicked.connect(self._restore)
        row.addWidget(self._go)
        lay.addLayout(row)
        if not self._list.topLevelItemCount():
            self._log.setPlainText(tr("No backups for this game."))

    def _restore(self):
        it = self._list.currentItem()
        if it is None:
            return
        kind, where = it.data(0, Qt.UserRole)
        try:
            if kind == "dll":
                folders = list(self._st.game.folders)        # where the launcher says the game is now
                if dll_ops.unlocated(where, folders):
                    d = QFileDialog.getExistingDirectory(
                        self, tr("The game folder moved — where is it now?"),
                        str(folders[0] if folders else Path.home()))
                    if d:
                        folders.insert(0, Path(d))
                n, notes = dll_ops.restore(where, self._log.appendPlainText, folders)
                for note in notes:
                    self._log.appendPlainText("  " + note)
            else:
                n, stamp = restore_prefix_backup(where)
                self._log.appendPlainText(f"  restored {n} file(s) from {stamp}")
        except PrefixRestoreError as ex:
            self.restored = self.restored or ex.restored > 0
            self._log.appendPlainText(f"⚠ Partial restore: {ex.restored} file(s) restored")
            self._log.appendPlainText(f"  Backup retained: {ex.backup}")
            for note in ex.notes:
                self._log.appendPlainText(f"  – {note}")
            return
        except (OSError, ValueError, RuntimeError) as ex:
            self._log.appendPlainText(f"✗ Restore failed: {ex}")
            return
        self._log.appendPlainText(f"✓ {n} file(s) restored")
        self.restored = self.restored or n > 0
        if kind == "prefix":
            self._list.takeTopLevelItem(self._list.indexOfTopLevelItem(it))


class DllManagerWidget(QWidget):
    """Extra Tools › DLL Manager."""

    _LOG_COLORS = {"info": T["text2"], "ok": T["accent_hi"], "warn": T["warn"], "err": T["danger"]}
    _STATE_COLORS = {"none": T["faint"], "ok": T["accent"], "old": T["warn"], "managed": T["muted"],
                     "unknown": T["text2"]}

    def __init__(self, parent=None):
        super().__init__(parent)
        self._qs = QSettings(APP_ID, APP_ID)
        self._states: Dict[str, DllGameState] = {}
        self._items: Dict[str, QTreeWidgetItem] = {}
        self._builds: List["NgxBuild"] = []
        self._rels: Dict[str, dict] = {}
        self._worker: Optional[QThread] = None
        self._scan_worker: Optional[_DllScanWorker] = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 8, 4, 4)
        lay.setSpacing(8)
        lay.addWidget(_title_label(tr("DLL Manager")))
        lay.addWidget(_desc_label(
            tr("Finds the games on this system (Steam, Lutris, Heroic, Bottles and folders you add) and "
            "updates the DLLs they ship: DLSS Super Resolution / Ray Reconstruction / Frame Generation "
            "and Streamline straight from NVIDIA's NGX servers, and DXVK / vkd3d-proton / dxvk-nvapi "
            "inside their Wine prefixes from GitHub. Only files a game already has are replaced; every "
            "replaced file is backed up and can be restored. Proton prefixes are kept in sync by Proton "
            "itself and are left alone. Launchers may put the original files back on a game update or "
            "“verify files”; games with anti-cheat may refuse modified DLLs (they are never selected "
            "automatically). Games that say “… .dll not found”: check one game or click "
            "its row, then use <b>Windows libraries…</b> to install the missing "
            "Visual C++ / DirectX / .NET runtime into that game's Wine prefix.")))
        if _CORE_ERR:
            lay.addWidget(_desc_label("⚠ " + _CORE_ERR))
            lay.addStretch(1)
            self._ok = False
            return
        self._ok = True

        top = FlowLayout()                  # wraps on narrow windows instead of widening the page
        self._scan_btn = _tool_btn(tr("⟳  Scan games"), bold=True)
        self._scan_btn.clicked.connect(lambda: self.scan())    # not clicked(bool) -> only=False
        top.addWidget(self._scan_btn)
        self._full_scan_btn = _tool_btn(tr("Force full rescan"))
        self._full_scan_btn.setToolTip(tr("Ignore the DLL metadata cache and inspect every game directory again"))
        self._full_scan_btn.clicked.connect(lambda: self.scan(force_full=True))
        top.addWidget(self._full_scan_btn)
        self._online_btn = _tool_btn(tr("Check for updates"), bg="#1d2a10", border="#4a7300", fg="#cfe8a8", bold=True)
        self._online_btn.setToolTip(tr("Lists every DLSS / Streamline build on ngx.download.nvidia.com (staged "
                                    "drops included) and the newest DXVK, vkd3d-proton and dxvk-nvapi releases"))
        self._online_btn.clicked.connect(self.check_online)
        top.addWidget(self._online_btn)
        self._tricks_btn = _tool_btn(tr("⊞  Windows libraries…"), bold=True)
        self._tricks_btn.setToolTip(
            tr("Check ONE game or click its row, then install Visual C++ runtimes, DirectX / D3DX, "
            ".NET and other winetricks libraries into that game's Wine prefix. "
            "One game is enough (protontricks is used for Steam/Proton prefixes)."))
        self._tricks_btn.clicked.connect(self._open_tricks)
        top.addWidget(self._tricks_btn)
        add = _tool_btn(tr("Add folder…"))
        add.setToolTip(tr("A game folder or a Wine prefix that the scan does not find on its own"))
        add.clicked.connect(self._add_folder)
        top.addWidget(add)
        self._rm_custom = _tool_btn(tr("Forget folder"))
        self._rm_custom.setToolTip(tr("Remove the selected custom folder from the list"))
        self._rm_custom.clicked.connect(self._forget_folder)
        top.addWidget(self._rm_custom)
        top.add_stretch()
        self._filter = QLineEdit()
        self._filter.setPlaceholderText(tr("filter games…"))
        self._filter.setStyleSheet(_LINEEDIT_QSS)
        self._filter.setFixedWidth(200)
        self._filter.textChanged.connect(lambda _t: self._apply_filter())
        top.addWidget(self._filter)
        self._show = QComboBox()
        self._show.setStyleSheet(_COMBO_QSS)
        for t in ("Games with DLLs / prefixes", "Updates available", "All games"):
            self._show.addItem(tr(t))
        self._show.currentIndexChanged.connect(lambda _i: self._apply_filter())
        top.addWidget(self._show)
        lay.addLayout(top)

        # target versions
        tgt = QFrame()
        tgt.setObjectName("dllmTargets")
        tgt.setAttribute(Qt.WA_StyledBackground, True)
        tgt.setStyleSheet(f"QFrame#dllmTargets {{ background:{T['raised']}; border:1px solid {T['border_hi']};"
                          f" border-radius:8px; }}")
        tg = QVBoxLayout(tgt)
        tg.setContentsMargins(10, 8, 10, 8)
        tg.setSpacing(4)
        tg.addWidget(caption(tr("Update to")))
        cells = FlowLayout(spacing=10)      # 4 per line when there is room, fewer otherwise
        tg.addLayout(cells)
        self._t_on: Dict[str, QCheckBox] = {}
        self._t_ver: Dict[str, QComboBox] = {}
        for cid, title in DLLM_COLS:
            holder = QWidget()
            holder.setMinimumWidth(230)
            cell = QHBoxLayout(holder)
            cell.setContentsMargins(0, 0, 0, 0)
            cb = QCheckBox(title)
            cb.setChecked(True)
            cb.setStyleSheet(f"color:{_ngx_accent(cid) if cid in _DLLM_NGX else T['text2']}; font-weight:700;")
            cb.toggled.connect(lambda _c: self._targets_changed())
            cell.addWidget(cb)
            combo = QComboBox()
            combo.setStyleSheet(_COMBO_QSS)
            combo.setMinimumWidth(110)
            combo.addItem(tr("not checked yet"))
            combo.setEnabled(False)
            combo.currentIndexChanged.connect(lambda _i: self._targets_changed())
            cell.addWidget(combo, 1)
            cells.addWidget(holder)
            self._t_on[cid], self._t_ver[cid] = cb, combo
        self._install_missing = QCheckBox(tr("Also install DXVK / vkd3d / nvapi into prefixes that don't have it"))
        self._install_missing.setStyleSheet(f"color:{T['text2']};")
        self._install_missing.toggled.connect(lambda _c: self._targets_changed())
        tg.addWidget(self._install_missing)
        lay.addWidget(tgt)

        self._tree = QTreeWidget()
        self._tree.setColumnCount(3 + len(DLLM_COLS))
        self._tree.setHeaderLabels([tr("Game"), tr("Launcher")] + [t for _c, t in DLLM_COLS] + [tr("Notes")])
        self._tree.setStyleSheet(_pack2_table_ss())
        self._tree.setUniformRowHeights(True)
        self._tree.setSortingEnabled(True)
        self._tree.sortByColumn(0, Qt.AscendingOrder)
        self._tree.setMinimumHeight(300)
        hh = self._tree.header()
        hh.setSectionResizeMode(0, QHeaderView.Interactive)
        self._tree.setColumnWidth(0, 260)
        for i in range(1, 2 + len(DLLM_COLS)):
            hh.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2 + len(DLLM_COLS), QHeaderView.Stretch)
        self._tree.itemChanged.connect(self._on_item_changed)
        self._tree.currentItemChanged.connect(lambda *_: self._sync_buttons())
        lay.addWidget(self._tree, 1)

        row = QHBoxLayout()
        link_ss = (f"QPushButton{{background:transparent; border:none; color:{T['text2']}; font-size:12px;"
                   f" padding:2px 6px; text-decoration:underline;}} QPushButton:hover{{color:{T['accent_hi']};}}"
                   f" QPushButton:disabled{{color:{T['faint']};}}")
        self._sel_old = QPushButton(tr("Select games with updates"))
        self._sel_none = QPushButton(tr("Clear selection"))
        for b, fn in ((self._sel_old, self._select_outdated), (self._sel_none, self._select_none)):
            b.setStyleSheet(link_ss)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        self._summary = QLabel("")
        self._summary.setStyleSheet(f"color:{T['muted']}; font-size:12px;")
        row.addWidget(self._summary)
        lay.addLayout(row)

        self._bar = QProgressBar()
        self._bar.setRange(0, 1000)
        self._bar.setTextVisible(False)
        self._bar.setFixedHeight(5)
        lay.addWidget(self._bar)

        self._bar_lbl = ElidedLabel()
        self._bar_lbl.setStyleSheet(f"color:{T['text2']}; font-size:11px;")
        lay.addWidget(self._bar_lbl)
        btns = FlowLayout()
        btns.add_stretch()                  # right-aligned, wrapping when the window is narrow
        self._restore_btn = _tool_btn(tr("Restore…"))
        self._restore_btn.setToolTip(tr("Put back the DLLs a previous update replaced in the selected game"))
        self._restore_btn.clicked.connect(self._restore)
        btns.addWidget(self._restore_btn)
        self._open_btn = _tool_btn(tr("Open folder"))
        self._open_btn.clicked.connect(self._open_folder)
        btns.addWidget(self._open_btn)
        self._dl_only = _tool_btn(tr("Download only…"))
        self._dl_only.setToolTip(tr("Save the chosen DLSS / Streamline versions into a folder without "
                                 "touching any game"))
        self._dl_only.clicked.connect(self._download_only)
        btns.addWidget(self._dl_only)
        self._cancel_btn = _tool_btn(tr("Cancel"))
        self._cancel_btn.clicked.connect(self._cancel)
        btns.addWidget(self._cancel_btn)
        self._update_btn = QPushButton(tr("Update selected"))
        self._update_btn.setStyleSheet(btn_ss("primary", "lg"))
        self._update_btn.clicked.connect(self._update)
        btns.addWidget(self._update_btn)
        lay.addLayout(btns)

        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setMaximumBlockCount(3000)
        self._log.setMinimumHeight(120)
        self._log.setStyleSheet(_MONO_BOX_QSS)
        lay.addWidget(self._log)

        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)
        self._sync_buttons()
        QTimer.singleShot(0, self.scan)

    # ── helpers ─────────────────────────────────────────────────────────────
    def _say(self, level: str, msg: str):
        color = self._LOG_COLORS.get(level, T["text2"])
        safe = msg.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        self._log.appendHtml(f'<span style="color:{T["muted"]}">{datetime.now():%H:%M:%S}</span> '
                             f'<span style="color:{color}">{safe}</span>')

    def _custom(self) -> List[str]:
        v = self._qs.value("dllmgr/custom", [])
        if isinstance(v, str):
            v = [v] if v else []
        return [str(x) for x in (v or [])]

    def _busy(self) -> bool:
        return any(w is not None and w.isRunning() for w in (self._worker, self._scan_worker))

    def _tricks_target_state(self) -> Optional[DllGameState]:
        """One ticked game is enough, even if Qt's currentItem is elsewhere.

        Checkboxes are also used for batch DLL updates. With several checked
        games, the highlighted row only identifies a safe, unambiguous target
        if it belongs to that set. With no checks, a highlighted row works.
        """
        selected = self._checked_states()
        if len(selected) == 1:
            return selected[0]
        current = self._current_state()
        if not selected or (current is not None and current in selected):
            return current
        return None

    def _open_tricks(self):
        if self._busy():
            return
        st = self._tricks_target_state()
        if st is None:
            toast(tr("Check one game or highlight one of the checked rows to select its Wine prefix"), "info")
            return
        if st.game.prefix is None:
            toast(tr('{value_1} has no Wine prefix (native game?) — nothing to install into').format(value_1=st.game.name), "warn")
            return
        from .winetricks_dialog import WinetricksDialog
        from drstool_core.prefix_map import other_games
        runner_context = {"game": st.game} if st.game.launcher == "Lutris" else {}
        shared = [g["name"] for g in other_games([s.game for s in self._states.values()], st.game)]
        WinetricksDialog(st.game.prefix, st.game.name, self, shared_with=shared, **runner_context).exec()
        self.scan(only=[st.game])

    def _sync_buttons(self):
        if not self._ok:
            return
        busy = self._busy()
        st = self._current_state()
        self._scan_btn.setEnabled(not busy)
        self._full_scan_btn.setEnabled(not busy)
        self._online_btn.setEnabled(not busy)
        self._cancel_btn.setVisible(busy)
        sel = self._checked_states()
        plan_n = sum(self._plan_size(s) for s in sel)
        self._update_btn.setEnabled(not busy and plan_n > 0)
        self._update_btn.setText(tr('Update {value_1} game(s) · {value_2} item(s)').format(value_1=len(sel),
                                    value_2=plan_n) if sel else tr("Update selected"))
        self._restore_btn.setEnabled(not busy and st is not None)
        self._tricks_btn.setEnabled(not busy)          # without a game it says what to do instead
        self._open_btn.setEnabled(st is not None)
        self._dl_only.setEnabled(not busy and any(isinstance(self._target(c), NgxBuild) for c in _DLLM_NGX))
        self._rm_custom.setEnabled(st is not None and st.game.launcher == "Custom")
        self._sel_old.setEnabled(not busy and bool(self._states))

    def _target(self, cid: str):
        if not self._t_on[cid].isChecked():
            return None
        combo = self._t_ver[cid]
        if not combo.isEnabled() or combo.currentIndex() < 0:
            return None
        return combo.currentData()

    def _targets(self) -> Dict[str, object]:
        return {cid: t for cid, _ in DLLM_COLS if (t := self._target(cid)) is not None}

    def _plan_size(self, st: DllGameState) -> int:
        p = dllm_plan(st, self._targets(), self._install_missing.isChecked())
        return len(p["files"]) + len(p["prefix"])

    def _current_state(self) -> Optional[DllGameState]:
        it = self._tree.currentItem()
        while it is not None and it.parent() is not None:
            it = it.parent()
        return self._states.get(it.data(0, Qt.UserRole)) if it is not None else None

    def _checked_states(self) -> List[DllGameState]:
        out = []
        for key, it in self._items.items():
            if it.checkState(0) == Qt.Checked and key in self._states:
                out.append(self._states[key])
        return out

    # ── scan ────────────────────────────────────────────────────────────────
    def scan(self, only: Optional[list] = None, *, force_full: bool = False):
        if not self._ok:
            return
        if self._busy():
            if only is not None:        # e.g. right after an update: its thread is still winding down
                QTimer.singleShot(250, lambda: self.scan(only=only))
            return
        if only is None:
            self._tree.clear()
            self._states.clear()
            self._items.clear()
        # Sorting a growing QTreeWidget on every new game is quadratic.
        self._tree.setSortingEnabled(False)
        w = _DllScanWorker(self._custom(), only, self, force_full=force_full)
        self._scan_worker = w
        w.game_ready.connect(self._on_game)
        w.progress.connect(self._on_progress)
        w.done.connect(self._on_scan_done)
        w.finished.connect(self._sync_buttons)
        TASKS.track(w, "DLL Manager: scan", _NAV("DLL Manager"), w.progress)
        self._bar_lbl.setText(tr("scanning …"))
        w.start()
        self._sync_buttons()

    def _on_progress(self, frac: float, label: str):
        set_progress(self._bar, int(frac * 1000))
        if label:
            self._bar_lbl.setText(label)

    def _on_game(self, st: DllGameState):
        key = st.game.key
        self._states[key] = st
        self._tree.blockSignals(True)
        it = self._items.get(key)
        if it is None:
            it = QTreeWidgetItem()
            it.setData(0, Qt.UserRole, key)
            it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            it.setCheckState(0, Qt.Unchecked)
            self._tree.addTopLevelItem(it)
            self._items[key] = it
        else:
            it.takeChildren()
        g = st.game
        it.setText(0, g.name)
        it.setToolTip(0, "\n".join(str(f) for f in g.folders) + (f"\nprefix: {g.prefix}" if g.prefix else ""))
        it.setText(1, g.launcher + (f" · {g.note}" if g.launcher == "Heroic" and g.note else ""))
        for d in st.dlls.dlls:
            child = QTreeWidgetItem([str(d.path.parent), ""])
            col = 2 + [c for c, _t in DLLM_COLS].index(d.kind)
            child.setText(col, d.version_str)
            child.setToolTip(0, "\n".join(str(p) for p in (d.group or [d.path])))
            child.setForeground(0, QColor(T["muted"]))
            it.addChild(child)
        self._paint(it, st)
        self._tree.blockSignals(False)
        self._apply_filter_item(it)

    def _paint(self, it: QTreeWidgetItem, st: DllGameState):
        targets = self._targets_all()
        for i, (cid, _t) in enumerate(DLLM_COLS):
            txt, state = dllm_cell(st, cid, targets)
            it.setText(2 + i, txt)
            it.setForeground(2 + i, QColor(self._STATE_COLORS[state]))
        notes = []
        if st.dlls.anti_cheat:
            notes.append("⚠ " + tr("anti-cheat") + ": " + ", ".join(st.dlls.anti_cheat[:2]))
        if st.dlls.truncated:
            notes.append(tr("folder too large, scan stopped early"))
        if st.game.prefix_manager == "Bottles":
            notes.append(tr("Bottles manages DXVK/vkd3d"))
        it.setText(2 + len(DLLM_COLS), "  ·  ".join(notes))
        it.setToolTip(2 + len(DLLM_COLS), "\n".join(notes + ([st.game.note] if st.game.note and
                                                             st.game.launcher != "Heroic" else [])))
        it.setForeground(2 + len(DLLM_COLS), QColor(T["warn"] if st.dlls.anti_cheat else T["muted"]))

    def _targets_all(self) -> Dict[str, object]:
        """Newest-known targets for colouring, independent of the include ticks."""
        out = {}
        for cid, _ in DLLM_COLS:
            combo = self._t_ver[cid]
            if combo.isEnabled() and combo.currentIndex() >= 0 and combo.currentData() is not None:
                out[cid] = combo.currentData()
        return out

    def _on_scan_done(self, n: int, total: int, cancelled: bool, errors: list):
        # One sort for the whole batch; keep normal user sorting after completion.
        self._tree.setSortingEnabled(True)
        for e in errors[:20]:
            self._say("warn", e)
        with_dlls = sum(1 for s in self._states.values() if s.dlls.dlls or s.prefix)
        if cancelled:
            self._bar_lbl.setText(tr('scan cancelled · {value_1}/{value_2} game(s) scanned').format(value_1=n,
                                     value_2=total))
            self._say("warn", self._bar_lbl.text())
        else:
            self._bar_lbl.setText(tr('{value_1} game(s) scanned · {value_2} with DLLs DRSTool can update').format(value_1=n,
                                     value_2=with_dlls))
            self._say("ok", self._bar_lbl.text())
        self._apply_filter()
        self._sync_buttons()

    def _apply_filter(self):
        for it in self._items.values():
            self._apply_filter_item(it)
        self._update_summary()

    def _apply_filter_item(self, it: QTreeWidgetItem):
        st = self._states.get(it.data(0, Qt.UserRole))
        if st is None:
            return
        mode = self._show.currentIndex()
        hide = not matches(words(self._filter.text()), st.game.name)
        if mode == 0:
            # A prefix may have no DXVK/DLSS DLLs at all yet still need
            # winetricks libraries. Keep these games visible in the default view.
            hide = hide or not (st.dlls.dlls or st.game.prefix is not None or
                                any(v.get("state") != "none" for v in st.prefix.values()))
        elif mode == 1:
            hide = hide or self._plan_size_all(st) == 0
        it.setHidden(hide)

    def _plan_size_all(self, st: DllGameState) -> int:
        p = dllm_plan(st, self._targets_all(), False)
        return len(p["files"]) + len(p["prefix"])

    def _update_summary(self):
        shown = sum(1 for it in self._items.values() if not it.isHidden())
        self._summary.setText(tr('{value_1} of {value_2} games shown').format(value_1=shown,
                                 value_2=len(self._items)))

    def _on_item_changed(self, it: QTreeWidgetItem, col: int):
        if col != 0 or it.parent() is not None:
            return
        st = self._states.get(it.data(0, Qt.UserRole))
        if st is not None and it.checkState(0) == Qt.Checked and st.dlls.anti_cheat \
                and not getattr(self, "_bulk", False):
            if QMessageBox.question(self, tr("Anti-cheat"), tr('{value_1} ships {value_2}. Anti-cheat software may refuse to start the game or flag the account when DLLs are changed. Select it anyway?').format(value_1=st.game.name,
                                                               value_2=', '.join(st.dlls.anti_cheat)),
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                self._tree.blockSignals(True)
                it.setCheckState(0, Qt.Unchecked)
                self._tree.blockSignals(False)
        self._sync_buttons()

    def _select_outdated(self):
        self._bulk = True
        try:
            for key, it in self._items.items():
                st = self._states[key]
                want = (not it.isHidden() and not st.dlls.anti_cheat and self._plan_size(st) > 0)
                it.setCheckState(0, Qt.Checked if want else Qt.Unchecked)
        finally:
            self._bulk = False
        self._sync_buttons()

    def _select_none(self):
        self._bulk = True
        try:
            for it in self._items.values():
                it.setCheckState(0, Qt.Unchecked)
        finally:
            self._bulk = False
        self._sync_buttons()

    def _targets_changed(self):
        for key, it in self._items.items():
            self._paint(it, self._states[key])
        self._apply_filter()
        self._sync_buttons()

    # ── online ──────────────────────────────────────────────────────────────
    def check_online(self):
        if not self._ok or self._busy():
            return
        w = _DllOnlineWorker(self)
        self._worker = w
        w.log.connect(self._say)
        w.progress.connect(self._on_progress)
        w.ready.connect(self._on_online)
        w.finished.connect(self._sync_buttons)
        TASKS.track(w, "DLL Manager: check for updates", _NAV("DLL Manager"), w.progress)
        self._say("info", tr("checking NVIDIA NGX and GitHub …"))
        w.start()
        self._sync_buttons()

    def _on_online(self, builds: list, rels: dict):
        self._builds, self._rels = builds, rels
        by_feat: Dict[str, List["NgxBuild"]] = {}
        for b in builds:                       # sorted: feature order, newest first
            by_feat.setdefault(b.feature, []).append(b)
        for cid, _t in DLLM_COLS:
            combo = self._t_ver[cid]
            combo.blockSignals(True)
            combo.clear()
            if cid in _DLLM_NGX:
                for i, b in enumerate(by_feat.get(cid, [])):
                    tag = f" [{b.tag()}]" if b.tag() else ""
                    combo.addItem(f"{b.version}{tag}" + (tr("  (newest)") if i == 0 else ""), b)
            elif rels.get(cid):
                combo.addItem(str(rels[cid].get("tag_name", "?")).lstrip("v") + tr("  (latest release)"), rels[cid])
            if not combo.count():
                combo.addItem(tr("unavailable"), None)
            combo.setEnabled(combo.itemData(0) is not None)
            combo.blockSignals(False)
        n = sum(len(v) for v in by_feat.values())
        self._say("ok", tr("{value_1} NGX builds, {value_2} GitHub releases").format(value_1=n, value_2=len(rels)))
        self._show.setCurrentIndex(1 if self._states else 0)
        self._targets_changed()

    # ── update ──────────────────────────────────────────────────────────────
    def _update(self):
        if self._busy():
            return
        targets = self._targets()
        jobs = []
        files = prefix = 0
        ac = []
        for st in self._checked_states():
            plan = dllm_plan(st, targets, self._install_missing.isChecked())
            if plan["files"] or plan["prefix"]:
                jobs.append((st, plan))
                files += len(plan["files"])
                prefix += len(plan["prefix"])
                if st.dlls.anti_cheat:
                    ac.append(st.game.name)
        if not jobs:
            self._say("info", tr("nothing to update for the selected games and versions"))
            return
        tl = [f"{t}: {self._t_ver[c].currentText().split('  (')[0]}" for c, t in DLLM_COLS if c in targets]
        msg = "\n\n".join((
            tr("Update {value_1} game(s)?").format(value_1=len(jobs)),
            tr("{value_1} DLSS/Streamline location(s) and {value_2} prefix component(s).").format(
                value_1=files, value_2=prefix) + "\n" + tr("Versions:") + " " + ", ".join(tl),
            tr("Originals are backed up (Restore… puts them back).")))
        if ac:
            msg += "\n\n⚠ " + tr("Anti-cheat present in:") + " " + ", ".join(ac[:5])
        if QMessageBox.question(self, tr("DLL Manager"), msg, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        running = [n for n in ("steam", "lutris", "heroic", "bottles") if _proc_running(n)]
        w = _DllUpdateWorker(jobs, self._rels, self)
        self._worker = w
        w.log.connect(self._say)
        w.progress.connect(self._on_progress)
        w.finished_ok.connect(self._on_updated)
        w.finished.connect(self._sync_buttons)
        TASKS.track(w, "DLL Manager: update", _NAV("DLL Manager"), w.progress)
        if running:
            self._say("warn", tr("running: {value_1} — a game that is open keeps the old DLLs until it is restarted").format(
                value_1=", ".join(running)))
        w.start()
        self._sync_buttons()

    def _on_updated(self, replaced: int, failed: int, touched: list):
        text = tr("{value_1} file(s) updated").format(value_1=replaced)
        if failed:
            text += ", " + tr("{value_1} problem(s) — see the log").format(value_1=failed)
        prefixes = {os.path.realpath(g.prefix) for g in touched if g.prefix}
        keys = {g.key for g in touched}
        touched = touched + [s.game for s in self._states.values() if s.game.key not in keys
                             and s.game.prefix and os.path.realpath(s.game.prefix) in prefixes]
        self._say("ok" if not failed else "warn", text)
        self._bar_lbl.setText(text)
        toast(tr('DLL Manager: {value_1}').format(value_1=text), "ok" if not failed else "warn")
        if touched:
            QTimer.singleShot(0, lambda: self.scan(only=touched))

    # ── misc actions ────────────────────────────────────────────────────────
    def _restore(self):
        st = self._current_state()
        if st is None:
            return
        dlg = DllRestoreDialog(st, self)
        dlg.exec()
        if dlg.restored:
            self.scan(only=[st.game])

    def _open_folder(self):
        st = self._current_state()
        if st is None:
            return
        target = st.game.folders[0] if st.game.folders else st.game.prefix
        if target is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def _add_folder(self):
        d = QFileDialog.getExistingDirectory(self, tr("Game folder or Wine prefix"), str(Path.home()))
        if not d:
            return
        cur = self._custom()
        if d not in cur:
            cur.append(d)
            self._qs.setValue("dllmgr/custom", cur)
        e = game_scan.custom_entry(Path(d))
        if e is not None:
            self.scan(only=[e])

    def _forget_folder(self):
        st = self._current_state()
        if st is None or st.game.launcher != "Custom":
            return
        path = st.game.key.split(":", 1)[1]
        self._qs.setValue("dllmgr/custom", [c for c in self._custom()
                                            if str(Path(os.path.expanduser(c))) != path])
        it = self._items.pop(st.game.key, None)
        self._states.pop(st.game.key, None)
        if it is not None:
            self._tree.takeTopLevelItem(self._tree.indexOfTopLevelItem(it))
        self._sync_buttons()

    def _download_only(self):
        sel = [b for c in _DLLM_NGX if isinstance(b := self._target(c), NgxBuild)]
        if not sel or self._busy():
            return
        base = self._qs.value("ngx/base_dir", "") or \
            (QStandardPaths.writableLocation(QStandardPaths.DownloadLocation) or str(Path.home()))
        d = QFileDialog.getExistingDirectory(self, tr("Save the DLLs into…"), str(base))
        if not d:
            return
        self._qs.setValue("ngx/base_dir", d)
        dlss = [b.vid for b in sel if not ngx_is_sl(b.feature)]
        sub = ngx_ver_str(max(dlss)) if dlss else ngx_ver_str(max(b.vid for b in sel))
        dest = Path(d) / sub
        w = _NgxWorker(sel, dest, parent=self)
        self._worker = w
        w.log.connect(self._say)
        w.progress.connect(self._on_progress)
        w.downloaded.connect(lambda ok, bad, where: (
            self._say("ok" if not bad else "warn", f"saved {ok} build(s) to {where}" + (f", {bad} failed" if bad else "")),
            QDesktopServices.openUrl(QUrl.fromLocalFile(where)) if ok else None))
        w.failed.connect(lambda m: self._say("err", m))
        w.finished.connect(self._sync_buttons)
        TASKS.track(w, "DLL Manager: download", _NAV("DLL Manager"), w.progress, w.failed)
        self._say("info", f"downloading {len(sel)} build(s) to {dest}")
        w.start()
        self._sync_buttons()

    def _cancel(self):
        for w in (self._worker, self._scan_worker):
            if w is not None and w.isRunning() and hasattr(w, "cancel"):
                w.cancel()

    def shutdown(self):
        self._cancel()
        for w in (self._worker, self._scan_worker):
            if w is not None and w.isRunning():
                w.requestInterruption()
