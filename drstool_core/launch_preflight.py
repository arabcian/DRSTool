"""Conservative, read-only pre-launch checks for games and saved profiles.

No process is started or privileged information collected. Unknown runtime state is
never treated as a confirmed incompatibility. Caller owns launch policy.
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Callable, Mapping, Sequence

from .vulkan_layers import LAYER_PATH_VARIABLES, discover


def _finding(severity: str, code: str, message: str, evidence: str, check: str) -> dict:
    return dict(severity=severity, code=code, message=message, evidence=evidence, verify=check)


def evaluate(payload: Mapping, *, command: Sequence[str] = (), prefix: str = "",
             runtime: Mapping | None = None, env_base: Mapping | None = None,
             which=None, path_exists=None, path_is_dir=None, path_executable=None, tr: Callable[[str], str] = str) -> dict:
    """Return findings (error/warn/info/unknown) and a status, without writes.

    Optional functions allow safe unit tests and avoid relying on host tool paths.
    `prefix` is the *Wine prefix* rather than STEAM_COMPAT_DATA_PATH.
    """
    env_base = os.environ if env_base is None else env_base
    which = which or shutil.which
    path_exists = path_exists or os.path.exists
    path_is_dir = path_is_dir or os.path.isdir
    path_executable = path_executable or (lambda p: os.access(p, os.X_OK))
    overrides = {k: v for k, v in (payload.get('env') or {}).items() if v != ''}
    env = {**env_base, **overrides}
    findings = []
    add = lambda *args: findings.append(_finding(*args))
    command = list(command or ())

    if command:
        exe = str(command[0])
        if exe in ('%command%', '$@'):
            add('unknown', 'launch-placeholder', tr('The launcher will supply the executable at runtime.'),
                tr('Command contains an unresolved launcher placeholder.'), tr('Inspect the launch option in the launcher.'))
        elif '/' in exe:
            if not path_exists(exe):
                add('error', 'executable-missing', tr('Launch executable does not exist.'),
                    tr('Command first argument basename: {filename}').format(filename=Path(exe).name), tr('Correct the executable path in launch options.'))
            elif path_is_dir(exe) or not path_executable(exe):
                add('error', 'executable-unusable', tr('Launch target is not an executable file.'),
                    tr('Command first argument basename: {filename}').format(filename=Path(exe).name), tr('Check executable permission and file type.'))
        elif not which(exe, path=env.get('PATH')):
            add('error', 'executable-not-in-path', tr('Command is not in PATH: {exe}').format(exe=exe),
                tr('First argument basename: {filename}').format(filename=Path(exe).name), tr('Inspect PATH and the launch command.'))
    else:
        add('unknown', 'launch-command-unknown', tr('Game executable cannot be verified without a launch command.'),
            tr('No command supplied.'), tr('Use drstool --preflight PROFILE -- COMMAND or inspect launcher settings.'))

    if payload.get('gs_on'):
        if not which('gamescope', path=env.get('PATH')):
            add('error', 'gamescope-unavailable', tr('Gamescope is enabled but no gamescope binary is found in PATH.'),
                tr('Profile gamescope_enabled=true.'), tr('Install gamescope or disable the gamescope wrapper.'))

    actual_prefix = prefix or str(env.get('WINEPREFIX') or '')
    if not actual_prefix and env.get('STEAM_COMPAT_DATA_PATH'):
        actual_prefix = os.path.join(str(env['STEAM_COMPAT_DATA_PATH']), 'pfx')
    if actual_prefix:
        p = os.path.expanduser(actual_prefix)
        if not path_exists(p):
            add('warn', 'prefix-not-created', tr('Wine prefix does not exist yet; it may be created on first run.'),
                tr('Explicit Wine prefix path was supplied.'), tr('Verify intended prefix and whether the runner creates it.'))
        elif not path_is_dir(p):
            add('error', 'prefix-not-directory', tr('Wine prefix points to a non-directory.'),
                tr('Explicit Wine prefix path was supplied.'), tr('Select the correct prefix directory.'))
    else:
        add('unknown', 'prefix-unknown', tr('Wine prefix is not specified; launcher may select it dynamically.'),
            tr('No WINEPREFIX and no game prefix supplied.'), tr('Inspect launcher and STEAM_COMPAT_DATA_PATH.'))

    for name in LAYER_PATH_VARIABLES:
        if name == 'VK_ADD_LAYER_PATH' and 'VK_LAYER_PATH' in env:
            continue
        if name == 'VK_ADD_IMPLICIT_LAYER_PATH' and 'VK_IMPLICIT_LAYER_PATH' in env:
            continue
        parts = str(env.get(name, '')).split(os.pathsep)
        absent = [p for p in parts if p and not path_is_dir(p)
                  and not (p.endswith(".json") and path_exists(p))]
        if absent:
            add('warn', 'layer-dir-missing', tr('{name} contains a missing path.').format(name=name),
                f'{name}: ' + os.pathsep.join(absent), tr('Inspect configured Vulkan layer search paths.'))

    layers, manifest_errors = discover(env)
    for name, manifests in layers.items():
        details = []
        for manifest in manifests:
            library = manifest.library
            if manifest.missing_library:
                library += " " + tr("(library missing)")
            elif library and "/" not in library:
                library += " " + tr("(resolved by the dynamic linker)")
            arch = f" [{manifest.architecture}]" if manifest.architecture else ""
            details.append(f"{manifest.file}{arch} → {library or tr('(no library path)')}")
        duplicate = len({manifest.file for manifest in manifests}) > 1
        message = (tr("Vulkan layer appears in multiple manifests: {name}") if duplicate
                   else tr("Vulkan layer manifest: {name}"))
        add('warn' if any(m.missing_library for m in manifests) else 'info',
            'layer-manifest-duplicate' if duplicate else 'layer-manifest', message.format(name=name),
            "\n".join(details), tr('Check the manifest and its library in the game runtime.'))
    for file, error in manifest_errors:
        add('warn', 'layer-manifest-invalid', tr("Could not read a Vulkan layer manifest."),
            f'{file}: {error}', tr('Check the manifest and its library in the game runtime.'))
    preload = str(env.get('LD_PRELOAD') or '').strip()
    if preload:
        # glibc accepts spaces and colons as separators, not shell quoting.
        paths = re.split(r'[:\s]+', preload)
        missing = [x for x in paths if x.startswith('/') and '$' not in x and not path_exists(x)]
        if missing:
            add('warn', 'preload-missing', tr('LD_PRELOAD references {count} missing absolute file(s).').format(count=len(missing)),
                tr('One or more absolute paths do not exist.'), tr('Inspect LD_PRELOAD paths; relative library names need runtime lookup.'))

    if (str(env.get('PROTON_ENABLE_NVAPI', '')).strip().lower() in ('1', 'true', 'yes') and
            str(env.get('PROTON_DISABLE_NVAPI', '')).strip().lower() in ('1', 'true', 'yes')):
        add('warn', 'nvapi-conflicting-switches', tr('NVAPI enable and disable switches both set.'),
            tr('PROTON_ENABLE_NVAPI and PROTON_DISABLE_NVAPI are enabled.'),
            tr('Check the profile linter for a suggested resolution.'))

    runtime = runtime or {}
    if runtime.get('runner') and not runtime.get('configured'):
        add('unknown', 'runner-build-unknown', tr('Runner build cannot be verified from current metadata.'),
            tr('Runner: {runner}').format(runner=runtime['runner']), tr('Check the game compatibility tool in your launcher.'))
    if str(env.get('FLM_MODE', '')).lower() not in ('', 'off') and not env.get('VK_INSTANCE_LAYERS'):
        add('unknown', 'flm-layer-unverified', tr('FLM configuration exists, but layer activation is not proven.'),
            tr('Layer activation requires a runtime Vulkan inspection.'),
            tr('Inspect the game log and active Vulkan layers (not just VK_INSTANCE_LAYERS).'))
    return {'status': 'blocked' if any(f['severity'] == 'error' for f in findings) else
            'review' if any(f['severity'] == 'warn' for f in findings) else 'ready-unverified',
            'counts': {s: sum(f['severity'] == s for f in findings) for s in
                       ('error', 'warn', 'info', 'unknown')}, 'findings': findings,
            'read_only': True}
