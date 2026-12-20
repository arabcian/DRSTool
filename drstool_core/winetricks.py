"""winetricks / protontricks command planning for a Wine prefix (Qt-free).

Steam (Proton) prefixes live at steamapps/compatdata/<appid>/pfx and are driven by
protontricks, which needs the app id. Every other prefix (Lutris, Bottles, ~/.wine,
custom folders) is driven by winetricks with WINEPREFIX set. Only the verbs in the catalog
(data/winetricks_dlls.json, every winetricks library) can be requested; the command is always an argv list, never a shell string.
"""

import json
import os
import re
import shutil
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

_DATA = Path(__file__).resolve().parent / "data" / "winetricks_dlls.json"

# Used only when the catalog file is missing or unreadable.
_FALLBACK = (
    ("vcrun2019", "Visual C++ 2015-2019 runtime"),
    ("vcrun2022", "Visual C++ 2015-2022 runtime"),
    ("d3dcompiler_47", "D3D compiler 47 (shader compiler)"),
    ("d3dx9", "D3DX9 (older games)"),
    ("xact", "XACT audio"),
)


@lru_cache(maxsize=1)
def _load() -> Tuple[List[dict], List[dict]]:
    """-> (categories, verbs) from data/winetricks_dlls.json: every library verb of
    winetricks' "dlls" category, with a description, a category and (for the ones games
    most often ask for) a one-line reason in "pop"."""
    try:
        d = json.loads(_DATA.read_text(encoding="utf-8"))
        verbs = [v for v in d["verbs"] if isinstance(v, dict) and re.fullmatch(r"[a-z0-9_.\-]+", str(v.get("verb", "")))]
        if verbs:
            return list(d.get("categories") or []), verbs
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return ([{"id": "pop", "title": "Common"}],
            [{"verb": v, "desc": label, "cat": "pop", "pop": label} for v, label in _FALLBACK])


def categories() -> List[dict]:
    return [dict(c) for c in _load()[0]]


def catalog() -> List[dict]:
    """Every library verb, sorted by name (copies: callers may change them)."""
    return [dict(v) for v in sorted(_load()[1], key=lambda v: v["verb"])]


def recommended() -> List[dict]:
    """The libraries games ask for most often, in catalog order."""
    return [v for v in catalog() if v.get("pop")]


_KNOWN = frozenset(v["verb"] for v in _load()[1])

# A game's log line -> the library that fixes it. (regex on a lower-cased line, verb, why)
LOG_HINTS: Tuple[Tuple[str, str, str], ...] = tuple(
    (h["regex"], h["verb"], h["why"])
    for h in json.loads((_DATA.parent / "winetricks_log_hints.json").read_text(encoding="utf-8"))
)


def suggest_from_text(text: str) -> List[Tuple[str, str]]:
    """Libraries a log excerpt asks for -> [(verb, reason)], each verb once, in log order."""
    seen: Dict[str, str] = {}
    for line in (text or "").lower().splitlines():
        if not any(w in line for w in ("not found", "cannot find", "failed to load", "could not load",
                                       "err:module", "import_dll", "unable to load", "missing")):
            continue
        for pat, verb, why in LOG_HINTS:
            if verb not in seen and re.search(pat, line):
                seen[verb] = why
    return list(seen.items())


def installed_verbs(prefix: Path) -> Set[str]:
    """Verbs winetricks logged as installed in this prefix (<prefix>/winetricks.log)."""
    try:
        text = (Path(prefix) / "winetricks.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    return {ln.strip() for ln in text.splitlines() if re.fullmatch(r"[a-z0-9_.\-]+", ln.strip())}


@dataclass(frozen=True)
class Plan:
    argv: List[str]
    env: Dict[str, str]        # extra environment, merged over os.environ
    tool: str


@dataclass(frozen=True)
class WineRunner:
    wine: str
    wineserver: str
    proton: str = ""
    umu: str = ""

    def environment(self) -> Dict[str, str]:
        if self.proton:
            return {"PROTONPATH": self.proton, "GAMEID": "umu-default",
                    "STORE": "", "PROTON_VERB": "waitforexitandrun"}
        return {"WINE": self.wine, "WINELOADER": self.wine, "WINE64": "",
                "WINESERVER": self.wineserver,
                "PATH": str(Path(self.wine).parent) + os.pathsep + os.environ.get("PATH", os.defpath)}


def _runner_pair(wine, server) -> Optional[WineRunner]:
    if all(p and Path(p).is_file() and os.access(p, os.X_OK) for p in (wine, server)):
        return WineRunner(str(Path(wine).absolute()), str(Path(server).absolute()))
    return None


def system_runner() -> Optional[WineRunner]:
    return _runner_pair(shutil.which(os.environ.get("WINE") or "wine"),
                        shutil.which(os.environ.get("WINESERVER") or "wineserver"))


def lutris_runners(game, home: Optional[Path] = None):
    """Return the configured label, its resolved pair, locally installed alternatives and
    the conflicting paths (empty unless the Lutris configuration is ambiguous)."""
    if game is None or game.launcher != "Lutris":
        return "", None, [], []
    import yaml
    from .launcher_paths import steam_libraries, steam_roots

    home = Path.home() if home is None else home
    config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share")
    flatpak = home / ".var/app/net.lutris.Lutris"
    locations = (
        (config / "lutris", data / "lutris"),
        (data / "lutris", data / "lutris"),
        (flatpak / "config/lutris", flatpak / "data/lutris"),
        (flatpak / "data/lutris", flatpak / "data/lutris"),
        (home / ".config/lutris", home / ".local/share/lutris"),
    )

    def read_wine(path):
        try:
            tree = yaml.safe_load(path.read_text(encoding="utf-8"))
            wine = tree.get("wine") if isinstance(tree, dict) else None
            return wine if isinstance(wine, dict) else {}
        except (OSError, UnicodeError, yaml.YAMLError):
            return {}

    def same(a, b):
        try:
            return Path(a).resolve() == Path(b).resolve()
        except OSError:
            return Path(a) == Path(b)

    def game_prefix(path):
        from .game_scan import _lutris_game_paths
        try:
            prefix = _lutris_game_paths(path.read_text(errors="replace"))[2]
        except OSError:
            return None
        return Path(os.path.expanduser(prefix)) if prefix else None

    # The game file, the global wine.yml and the runner folders all come from the
    # one installation the scanner read the game from (GameEntry.config_path).
    game_id = game.key.partition(":")[2]
    files = []
    picked = getattr(game, "config_path", None)
    if picked:
        picked = Path(picked)
        base = picked.parent.parent
        data_dir = next((d for c, d in locations if same(c, base)), base)
        files.append((base, data_dir, picked))
    elif game_id and Path(game_id).name == game_id:
        for config_dir, data_dir in locations:
            game_file = config_dir / "games" / f"{game_id}.yml"
            if game_file.is_file() and not any(same(game_file, f) for _, _, f in files):
                files.append((config_dir, data_dir, game_file))
    conflict = []
    scanned = getattr(game, "prefix", None)
    if picked and picked.is_file():
        current = game_prefix(picked)
        if scanned and current and not same(current, scanned):
            conflict = [Path(scanned), current]          # the file changed after the scan
    elif len(files) > 1:
        prefixes = [game_prefix(f) for _, _, f in files]
        if any(p and not same(p, prefixes[0] or "") for p in prefixes[1:]):
            conflict = [f for _, _, f in files]          # several installations disagree
    configured_data, wine_config = None, {}
    if files and files[0][2].is_file():
        config_dir, configured_data, game_file = files[0]
        wine_config = read_wine(config_dir / "runners/wine.yml")
        wine_config.update({key: value for key, value in read_wine(game_file).items()
                            if value is not None and value != ""})
    version = str(wine_config.get("version") or "")
    defaults = {"system": system_runner()}
    for name, path in (("winehq-devel", "/opt/wine-devel/bin/wine"),
                       ("winehq-staging", "/opt/wine-staging/bin/wine"),
                       ("wine-development", "/usr/lib/wine-development/wine")):
        wine = Path(path)
        defaults[name] = _runner_pair(wine, wine.with_name("wineserver"))
    for build in sorted(Path("/usr/lib").glob("wine-*")):
        defaults["System " + build.name] = _runner_pair(build / "bin/wine", build / "bin/wineserver")
    choices = [("System Wine" if name == "system" else name, pair)
               for name, pair in defaults.items() if pair]
    seen = {pair for _, pair in choices}
    resolved = defaults.get(version)
    if version == "custom" and wine_config.get("custom_wine_path"):
        wine = Path(str(wine_config["custom_wine_path"])).expanduser()
        if wine.is_absolute():
            resolved = _runner_pair(wine, wine.with_name("wineserver"))

    def installed_builds(folder):
        # An actual Proton installation requires the same UMU runtime Lutris uses.
        proton = (folder / "proton").is_file()
        if proton:
            candidates = ["umu-run", "/usr/local/share/umu/umu-run", "/usr/share/umu/umu-run"]
            if configured_data:
                candidates.append(str(configured_data / "runtime/umu/umu-run"))
            umu = next((path for candidate in candidates if (path := shutil.which(candidate))), None)
            if not umu:
                return None
        for subdir in (("files/bin", "dist/bin") if proton else ("bin",)):
            pair = _runner_pair(folder / subdir / "wine", folder / subdir / "wineserver")
            if pair:
                return WineRunner(pair.wine, pair.wineserver, str(folder.absolute()), umu) if proton else pair
        return None

    data_roots = list(dict.fromkeys(root for root in [configured_data, *(p for _, p in locations)] if root))
    lutris_folders = [root / "runners/wine" for root in data_roots]
    proton_folders = [root.parent / "umu/compatibilitytools" for root in data_roots]
    # Lutris installs the GE-Proton builds it downloads here even without Steam.
    proton_folders.append(data / "Steam/compatibilitytools.d")
    steam = steam_roots(home)
    proton_folders.extend(root / "compatibilitytools.d" for root in steam)
    proton_folders.extend(library / "common" for root in steam
                          for library in steam_libraries(root))
    for folder in dict.fromkeys(lutris_folders + proton_folders):
        for build in sorted(folder.glob("*")):
            pair = installed_builds(build)
            if pair is None:
                continue
            if pair not in seen:
                choices.append((build.name, pair))
                seen.add(pair)
            is_configured_dir = configured_data and folder == configured_data / "runners/wine"
            if resolved is None and build.name == version and (is_configured_dir or pair.proton):
                resolved = pair

    if conflict:
        resolved = None                          # never pick a runner automatically then
    return version, resolved, choices, conflict


def steam_appid(prefix: Path) -> Optional[str]:
    """steamapps/compatdata/<appid>/pfx -> '<appid>', anything else -> None."""
    prefix = Path(prefix)
    if (prefix.name == "pfx" and re.fullmatch(r"[0-9]{1,10}", prefix.parent.name)
            and prefix.parent.parent.name == "compatdata"
            and prefix.parent.parent.parent.name == "steamapps"
            and 0 < int(prefix.parent.name) <= 0xFFFFFFFF):
        return prefix.parent.name
    return None


def required_tool(prefix: Path) -> str:
    return "protontricks" if steam_appid(prefix) else "winetricks"


def tool_path(prefix: Path) -> Optional[str]:
    """Absolute path of the tool this prefix needs, or None when it is not installed."""
    return shutil.which(required_tool(prefix))


def plan(prefix: Path, components: Sequence[str], force: bool = False, *,
         runner: Optional[WineRunner] = None) -> Plan:
    """Build the command that installs `components` into `prefix`.

    Raises ValueError for an unknown component or a folder that is not a Wine prefix,
    and RuntimeError when the needed tool is not installed.
    """
    prefix = Path(prefix).absolute()
    if not (prefix / "drive_c" / "windows").is_dir():
        raise ValueError(f"not a Wine prefix (drive_c/windows missing): {prefix}")
    if not components:
        raise ValueError("no component selected")
    bad = [c for c in components if c not in _KNOWN]
    if bad:
        raise ValueError("unknown component: " + ", ".join(bad))
    tool = required_tool(prefix)
    appid = steam_appid(prefix)
    opts = ["-q", "--force"] if force else ["-q"]
    if not appid and runner and runner.umu:
        return Plan([runner.umu, "winetricks", *opts, *components],
                    {"WINEPREFIX": str(prefix), **runner.environment()}, "umu-run")
    exe = shutil.which(tool)
    if exe is None:
        raise RuntimeError(f"{tool} is not installed")
    if appid:
        return Plan([exe, appid, *opts, *components], {}, tool)
    env = {"WINEPREFIX": str(prefix)}
    if runner:
        env.update(runner.environment())
    return Plan([exe, *opts, *components], env, tool)


PREFIX_ACTIONS = ("winecfg", "regedit", "kill")


def prefix_command(prefix: Path, action: str, *, runner: Optional[WineRunner] = None) -> Plan:
    """winecfg / regedit / wineserver -k for a prefix, through protontricks for Steam games
    (so the game's own Proton build is used) and winetricks / the system wine otherwise."""
    prefix = Path(prefix).absolute()
    if not (prefix / "drive_c" / "windows").is_dir():
        raise ValueError(f"not a Wine prefix (drive_c/windows missing): {prefix}")
    if action not in PREFIX_ACTIONS:
        raise ValueError(f"unknown prefix action: {action}")
    appid = steam_appid(prefix)
    if appid:
        exe = shutil.which("protontricks")
        if exe is None:
            raise RuntimeError("protontricks is not installed")
        if action == "kill":
            return Plan([exe, "-c", "wineserver -k", appid], {}, "protontricks")
        return Plan([exe, appid, action], {}, "protontricks")
    if runner:
        env = {"WINEPREFIX": str(prefix), **runner.environment()}
        if runner.umu:
            if action == "kill":
                env["PROTON_VERB"] = "runinprefix"
                return Plan([runner.umu, "wineboot", "-k"], env, "umu-run")
            return Plan([runner.umu, action + ".exe"], env, "umu-run")
        if action == "kill":
            return Plan([runner.wineserver, "-k"], env, "wineserver")
        return Plan([runner.wine, action], env, "wine")
    tool = "wineserver" if action == "kill" else "winetricks"
    exe = shutil.which(tool)
    if exe is None:
        raise RuntimeError(f"{tool} is not installed")
    return Plan([exe, "-k"] if action == "kill" else [exe, action], {"WINEPREFIX": str(prefix)}, tool)
