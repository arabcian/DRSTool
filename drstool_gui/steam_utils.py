"""Steam files: library / compat-tool discovery, umu stores."""

import re
from pathlib import Path
from typing import List

from drstool_core.launcher_paths import STEAM_TOOL_NAMES, official_proton_name, steam_apps
from drstool_core.vdf_edit import (  # noqa: F401 - the sync pages and the Tool Manager import them from here
    _LOCALCONFIG_APPS, STEAM_COMPAT_PATH, _vdf_esc, vdf_get_app_value, vdf_get_launch_options, vdf_remove_app_block,
    vdf_set_app_value, vdf_set_launch_options,
)


def steam_compat_tools(root: Path) -> List[tuple]:
    """[(internal_name, label)] of Proton builds Steam can use (custom + official)."""
    from .launchers import SteamBackend
    out, seen = [], set()
    cdirs = [root / "compatibilitytools.d", Path.home() / ".steam/root/compatibilitytools.d",
             Path("/usr/share/steam/compatibilitytools.d"),
             Path("/usr/local/share/steam/compatibilitytools.d")]
    for cd in cdirs:
        try:
            subs = sorted(p for p in cd.iterdir() if p.is_dir())
        except OSError:
            continue
        for d in subs:
            internal, disp = d.name, ""
            try:
                t = (d / "compatibilitytool.vdf").read_text(errors="replace")
                m = re.search(r'"compat_tools"\s*\{\s*"([^"]+)"', t)
                if m:
                    internal = m.group(1)
                m = re.search(r'"display_name"\s+"([^"]+)"', t)
                if m:
                    disp = m.group(1)
            except OSError:
                pass
            if internal not in seen:
                seen.add(internal)
                out.append((internal, f"{disp or d.name}  ({internal})" if (disp or d.name) != internal
                            else internal))
    for lib in SteamBackend._libraries(root):
        try:
            subs = sorted(p for p in (lib / "common").iterdir()
                          if p.is_dir() and p.name.lower().startswith("proton") and (p / "proton").exists())
        except OSError:
            continue
        for d in subs:
            nm = official_proton_name(d.name)
            if nm and nm not in seen:
                seen.add(nm)
                out.append((nm, f"{d.name}  ({nm})"))
    return out


def steam_config_vdf(localconfig: Path) -> Path:
    return localconfig.parents[3] / "config" / "config.vdf"


def steam_install_dirs() -> List[tuple]:
    """[(label, installdir Path)] of installed Steam games."""
    from .launchers import SteamBackend
    res, seen = [], set()
    for root in SteamBackend.roots():
        for lib in SteamBackend._libraries(root):
            for appid, name, installdir in steam_apps(lib):
                if not installdir or appid in seen:
                    continue
                p = lib / "common" / installdir
                if p.is_dir() and not STEAM_TOOL_NAMES.match(name):
                    seen.add(appid)
                    res.append((f"{name}  [{appid}]", p, appid))
    res.sort(key=lambda x: x[0].lower())
    return res


# ----------------------------------------------------------------------------
# umu-launcher helpers
# ----------------------------------------------------------------------------

UMU_STORES = ["", "none", "steam", "gog", "egs", "amazon", "battlenet", "ea", "humble",
              "itchio", "ubisoft", "zoomplatform"]


def proton_tool_dirs() -> List[tuple]:
    """[(label, absolute dir)] of installed Proton builds, for umu's PROTONPATH."""
    out, seen = [], set()
    roots = [Path.home() / ".local/share/Steam", Path.home() / ".steam/root"]
    cds = [r / "compatibilitytools.d" for r in roots]
    cds += [Path.home() / ".local/share/umu/compatibilitytools",
            Path("/usr/share/steam/compatibilitytools.d")]
    for cd in cds:
        try:
            for d in sorted(cd.iterdir()):
                rp = d.resolve()
                if d.is_dir() and (d / "proton").exists() and rp not in seen:
                    seen.add(rp)
                    out.append((d.name, str(d)))
        except OSError:
            continue
    return out
