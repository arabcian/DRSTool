"""Inspect Vulkan loader manifest search paths without loading any layers."""
import json
import os
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

LAYER_PATH_VARIABLES = ("VK_LAYER_PATH", "VK_ADD_LAYER_PATH",
                        "VK_IMPLICIT_LAYER_PATH", "VK_ADD_IMPLICIT_LAYER_PATH")


@dataclass(frozen=True)
class LayerManifest:
    name: str
    file: Path
    library: str
    missing_library: bool
    architecture: str


def _paths(value):
    return [Path(item) for item in str(value).split(os.pathsep) if item]


def discover(env):
    home = Path(env.get("HOME") or Path.home())
    defaults = [
        Path(env.get("XDG_CONFIG_HOME") or home / ".config"),
        *_paths(env.get("XDG_CONFIG_DIRS") or "/etc/xdg"),
        Path("/usr/local/etc"),
        Path("/etc"),
        Path(env.get("XDG_DATA_HOME") or home / ".local/share"),
        *_paths(env.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"),
    ]
    groups = defaultdict(list)
    errors = []
    seen = set()
    for (replace, add), kind in zip((LAYER_PATH_VARIABLES[:2], LAYER_PATH_VARIABLES[2:]),
                                    ("explicit", "implicit")):
        paths = (_paths(env[replace]) if replace in env else
                 _paths(env.get(add, "")) + [p / "vulkan" / f"{kind}_layer.d" for p in defaults])
        for path in paths:
            candidates = [path] if path.suffix == ".json" and path.is_file() else sorted(path.glob("*.json"))
            for file in candidates:
                try:
                    canonical = file.resolve()
                    if canonical in seen:
                        continue
                    seen.add(canonical)
                    if not file.is_file():
                        continue
                    with file.open("rb") as stream:
                        data = json.loads(stream.read(1024 * 1024 + 1))
                    layers = data.get("layers", [data.get("layer")])
                    if not isinstance(layers, list) or not layers:
                        raise ValueError("no layer entries")
                    for layer in layers:
                        if not isinstance(layer, dict) or not isinstance(layer.get("name"), str):
                            raise ValueError("layer name is missing")
                        library = layer.get("library_path", "")
                        if not isinstance(library, str):
                            raise ValueError("invalid library_path")
                        if "/" in library:
                            library = os.path.normpath(file.absolute().parent / library)
                            missing = not Path(library).is_file()
                        else:
                            missing = False
                        item = LayerManifest(layer["name"], file.absolute(), library, missing,
                                             str(layer.get("library_arch", "")))
                        if item not in groups[item.name]:
                            groups[item.name].append(item)
                except (OSError, ValueError, RecursionError, AttributeError, RuntimeError) as ex:
                    errors.append((file.absolute(), str(ex)))
    return dict(groups), errors
