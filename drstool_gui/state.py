"""Editor state snapshots, diffs and the undo timeline."""

import time
from typing import Dict, List, Optional

from .base import _as_dict
from .catalog_data import vkd3d_config_tokens
from .gamescope import GamescopeFlagsWidget, normalize_gs_flags
from .i18n import tr
from .launch_line import gamescope_arg_string
from .lookup import _ENV_NAME_RX, canonical_drs_key, canonical_drs_value, drs_lookup
from .widgets import _fmt_drs_value


# ----------------------------------------------------------------------------
# Profile flatten / diff
# ----------------------------------------------------------------------------

def _flat_profile(p) -> Dict[tuple, str]:
    out: Dict[tuple, str] = {}
    if not isinstance(p, dict):
        return out
    for k, v in _as_dict(p.get("settings")).items():
        # Canonical forms: "0x1" vs "0x00000001" (or a decimal ID) is the same
        # setting/value and must not show up as a difference.
        out[("DRS", canonical_drs_key(k).upper())] = canonical_drs_value(drs_lookup(k), v)
    if p.get("arch"):
        out[("Arch", "GPU arch")] = str(p["arch"])
    for k, v in _as_dict(p.get("env_vars")).items():
        out[("Env", str(k))] = str(v)
    if p.get("gamescope_enabled"):
        out[("Gamescope", "enabled")] = "on"
    for k, v in _as_dict(p.get("gamescope_flags")).items():
        out[("Gamescope", str(k))] = str(v)
    return out


def diff_profiles(a, b) -> List[tuple]:
    """(section, key, value_in_a, value_in_b) for every difference; None = absent."""
    fa, fb = _flat_profile(a), _flat_profile(b)
    order = {"Arch": 0, "DRS": 1, "Env": 2, "Gamescope": 3}
    rows = []
    for key in sorted(set(fa) | set(fb), key=lambda k: (order.get(k[0], 9), k[1])):
        va, vb = fa.get(key), fb.get(key)
        if va != vb:
            rows.append((key[0], key[1], va, vb))
    return rows


# ----------------------------------------------------------------------------
# Editor state: one plain dict for everything the launch string is made of
# ----------------------------------------------------------------------------

def empty_state() -> dict:
    return {"settings": {}, "arch": None, "env": {}, "gs_on": False, "gs_flags": {}}


def copy_state(st: dict) -> dict:
    return {"settings": dict(st.get("settings") or {}), "arch": st.get("arch"),
            "env": dict(st.get("env") or {}), "gs_on": bool(st.get("gs_on")),
            "gs_flags": dict(st.get("gs_flags") or {})}


def state_as_profile(st: dict, raw_gs: bool = False) -> dict:
    """Profile-shaped dict. raw_gs keeps gamescope flags while it is off (undo needs
    them; saved profiles don't store them)."""
    return {"settings": dict(st["settings"]), "arch": st["arch"], "env_vars": dict(st["env"]),
            "gamescope_enabled": st["gs_on"],
            "gamescope_flags": dict(st["gs_flags"]) if (st["gs_on"] or raw_gs) else {}}


def state_from_profile(p) -> dict:
    p = p if isinstance(p, dict) else {}
    return {"settings": {canonical_drs_key(k): canonical_drs_value(drs_lookup(k), v)
                         for k, v in _as_dict(p.get("settings")).items() if v is not None and str(v).strip()},
            "arch": str(p["arch"]).strip().upper() if p.get("arch") else None,
            "env": {str(k): str(v) for k, v in _as_dict(p.get("env_vars")).items()
                    if _ENV_NAME_RX.fullmatch(str(k))},
            "gs_on": bool(p.get("gamescope_enabled")),
            "gs_flags": normalize_gs_flags(p.get("gamescope_flags"))[0]}


def overlay_profile(base: dict, top: dict) -> dict:
    """`base` with everything `top` sets on top of it, setting by setting. Gamescope: the flags of
    both count when `top` uses gamescope, otherwise `base` keeps its own."""
    a, b = state_from_profile(base), state_from_profile(top)
    return {"settings": {**a["settings"], **b["settings"]},
            "env_vars": {**a["env"], **{k: v for k, v in b["env"].items() if v != ""}},
            "arch": b["arch"] or a["arch"],
            "gamescope_enabled": a["gs_on"] or b["gs_on"],
            "gamescope_flags": {**(a["gs_flags"] if a["gs_on"] else {}), **(b["gs_flags"] if b["gs_on"] else {})}}


def canon_flat(p) -> Dict[tuple, str]:
    """_flat_profile with DRS ids folded to one spelling — for equality tests."""
    out = {}
    for (sec, key), v in _flat_profile(p).items():
        if sec == "DRS":
            s = drs_lookup(key)
            key = canonical_drs_key(key).upper()
            v = canonical_drs_value(s, v).lower()
        out[(sec, key)] = v
    return out


def state_payload(st: dict) -> dict:
    """Same shape as MainWindow.collect_launch_payload(), computed from a state dict."""
    env: Dict[str, str] = {}
    if st["arch"]:
        env["DXVK_NVAPI_GPU_ARCH"] = st["arch"]
    if st["settings"]:
        env["DXVK_NVAPI_DRS_SETTINGS"] = ",".join(f"{k}={v}" for k, v in st["settings"].items())
    env.update(st["env"])
    gs_flags = dict(st["gs_flags"]) if st["gs_on"] else {}
    gs_cmd = ""
    if st["gs_on"]:
        gs_cmd = " ".join(p for p in ("gamescope", gamescope_arg_string(gs_flags), "--") if p)
        if GamescopeFlagsWidget.MANGOHUD_KEY in gs_flags:
            gs_cmd += " " + GamescopeFlagsWidget.MANGOHUD_PREFIX
    return {"env": env, "drs": dict(st["settings"]), "arch": st["arch"] or "", "gs_on": st["gs_on"],
            "gs_flags": gs_flags, "mangohud": GamescopeFlagsWidget.MANGOHUD_KEY in gs_flags,
            "gs_cmd": gs_cmd}


def _gs_flag_name(flag: str) -> str:
    from .lutris_sync import LutrisSyncWidget
    if flag == GamescopeFlagsWidget.MANGOHUD_KEY:
        return tr("MangoHud (after --)")
    gf = LutrisSyncWidget._flag_lookup().get(flag)
    return f"{gf.name}  ({flag})" if gf else flag


def _change_name(sec: str, key: str) -> str:
    if sec == "DRS":
        s = drs_lookup(key)
        return s.name if s else key
    if sec == "Arch":
        return tr("GPU arch")
    if sec == "Gamescope":
        return "gamescope" if key == "enabled" else f"gamescope {key}"
    return key


def _change_value(sec: str, key: str, val) -> str:
    if val is None:
        return ""
    if sec == "DRS":
        s = drs_lookup(key)
        return _fmt_drs_value(s, val) if s else str(val)
    return str(val) if val != "" else tr("on")


def state_diff(a: dict, b: dict) -> List[tuple]:
    return diff_profiles(state_as_profile(a, True), state_as_profile(b, True))


def describe_change(a: dict, b: dict) -> str:
    rows = state_diff(a, b)
    if not rows:
        return tr("No change")
    if len(rows) == 1:
        sec, key, va, vb = rows[0]
        name = _change_name(sec, key)
        if vb is None:
            return tr("{value_1} cleared").format(value_1=name)
        return f"{name} → {_change_value(sec, key, vb)}"
    names = []
    for sec, key, _va, _vb in rows:
        n = _change_name(sec, key)
        if n not in names:
            names.append(n)
    shown = ", ".join(names[:3]) + (f" +{len(names) - 3}" if len(names) > 3 else "")
    return tr("{value_1} changes: {value_2}").format(value_1=len(rows), value_2=shown)


class UndoTimeline:
    """Linear undo/redo over whole-editor snapshots.

    Consecutive edits of the *same single key* within COALESCE_S collapse into
    one step, so dragging a spin box or typing a value is one undo, not twelve."""
    LIMIT = 150
    COALESCE_S = 1.5

    def __init__(self, state: dict):
        self._items: List[dict] = [dict(state=copy_state(state), label=tr("Session start"),
                                        t=time.time(), key=None)]
        self._idx = 0

    def current(self) -> dict:
        return copy_state(self._items[self._idx]["state"])

    def push(self, state: dict, label: str, key=None):
        del self._items[self._idx + 1:]
        last = self._items[-1]
        now = time.time()
        if (key is not None and last["key"] == key and self._idx > 0
                and now - last["t"] < self.COALESCE_S):
            last.update(state=copy_state(state), label=label, t=now)
            return
        self._items.append(dict(state=copy_state(state), label=label, t=now, key=key))
        if len(self._items) > self.LIMIT:
            self._items = self._items[-self.LIMIT:]
            self._items[0]["label"] = tr("(older history dropped)")
        self._idx = len(self._items) - 1

    def can_undo(self) -> bool:
        return self._idx > 0

    def can_redo(self) -> bool:
        return self._idx < len(self._items) - 1

    def undo_label(self) -> str:
        return self._items[self._idx]["label"] if self.can_undo() else ""

    def redo_label(self) -> str:
        return self._items[self._idx + 1]["label"] if self.can_redo() else ""

    def undo(self) -> Optional[dict]:
        if not self.can_undo():
            return None
        self._idx -= 1
        return self.current()

    def redo(self) -> Optional[dict]:
        if not self.can_redo():
            return None
        self._idx += 1
        return self.current()

    def jump(self, idx: int) -> Optional[dict]:
        if 0 <= idx < len(self._items) and idx != self._idx:
            self._idx = idx
            return self.current()
        return None

    def entries(self) -> List[tuple]:
        return [(i, it["label"], it["t"], i == self._idx) for i, it in enumerate(self._items)]


def single_change_key(a: dict, b: dict):
    rows = state_diff(a, b)
    return (rows[0][0], rows[0][1]) if len(rows) == 1 else None


# ── layered profiles: a profile may name a "base" and store only its differences ──
_META_KEYS = ("notes", "tags")                 # per-profile, never inherited


def _unflat(flat: Dict[tuple, str]) -> dict:
    """Inverse of _flat_profile()."""
    p: dict = {"settings": {}, "arch": None, "env_vars": {}, "gamescope_enabled": False, "gamescope_flags": {}}
    for (sec, key), v in flat.items():
        if sec == "DRS":
            p["settings"][key] = v
        elif sec == "Arch":
            p["arch"] = v
        elif sec == "Env":
            p["env_vars"][key] = v
        elif key == "enabled":
            p["gamescope_enabled"] = True
        else:
            p["gamescope_flags"][key] = v
    return p


def base_chain(profiles: dict, name: str) -> List[str]:
    """[name, its base, the base's base, …] — stops at a missing base or a cycle."""
    chain = []
    while name in profiles and name not in chain:
        chain.append(name)
        p = profiles[name]
        name = p.get("base") if isinstance(p, dict) else None
    return chain


def resolve_layers(profiles: dict, name: str) -> dict:
    """The full profile `name` stands for: its base chain merged, its own values on top."""
    chain = base_chain(profiles, name)
    flat: Dict[tuple, str] = {}
    for n in reversed(chain):
        p = profiles[n]
        for k in (p.get("unset") or []) if n != chain[-1] else []:
            flat.pop(tuple(k), None)
        flat.update(_flat_profile(p))
    out = _unflat(flat)
    me = profiles.get(name)
    if isinstance(me, dict):
        if me.get("base"):
            out["base"] = me["base"]
        out.update({k: me[k] for k in _META_KEYS if k in me})
    return out


def layer_diff(base_full: dict, full: dict) -> dict:
    """What a profile based on `base_full` has to store to come out as `full`."""
    fb, ff = _flat_profile(base_full), _flat_profile(full)
    out = _unflat({k: v for k, v in ff.items() if fb.get(k) != v})
    unset = [list(k) for k in fb if k not in ff]
    if unset:
        out["unset"] = unset
    return out


# ── bisect: one item per setting that can be switched off on its own ──
def bisect_items(st: dict) -> List[tuple]:
    """VKD3D_CONFIG is split into one ("vkd3d", flag) item per flag."""
    flags = vkd3d_config_tokens(st["env"].get("VKD3D_CONFIG", ""))
    return ([("settings", k) for k in st["settings"]]
            + [("env", k) for k in st["env"] if not (k == "VKD3D_CONFIG" and flags)]
            + [("vkd3d", f) for f in flags]
            + ([("gs_on", "")] if st["gs_on"] else []))


def bisect_state(st: dict, keep) -> dict:
    """`st` with only the bisect items in `keep` switched on (the GPU arch always stays)."""
    keep = set(keep)
    out = copy_state(st)
    out["settings"] = {k: v for k, v in st["settings"].items() if ("settings", k) in keep}
    out["env"] = {k: v for k, v in st["env"].items() if ("env", k) in keep}
    flags = [f for f in vkd3d_config_tokens(st["env"].get("VKD3D_CONFIG", "")) if ("vkd3d", f) in keep]
    if flags:
        out["env"]["VKD3D_CONFIG"] = ",".join(flags)
    out["gs_on"] = st["gs_on"] and ("gs_on", "") in keep
    return out
