"""Recipes: named bundles of settings, as data. Qt-free.

The built-in ones are data/recipes.json, the user's own are recipes.json in the config folder;
both have the same format:

    {"version": 2, "recipes": [
      {"id": ..., "title": ..., "tags": [...], "summary": ..., "details": ...,
       "when": {condition: value, ...},      what the recipe needs (all of them)
       "gs_replace": false,                  replace the Gamescope flags instead of adding to them
       "ops": [{"kind": ..., "key": ..., "value": ..., "if": {condition: value}}]}]}

A user recipe has no id: its title is unique. Version 1 (title, summary and ops only) is read as
it is. Nothing in a recipe is code: `CONDITIONS` is the complete list of what one can ask for.

A recipe travels as a DRSTOOLR1: code or as a file with the same content. Both are read with the
checks and the review of profile share codes.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional

from . import catalog, share_code
from .share_code import ShareCodeError

VERSION = 2
PREFIX = "DRSTOOLR1:"
MAX_OPS = 500
USER = "user:"

SET_KINDS = ("arch", "drs", "env", "gs_on", "gs_flag")
UNSET_KINDS = ("drs_unset", "env_unset")
_FIXED_KEY = {"arch": "GPU arch", "gs_on": "enabled"}       # these kinds have a single target

# condition -> type of its value
CONDITIONS = {
    "min_gpu": "gpu",           # code of the oldest GPU generation (gpu_archs.json)
    "vulkan_ext": "text",
    "wayland": "yes",
    "two_gpus": "yes",
    "ntsync": "yes",
    "driver_min": "number",     # NVIDIA driver branch, both ends included
    "driver_max": "number",
}


class RecipeFileError(ValueError):
    """The user's recipe file cannot be changed safely. The message is user-facing."""


@dataclass
class Recipe:
    title: str
    rid: str = ""
    tags: List[str] = field(default_factory=list)
    summary: str = ""
    details: str = ""               # HTML in built-in recipes, plain text in the user's own
    when: Dict[str, object] = field(default_factory=dict)
    ops: List[dict] = field(default_factory=list)
    gs_replace: bool = False
    notes: List[str] = field(default_factory=list)      # what could not be used when it was read

    @property
    def mine(self) -> bool:
        return self.rid.startswith(USER)


@dataclass
class Facts:
    """What is known about a machine. None (or "") is unknown, and unknown is never a "no"."""
    gpu: str = ""                                       # GPU generation code
    no_nvidia: bool = False                             # known to have no NVIDIA GPU
    driver: Optional[int] = None                        # 595
    has_ext: Callable[[str], Optional[bool]] = lambda _name: None
    session: str = ""
    gpus: Optional[int] = None
    ntsync: Optional[bool] = None


@lru_cache(maxsize=1)
def _generations() -> tuple:
    return tuple(a.code for a in catalog.gpu_archs())   # oldest first


def holds(name: str, value, facts: Facts) -> Optional[bool]:
    """Does this machine meet one condition? None = cannot be told."""
    if name == "min_gpu":
        if facts.no_nvidia:
            return False
        order = _generations()
        return order.index(facts.gpu) >= order.index(value) if facts.gpu in order and value in order else None
    if name == "vulkan_ext":
        return facts.has_ext(value)
    if name == "wayland":
        return "wayland" in facts.session.lower() if facts.session else None
    if name == "two_gpus":
        return None if facts.gpus is None else facts.gpus >= 2
    if name == "ntsync":
        return facts.ntsync
    if name in ("driver_min", "driver_max"):
        if not facts.driver:
            return None
        return facts.driver >= value if name == "driver_min" else facts.driver <= value
    return None


def unmet(recipe: Recipe, facts: Facts) -> List[str]:
    """The conditions this machine is known not to meet."""
    return [name for name, value in recipe.when.items() if holds(name, value, facts) is False]


def operations(recipe: Recipe, facts: Facts) -> List[dict]:
    """The recipe's operations here. One with its own condition needs that to be known to hold."""
    return [{"kind": o["kind"], "key": o["key"], "value": o.get("value")} for o in recipe.ops
            if all(holds(name, value, facts) for name, value in o.get("if", {}).items())]


# ── reading: nothing in a file or a code is trusted ──────────────────────────

def _conditions(raw, notes: List[str]) -> dict:
    out: Dict[str, object] = {}
    for name, value in raw.items() if isinstance(raw, dict) else ():
        kind = CONDITIONS.get(name) if isinstance(name, str) else None
        good = (kind == "yes" and value is True
                or kind == "number" and type(value) is int and 0 < value < 100000
                or kind == "text" and isinstance(value, str) and re.fullmatch(r"\w{1,100}", value)
                or kind == "gpu" and value in _generations())
        if good:
            out[name] = value
        else:
            notes.append(f"condition: {str(name)[:40]} is unknown or has an invalid value")
    return out


def _text(raw, limit: int) -> str:
    return re.sub(r"[\x00-\x09\x0b-\x1f]", " ", raw).strip()[:limit] if isinstance(raw, str) else ""


def _operations(raw, notes: List[str]) -> List[dict]:
    """The usable operations, one per target; values pass the checks of a shared profile."""
    ops: Dict[tuple, dict] = {}
    for o in raw[:MAX_OPS] if isinstance(raw, list) else ():
        kind = o.get("kind") if isinstance(o, dict) else None
        key = _FIXED_KEY.get(kind, o.get("key")) if isinstance(kind, str) else None
        if kind not in SET_KINDS + UNSET_KINDS or not isinstance(key, str) or not key.strip():
            notes.append("operation of an unknown kind")
            continue
        op = {"kind": kind, "key": key.strip()}
        if kind in SET_KINDS:
            op["value"] = "on" if kind == "gs_on" else o.get("value")
        if o.get("if"):
            before = len(notes)
            op["if"] = _conditions(o["if"], notes)
            if len(notes) > before or not op["if"]:     # not run without the condition it asked for
                notes.append(f"{op['key']}: left out, its condition is not understood")
                continue
        ops[(kind.removesuffix("_unset"), op["key"])] = op

    def of(kind):
        return {o["key"]: o["value"] for o in ops.values() if o["kind"] == kind}
    unset = [o for o in ops.values() if o["kind"] in UNSET_KINDS]
    profile = {"settings": of("drs"), "env_vars": of("env"), "gamescope_flags": of("gs_flag"),
               "arch": next(iter(of("arch").values()), None)}
    clean, dropped = share_code.sanitize_profile({**profile, "gamescope_enabled": True})
    notes += dropped
    good = {"drs": clean["settings"], "env": clean["env_vars"], "gs_flag": clean["gamescope_flags"],
            "arch": {_FIXED_KEY["arch"]: clean["arch"]} if clean["arch"] in _generations() else {},
            "gs_on": {_FIXED_KEY["gs_on"]: "on"}}
    names = share_code.sanitize_profile({
        "settings": {o["key"]: "" for o in unset if o["kind"] == "drs_unset"},
        "env_vars": {o["key"]: "" for o in unset if o["kind"] == "env_unset"}, "gamescope_enabled": True})[0]
    out = []
    for o in ops.values():
        if o["kind"] in UNSET_KINDS:
            if o["key"] in names["settings" if o["kind"] == "drs_unset" else "env_vars"]:
                out.append(o)
        elif o["key"] in good[o["kind"]]:
            out.append({**o, "value": good[o["kind"]][o["key"]]})
    return out


def parse(raw, mine: bool = False) -> Optional[Recipe]:
    """One recipe object, with `notes` on what was left out. None if there is no title."""
    notes: List[str] = []
    if not isinstance(raw, dict):
        return None
    title = _text(raw.get("title"), 200).replace("\n", " ")
    if not title:
        return None
    tags = raw.get("tags")
    return Recipe(title, USER + title if mine else _text(raw.get("id"), 100),
                  [_text(t, 32) for t in tags if _text(t, 32)][:16] if isinstance(tags, list) else [],
                  _text(raw.get("summary"), 1000), _text(raw.get("details"), 4000),
                  _conditions(raw.get("when"), notes), _operations(raw.get("ops"), notes),
                  raw.get("gs_replace") is True, notes)


def to_dict(recipe: Recipe) -> dict:
    """The file form of a user recipe; empty fields are left out."""
    d = {"title": recipe.title, "tags": recipe.tags, "summary": recipe.summary, "details": recipe.details,
         "when": recipe.when, "gs_replace": recipe.gs_replace, "ops": recipe.ops}
    return {k: v for k, v in d.items() if v or k in ("title", "ops")}


def builtin() -> List[Recipe]:
    return [r for r in map(parse, catalog.recipes()) if r is not None]


# ── the user's own recipes ───────────────────────────────────────────────────

class UserRecipes:
    """recipes.json in the config folder. A file that cannot be read is never written over."""

    def __init__(self, path: Path):
        self.path = path

    def _raw(self) -> list:
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError, RecursionError) as ex:
            raise RecipeFileError(f"{self.path} cannot be read: {ex}") from ex
        if not isinstance(doc, dict) or not isinstance(doc.get("recipes", []), list):
            raise RecipeFileError(f"{self.path} is not a recipe file")
        version = doc.get("version")
        if isinstance(version, int) and version > VERSION:
            raise RecipeFileError(f"{self.path} was written by a newer DRSTool")
        return doc.get("recipes", [])

    def load(self) -> List[Recipe]:
        """Raises RecipeFileError."""
        found = {r.rid: r for r in (parse(raw, mine=True) for raw in self._raw()) if r is not None}
        return list(found.values())

    def save(self, recipe: Recipe, replaces: str = "") -> Recipe:
        """Add a recipe, or put it in the place of the one titled `replaces`. The same title
        anywhere else is replaced as well; ask first."""
        saved = parse(to_dict(recipe), mine=True)
        if saved is None:
            raise ValueError("a recipe needs a title")
        raw, new, placed = [], to_dict(saved), False
        for r in self._raw():
            title = parse(r, mine=True)
            if title is not None and title.title in (replaces, saved.title):
                if not placed:
                    raw.append(new)
                placed = True
            else:
                raw.append(r)
        self._write(raw if placed else [*raw, new])
        return saved

    def delete(self, title: str) -> None:
        def is_it(raw):
            r = parse(raw, mine=True)
            return r is not None and r.title == title
        self._write([r for r in self._raw() if not is_it(r)])

    def _write(self, recipes: list) -> None:
        from .file_transactions import atomic_write_json
        atomic_write_json(self.path, {"version": VERSION, "recipes": recipes})


# ── sharing ──────────────────────────────────────────────────────────────────

@dataclass
class SharedRecipe:
    recipe: Recipe
    flagged: Dict[str, str] = field(default_factory=dict)   # environment variable -> reason

    def without_flagged(self) -> Recipe:
        return replace(self.recipe, ops=[o for o in self.recipe.ops
                                         if o["kind"] != "env" or o["key"] not in self.flagged])


def _map_values(recipe: Recipe, change: Callable[[str], str]) -> List[dict]:
    return [{**o, "value": change(o["value"])} if o["kind"] in ("env", "gs_flag") else o for o in recipe.ops]


def _document(recipe: Recipe, home: Optional[str]) -> dict:
    clean = parse(to_dict(recipe), mine=True)
    if clean is None or not clean.ops:
        raise ShareCodeError("the recipe is empty")
    clean.ops = _map_values(clean, lambda v: share_code.redact(v, home))
    return {"v": 1, "recipe": to_dict(clean)}


def encode(recipe: Recipe, home: Optional[str] = None) -> str:
    """Recipe -> share code; a path below `home` is written as "~"."""
    return share_code.pack(_document(recipe, home), PREFIX)


def to_file(recipe: Recipe, home: Optional[str] = None) -> str:
    return json.dumps({"drstool": "recipe", **_document(recipe, home)}, indent=1, ensure_ascii=False) + "\n"


def looks_like_code(text) -> bool:
    return isinstance(text, str) and PREFIX in text


def decode(text: str, home: Optional[str] = None) -> SharedRecipe:
    """A share code (also inside other text) or the content of an exported file."""
    if looks_like_code(text):
        doc: Mapping = share_code.unpack(text, PREFIX)
    else:
        try:
            doc = json.loads(text) if len(text) <= share_code.MAX_JSON_BYTES else None
        except (ValueError, RecursionError):
            doc = None
        if not isinstance(doc, dict) or doc.get("drstool") != "recipe":
            raise ShareCodeError(f"no recipe found (a code starts with {PREFIX})")
    version = doc.get("v")
    if type(version) is not int or version < 1:
        raise ShareCodeError("unknown recipe format")
    if version > 1:
        raise ShareCodeError(f"this recipe was made by a newer DRSTool (format {version}); update DRSTool")
    recipe = parse(doc.get("recipe"), mine=True)
    if recipe is None or not recipe.ops:
        raise ShareCodeError("the shared recipe is empty")
    recipe.ops = _map_values(recipe, lambda v: share_code.expand(v, home))
    env = {o["key"]: o["value"] for o in recipe.ops if o["kind"] == "env"}
    return SharedRecipe(recipe, share_code.flag_env(env))
