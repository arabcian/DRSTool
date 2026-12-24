#!/usr/bin/env python3
"""DRSTool — dxvk-nvapi / NVIDIA DRS profile editor with Proton, DXVK, VKD3D and gamescope tooling.

Entry script. The GUI lives in the ``drstool_gui`` package (``drstool_gui.app.main``), the
Qt-free helpers and the catalog data in ``drstool_core``.
"""
import gc
import sys
from pathlib import Path

# git checkout: drstool_gui / drstool_core sit next to this file
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from drstool_core import appimage  # noqa: E402

appimage.leave_environment()        # before anything reads the environment or starts a program

# Every game start through --run pays for these imports. The garbage collector finds nothing in
# them, so it waits until they are done and then leaves these objects alone.
_gc_on = gc.isenabled()
gc.disable()
from drstool_gui.app import main  # noqa: E402

gc.freeze()
if _gc_on:
    gc.enable()

if __name__ == "__main__":
    main()
