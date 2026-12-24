"""GUI language selection, persisted in Qt settings."""
import os
from functools import cache
from PySide6.QtCore import QLocale, QSettings
from drstool_core.i18n import translate, language_tag
from .base import APP_ID


@cache
def _saved_language() -> str:
    """Read once: a changed language applies after a restart, like the rest of Appearance."""
    return str(QSettings(APP_ID, APP_ID).value('appearance/language', 'auto'))


def current_language() -> str:
    return language_tag(os.environ.get('DRSTOOL_LANG') or _saved_language(), QLocale.system().name())


def tr(s: str) -> str:
    return translate(s, current_language())


@cache
def caps(text: str) -> str:
    """Upper case for captions. str.upper() turns the Turkish i into a dotless I."""
    if current_language() == "tr":
        text = text.replace("i", "İ")
    return text.upper()
