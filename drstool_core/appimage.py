"""Running from an AppImage (no Qt). Everywhere else these functions do nothing.

The runtime that mounts an AppImage puts APPDIR, APPIMAGE and others into the environment, and a
wrapper may add folders of the mount to LD_LIBRARY_PATH or QT_PLUGIN_PATH. None of that may reach what
DRSTool starts: a game, Steam, pkexec, nvidia-smi. leave_environment() runs once, before anything else,
and cleans this process; every child then inherits a clean environment however it is started.
"""
from __future__ import annotations

import filecmp
import os
import shutil
from pathlib import Path
from typing import MutableMapping, Optional

# Set by the AppImage runtime itself. OWD is the folder the user started it from.
_RUNTIME = ("APPIMAGE", "APPDIR", "ARGV0", "OWD", "APPIMAGE_EXTRACT_AND_RUN", "APPIMAGE_UUID")
_HERE = Path(__file__).resolve()
_CERTIFICATES = ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt",
                 "/etc/ssl/ca-bundle.pem", "/etc/ssl/cert.pem", "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem")
_path = ""


def path() -> str:
    """The AppImage file this process runs from, "" when it runs from anything else."""
    return _path


def leave_environment(env: Optional[MutableMapping[str, str]] = None, code: Path = _HERE) -> None:
    """Take everything that belongs to the AppImage out of `env` (default: this process).

    Another program's AppImage can start an installed DRSTool. Its variables are not ours, so nothing
    is touched unless this code lies inside APPDIR.
    """
    global _path
    env = os.environ if env is None else env
    appdir = env.get("APPDIR", "")
    if not os.path.isabs(appdir) or not code.is_relative_to(os.path.realpath(appdir)):
        return
    image = env.get("APPIMAGE", "")
    _path = image if os.path.isabs(image) else ""
    roots = {appdir.rstrip("/"), os.path.realpath(appdir)}

    def ours(part: str) -> bool:
        return any(part == root or part.startswith(root + "/") for root in roots)
    for name, value in list(env.items()):
        if name in _RUNTIME:
            del env[name]
        elif any(root in value for root in roots):
            kept = [p for p in value.split(":") if not ours(p)]
            if any(kept):
                env[name] = ":".join(kept)
            else:
                del env[name]


def unpacked(folder: Path, cache: Path) -> Path:
    """A copy of a source folder outside the image. pkexec needs one: root cannot read a user's mount."""
    if not _path:
        return folder
    target = cache / "appimage" / folder.name
    try:
        for source in sorted(p for p in folder.rglob("*") if p.is_file()):
            copy = target / source.relative_to(folder)
            if not copy.is_file() or not filecmp.cmp(source, copy, shallow=False):
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(source, copy)     # with the mode, without the image's old time stamp
    except OSError:
        return folder
    return target


def use_system_certificates() -> None:
    """The bundled OpenSSL looks where one distribution keeps its certificates. Name the file
    explicitly if this one keeps it elsewhere."""
    if not _path or os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):
        return
    import ssl
    import urllib.request
    if ssl.get_default_verify_paths().cafile:
        return
    found = next((p for p in _CERTIFICATES if os.path.isfile(p)), None)
    if found:
        context = ssl.create_default_context(cafile=found)
        urllib.request.install_opener(urllib.request.build_opener(urllib.request.HTTPSHandler(context=context)))
