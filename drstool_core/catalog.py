"""Loads the DRSTool catalog from the JSON files in ``drstool_core/data/`` or from a newer signed
catalog package (``catalog_package.py``).

Qt-free. Fields that equal the dataclass default are omitted from the files, so an entry
only has to spell out what is special about it.

    gpu_archs.json          list of GPUArch
    drs_settings.json       list of Setting (values / bits / presets nested)
    env_vars.json           {group name: [EnvVarDef, ...]} — group order is the sidebar order
    gamescope_flags.json    list of GamescopeFlagDef
    dxvk_config_keys.json   [[key, kind, options-or-default, description], ...]
    vkd3d_config_descs.json {VKD3D_CONFIG flag: description}
    recipes.json            built-in recipes (format: recipes.py)
    whats_new.json          what each catalog update added or changed
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Callable, Dict, List, Tuple

from .models import (BitField, EnvVarDef, GamescopeFlagDef, GPUArch, Preset, Setting,
                     SettingValue)

DATA_DIR = Path(__file__).resolve().parent / "data"


def builtin(name: str):
    """A data file as this DRSTool came with it."""
    with open(DATA_DIR / name, encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def package():
    """The installed catalog package in use, or None. Looked up once: a new one needs a restart."""
    from . import catalog_package
    return catalog_package.newest()


def read(name: str):
    """A catalog file, from the catalog package in use if there is one."""
    found = package()
    if found is None:
        return builtin(name)
    if name == "translations_tr.json":          # the program's own texts are in the built-in file
        return {**builtin(name), **found.read(name)}
    return found.read(name)


def _setting(d: dict) -> Setting:
    d = dict(d)
    d["values"] = [SettingValue(**v) for v in d.get("values", [])]
    d["bits"] = [BitField(**b) for b in d.get("bits", [])]
    d["presets"] = [Preset(**p) for p in d.get("presets", [])]
    return Setting(**d)


def gpu_archs(read: Callable = read) -> List[GPUArch]:
    return [GPUArch(**d) for d in read("gpu_archs.json")]


def drs_settings(read: Callable = read) -> List[Setting]:
    return [_setting(d) for d in read("drs_settings.json")]


def env_var_groups(read: Callable = read) -> Dict[str, List[EnvVarDef]]:
    return {g: [EnvVarDef(**d) for d in items] for g, items in read("env_vars.json").items()}


def gamescope_flags(read: Callable = read) -> List[GamescopeFlagDef]:
    return [GamescopeFlagDef(**d) for d in read("gamescope_flags.json")]


def recipes(read: Callable = read) -> List[dict]:
    return read("recipes.json")["recipes"]


def whats_new(read: Callable = read) -> List[dict]:
    """Catalog updates, newest first: {date, env, dxvk_config, drs, …, changed}."""
    return read("whats_new.json")["releases"]


def dxvk_config_keys(read: Callable = read) -> List[Tuple]:
    return [tuple(k) for k in read("dxvk_config_keys.json")]


def vkd3d_config_descs(read: Callable = read) -> Dict[str, str]:
    return read("vkd3d_config_descs.json")


def problems(read: Callable) -> List[str]:
    """What is wrong with the catalog that `read` gives; for the built-in one and for packages."""
    out: List[str] = []

    def unique(what: str, names: list) -> None:
        for name in sorted({n for n in names if names.count(n) > 1}):
            out.append(f"{what}: {name} is there twice")

    def one_of(what: str, value: str, allowed: tuple) -> None:
        if value not in allowed:
            out.append(f"{what}: unknown kind {value!r}")

    settings = drs_settings(read)
    unique("drs_settings", [s.id.upper() for s in settings])
    for s in settings:
        if not re.fullmatch(r"0x[0-9A-Fa-f]{1,8}", s.id):
            out.append(f"drs_settings: invalid id {s.id!r}")
        one_of(s.id, s.type, ("enum", "numeric", "hex", "hex-preset", "bitfield"))
        if s.type == "enum" and not s.values or s.type == "bitfield" and not s.bits:
            out.append(f"{s.id}: {s.type} without entries")
    variables = [v for group in env_var_groups(read).values() for v in group]
    unique("env_vars", [v.name for v in variables])
    for v in variables:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", v.name):
            out.append(f"env_vars: invalid name {v.name!r}")
        if v.vtype in ("enum", "flags") and not v.options:
            out.append(f"{v.name}: {v.vtype} without options")
        if not set(v.exclusive) <= set(v.options):
            out.append(f"{v.name}: exclusive entry not in options")
    flags = gamescope_flags(read)
    unique("gamescope_flags", [f.flag for f in flags])
    for f in flags:
        one_of(f.flag, f.kind, ("toggle", "int", "enum", "string"))
        if not f.flag.startswith("-") or f.kind == "enum" and not f.options:
            out.append(f"{f.flag}: invalid flag or no options")
    unique("gpu_archs", [a.code for a in gpu_archs(read)])
    keys = dxvk_config_keys(read)
    unique("dxvk_config_keys", [k[0] for k in keys])
    out += [f"dxvk_config_keys: {k[0]} is invalid" for k in keys
            if len(k) != 4 or k[1] == "enum" and not isinstance(k[2], list)]
    for name, texts in (("vkd3d_config_descs", vkd3d_config_descs(read)), ("translations_tr", read("translations_tr.json"))):
        out += [f"{name}: {k} has no text" for k, v in texts.items() if not isinstance(v, str) or not v]
    if not isinstance(whats_new(read)[0]["env"], list):
        out.append("whats_new: no list of variables")
    unique("recipes", [r["id"] for r in recipes(read)])
    out += [f"recipes: {r['id']} is incomplete" for r in recipes(read) if not (r["title"] and r["ops"])]
    for name, part, kind in (("driver_notes.json", "notes", list), ("compatibility_rules.json", "env", dict),
                             ("setting_dependencies.json", "rules", list)):
        doc = read(name)
        if doc.get("schema") != 1 or not isinstance(doc.get(part), kind):
            out.append(f"{name}: unknown format")
    return out
