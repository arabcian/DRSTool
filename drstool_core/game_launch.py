"""How to start a game through the launcher it belongs to."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

# launcher -> (program, Flatpak id)
_APPS = {"steam": ("steam", "com.valvesoftware.Steam"), "lutris": ("lutris", "net.lutris.Lutris"),
         "heroic": ("heroic", "com.heroicgameslauncher.hgl")}


def _has_flatpak(flatpak: str, app: str) -> bool:
    try:
        return subprocess.run([flatpak, "info", app], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def launcher_argv(kind: str, data_path: Path | str | None = None) -> list[str]:
    """Command that opens Steam / Lutris / Heroic: native, else Flatpak, else xdg-open (for URIs).
    `data_path` is a file or folder of that launcher; one inside a Flatpak's data picks the Flatpak."""
    prog, app = _APPS[kind]
    flatpak = shutil.which("flatpak")
    if flatpak and data_path and f"/.var/app/{app}/" in f"{data_path}/":
        return [flatpak, "run", app]
    native = shutil.which(prog)
    if native:
        return [native]
    if flatpak and _has_flatpak(flatpak, app):
        return [flatpak, "run", app]
    return [shutil.which("xdg-open") or "xdg-open"]


def game_uri(game) -> str:
    """The launcher's own address for a game_scan.GameEntry ("" = it cannot be started from outside:
    a whole bottle or a custom folder)."""
    kind, _, key = game.key.partition(":")
    if kind == "steam" and key.isdigit():
        return f"steam://rungameid/{key}"
    if kind == "lutris" and game.launch_id:
        return f"lutris:rungame/{game.launch_id}"
    if kind == "heroic" and game.launch_id:
        return f"heroic://launch/{game.launch_id}"
    return ""


def play_argv(game) -> list[str]:
    """[] when the game cannot be started from outside its launcher."""
    uri = game_uri(game)
    if not uri:
        return []
    kind = game.key.partition(":")[0]
    data = game.config_path or next(iter(game.folders), None)
    argv = launcher_argv(kind, data)
    if kind == "heroic" and not argv[0].endswith("xdg-open"):
        argv = [*argv, "--no-gui"]
    return [*argv, uri]
