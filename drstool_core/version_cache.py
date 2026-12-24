"""Versions read out of DLLs, remembered across program starts (no Qt).

Finding the version of a DXVK / vkd3d-proton DLL means searching the whole file, and a library
with 60 prefixes holds about 2 GB of them. A result is reused only while the file's size, inode,
mtime and ctime are the ones it was read with, so a replaced or edited DLL is always read again.
"""

import json
import logging
import os
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Optional

from .fsutil import atomic_write

_log = logging.getLogger(__name__)

_FORMAT = 1
# A file written this shortly before it was read may change again without a new timestamp
# (coarse filesystem clocks), so such a result is not written to disk.
_SETTLE_NS = 2_000_000_000


def _signature(st: os.stat_result) -> tuple:
    # No st_dev: btrfs and network filesystems hand out a new one on every mount.
    return st.st_size, st.st_ino, st.st_mtime_ns, st.st_ctime_ns


class VersionCache:
    LIMIT = 8192

    def __init__(self, rules: str):
        """`rules` identifies how versions are found; a file written under other rules is ignored."""
        self._rules = rules
        self._lock = threading.RLock()
        self._items: "OrderedDict[tuple, tuple]" = OrderedDict()   # (path, kind) -> (signature, version, settled)
        self._loaded: Optional[Path] = None
        self._dirty = False

    def __len__(self) -> int:
        return len(self._items)

    def get(self, path, kind: str, st: os.stat_result) -> tuple:
        """(True, version) when the file is unchanged since it was read, else (False, None)."""
        key = (str(path), kind)
        with self._lock:
            hit = self._items.get(key)
            if hit is None or hit[0] != _signature(st):
                return False, None
            self._items.move_to_end(key)
            return True, hit[1]

    def put(self, path, kind: str, st: os.stat_result, version: Optional[str]) -> None:
        """`st` must have been taken before the file was read."""
        settled = max(st.st_mtime_ns, st.st_ctime_ns) + _SETTLE_NS < time.time_ns()
        key = (str(path), kind)
        with self._lock:
            self._items[key] = (_signature(st), version, settled)
            self._items.move_to_end(key)
            while len(self._items) > self.LIMIT:
                self._items.popitem(last=False)
            self._dirty = self._dirty or settled

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._dirty = True

    def load(self, file: Path) -> None:
        """Add what an earlier run stored; read once per file. Known entries win."""
        with self._lock:
            if self._loaded == file:
                return
            self._loaded = file
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
                if data["format"] != _FORMAT or data["rules"] != self._rules:
                    return
                stored = OrderedDict()
                for path, kind, version, *sig in data["files"]:
                    if len(sig) == 4 and (version is None or isinstance(version, str)):
                        stored[(path, kind)] = (tuple(sig), version, True)
            except (OSError, ValueError, KeyError, TypeError):
                return                          # missing or damaged: everything is read again
            stored.update(self._items)
            self._items = stored
            while len(self._items) > self.LIMIT:
                self._items.popitem(last=False)

    def save(self, file: Path) -> None:
        """Write the settled results, if there are new ones. Never raises: it is only a cache."""
        with self._lock:
            if not self._dirty:
                return
            self._dirty = False
            files = [[path, kind, version, *sig]
                     for (path, kind), (sig, version, settled) in self._items.items() if settled]
        try:
            atomic_write(file, json.dumps({"format": _FORMAT, "rules": self._rules, "files": files},
                                          separators=(",", ":")))
        except (OSError, ValueError):
            _log.debug("version cache not saved", exc_info=True)
