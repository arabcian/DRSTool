"""Which major release line a tool version belongs to (no Qt).

Proton, Wine, DXVK and vkd3d builds of different major versions are installed side by side, so
an installed build is only updated by a newer one of its own major: GE-Proton10-34 is not
replaced by GE-Proton11-1. A line of None means that the label carries no usable major; such a
build is compared with the newest release of the tool.
"""
from __future__ import annotations

import re
from typing import Callable, Dict, Iterable, Optional, TypeVar

# Release sources whose labels are run ids or branch names, not versions.
_NO_LINES = ("actions", "branch", "stl")
_V = TypeVar("_V")


def major_line(label: str, src: str = "", fixed_dir: str = "") -> Optional[int]:
    """'GE-Proton10-34' -> 10, 'cachyos-11.0-20260429-slr' -> 11, 'v2.7.1' -> 2.

    A tool that always unpacks into one folder (`fixed_dir`) cannot hold two majors at once,
    and a number of four digits or more is a date or a build counter, not a major.
    """
    if src in _NO_LINES or fixed_dir:
        return None
    m = re.search(r"\d+", str(label or ""))
    return int(m.group()) if m and len(m.group()) < 4 else None


def newest_by_line(releases: Iterable[_V], line_of: Callable[[_V], Optional[int]]) -> Dict[Optional[int], _V]:
    """`releases` newest first -> {line: its newest release}; key None holds the newest of all."""
    out: Dict[Optional[int], _V] = {}
    for r in releases:
        out.setdefault(None, r)
        out.setdefault(line_of(r), r)
    return out


def newer_major(line: Optional[int], by_line: Dict[Optional[int], _V]) -> Optional[_V]:
    """The newest release of the highest major above `line`, or None."""
    if line is None:
        return None
    top = max((n for n in by_line if n is not None), default=line)
    return by_line[top] if top > line else None
