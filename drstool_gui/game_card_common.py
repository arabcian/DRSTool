"""Small formatting helpers shared by the game card and its parts."""

import time
from datetime import datetime
from typing import List

from .i18n import tr
from .theme import T


def _ago(ts: float) -> str:
    if not ts:
        return ""
    d = max(0, time.time() - ts)
    for unit, sec in (("d", 86400), ("h", 3600), ("min", 60)):
        if d >= sec:
            return tr("{value_1} %s ago" % unit).format(value_1=int(d // sec))
    return tr("just now")


def _when(ts: float) -> str:
    return f"{datetime.fromtimestamp(ts):%Y-%m-%d %H:%M}  ·  {_ago(ts)}" if ts else ""


def _esc(s: str) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _rows_html(rows: List[tuple]) -> str:
    """[(label, value, color)] as a two-column table."""
    out = []
    for label, value, color in rows:
        out.append(f'<tr><td style="color:{T["muted"]}; padding-right:14px;">{_esc(label)}</td>'
                   f'<td style="color:{color or T["text"]}; font-family:monospace;">{_esc(value)}</td></tr>')
    return "<table cellspacing=0 cellpadding=1>" + "".join(out) + "</table>"
