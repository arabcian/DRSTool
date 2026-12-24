#!/usr/bin/env python3
"""Remove the Qt libraries that nothing in the pruned PySide6 folder needs, then check the rest.

    appimage_prune.py .../site-packages/PySide6

Starts from the three modules DRSTool imports and the plugins that were kept, follows DT_NEEDED and
deletes every other library in Qt/lib. Fails when a file needs a newer glibc than the wheels promise.
"""
import re
import subprocess
import sys
from pathlib import Path

GLIBC = (2, 35)                               # Ubuntu 22.04; the PySide6 wheel needs 2.34


def dynamic(path: Path) -> list:
    out = subprocess.run(["objdump", "-p", str(path)], capture_output=True, text=True, check=True).stdout
    versions = [tuple(map(int, v.split("."))) for v in re.findall(r"GLIBC_(\d+\.\d+)", out)]
    if max(versions, default=(0,)) > GLIBC:
        sys.exit(f"{path.name} needs glibc {max(versions)}")
    return re.findall(r"NEEDED\s+(\S+)", out)


def main() -> None:
    qt = Path(sys.argv[1])
    lib = qt / "Qt/lib"
    todo = [p for folder in (qt, qt.parent / "shiboken6", qt / "Qt/plugins") for p in folder.rglob("*.so*")
            if p.is_file() and lib not in p.parents]
    for needed in ("QtCore.abi3.so", "QtGui.abi3.so", "QtWidgets.abi3.so", "Qt/plugins/platforms/libqxcb.so",
                   "Qt/plugins/platforms/libqwayland.so"):
        if not (qt / needed).is_file():
            sys.exit(f"missing: {needed}")
    keep = set()
    while todo:
        for name in dynamic(todo.pop()):
            if name not in keep and (lib / name).is_file():
                keep.add(name)
                todo.append(lib / name)
    for path in lib.iterdir():
        if path.is_file() and path.name not in keep:
            path.unlink()
    print(f"Qt libraries kept: {len(keep)}")


if __name__ == "__main__":
    main()
