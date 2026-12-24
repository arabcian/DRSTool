"""After Play: checks in the background whether the written profile reached the game (one message)."""

import logging
import time
from typing import Optional

from PySide6.QtCore import QThread, Signal

from drstool_core import game_scan, launch_check

from .game_card_common import _esc, _when
from .i18n import tr
from .state import state_from_profile, state_payload
from .theme import APPEARANCE, T

_log = logging.getLogger(__name__)


def expected_env(profile: dict) -> dict:
    """The variables a saved profile gives to a game."""
    return dict(state_payload(state_from_profile(profile))["env"])


class LaunchCheckWorker(QThread):
    done = Signal(object)                              # launch_check.Check

    def __init__(self, game, expected: dict, profile: str, fp: str, *, scan_ac: bool):
        super().__init__()
        self.game, self.profile, self.fp = game, profile, fp
        self._expected, self._scan_ac = dict(expected), scan_ac
        self._before = launch_check.pids()             # now, before the launcher is asked to start it

    def _sleep(self, seconds: float):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not self.isInterruptionRequested():
            self.msleep(100)

    def run(self):
        g = self.game
        try:
            if self._scan_ac and game_scan.find_dlls(g).anti_cheat:
                self.done.emit(launch_check.Check("unverified", "anti-cheat"))
                return
            result = launch_check.watch(g.key, self._expected, prefix=g.prefix, folders=g.folders,
                                        ignore=self._before, sleep=self._sleep,
                                        cancelled=self.isInterruptionRequested)
        except Exception:                              # noqa: BLE001 - an extra must never disturb the game start
            _log.exception("launch check failed")
            result = launch_check.Check("unverified", "failed")
        self.done.emit(result)


def make_worker(game, link: dict, profile: Optional[dict], fp: str) -> Optional[LaunchCheckWorker]:
    """None = nothing to check, or the check is switched off. `fp` is what the game was given; the
    caller has made sure that it is `profile`."""
    if not APPEARANCE["launch_check"] or not isinstance(profile, dict):
        return None
    also_ac = APPEARANCE["launch_check_ac"]
    if link.get("ac") and not also_ac:
        return None
    expected = expected_env(profile)
    if not expected:
        return None
    return LaunchCheckWorker(game, expected, link["profile"], fp, scan_ac=not also_ac)


def _names(names: list) -> str:
    return ", ".join(names[:4]) + (" …" if len(names) > 4 else "")


def result_text(game_name: str, check) -> str:
    """The one message about a check ("" = nothing worth saying)."""
    if check.status == "ok":
        text = tr("{game}: all {count} variables of the profile reached the game.").format(
            game=game_name, count=len(check.reached))
        if check.no_nvapi:
            text += " " + tr("No NVAPI library is loaded yet, so the DRS settings may have no effect.")
        return text
    if check.status == "problem":
        parts = []
        if check.missing:
            parts.append(tr("missing: {names}").format(names=_names(check.missing)))
        if check.changed:
            parts.append(tr("different value: {names}").format(names=_names(check.changed)))
        return tr("{game}: {count} variable(s) did not reach the game as set").format(
            game=game_name, count=len(check.missing) + len(check.changed)) + " — " + "; ".join(parts)
    if check.reason in ("cancelled", "anti-cheat"):
        return ""
    return tr("{game}: could not be verified").format(game=game_name) + " — " + reason_text(check.reason)


def reason_text(reason: str) -> str:
    return {"not-found": tr("its process was not found within 3 minutes"),
            "guarded": tr("safe launch started it with other settings"),
            "unreadable": tr("its process cannot be read")}.get(reason, tr("the check failed"))


def card_line(link: dict) -> str:
    """HTML line of the game card about the last check, for the profile that is still linked."""
    check = link.get("check")
    if not isinstance(check, dict) or check.get("profile") != link.get("profile") or not link.get("profile"):
        return ""
    names = [str(n) for f in ("missing", "changed") for n in (check.get(f) or [])]
    if check.get("status") == "ok":
        text, color = tr("✔ Reached the game at the last start"), T["accent"]
    elif check.get("status") == "problem":
        text, color = tr("⚠ Not as set at the last start: {names}").format(names=_names(names)), T["warn"]
    else:
        text, color = tr("Last start could not be verified: {reason}").format(
            reason=reason_text(str(check.get("reason", "")))), T["muted"]
    return (f'<span style="color:{color}">{_esc(text)}</span>'
            f"<br><span style='color:{T['muted']}'>{_esc(_when(check.get('at') or 0))}</span>")
