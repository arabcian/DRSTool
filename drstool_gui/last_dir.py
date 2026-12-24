"""File dialogs open where the same kind of file was picked last time."""

import os
from pathlib import Path

from PySide6.QtCore import QSettings

from .base import APP_ID


def start_dir(kind: str, default: Path | None = None) -> str:
    d = str(QSettings(APP_ID, APP_ID).value(f"dirs/{kind}", "") or "")
    return d if os.path.isdir(d) else str(default or Path.home())


def start_file(kind: str, name: str) -> str:
    return os.path.join(start_dir(kind), name)


def keep_dir(kind: str, path: str) -> None:
    QSettings(APP_ID, APP_ID).setValue(f"dirs/{kind}", os.path.dirname(path))
