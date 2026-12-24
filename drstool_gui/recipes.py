"""Recipes on this machine: the format and the user's file are in drstool_core/recipes.py."""

import logging
import os
from pathlib import Path
from typing import List, Tuple

from drstool_core import recipes as core
from drstool_core.recipes import Recipe

from .i18n import tr
from .launch_import import op_status
from .lookup import (
    _ENV_BY_NAME, _parse_int_any, arch_by_code, canonical_drs_value, detect_real_arch, drs_lookup,
)
from .sysinfo import SYSHUB

_log = logging.getLogger(__name__)

RECIPES: List[Recipe] = core.builtin()


def facts(si=None) -> core.Facts:
    si = si or SYSHUB.info
    return core.Facts(gpu=detect_real_arch(si), no_nvidia=si.nvidia_known_absent, driver=si.nv_major or None,
                      has_ext=si.has_ext, session=si.session, gpus=len(si.vk_gpus) if si.vk_ok else None,
                      ntsync=si.ntsync_dev if si.probed else None)


def condition_text(name: str, value) -> str:
    """A condition in words, e.g. "an RTX 50 or newer GPU"."""
    if name == "min_gpu":
        arch = arch_by_code(value)
        return tr("{gpu} or a newer GPU").format(gpu=arch.name if arch else value)
    return {"vulkan_ext": tr("the Vulkan extension {value}"), "wayland": tr("a Wayland session"),
            "two_gpus": tr("two GPUs"), "ntsync": tr("/dev/ntsync (kernel 6.14+ with CONFIG_NTSYNC)"),
            "driver_min": tr("NVIDIA driver {value} or newer"),
            "driver_max": tr("NVIDIA driver {value} or older")}[name].format(value=value)


def recipe_requirement(r: Recipe, si=None) -> str:
    """What this machine is known to lack for the recipe; "" = nothing."""
    unmet = core.unmet(r, facts(si))
    return tr("Needs {what}").format(what=", ".join(condition_text(n, r.when[n]) for n in unmet)) if unmet else ""


def _problem(o: dict) -> str:
    """Why an operation does not match the catalog, "" if it does."""
    if o["kind"] in ("env", "env_unset"):
        ev = _ENV_BY_NAME.get(o["key"])
        if ev is None:
            return tr("{name} is not in the catalog").format(name=o["key"])
        if o["kind"] == "env" and ev.vtype == "enum" and ev.options and o["value"] not in ev.options:
            return tr("{name} does not know the value {value}").format(name=o["key"], value=o["value"])
    elif o["kind"] in ("drs", "drs_unset"):
        s = drs_lookup(o["key"])
        if s is None:
            return tr("{name} is not in the catalog").format(name=o["key"])
        if o["kind"] == "drs" and s.type == "enum" and not any(
                _parse_int_any(v.val) == _parse_int_any(o["value"]) for v in s.values):
            return tr("{name} does not know the value {value}").format(name=s.name, value=o["value"])
    return ""


def recipe_plan(r: Recipe, si=None) -> Tuple[List[dict], List[str]]:
    """(operations for this machine, notes for the user). A built-in recipe leaves out what the
    catalog does not know, so a catalog edit cannot make it write a misspelt variable; in the
    user's own recipe it stays and is named."""
    ops, notes = [], [tr("Left out: {what}").format(what=n) for n in r.notes]
    for o in core.operations(r, facts(si)):
        why = _problem(o)
        if why:
            notes.append(why if r.mine else tr("Left out: {what}").format(what=why))
            if not r.mine:
                continue
        elif o["kind"] == "drs":
            s = drs_lookup(o["key"])
            o = dict(o, key=s.id, value=canonical_drs_value(s, o["value"]))
        ops.append(o)
    return ops, notes


def recipe_ops(r: Recipe, si=None) -> List[dict]:
    return recipe_plan(r, si)[0]


def recipe_text(r: Recipe) -> Tuple[str, str]:
    """(title, summary) as shown: built-in ones are translated."""
    return (r.title, r.summary) if r.mine else (tr(r.title), tr(r.summary))


def recipe_coverage(r: Recipe, cur: dict) -> tuple:
    """(positive ops already in place, positive ops, fully applied?). Removals only
    count towards "fully applied" — an already-absent variable is not progress."""
    ops = recipe_ops(r)
    pos = [o for o in ops if o["kind"] not in ("env_unset", "drs_unset")]
    done = sum(1 for o in pos if op_status(o, cur) == "same")
    clean = all(op_status(o, cur) == "absent" for o in ops if o not in pos)
    return done, len(pos), bool(pos) and done == len(pos) and clean


def user_store() -> core.UserRecipes:
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return core.UserRecipes(config / "drstool" / "recipes.json")


def all_recipes() -> List[Recipe]:
    try:
        return RECIPES + user_store().load()
    except core.RecipeFileError as ex:              # the gallery shows it
        _log.warning("%s", ex)
        return list(RECIPES)


def ops_from_diff(base: dict, cur: dict) -> List[dict]:
    """Recipe operations that turn editor state `base` into `cur`."""
    ops = [dict(kind="drs", key=k, value=v) for k, v in cur["settings"].items() if base["settings"].get(k) != v]
    ops += [dict(kind="drs_unset", key=k, value=None) for k in base["settings"] if k not in cur["settings"]]
    ops += [dict(kind="env", key=k, value=v) for k, v in cur["env"].items() if base["env"].get(k) != v]
    ops += [dict(kind="env_unset", key=k, value=None) for k in base["env"] if k not in cur["env"]]
    if cur["arch"] and cur["arch"] != base["arch"]:
        ops.append(dict(kind="arch", key="GPU arch", value=cur["arch"]))
    if cur["gs_on"]:
        if not base["gs_on"]:
            ops.append(dict(kind="gs_on", key="enabled", value="on"))
        ops += [dict(kind="gs_flag", key=k, value=v) for k, v in cur["gs_flags"].items() if base["gs_flags"].get(k) != v or not base["gs_on"]]
    return ops
