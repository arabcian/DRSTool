"""Every saved profile as a file of its own in a folder the user chose (no Qt).

The folder is meant for git or Syncthing. DRSTool writes the files and never sends them anywhere.
$XDG_STATE_HOME/drstool/mirror.json remembers what was written last. A file that differs from that was
changed outside: it is reported by incoming(), and save() does not write until that is settled.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from .file_transactions import atomic_write_json, file_lock
from .fsutil import atomic_write
from .full_backup import _hide_home, _own_home

MARK, FORMAT = "drstool_profile", 1
_NAME = re.compile(r".*-[0-9a-f]{8}\.json")
_MAX_BYTES = 4 << 20


class MirrorError(ValueError):
    """The folder cannot be used. The message is for the user."""


@dataclass
class Incoming:
    changed: Dict[str, dict] = field(default_factory=dict)      # profile -> its new content
    removed: List[str] = field(default_factory=list)
    broken: List[str] = field(default_factory=list)             # files that cannot be read (merge conflict …)

    def __bool__(self):
        return bool(self.changed or self.removed or self.broken)


def file_name(profile: str) -> str:
    slug = re.sub(r"[^\w.-]+", "-", profile, flags=re.ASCII).strip("-.")[:60] or "profile"
    return f"{slug}-{hashlib.sha256(profile.encode('utf-8', 'surrogatepass')).hexdigest()[:8]}.json"


class Mirror:
    def __init__(self, folder: Path, state: Optional[Path] = None, home: Optional[Path] = None):
        base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
        self.folder = Path(os.path.realpath(folder))
        self.state = Path(state) if state else base / "drstool" / "mirror.json"
        self.home = str(home or Path.home())

    def _known(self) -> Dict[str, dict]:
        """{file: {"sha", "name"}} as written last; empty for another folder."""
        try:
            data = json.loads(self.state.read_text(encoding="utf-8"))
            files = data["files"] if data["folder"] == str(self.folder) else {}
            return {f: e for f, e in files.items() if isinstance(e["sha"], str) and isinstance(e["name"], str)}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}

    def _files(self) -> Dict[str, bytes]:
        if not self.folder.is_dir():
            raise MirrorError(f"{self.folder}: no such folder")
        out = {}
        for path in sorted(self.folder.iterdir()):
            if _NAME.fullmatch(path.name) and path.is_file() and not path.is_symlink():
                if path.stat().st_size > _MAX_BYTES:
                    raise MirrorError(f"{path}: too large for a profile")
                out[path.name] = path.read_bytes()
        return out

    def _render(self, profiles: Dict[str, dict]) -> Dict[str, tuple]:
        """{file: (profile, document)}"""
        hidden = _hide_home({"profiles": profiles}, self.home)["profiles"]
        return {file_name(n): (n, {MARK: FORMAT, "name": n, "profile": p}) for n, p in hidden.items() if isinstance(p, dict)}

    def _compare(self, files: Dict[str, bytes], profiles: Dict[str, dict]) -> Incoming:
        known, ours, out = self._known(), self._render(profiles), Incoming()
        for name, raw in files.items():
            if name in known and known[name]["sha"] == hashlib.sha256(raw).hexdigest():
                continue
            try:
                doc = json.loads(raw.decode("utf-8"))
                mine = isinstance(doc, dict) and doc.get(MARK) == FORMAT and isinstance(doc.get("profile"), dict)
                if not mine or file_name(str(doc.get("name"))) != name:
                    if name in known:
                        out.broken.append(name)
                    continue                  # another program's file, or a copy under another name
            except (ValueError, RecursionError):
                if name in known or name in ours:
                    out.broken.append(name)
                continue
            if name in ours and ours[name][1]["profile"] == doc["profile"]:
                continue
            out.changed[doc["name"]] = _own_home({"profiles": {"p": doc["profile"]}}, self.home)["profiles"]["p"]
        if any(f in files for f in known):    # none left: an emptied or unmounted folder is filled again
            out.removed = [e["name"] for f, e in known.items() if f not in files and f in ours]
        return out

    def incoming(self, profiles: Dict[str, dict]) -> Incoming:
        return self._compare(self._files(), profiles)

    def save(self, profiles: Dict[str, dict], *, overwrite: bool = False) -> Incoming:
        """Bring the folder up to date. Changes made outside stop it, and are returned, unless
        `overwrite` is set."""
        with file_lock(self.state):
            files = self._files()
            found = self._compare(files, profiles)
            if found and not overwrite:
                return found
            known, written = self._known(), {}
            for name, (profile, doc) in self._render(profiles).items():
                raw = (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8", "surrogatepass")
                if files.get(name) != raw:
                    atomic_write(self.folder / name, raw)
                written[name] = {"sha": hashlib.sha256(raw).hexdigest(), "name": profile}
            for name in files:                # only files that were written here, or that the user gave up
                if name not in written and (name in known or self._is_ours(files[name])):
                    (self.folder / name).unlink(missing_ok=True)
            atomic_write_json(self.state, {"folder": str(self.folder), "files": written})
        return Incoming()

    @staticmethod
    def _is_ours(raw: bytes) -> bool:
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            return False
        return isinstance(doc, dict) and doc.get(MARK) == FORMAT


def take(profiles: Dict[str, dict], found: Incoming) -> Dict[str, dict]:
    """`profiles` with the changes from the folder."""
    return {**{n: p for n, p in profiles.items() if n not in found.removed}, **found.changed}
