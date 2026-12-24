"""The profiles.json format: schema number, reading, writing and upgrades. Qt-free.

The file is a plain ``{profile name: profile}`` mapping. One reserved key carries the format:

    {"$drstool": {"schema": 2}, "My profile": {...}}

It is a key and not an envelope on purpose: a DRSTool that does not know it lists one empty extra
profile, but still finds every real one and writes the key back unchanged.

Schema history (1 is the file without the reserved key):
    1 -> 2   the reserved key itself
"""
from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

RESERVED = "$drstool"
SCHEMA = 2


class NewerSchemaError(ValueError):
    """The file was written by a newer DRSTool; this one must not write to it."""


@dataclass
class ProfileFile:
    profiles: dict                              # name -> profile, without the reserved key
    schema: int = SCHEMA                        # the number the file has on disk
    meta: dict = field(default_factory=dict)    # other fields under the reserved key, kept as they are

    @property
    def newer(self) -> bool:
        return self.schema > SCHEMA


def _schema_of(data: dict) -> int:
    meta = data.get(RESERVED)
    number = meta.get("schema") if isinstance(meta, dict) else None
    return number if isinstance(number, int) and not isinstance(number, bool) and number > 1 else 1


def _to_2(data: dict) -> dict:
    """A profile that happened to have the reserved name keeps its content under another one."""
    if RESERVED not in data:
        return data
    name, i = "drstool", 2
    while name in data:
        name, i = f"drstool ({i})", i + 1
    return {(name if k == RESERVED else k): v for k, v in data.items()}


_STEPS = {1: _to_2}                             # schema -> function that returns the next schema's data


def from_data(data) -> ProfileFile:
    """Parsed JSON -> profiles in the current schema. A newer file is read as well as it can be
    (`newer` is set). Raises ValueError if this is no profiles file."""
    if not isinstance(data, dict):
        raise ValueError("profiles file is not a JSON object")
    schema = _schema_of(data)
    for step in range(schema, SCHEMA):
        data = _STEPS[step](data)
    meta = data.get(RESERVED) if schema > 1 else None
    return ProfileFile({k: v for k, v in data.items() if k != RESERVED}, schema,
                       {k: v for k, v in (meta or {}).items() if k != "schema"})


def parse(raw: bytes | str) -> ProfileFile:
    return from_data(json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw))


def dump(doc: ProfileFile) -> str:
    """The file text in the current schema. Refuses a document from a newer one."""
    if doc.newer:
        raise NewerSchemaError(f"the file has format {doc.schema}, this DRSTool writes format {SCHEMA}")
    if RESERVED in doc.profiles:
        raise ValueError(f'"{RESERVED}" is reserved and cannot be a profile name')
    return json.dumps({RESERVED: {**doc.meta, "schema": SCHEMA}, **doc.profiles}, indent=2)


def old_copy_path(path: Path, schema: int) -> Path:
    return path.with_name(f"{path.stem}.v{schema}{path.suffix}")


def keep_old_copy(path: Path, schema: int) -> None:
    """Before the first write in a newer schema: a copy of the old file. An older copy stays."""
    copy = old_copy_path(path, schema)
    if schema < SCHEMA and path.exists() and not copy.exists():
        shutil.copy2(path, copy)
