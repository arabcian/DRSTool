"""Finds running games and reads what reached them: environment, mapped libraries and the DRS
ids their dxvk-nvapi log mentions. Read-only and Qt-free; everything comes from /proc.

`proc` is the /proc folder, so tests can use a made-up one.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, List, Tuple

PROC = "/proc"

_WINE_PROGRAMS = re.compile(r"wine(64)?(-staging|-preloader|64-preloader)?|proton|umu-run|gamescope(-wl)?")
_INTERPRETERS = re.compile(r"(python[\d.]*|bash|sh|env)")
_WINE_NOISE = ("services.exe", "winedevice.exe", "plugplay.exe", "explorer.exe", "rpcss.exe",
               "svchost.exe", "conhost.exe", "start.exe", "tabtip.exe", "wineserver", "crashhandler",
               "steamwebhelper", "steam.exe", "pressure-vessel", "reaper", "lsteamclient", "winedbg")


def _is_game_process(argv: List[str], exe: str) -> bool:
    """Judged by the program that runs, not by the text of its arguments: an editor or a
    file manager with "wine" or ".exe" in its command line is not a game."""
    programs = [re.split(r"[/\\]", argv[0])[-1].lower()]
    if _INTERPRETERS.fullmatch(programs[0]):         # python3 …/proton run game.exe
        programs += [re.split(r"[/\\]", a)[-1].lower() for a in argv[1:] if not a.startswith("-")][:1]
    if any(noise in p for p in programs for noise in _WINE_NOISE):
        return False
    return (os.path.basename(exe).startswith("wine")  # Windows programs run in wine(64)-preloader
            or any(p.endswith(".exe") or _WINE_PROGRAMS.fullmatch(p) for p in programs))


# (component, pattern of the mapped file)
_MOD_RULES = [
    ("DXVK (d3d8/9/10/11/dxgi)", r"/(d3d8|d3d9|d3d10core|d3d11|dxgi)\.dll$"),
    ("D3D12 (vkd3d-proton)", r"/(d3d12|d3d12core)\.dll$"),
    ("dxvk-nvapi", r"/nvapi(64)?\.dll$"),
    ("NGX / DLSS", r"/_?nvngx[^/]*\.dll$"),
    ("Streamline", r"/sl\.[a-z_.]+\.dll$"),
    ("nvcuda / PhysX", r"/(nvcuda|physxcore|physx3)[^/]*\.dll$"),
    ("winevulkan", r"/winevulkan\.(dll|so)$"),
    ("MangoHud", r"libMangoHud"),
    ("vk_flip_meter", r"cpu_flip_meter"),
    ("Vulkan layer / overlay", r"VkLayer|vkbasalt|libgamescope|gamescope_layer"),
    ("OptiScaler / ReShade", r"(?i)optiscaler|reshade"),
    ("NVIDIA driver", r"libGLX_nvidia|libnvidia-glcore|libnvidia-vulkan|libnvidia-rtcore|libnvidia-eglcore"),
    ("Mesa Vulkan", r"libvulkan_(radeon|intel|lvp)"),
]


def module_origin(path: str) -> str:
    lp = path.lower()
    for key, name in (("dxvk-nvapi", "dxvk-nvapi"), ("vkd3d", "vkd3d-proton"), ("dxvk", "DXVK")):
        if key in lp:
            return name
    if "/lib/wine/" in lp or "/lib64/wine/" in lp or "/files/lib" in lp:
        return "Wine builtin"
    if "/steamapps/common/" in lp:
        return "game / Proton folder"
    return ""


def mapped_components(paths: List[str]) -> List[Tuple[str, str]]:
    """[(component, file)] of the mapped files DRSTool knows, in the given order."""
    out = []
    for path in paths:
        for label, rx in _MOD_RULES:
            if re.search(rx, path):
                out.append((label, path))
                break
    return out


def list_game_procs(only_wine: bool = True, proc: str = PROC) -> List[tuple]:
    """[(pid, rss_mb, name, cmdline)] of this user's processes, biggest first."""
    uid, me, page = os.getuid(), os.getpid(), os.sysconf("SC_PAGE_SIZE")
    out = []
    try:
        names = [n for n in os.listdir(proc) if n.isdigit()]
    except OSError:
        return out
    for n in names:
        pid = int(n)
        if pid == me:
            continue
        try:
            if os.stat(f"{proc}/{n}").st_uid != uid:
                continue
            with open(f"{proc}/{n}/cmdline", "rb") as f:
                argv = f.read().rstrip(b"\0").decode("utf-8", "replace").split("\0")
            cmd = " ".join(argv).strip()
            if not cmd:
                continue
            if only_wine:
                try:
                    exe = os.readlink(f"{proc}/{n}/exe")
                except OSError:
                    exe = ""
                if not _is_game_process(argv, exe):
                    continue
            with open(f"{proc}/{n}/statm") as f:
                rss = int(f.read().split()[1]) * page / 1048576
            with open(f"{proc}/{n}/comm") as f:
                comm = f.read().strip()
        except (OSError, ValueError, IndexError):
            continue
        out.append((pid, rss, comm, cmd))
    out.sort(key=lambda r: -r[1])
    return out


def read_proc_environ(pid: int, proc: str = PROC) -> Dict[str, str]:
    env = {}
    raw = Path(f"{proc}/{pid}/environ").read_bytes()
    for item in raw.split(b"\0"):
        if b"=" in item:
            k, v = item.split(b"=", 1)
            env[k.decode("utf-8", "replace")] = v.decode("utf-8", "replace")
    return env


def read_proc_modules(pid: int, proc: str = PROC) -> List[str]:
    paths, seen = [], set()
    with open(f"{proc}/{pid}/maps", "rb") as f:
        for ln in f:
            parts = ln.decode("utf-8", "replace").rstrip("\n").split(None, 5)
            if len(parts) == 6 and parts[5].startswith("/"):
                p = parts[5].replace(" (deleted)", "")
                if p not in seen:
                    seen.add(p)
                    paths.append(p)
    return paths


def nvapi_log_files(env: Dict[str, str]) -> List[Path]:
    """Logs the running game's dxvk-nvapi can have written: DXVK_NVAPI_LOG_PATH, or the Proton log."""
    out = []
    d = env.get("DXVK_NVAPI_LOG_PATH")
    if d and Path(d).is_dir():
        out += sorted(Path(d).glob("*nvapi*.log"))
    appid = env.get("SteamAppId") or env.get("SteamGameId")
    if appid:
        p = Path(env.get("PROTON_LOG_DIR") or Path.home()) / f"steam-{appid}.log"
        if p.is_file():
            out.append(p)
    return out


def _log_tail(path: Path, max_chars: int = 2_000_000) -> str:
    # A UTF-8 character takes at most four bytes. This also leaves room
    # for CRLF line endings before returning the requested number of characters.
    max_bytes = 4 * max_chars
    with path.open("rb") as f:
        size = f.seek(0, os.SEEK_END)
        f.seek(max(0, size - max_bytes))
        text = f.read(max_bytes).decode("utf-8", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")[-max_chars:].lower()


def drs_ids_in_logs(drs: str, files: List[Path]) -> tuple:
    """Which ids of a DXVK_NVAPI_DRS_SETTINGS value the logs mention -> (seen, not seen)."""
    patterns = []
    for pair in filter(None, (x.strip() for x in drs.split(","))):
        key = pair.split("=", 1)[0].strip()
        try:                                        # any zero padding, never a prefix of a longer id
            rx = rf"\b0x0*{int(key, 0):x}\b"
        except ValueError:
            rx = rf"\b{re.escape(key.lower())}\b"
        patterns.append((key, re.compile(rx)))
    pending = dict(patterns)
    for path in files:
        if not pending:
            break
        try:
            text = _log_tail(path)
        except OSError:
            continue
        for key, rx in list(pending.items()):
            if rx.search(text):
                del pending[key]
    seen, missing = [], []
    for key, _ in patterns:
        (missing if key in pending else seen).append(key)
    return seen, missing
