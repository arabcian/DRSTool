"""Steam files: VDF text editing, library / compat-tool discovery, umu stores."""

import re
from functools import lru_cache
from pathlib import Path
from typing import List

from drstool_core.launcher_paths import STEAM_TOOL_NAMES, steam_apps


# ── minimal VDF (Valve KeyValues text) editor ───────────────────────────────

_VDF_TOK = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])', re.S)


def _vdf_unesc(s: str) -> str:
    if "\\" not in s:
        return s
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), s)


def _vdf_esc(s: str) -> str:
    # Newlines/tabs too: _vdf_unesc() decodes \n and \t, so a raw newline in a
    # value broke the read-back self-check (and the file's line structure).
    return (s.replace("\\", "\\\\").replace('"', '\\"')
             .replace("\n", "\\n").replace("\t", "\\t"))


_VDF_CACHE_MAX_CHARS = 2 * 1024 * 1024
_LOCALCONFIG_APPS = ("UserLocalConfigStore", "Software", "Valve", "Steam", "apps")


def _vdf_tokens(text: str):
    for m in _VDF_TOK.finditer(text):
        brace = m.group(2)
        if brace:
            yield ("open" if brace == "{" else "close", "", m.start(), m.end())
        else:
            yield ("str", _vdf_unesc(m.group(1)), m.start(), m.end())


def _vdf_parse_path(text: str, path: tuple):
    """Validate the VDF while retaining only the requested path, apps and their direct values."""
    tokens = _vdf_tokens(text)
    app_depth = len(path) + 1

    def block(depth):
        items = []
        token = next(tokens, None)
        while token is not None:
            if token[0] == "close":
                return items, token
            if token[0] != "str":
                token = next(tokens, None)
                continue
            next_token = next(tokens, None)
            if next_token is None:
                break
            if next_token[0] == "close":
                return items, next_token
            if next_token[0] == "str":
                if depth == app_depth:
                    items.append((token, "val", next_token))
            else:
                keep = depth is not None and (
                    depth == len(path) or (depth < len(path) and token[1].lower() == path[depth]))
                sub, close = block(depth + 1 if keep else None)
                if close is None:
                    raise ValueError(f'unbalanced braces in VDF: block "{token[1]}" is never closed')
                if keep:
                    items.append((token, "block", (next_token, sub, close)))
            token = next(tokens, None)
        return items, None

    items, _ = block(0)
    return items


_vdf_parse_cached = lru_cache(maxsize=8)(_vdf_parse_path)


def _vdf_parse(text: str, path: tuple):
    parser = _vdf_parse_cached if len(text) <= _VDF_CACHE_MAX_CHARS else _vdf_parse_path
    return parser(text, tuple(part.lower() for part in path))


def _vdf_find(items, key: str, kind: str):
    kl = key.lower()
    for k, kd, payload in items:
        if kd == kind and k[1].lower() == kl:
            return payload
    return None


def _vdf_apps_block(text: str):
    items = _vdf_parse(text, _LOCALCONFIG_APPS)
    node = items
    for part in _LOCALCONFIG_APPS:
        b = _vdf_find(node, part, "block")
        if b is None:
            raise ValueError(f'"{part}" section not found in localconfig.vdf '
                             "(start Steam once with this account first)")
        node = b[1]
        last = b
    return last            # (open_tok, items, close_tok) of "apps"


def vdf_get_launch_options(text: str, appid: str) -> str:
    try:
        apps = _vdf_apps_block(text)
    except ValueError:
        return ""
    app = _vdf_find(apps[1], str(appid), "block")
    if app is None:
        return ""
    v = _vdf_find(app[1], "LaunchOptions", "val")
    return v[1] if v else ""


def vdf_set_launch_options(text: str, appid: str, value: str) -> str:
    apps = _vdf_apps_block(text)
    appid = str(appid)
    app = _vdf_find(apps[1], appid, "block")
    esc = _vdf_esc(value)

    def child_insert(close_tok, body: str) -> str:
        pos = close_tok[2]
        ls = text.rfind("\n", 0, pos) + 1
        indent = text[ls:pos]
        if indent.strip() == "":                       # brace alone on its line
            return text[:ls] + body + text[ls:]
        return text[:pos] + "\n" + body + text[pos:]

    def indent_of(close_tok) -> str:
        pos = close_tok[2]
        ls = text.rfind("\n", 0, pos) + 1
        ind = text[ls:pos]
        return ind if ind.strip() == "" else ""

    if app is not None:
        v = _vdf_find(app[1], "LaunchOptions", "val")
        if v is not None:
            tok = v
            return text[:tok[2]] + f'"{esc}"' + text[tok[3]:]
        ind = indent_of(app[2]) + "\t"
        return child_insert(app[2], f'{ind}"LaunchOptions"\t\t"{esc}"\n')
    ind = indent_of(apps[2]) + "\t"
    body = (f'{ind}"{appid}"\n{ind}{{\n{ind}\t"LaunchOptions"\t\t"{esc}"\n{ind}}}\n')
    return child_insert(apps[2], body)


# ----------------------------------------------------------------------------
# VDF: generic "set a value inside <path>/<appid>" (Steam config.vdf)
# ----------------------------------------------------------------------------

def _vdf_indent_at(text: str, close_tok) -> str:
    pos = close_tok[2]
    ls = text.rfind("\n", 0, pos) + 1
    ind = text[ls:pos]
    return ind if ind.strip() == "" else ""


def _vdf_insert_before_close(text: str, close_tok, body: str) -> str:
    pos = close_tok[2]
    ls = text.rfind("\n", 0, pos) + 1
    if text[ls:pos].strip() == "":
        return text[:ls] + body + text[ls:]
    return text[:pos] + "\n" + body + text[pos:]


def _vdf_descend(text: str, path: tuple):
    """-> (deepest existing block or None, #path parts that exist)."""
    node, blk, depth = _vdf_parse(text, path), None, 0
    for part in path:
        b = _vdf_find(node, part, "block")
        if b is None:
            break
        blk, node, depth = b, b[1], depth + 1
    return blk, depth


def vdf_get_app_value(text: str, path: tuple, appid: str, key: str) -> str:
    blk, depth = _vdf_descend(text, path)
    if blk is None or depth < len(path):
        return ""
    app = _vdf_find(blk[1], str(appid), "block")
    if app is None:
        return ""
    v = _vdf_find(app[1], key, "val")
    return v[1] if v else ""


def vdf_set_app_value(text: str, path: tuple, appid: str, key: str, value: str) -> str:
    appid, esc = str(appid), _vdf_esc(value)
    blk, depth = _vdf_descend(text, path)
    if blk is None:
        raise ValueError(f'"{path[0]}" section not found in the VDF file')
    if depth < len(path):                      # container missing -> create the chain
        cur = _vdf_indent_at(text, blk[2]) + "\t"
        lines = []
        for n in path[depth:]:
            lines.append(f'{cur}"{n}"\n{cur}{{\n')
            cur += "\t"
        lines.append(f'{cur}"{appid}"\n{cur}{{\n{cur}\t"{key}"\t\t"{esc}"\n{cur}}}\n')
        for _ in path[depth:]:
            cur = cur[:-1]
            lines.append(f"{cur}}}\n")
        return _vdf_insert_before_close(text, blk[2], "".join(lines))
    app = _vdf_find(blk[1], appid, "block")
    if app is None:
        ind = _vdf_indent_at(text, blk[2]) + "\t"
        return _vdf_insert_before_close(
            text, blk[2], f'{ind}"{appid}"\n{ind}{{\n{ind}\t"{key}"\t\t"{esc}"\n{ind}}}\n')
    v = _vdf_find(app[1], key, "val")
    if v is not None:
        return text[:v[2]] + f'"{esc}"' + text[v[3]:]
    ind = _vdf_indent_at(text, app[2]) + "\t"
    return _vdf_insert_before_close(text, app[2], f'{ind}"{key}"\t\t"{esc}"\n')


def vdf_remove_app_block(text: str, path: tuple, appid: str) -> str:
    blk, depth = _vdf_descend(text, path)
    if blk is None or depth < len(path):
        return text
    app = _vdf_find(blk[1], str(appid), "block")
    if app is None:
        return text
    # app = (open_tok, items, close_tok); the key token sits right before open_tok
    close_tok = app[2]
    items = blk[1]
    key_tok = next((k for k, kd, pl in items if kd == "block" and pl is app), None)
    if key_tok is None:
        return text
    start = text.rfind("\n", 0, key_tok[2]) + 1
    if text[start:key_tok[2]].strip():
        start = key_tok[2]
    end = close_tok[3]
    if text[end:end + 1] == "\n":
        end += 1
    return text[:start] + text[end:]


STEAM_COMPAT_PATH = ("InstallConfigStore", "Software", "Valve", "Steam", "CompatToolMapping")


def _official_proton_name(dirname: str) -> str:
    low = dirname.lower()
    if "experimental" in low:
        return "proton_experimental"
    if "hotfix" in low:
        return "proton_hotfix"
    m = re.match(r"proton\s+(\d+)\.(\d+)", low)
    if m:
        major, minor = m.groups()
        return f"proton_{major}" if minor == "0" else f"proton_{major}{minor}"
    return ""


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
            nm = _official_proton_name(d.name)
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
