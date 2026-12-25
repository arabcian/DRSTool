"""Game card: the ProtonDB tile and the Steam appid lookup behind it."""

import time

from PySide6.QtCore import QThread, Signal

from drstool_core import game_info

from . import game_hints as _gh
from .game_card_common import _ago, _esc, _rows_html
from .game_hints import _HintWorker, pick_appid
from .i18n import tr
from .links import LINKS
from .tasks import TASKS
from .theme import T
from .toasts import toast

_TIER_COLOR = {"platinum": "#b9cde4", "gold": "#d8b638", "silver": "#b0b6c0", "bronze": "#cd8a4a",
               "borked": T["danger"], "native": T["accent"]}
_PDB_TTL = 7 * 86400         # a ProtonDB summary older than this is fetched again when the game is opened
_MISS_TTL = 30 * 86400       # a game that matched no Steam app is searched for again only after this


class _AppidFindWorker(QThread):
    """Steam store search by game name (network); the card decides what the matches mean."""
    done = Signal(object, str)            # [match dicts], error text

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self._name = name

    def run(self):
        try:
            self.done.emit(_gh.steam_appid_search(self._name), "")
        except Exception as ex:           # noqa: BLE001
            self.done.emit([], str(ex))


class ProtonDbMixin:
    """ProtonDB tile of GameCardWidget."""

    def _render_pdb(self, p: dict):
        if self.t_pdb.gauge is not None:
            self.t_pdb.gauge.set_tier("")            # shown again below when there is a tier
        appid = p.get("appid", "")
        is_steam = bool(game_info.steam_appid(self.game))
        self._appid.setVisible(not is_steam)
        if not self._appid.hasFocus():
            self._appid.setText(appid if not is_steam else "")
        busy = self._busy is not None and self.game is not None and self._busy[1] == self.game.key
        self._pdb_btn.setEnabled(not busy)           # always available: with no appid it searches Steam
        if self._over is not None and self.game is not None and self._over[0] == self.game.key:
            self.t_pdb.set(self._over[1], self._over[2], self._over[3])
            return
        pd = p.get("protondb")
        if p.get("error"):
            self.t_pdb.set("?", _esc(p["error"]), T["danger"])
        elif not appid:
            self.t_pdb.set(tr("no appid"), tr("Press Fetch to find this game on Steam, or type its Steam appid."),
                           T["muted"])
        elif p.get("norating"):
            self.t_pdb.set(tr("no rating"), tr('ProtonDB has no summary for appid {value_1} yet.').format(value_1=appid), T["muted"])
        elif not pd or not pd.get("tier"):
            self.t_pdb.set(tr("not fetched"), tr('appid {value_1}').format(value_1=appid), T["muted"])
        else:
            tier = str(pd.get("tier"))
            rows = [(tr("trending"), str(pd.get("trendingTier") or "—"), _TIER_COLOR.get(str(pd.get("trendingTier")), "")),
                    (tr("best reported"), str(pd.get("bestReportedTier") or "—"),
                     _TIER_COLOR.get(str(pd.get("bestReportedTier")), "")),
                    (tr("reports"), str(pd.get("total") or "—"), ""), (tr("confidence"), str(pd.get("confidence") or "—"), "")]
            ac = p.get("awacy")
            if ac:
                rows.append((tr("anti-cheat"), f"{ac.get('status') or '?'} ({', '.join(ac.get('anticheats') or [])})",
                             {"Supported": T["accent"], "Running": T["accent"], "Broken": T["danger"],
                              "Denied": T["danger"]}.get(ac.get("status"), T["warn"])))
            self.t_pdb.set(tier.capitalize(), _rows_html(rows) +
                           tr('<br><span style="color:{value_1}">appid {value_2} · fetched {value_3}</span>').format(value_1=T['muted'],
                              value_2=_esc(appid),
                              value_3=_ago(p.get('ts', 0))),
                           _TIER_COLOR.get(tier, T["text"]))
            if self.t_pdb.gauge is not None:
                self.t_pdb.gauge.set_tier(tier, _TIER_COLOR.get(tier, ""))

    def _known_appid(self) -> str:
        """The Steam appid of this game: its own (Steam) or the one remembered for it."""
        if self.game is None:
            return ""
        return game_info.steam_appid(self.game) or str(self.link().get("appid") or "")

    def _link_time(self, field: str) -> float:
        try:
            return float(self.link().get(field) or 0)
        except (TypeError, ValueError):
            return 0.0

    def _save_appid(self):
        """Editing finished: remember a typed appid (no lookup; Enter or Fetch does that)."""
        if self.game is None or game_info.steam_appid(self.game):
            return
        v = self._appid.text().strip()
        if v and not v.isdigit():
            toast(tr("A Steam appid is a number"), "warn")
            return
        if v != (self.link().get("appid") or ""):
            LINKS.set_field(self.game.key, "appid", v, name=self.game.name)

    def _begin(self, value: str, detail: str) -> int:
        """Show a running lookup on the tile; returns the request number that must still be current."""
        self._req += 1
        self._busy = (self._req, self.game.key)
        self._over = (self.game.key, value, detail, T["muted"])
        self._render_pdb(self._info.get("pdb") or {})
        self._equalize()
        return self._req

    def _end(self, token: int) -> bool:
        """True when `token` is still the running request (a newer one or a switch to another game wins)."""
        if self._busy is None or self._busy[0] != token:
            return False
        self._busy = None
        return True

    def _set_over(self, value: str, detail: str, colour: str):
        self._over = (self.game.key, value, detail, colour)
        self._render_pdb(self._info.get("pdb") or {})
        self._equalize()

    def _auto_pdb(self):
        """Opening a game: ProtonDB summary from the cache when fresh, otherwise look it up now."""
        appid = self._known_appid()
        if appid:
            pd = self._info.get("pdb") or {}
            fresh = bool(pd.get("protondb")) and time.time() - float(pd.get("ts") or 0) < _PDB_TTL
            if not fresh:
                self._start_pdb(appid, False)
            return
        if self._link_time("appid_miss") and time.time() - self._link_time("appid_miss") < _MISS_TTL:
            self._set_over(tr("not on Steam"), tr("No Steam game matched this title (searched again after 30 days). "
                           "Type its appid to set it yourself."), T["muted"])
            return
        self._find_appid()

    def _find_appid(self):
        """No appid known: search Steam by the game's name."""
        g = self.game
        token = self._begin(tr("looking up …"), tr('searching Steam for “{value_1}”').format(value_1=g.name))
        w = _AppidFindWorker(g.name, self)
        self._threads = [t for t in self._threads if t.isRunning()] + [w]
        w.done.connect(lambda items, err, t=token, k=g.key: self._on_found(t, k, items, err))
        TASKS.track(w, f"ProtonDB: find appid for {g.name}")
        w.start()

    def _on_found(self, token: int, key: str, items, err: str):
        if not self._end(token) or self.game is None or self.game.key != key:
            return
        if err:
            self._set_over("?", tr('Steam search failed: {value_1}').format(value_1=err), T["danger"])
            return
        best = pick_appid(list(items or []))
        if best is not None:                        # a clear winner: take it, the user can still change it
            if not game_info.steam_appid(self.game):
                LINKS.set_field(key, "appid", best["id"], name=self.game.name)
                LINKS.set_field(key, "appid_miss", "")
            self._appid.setText(best["id"])
            self._start_pdb(best["id"], False)
            return
        if items:
            self._set_over(tr("choose"), tr('{value_1} Steam games look similar: type the right appid above, or pick it in Game hints.').format(value_1=len(items)), T["warn"])
            return
        LINKS.set_field(key, "appid_miss", str(time.time()))
        self._set_over(tr("not on Steam"), tr("No Steam game matched this title. Type its appid to set it yourself."),
                       T["muted"])

    def _start_pdb(self, appid: str, force: bool):
        key = self.game.key
        token = self._begin(tr("fetching …"), tr('appid {value_1} · ProtonDB').format(value_1=appid))
        th = _HintWorker(appid, force, self)
        self._threads = [t for t in self._threads if t.isRunning()] + [th]
        th.done.connect(lambda res, t=token, k=key, a=appid: self._on_pdb(t, k, a, res))
        TASKS.track(th, f"ProtonDB: {appid}")
        th.start()

    def _use_appid(self, text: str, force: bool):
        """Typed appid (Enter): remember it for this game and fetch its summary."""
        g = self.game
        if g is None or not text:
            return
        if not text.isdigit():
            toast(tr("A Steam appid is a number"), "warn")
            return
        if not game_info.steam_appid(g) and text != str(self.link().get("appid") or ""):
            LINKS.set_field(g.key, "appid", text, name=g.name)
        if self._link_time("appid_miss"):
            LINKS.set_field(g.key, "appid_miss", "")
        self._start_pdb(text, force)

    def _fetch_pdb(self):
        """Fetch button: the typed or remembered appid, forced to refresh; without one, search Steam."""
        if self.game is None:
            return
        typed = "" if game_info.steam_appid(self.game) else self._appid.text().strip()
        appid = typed or self._known_appid()
        if appid:
            self._use_appid(appid, True)
        else:
            self._find_appid()

    def _on_pdb(self, token: int, key: str, appid: str, res: dict):
        if not self._end(token) or self.game is None or self.game.key != key:
            return
        self._over = None
        p = {"appid": appid, "protondb": res.get("protondb"), "ts": res.get("ts", time.time())}
        if not res.get("protondb"):
            p["norating"] = True
        self._info["pdb"] = p
        self._render_pdb(p)
        self._equalize()
