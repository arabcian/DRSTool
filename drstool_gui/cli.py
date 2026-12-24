"""Command-line mode (--list-profiles, --print-env, --lint, --apply, ...)."""

import argparse
import difflib
import json
import os
import shlex
import sys
from pathlib import Path

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from drstool_core import catalog, driver_advisor, launch_guard, modernize, run_target
from drstool_core.version import version_text

from .i18n import tr
from . import base as _base
from .base import _CORE_ERR, APP_TITLE, share_code
from .launch_line import build_launch_line
from .lint import lint_config
from .lookup import _ENV_NAME_RX, canonical_drs_key, canonical_drs_value, drs_lookup
from .profile_io import lint_profile, profile_share_code
from .settings_manager import SettingsManager
from .state import _flat_profile, overlay_profile, state_from_profile, state_payload
from .sysinfo import SYSHUB


class _HelpFormatter(argparse.HelpFormatter):
    def add_usage(self, usage, actions, groups, prefix=None):
        if prefix is None:
            prefix = tr("usage:") + " "
        return super().add_usage(usage, actions, groups, prefix)


class _ArgumentParser(argparse.ArgumentParser):
    def __init__(self, **kwargs):
        super().__init__(formatter_class=_HelpFormatter, add_help=False, **kwargs)
        self._positionals.title = tr("positional arguments")
        self._optionals.title = tr("options")
        self.add_argument("-h", "--help", action="help", help=tr("show this help message and exit"))

    def error(self, message):
        # argparse owns these diagnostics. Interpolate only the field containing
        # the original argument names or values.
        prefixes = (
            ("unrecognized arguments: ", "unrecognized arguments: {arguments}"),
            ("the following arguments are required: ", "the following arguments are required: {arguments}"),
        )
        for prefix, template in prefixes:
            if message.startswith(prefix):
                message = tr(template).format(arguments=message[len(prefix):])
                break
        self.print_usage(sys.stderr)
        self.exit(2, tr("{program}: error: {message}\n").format(program=self.prog, message=message))


def _cli_parse(argv):
    ap = _ArgumentParser(
        prog="drstool", allow_abbrev=False,
        description=tr("DRSTool. Without options the GUI starts; the options below run headless and exit."),
        epilog=tr("Exit status: 0 ok · 1 lint errors (or warnings with --strict) or a failed write · "
               "2 bad arguments / not found."))
    g = ap.add_argument_group(tr("headless commands"))
    g.add_argument("--list-profiles", action="store_true", help=tr("list the saved profiles"))
    g.add_argument("--print-env", metavar="PROFILE", help=tr("print a profile's launch line / environment"))
    g.add_argument("--format", choices=("steam", "shell", "export", "json"), default="steam",
                   help=tr("--print-env format: steam = env … -- %%command%% (default), "
                        "shell = env … \"$@\", export = export K=V lines, json = the full payload"))
    g.add_argument("--lint", metavar="PROFILE", help=tr("run the consistency linter on a profile"))
    g.add_argument("--strict", action="store_true", help=tr("--lint: warnings also give exit status 1"))
    g.add_argument("--lint-all", action="store_true", help=tr("lint every saved profile (one summary line each)"))
    g.add_argument("--apply", metavar="PROFILE", help=tr("write a profile into a launcher target "
                                                      "(needs --lutris, --steam, --heroic or --bottles)"))
    g.add_argument("--lutris", metavar="GAME", help=tr("--apply: game slug or name"))
    g.add_argument("--steam", metavar="APPID", help=tr("--apply: Steam app id (or name) — Steam must be closed"))
    g.add_argument("--steam-proton", metavar="TOOL", help=tr("--apply --steam: also set the per-game compat tool"))
    g.add_argument("--heroic", metavar="GAME", help=tr("--apply: Heroic game id/title, or \"global\""))
    g.add_argument("--bottles", metavar="BOTTLE", help=tr("--apply: bottle name"))
    g.add_argument("--lutris-dir", metavar="DIR", help=tr("--apply: Lutris games folder (default $XDG_DATA_HOME/lutris/games, "
                        "i.e. ~/.local/share/lutris/games)"))
    g.add_argument("--dry-run", action="store_true", help=tr("--apply: show the diff, write nothing"))
    g.add_argument("-y", "--yes", action="store_true", help=tr("--apply: write without asking"))
    g.add_argument("--import-nip", metavar="FILE", help=tr("convert an NVIDIA Profile Inspector .nip into "
                                                         "DXVK_NVAPI_DRS_SETTINGS pairs"))
    g.add_argument("--nip-profile", metavar="NAME", help=tr("--import-nip: profile inside the file (default: first)"))
    g.add_argument("--into", metavar="PROFILE", help=tr("--import-nip: merge the settings into this saved profile"))
    g.add_argument("--save-as", metavar="NAME", help=tr("--import-nip / --import-share: store as a new profile"))
    g.add_argument("--share", metavar="PROFILE", help=tr("print a profile's share code (DRSTOOL1:…)"))
    g.add_argument("--import-share", metavar="CODE", help=tr("import a share code (\"-\" reads it from stdin); "
                                                          "prints the content and the lint result, saves with --save-as"))
    g.add_argument("--include-flagged", action="store_true",
                   help=tr("--import-share: also keep variables flagged as sensitive (LD_PRELOAD, layer paths, …)"))
    g.add_argument("--record", metavar="PROFILE", help=tr("run and record a session: --record PROFILE "
                                                    "[--game-key steam:ID] [--scene LABEL] [--capture FILE] -- COMMAND"))
    g.add_argument("--preflight", metavar="PROFILE", help=tr("read-only launch preflight: --preflight PROFILE -- COMMAND"))
    g.add_argument("--pacing-report", metavar="PROFILE", help=tr("read-only VRR/MFG pacing report"))
    g.add_argument("--compat-check", metavar="PROFILE", help=tr("read-only version-aware setting report"))
    g.add_argument("--sessions", action="store_true", help=tr("show recorded sessions (JSON)"))
    g.add_argument("--perf-report", metavar="GAME_KEY", help=tr("show recorded performance groups (JSON)"))
    g.add_argument("--kernel-events", metavar="GAME_KEY", help=tr("F06: read-only session/kernel correlation JSON"))
    g.add_argument("--recovery-list", action="store_true", help=tr("F08: list known recoverable backups (JSON)"))
    g.add_argument("--game-report", metavar="GAME_KEY", help=tr("F11: export private per-game diagnostic ZIP"))
    g.add_argument("--restore-preview", metavar="BACKUP_DIR",
                   help=tr("dry-run a DLL backup restore (JSON); --apply --expect TOKEN restores it"))
    g.add_argument("--prefix-map", action="store_true", help=tr("list games that share one Wine prefix (JSON)"))
    g.add_argument("--session-files", metavar="SESSION_ID", help=tr("list (or --open) the output folder of a recorded session"))
    g.add_argument("--trials", action="store_true", help=tr("list trial profile writes (JSON)"))
    g.add_argument("--trial-end", metavar="TRIAL_ID", help=tr("end a trial: restore the original file, or --keep the trial"))
    g.add_argument("--trial-run", metavar="TRIAL_ID", help=tr("run a command, then end the trial: --trial-run ID [--keep] -- COMMAND"))
    g.add_argument("--tool-usage", metavar="TOOL_DIR", help=tr("games and profiles that use a Proton/Wine build (JSON)"))
    g.add_argument("--migrate-runner", metavar=("OLD", "NEW"), nargs="*",
                   help=tr("move every game from one Proton/Wine build to another (preview with --dry-run); "
                           "--migrate-runner --undo reverts the last move"))
    g.add_argument("--backup", metavar="FILE", help=tr("save profiles, game links, catalog, recipes and settings in one file"))
    g.add_argument("--restore-backup", metavar="FILE", help=tr("restore such a file (preview with --dry-run)"))
    g.add_argument("--archive-health", action="store_true", help=tr("check the saved offline tool archives (JSON)"))
    g.add_argument("--explain-setting", metavar="NAME", help=tr("show what a setting needs and what overrides it (JSON)"))
    g.add_argument("--storage-budget", action="store_true", help=tr("disk space used by DRSTool data per game (JSON)"))
    g.add_argument("--driver-check", metavar="PROFILE", nargs="?", help=tr("what the installed NVIDIA driver version means for the profiles (JSON)"))
    g.add_argument("--modernize", metavar="PROFILE", nargs="?", help=tr("list settings that current releases no longer read, with their replacement; --apply writes it (JSON)"))
    g.add_argument("--whats-new", action="store_true", help=tr("what the last catalog updates added and changed (JSON)"))
    g.add_argument("--catalog-status", action="store_true", help=tr("which setting catalog is in use (JSON)"))
    g.add_argument("--catalog-update", action="store_true", help=tr("download, check and install the newest catalog; --dry-run only shows what it changes (JSON)"))
    g.add_argument("--catalog-rollback", action="store_true", help=tr("remove the newest catalog update (JSON)"))
    g.add_argument("--trial", action="store_true", help=tr("--apply: write for the next launch only (see --trial-run)"))
    g.add_argument("--run", metavar="PROFILE", help=tr("run a command with a saved profile applied: "
                                                    "drstool --run PROFILE [--env NAME=VALUE]… -- COMMAND [ARG…] "
                                                    "(e.g. as Steam launch options: drstool --run NAME -- %%command%%)"))
    ap.add_argument("--version", action="store_true", help=tr("show the version and exit"))
    ap.add_argument("--profile", metavar="PROFILE", help=tr("GUI: start with this profile loaded"))
    a, rest = ap.parse_known_args(argv)
    if a.run:                                     # the valid form never gets here (cli_exec ran first)
        ap.error(tr(_RUN_USAGE))
    if a.version:
        print(f"DRSTool {version_text()}")
        ap.exit()
    return a, rest


_RUN_USAGE = ("usage: drstool --run PROFILE|@game [--with PROFILE]… [--env NAME=VALUE]… [--game-key KEY] "
              "[--strict] [--guard] -- COMMAND [ARG…]\n"
              "       (@game = the profile linked to the game that is started; --guard = after two crashes\n"
              "       at start, use the last settings that worked)\n"
              "       drstool --record PROFILE [--game-key steam:ID] [--scene NAME] "
              "[--capture CSV] -- COMMAND [ARG…]")


def _resolve_profile(profiles, name, err):
    """Exact name, else case-insensitive, else a unique substring; None (after err()) otherwise."""
    if name in profiles:
        return name
    low = [n for n in profiles if n.casefold() == name.casefold()]
    sub = low or [n for n in profiles if name.casefold() in n.casefold()]
    if len(sub) == 1:
        return sub[0]
    err(tr('"{value_1}" is ambiguous: ').format(value_1=name) + ", ".join(sub) if sub else tr('no such profile "{value_1}" (see --list-profiles)').format(value_1=name))
    return None


def _run_target(profiles, spec, game_key, strict, err) -> tuple:
    """--run / --record: (profile name or None, game key, exit status or None).

    "@game" (unless a profile has that name) means the profile linked to the game that is being
    started. Without one the game still starts, only without settings, unless --strict was given."""
    if game_key and not run_target.valid_key(game_key):
        err(tr("invalid --game-key (expected launcher:id, e.g. steam:123)"))
        return None, "", 2
    if spec != run_target.AUTO or spec in profiles:
        name = _resolve_profile(profiles, spec, err)
        keys = run_target.candidate_keys(game_key, os.environ)
        return name, keys[0] if keys else "", None if name else 2
    from drstool_core.game_links import LinkStore
    found = run_target.find(LinkStore().all(fields=("profile",)), profiles, explicit=game_key, env=os.environ)
    if found.profile:
        return found.profile, found.key, None
    why = {"no-game": tr("DRSTool cannot tell which game this is (no --game-key, SteamAppId or HEROIC_APP_NAME)."),
           "not-linked": tr("No profile is linked to {value_1}.").format(value_1=found.key),
           "missing": tr("The profile “{value_1}” linked to {value_2} no longer exists.").format(
               value_1=found.wanted, value_2=found.key)}[found.problem]
    if strict:
        err(why)
        return None, found.key, 2
    why += " " + tr("The game starts without DRSTool settings.")
    err(why)
    run_target.notify("DRSTool", why)
    return None, found.key, None


def run_argv(profile, command) -> tuple:
    """(environment to add, argv) that runs `command` the way the profile's launch line would."""
    p = state_payload(state_from_profile(profile))
    env = {k: v for k, v in p["env"].items() if v != ""}      # like the editor: an empty value is "not set"
    return env, shlex.split(p["gs_cmd"]) + list(command)


def _guarded_run(prof, base, overrides, name, game_key, command, err):
    """--run --guard: supervise the game and choose its settings from how the last starts ended.
    `prof` = the profile with its --with layers, `base` = without them (what the game card compares).
    -> exit status, or None when nothing could be recorded (the caller starts the game normally)."""
    from drstool_core.game_links import LinkStore
    from drstool_core.session_recorder import SessionStore, supervise
    from .links import profile_fp

    fp = profile_fp({**prof, 'env_vars': {**(prof.get('env_vars') or {}), **overrides}})
    base_fp = profile_fp(base) if base else fp
    store, copies = SessionStore(), launch_guard.KnownGood()
    known = copies.load(game_key)
    try:
        since = float(LinkStore().get(game_key).get('guard_retry') or 0)
    except (TypeError, ValueError):
        since = 0.0
    decision = launch_guard.decide(store.recent(game_key=game_key, limit=30), fp,
                                   known_fp=known['fp'] if known else '', since=since)
    used, extra, used_name, used_fp = prof, overrides, name, fp
    if decision.mode == launch_guard.KNOWN_GOOD:
        used, extra, used_name, used_fp = known['profile'], known['env'], str(known.get('name') or ''), known['fp']
        text = tr('“{value_1}” crashed the game at start {value_2} times in a row. This start uses the last settings that worked.')
    elif decision.mode == launch_guard.BARE:
        used, extra, used_name, used_fp = {}, {}, '', ''
        text = tr('“{value_1}” crashed the game at start {value_2} times in a row. This start uses no DRSTool settings.')
    env, cmd = run_argv(used, command)
    if not cmd:
        return None
    env = {**os.environ, run_target.KEY_ENV: game_key, **env, **extra}
    env.pop(launch_guard.MODE_ENV, None)
    try:
        session = store.begin(profile=used_name or '', profile_fp=used_fp, command=cmd, env=env, game_key=game_key)
    except (OSError, ValueError) as ex:
        err(tr('unable to record session: {value_1}').format(value_1=ex))
        return None
    session['guard'] = {'mode': decision.mode, 'wanted': name, 'wanted_fp': fp, 'base_fp': base_fp}
    if decision.active:
        env[launch_guard.MODE_ENV] = decision.mode
        text = tr('Safe launch') + ': ' + text.format(value_1=name, value_2=decision.crashes)
        err(text)
        run_target.notify('DRSTool', text)
    try:
        rc, session = supervise(store, session, cmd, env, warn=err)
        if session.get('error'):
            err(tr('cannot run {value_1}: {value_2}').format(value_1=cmd[0], value_2=session['error']))
        if decision.mode == launch_guard.PROFILE and launch_guard.is_good(session):
            copies.save(game_key, fp=fp, name=name, profile=prof, env=overrides, saved_at=session['ended_at'])
    except (OSError, ValueError) as ex:
        err(tr('session could not be saved: {value_1}').format(value_1=ex))
        rc = 1
    return rc


def _record_cli(argv) -> int:
    """Opt-in supervisor. Other launch modes keep execvpe's original semantics."""
    from drstool_core.frametime_csv import capture_state, load_session_metrics
    from drstool_core.game_links import LinkStore
    from drstool_core.session_recorder import SessionStore, supervise
    from .links import profile_fp

    parser = _ArgumentParser(prog='drstool --record', allow_abbrev=False)
    parser.add_argument('profile')
    parser.add_argument('--game-key', default='')
    parser.add_argument('--strict', action='store_true', help=tr('@game: do not start without a linked profile'))
    parser.add_argument('--scene', default='')
    parser.add_argument('--capture', default='')
    parser.add_argument('--dxvk-version', default='', help=tr('user-supplied DXVK version (not verified)'))
    parser.add_argument('--vkd3d-version', default='', help=tr('user-supplied vkd3d-proton version (not verified)'))
    parser.add_argument('--telemetry', action='store_true',
                        help=tr('log GPU temperature, power, clocks and VRAM once a second (NVIDIA, NVML)'))
    parser.add_argument('--session-folder', action='store_true',
                        help=tr('write the logs this launch already enables into a per-session folder'))
    if '--' not in argv:
        parser.error(_RUN_USAGE)
    cut = argv.index('--')
    opts = parser.parse_args(argv[:cut])
    command = argv[cut + 1:]
    if not command:
        parser.error(tr('missing command after --'))
    def err(msg):
        print(f"drstool: {msg}", file=sys.stderr)
    sm = SettingsManager()
    profiles = sm.get_profiles()
    name, game_key, status = _run_target(profiles, opts.profile, opts.game_key, opts.strict, err)
    if status is not None:
        return status
    profile = profiles[name] if name else {}
    env, cmd = run_argv(profile, command)
    if not cmd:
        err(tr('empty launch command'))
        return 2
    store = SessionStore()
    environment = {**os.environ, **({run_target.KEY_ENV: game_key} if game_key else {}), **env}
    try:
        session = store.begin(profile=name or '', profile_fp=profile_fp(profile) if name else '',
                              command=cmd, env=environment, game_key=game_key,
                              scene=opts.scene, capture=opts.capture)
        # Explicit manual labels never masquerade as auto-detected versions.
        session['runtime'].update({'dxvk': opts.dxvk_version[:80],
                                   'vkd3d': opts.vkd3d_version[:80]})
        session['runtime_evidence'] = {'dxvk': 'user' if opts.dxvk_version else 'unknown',
                                       'vkd3d': 'user' if opts.vkd3d_version else 'unknown'}
        store.write(session)
    except (OSError, ValueError) as ex:
        err(tr('unable to record session: {value_1}').format(value_1=ex))
        return 2
    environment['DRSTOOL_SESSION_ID'] = session['id']
    redirected = {}
    if opts.session_folder:
        from drstool_core import session_artifacts
        try:
            folder = session_artifacts.create(store.directory, session['id'])
            redirected, _original = session_artifacts.redirect_env(environment, folder)
            environment.update(redirected)
            # Variable names only: the record never stores environment values.
            session['artifacts'] = {'dir': str(folder), 'redirected': sorted(redirected)}
            store.write(session)
            err(tr('session outputs go to {value_1}').format(value_1=folder))
        except (OSError, ValueError) as ex:
            err(tr('unable to create the session folder: {value_1}').format(value_1=ex))
            return 2
    err(tr('session {value_1} recorded in {value_2}').format(value_1=session['id'],
           value_2=store.directory))
    # Identity of a capture file that already exists: an untouched file is never
    # associated with this session, and only rows appended during it are counted.
    capture_before = capture_state(Path(opts.capture).expanduser()) if opts.capture else None
    telemetry = None
    if opts.telemetry:
        from drstool_core import gpu_telemetry
        telemetry = gpu_telemetry.Recorder(gpu_telemetry.telemetry_path(store.directory, session['id'])).start()
    try:
        rc, session = supervise(store, session, cmd, environment, warn=err)
    except OSError as ex:
        err(tr('session could not be saved: {value_1}').format(value_1=ex))
        return 1
    finally:
        measured = telemetry.stop() if telemetry else None
    if measured:
        session['telemetry'] = measured
        if measured['status'] != 'ok':
            err(tr('no GPU telemetry: {value_1}').format(value_1=measured['reason']))
        try:
            store.write(session)
        except OSError as ex:
            err(tr('session could not be saved: {value_1}').format(value_1=ex))
    if session.get('write_errors'):
        # Reported apart from the game's own exit code, which is returned unchanged.
        err(tr('the session record may be incomplete: {value_1}').format(
            value_1='; '.join(session['write_errors'])))
    if not opts.capture and redirected:
        from drstool_core.session_artifacts import frametime_capture
        opts.capture = frametime_capture(Path(session['artifacts']['dir']), redirected)
    if opts.capture:
        try:
            capture = Path(opts.capture).expanduser().resolve(strict=True)
            stat = capture.stat()
            if not capture.is_file():
                raise ValueError('capture is not a file')
            if stat.st_size > 512 * 1024 * 1024:
                raise ValueError('capture exceeds 512 MiB')
            kind, metrics = load_session_metrics(str(capture), capture_before)
            perf = {'path': str(capture), 'mtime': stat.st_mtime,
                    'avg': metrics['average_fps'], 'low1': metrics['one_percent_low_fps'],
                    'low01': metrics['point_one_percent_low_fps'], 'p99': metrics['p99_ms'],
                    'stutters': metrics['stutters'],
                    'dur': metrics['duration_s'], 'kind': kind,
                    'scene': opts.scene, 'profile': name or '', 'fp': session['profile_fp'],
                    'session_id': session['id'],
                    'driver': session['runtime'].get('nvidia_driver', ''),
                    'proton': session['runtime'].get('proton', '') or session['runtime'].get('steam_compat_tool', ''),
                    'dxvk': session['runtime'].get('dxvk', ''), 'vkd3d': session['runtime'].get('vkd3d', '')}
            if 'flm_quality' in metrics:
                perf['flm_quality'] = metrics['flm_quality']
            session['performance'] = perf
            store.write(session)
            if session['game_key']:
                LinkStore().add_perf(session['game_key'], perf)
        except (OSError, ValueError, KeyError, TypeError) as ex:
            err(tr('capture was not associated: {value_1}').format(value_1=ex))
    return rc


def _report_cli(argv) -> int:
    from drstool_core.game_links import LinkStore
    from drstool_core.performance_history import trend_report
    from drstool_core.session_recorder import SessionStore
    if argv[0] == '--sessions':
        parser = _ArgumentParser(prog='drstool --sessions')
        parser.add_argument('--game-key', default='')
        parser.add_argument('--limit', type=int, default=40)
        args = parser.parse_args(argv[1:])
        print(json.dumps(SessionStore().recent(game_key=args.game_key, limit=args.limit),
                         indent=2, ensure_ascii=False))
        return 0
    if argv[0] == '--perf-report':
        if len(argv) != 2:
            print(tr('usage: drstool --perf-report GAME_KEY'), file=sys.stderr)
            return 2
        entry = LinkStore().get(argv[1])
        print(json.dumps(trend_report(entry.get('perf') or []), indent=2, ensure_ascii=False))
        return 0
    return 2


def _advisor_cli(argv) -> int:
    """Read-only F02/F04/F09 reports; no QApplication, no game execution."""
    from drstool_core.launch_preflight import evaluate as preflight
    from drstool_core.pacing_advisor import advise as pacing
    from drstool_core.compatibility import assess as compatibility

    mode = argv[0]
    parser = _ArgumentParser(prog=f'drstool {mode}', allow_abbrev=False)
    parser.add_argument('profile')
    parser.add_argument('--prefix', default='', help=tr('optional Wine prefix for launch checks'))
    parser.add_argument('--base-fps', type=float, default=None, help=tr('measured real frames/s (not output FPS)'))
    parser.add_argument('--refresh', type=float, default=None, help=tr('display refresh Hz (manual)'))
    parser.add_argument('--vrr-min', type=float, default=None, help=tr('VRR lower bound (manual)'))
    parser.add_argument('--vrr-max', type=float, default=None, help=tr('VRR upper bound (manual)'))
    parser.add_argument('--detect-display', nargs='?', const='', default=None, metavar='NAME',
                        help=tr('pacing: take refresh rate and VRR range from the connected display; '
                                'with several, give the connector or name'))
    parser.add_argument('--present-mode', default='', help=tr('actual present mode (manual observation)'))
    parser.add_argument('--dxvk-version', default='', help=tr('DXVK version, if known'))
    parser.add_argument('--dxvk-build', choices=('upstream', 'fork', 'unknown'), default='unknown')
    parser.add_argument('--proton-version', default='', help=tr('Proton version, if known'))
    parser.add_argument('--proton-build', choices=('upstream', 'fork', 'unknown'), default='unknown')
    parser.add_argument('--strict', action='store_true', help=tr('return 1 for warnings too (preflight)'))
    if '--' in argv:
        cut = argv.index('--')
        opts = parser.parse_args(argv[1:cut])
        command = argv[cut + 1:]
    else:
        opts = parser.parse_args(argv[1:])
        command = []
    if mode != '--preflight' and command:
        parser.error(tr('command after -- is only valid for --preflight'))
    if command and not command[0]:
        parser.error(tr('empty launch command'))
    profiles = SettingsManager(read_only=True).get_profiles()
    name = _resolve_profile(profiles, opts.profile,
                            lambda msg: print(f"drstool: {msg}", file=sys.stderr))
    if not name:
        return 2
    payload = state_payload(state_from_profile(profiles[name]))
    if mode == '--preflight':
        # The executable is the game; gamescope wrapper is checked separately.
        report = preflight(payload, command=command, prefix=opts.prefix)
        failure = report['counts']['error'] > 0 or (opts.strict and report['counts']['warn'] > 0)
    elif mode == '--pacing-report':
        display = None
        if opts.detect_display is not None:
            from drstool_core import display_info
            try:
                display = display_info.choose(display_info.detect(), opts.detect_display)
            except ValueError as ex:
                print(f'drstool: {ex}', file=sys.stderr)
                return 2
            # Values given by hand win over detected ones.
            opts.refresh = display_info.refresh(display)[0] if opts.refresh is None else opts.refresh
            opts.vrr_min = display['vrr_min'] if opts.vrr_min is None else opts.vrr_min
            opts.vrr_max = display['vrr_max'] if opts.vrr_max is None else opts.vrr_max
        report = pacing(payload, base_fps=opts.base_fps, refresh_hz=opts.refresh,
                        vrr_min=opts.vrr_min, vrr_max=opts.vrr_max,
                        present_mode=opts.present_mode)
        if display is not None:
            report['display'] = {**display, 'suggested_fps_limit': display_info.suggested_cap(display)}
        failure = False
    else:
        report = compatibility(payload,
                               versions={'dxvk': opts.dxvk_version, 'proton': opts.proton_version},
                               builds={'dxvk': opts.dxvk_build, 'proton': opts.proton_build})
        failure = bool(report['summary']['unsupported'])
    print(json.dumps({'profile': name, 'mode': mode, **report}, ensure_ascii=False, indent=2))
    return 1 if failure else 0


def _incident_cli(argv) -> int:
    """F06/F08/F11 commands. Never implicitly uploads, restores, or invokes sudo."""
    from drstool_core.gpu_telemetry import attach_to_events
    from drstool_core.kernel_events import correlate
    from drstool_core.recovery_center import inventory
    from drstool_core.game_report import export_game
    from drstool_core.session_recorder import SessionStore

    mode = argv[0]
    parser = _ArgumentParser(prog=f'drstool {mode}', allow_abbrev=False)
    if mode != '--recovery-list':
        parser.add_argument('game_key', help=tr('steam:ID, lutris:ID, heroic:ID, bottles:ID or custom:ID'))
    if mode == '--kernel-events':
        parser.add_argument('--session-id', default='')
        parser.add_argument('--before', type=int, default=30, help=tr('seconds before session, max 300'))
        parser.add_argument('--after', type=int, default=30, help=tr('seconds after session, max 300'))
    if mode == '--recovery-list':
        parser.add_argument('--game-key', default='')
        parser.add_argument('--prefix', type=Path)
    if mode == '--game-report':
        parser.add_argument('--out', type=Path, help=tr('destination ZIP; must not exist'))
        parser.add_argument('--include-kernel', action='store_true', help=tr('read system journal as current user'))
        parser.add_argument('--log', type=Path, help=tr('opt-in, redacted last 128 KiB of local log'))
        parser.add_argument('--include-telemetry', action='store_true',
                            help=tr('add the GPU telemetry CSV of the session'))
        parser.add_argument('--session-id', default='')
    opts = parser.parse_args(argv[1:])
    try:
        if mode == '--recovery-list':
            report = inventory(game_key=opts.game_key, prefix=opts.prefix)
            print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
            return 0
        if mode == '--kernel-events':
            store = SessionStore()
            if opts.session_id:
                selected = store.read(opts.session_id)
                if selected.get('game_key') != opts.game_key:
                    raise ValueError('session game key does not match')
            else:
                recent = store.recent(game_key=opts.game_key, limit=1)
                if not recent:
                    print(json.dumps({'status': 'no-session', 'events': [], 'count': 0}, indent=2))
                    return 1
                selected = recent[0]
            report = correlate(selected, before_seconds=opts.before, after_seconds=opts.after)
            report = attach_to_events(report, store.directory, selected)
            print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
            return 0 if report['status'] == 'ok' else 1
        result = export_game(opts.game_key, output=opts.out, include_kernel=opts.include_kernel,
                             log_file=opts.log, session_id=opts.session_id,
                             include_telemetry=opts.include_telemetry)
        print(str(result))
        return 0
    except (OSError, ValueError, TypeError, KeyError) as ex:
        print(tr('drstool: {value_1}: {value_2}').format(value_1=mode,
                 value_2=ex), file=sys.stderr)
        return 2


_FEATURE_COMMANDS = ('--restore-preview', '--prefix-map', '--session-files', '--trials',
                     '--trial-end', '--trial-run', '--tool-usage', '--archive-health',
                     '--explain-setting', '--storage-budget', '--driver-check',
                     '--modernize', '--whats-new', '--migrate-runner', '--backup',
                     '--restore-backup', '--catalog-status', '--catalog-update', '--catalog-rollback')


def _scan_games():
    from PySide6.QtCore import QSettings
    from drstool_core import game_scan
    custom = QSettings(_base.APP_ID, _base.APP_ID).value("dllmgr/custom", [])
    custom = [custom] if isinstance(custom, str) and custom else list(custom or [])
    return game_scan.scan_all(custom=[str(c) for c in custom]).games


def _print_json(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False, default=str))


def _features_cli(argv) -> int:
    """Restore preview, prefix map, session folders, trials, tool usage, archive
    health, setting dependencies, storage budget, driver notes, outdated settings and
    catalog news. Only --restore-preview --apply, --archive-health --remove, --trial-end,
    --trial-run, --modernize --apply, --migrate-runner, --backup, --restore-backup,
    --catalog-update and --catalog-rollback write anything."""
    mode = argv[0]
    parser = _ArgumentParser(prog=f'drstool {mode}', allow_abbrev=False)
    command = []
    if mode == '--trial-run':
        if '--' not in argv:
            parser.error(tr('usage: drstool --trial-run TRIAL_ID [--keep] -- COMMAND'))
        cut = argv.index('--')
        argv, command = argv[:cut], argv[cut + 1:]
        if not command or not command[0]:
            parser.error(tr('missing command after --'))
    if mode == '--restore-preview':
        parser.add_argument('backup_dir', type=Path)
        parser.add_argument('--journal', default='manifest.json',
                            help=tr('journal file in the backup folder (prefix backups: prefix-*.json)'))
        parser.add_argument('--folder', type=Path, action='append', default=[],
                            help=tr('current game folder, if the game moved'))
        parser.add_argument('--apply', action='store_true', help=tr('restore after checking --expect'))
        parser.add_argument('--expect', default='', help=tr('token printed by the preview'))
        parser.add_argument('--include-conflicts', action='store_true',
                            help=tr('also restore files changed by something else (saved aside first)'))
    elif mode == '--prefix-map':
        parser.add_argument('--prefix', type=Path, help=tr('only the games that use this prefix'))
    elif mode == '--session-files':
        parser.add_argument('session_id')
        parser.add_argument('--open', action='store_true', help=tr('open the folder in the file manager'))
    elif mode in ('--trial-end', '--trial-run'):
        parser.add_argument('trial_id')
        parser.add_argument('--keep', action='store_true', help=tr('keep the trial write permanently'))
    elif mode == '--tool-usage':
        parser.add_argument('tool_dir', type=Path)
        parser.add_argument('--alternative', default='', help=tr('preview a move to this build'))
    elif mode == '--migrate-runner':
        parser.add_argument('old', nargs='?', default='', help=tr('build the games use now (name or folder)'))
        parser.add_argument('new', nargs='?', default='', help=tr('installed build to move them to'))
        parser.add_argument('--dry-run', action='store_true', help=tr('only print the changes'))
        parser.add_argument('-y', '--yes', action='store_true', help=tr('write without asking'))
        parser.add_argument('--undo', action='store_true', help=tr('put the files of the last move back'))
    elif mode == '--backup':
        parser.add_argument('file', type=Path)
    elif mode == '--restore-backup':
        parser.add_argument('file', type=Path)
        parser.add_argument('--dry-run', action='store_true', help=tr('only print the changes'))
        parser.add_argument('-y', '--yes', action='store_true', help=tr('write without asking'))
        parser.add_argument('--mode', choices=('merge', 'replace'), default='merge',
                            help=tr('merge adds what is missing here (default), replace takes the backup'))
        parser.add_argument('--part', action='append', default=[], metavar='NAME=MODE',
                            help=tr('another mode for one part, e.g. profiles=replace or appearance=skip'))
        parser.add_argument('--drop-flagged', action='store_true',
                            help=tr('leave out variables that load libraries, programs or shell code'))
    elif mode == '--archive-health':
        parser.add_argument('--verify', action='store_true', help=tr('recompute every SHA-512 (slow)'))
        parser.add_argument('--remove', type=Path, nargs='+', default=[],
                            help=tr('delete these archive folders (paths from the report)'))
    elif mode == '--explain-setting':
        parser.add_argument('name')
        parser.add_argument('--profile', default='', help=tr('take the values from this profile'))
        parser.add_argument('--env', action='append', default=[], metavar='NAME=VALUE')
    elif mode == '--storage-budget':
        parser.add_argument('--game-key', default='')
    elif mode == '--driver-check':
        parser.add_argument('profile', nargs='?', default='', help=tr('profile to check (default: every saved profile)'))
        parser.add_argument('--driver-version', default='', help=tr('check this driver version instead of the installed one'))
    elif mode == '--modernize':
        parser.add_argument('profile', nargs='?', default='', help=tr('profile to check (default: every saved profile)'))
        parser.add_argument('--apply', action='store_true', help=tr('write the changes (default: only show them)'))
    elif mode == '--catalog-update':
        parser.add_argument('--dry-run', action='store_true', help=tr('only print the changes'))
    opts = parser.parse_args(argv[1:])
    try:
        if mode.startswith('--catalog-'):
            from drstool_core import catalog_package
            if mode == '--catalog-rollback':
                removed = catalog_package.rollback()
                _print_json({'removed': removed, **catalog_package.status()})
                return 0 if removed else 1
            if mode == '--catalog-update':
                package, used = catalog_package.fetch(), catalog_package.newest()
                if catalog_package.is_newer(package, used):
                    changes = catalog_package.compare(used.read if used else catalog.builtin, package.read)
                    if not opts.dry_run:
                        catalog_package.install(package)
                    _print_json({'date': package.date, 'installed': not opts.dry_run, 'changes': changes})
                    return 0
            _print_json(catalog_package.status())
            return 0
        if mode == '--restore-preview':
            from drstool_core import restore_preview
            plan = restore_preview.preview(opts.backup_dir, journal=opts.journal, folders=opts.folder)
            if not opts.apply:
                _print_json(plan.as_dict())
                return 0
            if opts.expect != plan.token:
                _print_json({'status': 'stale', 'token': plan.token, 'preview': plan.as_dict()})
                print(tr('drstool: the files changed since that preview (or no --expect); '
                         'review the new preview and pass its token'), file=sys.stderr)
                return 1
            result = restore_preview.execute(plan, include_conflicts=opts.include_conflicts)
            _print_json(result)
            return 0 if result['complete'] else 1
        if mode == '--prefix-map':
            from drstool_core import prefix_map
            games = _scan_games()
            _print_json({'games': prefix_map.affected_games(games, opts.prefix)} if opts.prefix
                        else {'shared': prefix_map.shared_prefixes(games)})
            return 0
        if mode == '--session-files':
            from drstool_core import session_artifacts
            from drstool_core.session_recorder import SessionStore
            store = SessionStore()
            entry = store.read(opts.session_id)
            folder = session_artifacts.artifacts_dir(store.directory, entry['id'])
            files = session_artifacts.list_artifacts(folder)
            _print_json({'session': entry['id'], 'game_key': entry.get('game_key', ''),
                         'dir': str(folder) if folder.is_dir() else '', 'files': files})
            if opts.open and folder.is_dir():
                session_artifacts.open_folder(folder)
            return 0 if folder.is_dir() else 1
        if mode in ('--trials', '--trial-end', '--trial-run'):
            from drstool_core.profile_trial import TrialStore
            store = TrialStore()
            if mode == '--trials':
                _print_json(store.all())
                return 0
            store.read(opts.trial_id)                   # fail before running anything
            rc = 0
            if command:
                import signal
                import subprocess
                old = signal.signal(signal.SIGINT, signal.SIG_IGN)   # Ctrl+C reaches the game
                try:
                    rc = subprocess.call(command)
                except OSError as ex:
                    print("drstool: " + tr('cannot run {value_1}: {value_2}').format(
                        value_1=command[0], value_2=ex.strerror), file=sys.stderr)
                    rc = 127
                finally:
                    signal.signal(signal.SIGINT, old)
            trial = store.keep(opts.trial_id) if opts.keep else store.revert(opts.trial_id)
            _print_json(trial)
            if trial['state'] == 'conflict':
                return 1
            return rc if command else 0
        if mode == '--tool-usage':
            from drstool_core import version_usage
            report = version_usage.report(opts.tool_dir, _scan_games(),
                                          SettingsManager(read_only=True).get_profiles(),
                                          alternative=opts.alternative)
            _print_json(report)
            return 0
        if mode == '--migrate-runner':
            if bool(opts.undo) == bool(opts.old or opts.new) or bool(opts.old) != bool(opts.new):
                parser.error(tr('expected OLD NEW, or --undo'))
            return _migrate_runner(opts)
        if mode in ('--backup', '--restore-backup'):
            return _backup(opts, mode)
        if mode == '--archive-health':
            from drstool_core import archive_health
            if opts.remove:
                _print_json(archive_health.remove(opts.remove))
                return 0
            from .tool_manager import TM_TOOLS, _tm_offline_tool_dir
            names = {_tm_offline_tool_dir(t).name: t.name for t in TM_TOOLS}
            report = archive_health.scan(tool_names=names, verify=opts.verify)
            _print_json(report)
            return 1 if report['counts']['bad'] else 0
        if mode == '--explain-setting':
            from drstool_core.setting_dependencies import explain
            env = {}
            if opts.profile:
                profiles = SettingsManager(read_only=True).get_profiles()
                name = _resolve_profile(profiles, opts.profile,
                                        lambda msg: print(f"drstool: {msg}", file=sys.stderr))
                if not name:
                    return 2
                env.update(state_payload(state_from_profile(profiles[name]))['env'])
            for item in opts.env:
                key, sep, value = item.partition('=')
                if not sep or not _ENV_NAME_RX.fullmatch(key):
                    parser.error(tr('expected --env NAME=VALUE'))
                env[key] = value
            _print_json(explain(opts.name, env))
            return 0
        if mode == '--storage-budget':
            from drstool_core.game_links import LinkStore
            from drstool_core.storage_budget import budget
            dirs = [Path.home()] + ([Path(os.environ['PROTON_LOG_DIR'])]
                                    if os.environ.get('PROTON_LOG_DIR') else [])
            _print_json(budget(_scan_games(), links=LinkStore().all(), log_dirs=dirs,
                               game_key=opts.game_key))
            return 0
        if mode == '--whats-new':
            _print_json([{**r, 'changed': [tr(t) for t in r['changed']]} for r in catalog.whats_new()])
            return 0
        if mode in ('--driver-check', '--modernize'):
            return _profile_check(opts, mode)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as ex:
        print(tr('drstool: {value_1}: {value_2}').format(value_1=mode, value_2=ex), file=sys.stderr)
        return 2
    return 2


def _backup(opts, mode) -> int:
    from drstool_core import full_backup as fb
    from .full_backup_ui import count_text, flagged_text, read_settings, save_settings, SECTION_NAMES
    if mode == '--backup':
        if opts.file.exists():
            fb.read(opts.file)                # only an older backup is overwritten
        data = fb.collect(read_settings())
        fb.write(opts.file, data)
        print(tr('Backup saved: {value_1}').format(value_1=opts.file))
        print(tr('Included: {value_1}').format(value_1=', '.join(tr(SECTION_NAMES[s]) for s in data)))
        print(tr('Not included: {value_1}').format(value_1=', '.join(tr(n) for n in fb.LEFT_OUT)))
        return 0
    modes = dict.fromkeys(fb.SECTIONS, opts.mode)
    for part in opts.part:
        name, _sep, value = part.partition('=')
        if name not in fb.SECTIONS or value not in fb.MODES:
            raise ValueError(tr('expected --part NAME=MODE with NAME in {value_1} and MODE in {value_2}').format(
                value_1=', '.join(fb.SECTIONS), value_2=', '.join(fb.MODES)))
        modes[name] = value
    data = fb.read(opts.file)
    settings = read_settings()
    todo = fb.plan(data, modes, settings, keep_flagged=not opts.drop_flagged)
    for section in data:
        count = todo.counts.get(section)
        print(f"{section} [{modes[section]}]: {count_text(count) if count is not None else '-'}")
    if todo.held_back:
        print(tr('Not added, because the base profile is different here: {value_1}').format(
            value_1=', '.join(todo.held_back)), file=sys.stderr)
    if (flags := flagged_text(data)) and not opts.drop_flagged:
        print(tr('These load libraries, programs or shell code:') + '\n' + flags, file=sys.stderr)
    if opts.dry_run or not todo:
        return 0
    if not opts.yes:
        if not sys.stdin.isatty():
            print('drstool: ' + tr('refusing to write without --yes (use --dry-run to preview)'), file=sys.stderr)
            return 1
        if input(tr('Write these changes? [y/N] ')).strip().lower() not in ('y', 'yes'):
            return 1
    folder = fb.apply(todo, settings, save_settings)
    print(tr('Backup restored. The state before is in {value_1}').format(value_1=folder))
    return 0


def _migrate_runner(opts) -> int:
    from drstool_core import runner_migration as rm
    from .steam_process import steam_running

    def err(msg):
        print(f"drstool: {msg}", file=sys.stderr)

    def confirmed(question):
        if opts.yes:
            return True
        if not sys.stdin.isatty():
            err(tr("refusing to write without --yes (use --dry-run to preview)"))
            return False
        return input(question).strip().lower() in ("y", "yes")

    steam_busy = tr("Steam is running — close it first (it rewrites config.vdf on exit).")
    for item in rm.recover(steam_running=steam_running):
        err(tr('an interrupted move was rolled back: {value_1}').format(value_1=item['folder']))
    if opts.undo:
        folder = rm.last_migration()
        if folder is None:
            err(tr('there is no move to undo'))
            return 1
        files = rm.targets(folder)
        print("\n".join(map(str, files)))
        if opts.dry_run:
            return 0
        if steam_running() and any(f.name == 'config.vdf' for f in files):
            err(steam_busy)
            return 1
        if not confirmed(tr("Put these files back? [y/N] ")):
            return 1
        print(tr('{value_1} file(s) restored').format(value_1=rm.undo(folder)))
        return 0
    todo = rm.plan(_scan_games(), rm.names_of(opts.old), opts.new)
    for item in todo.ready:
        print(f"{item.name} [{item.launcher}]  {item.old} → {item.new}")
    for item in todo.blocked:
        err(f"{item.name} [{item.launcher}]: {tr(item.reason)}")
    if not todo.files:
        err(tr('no game to move'))
        return 1
    if opts.dry_run or not opts.yes:
        sys.stdout.write(todo.diff())
    print(tr(rm.PREFIX_NOTE))
    if opts.dry_run:
        return 0
    if todo.touches_steam() and steam_running():
        err(steam_busy)
        return 1
    if not confirmed(tr("Write these changes? [y/N] ")):
        return 1
    folder = rm.apply(todo)
    print(tr('{value_1} game(s) moved. Undo with: drstool --migrate-runner --undo').format(value_1=len(todo.ready)))
    print(folder)
    return 0


def _profile_check(opts, mode) -> int:
    """--driver-check and --modernize for one profile, or for all of them."""
    def err(msg):
        print(f"drstool: {msg}", file=sys.stderr)

    apply = mode == '--modernize' and opts.apply
    sm = SettingsManager(read_only=not apply)
    profiles = sm.get_profiles()
    names = sorted(profiles)
    if opts.profile:
        name = _resolve_profile(profiles, opts.profile, err)
        if not name:
            return 2
        names = [name]
    if mode == '--driver-check':
        driver = opts.driver_version or driver_advisor.installed_driver()
        if not driver_advisor.parse_version(driver):
            err(tr('no NVIDIA driver found; pass --driver-version, e.g. 615.71.09'))
            return 2

        def notes(items):
            return [{**n, 'msg': tr(n['msg'])} for n in items]
        found = {}
        for name in names:
            st = state_from_profile(profiles[name])
            hits = driver_advisor.evaluate(driver, st['env'], st['settings'])
            if hits:
                found[name] = notes(hits)
        _print_json({'driver': driver, 'profiles': found, 'general': notes(
            n for n in driver_advisor.evaluate(driver, general=True) if not n['involved'])})
        return 0
    report, ok = {}, True
    if apply:                              # bases first, so that a layer stores no more than it has to
        names.sort(key=lambda n: -len(sm.children_of(n)))
    for name in names:
        env = state_from_profile(profiles[name])['env']
        todo = modernize.steps(env)
        if todo:
            report[name] = [{**s, 'reason': tr(s['reason'])} for s in todo]
            if apply:
                ok &= sm.set_env(name, modernize.apply(env, todo))
    _print_json({'applied': apply and ok, 'profiles': report})
    return 0 if ok else 1


def cli_exec(argv) -> None:
    """Non-GUI command paths; --run continues to use execvpe unchanged."""
    if not argv:
        return
    if argv[0] in _FEATURE_COMMANDS:
        sys.exit(_features_cli(argv))
    if argv[0] in ('--preflight', '--pacing-report', '--compat-check'):
        sys.exit(_advisor_cli(argv))
    if argv[0] in ('--kernel-events', '--recovery-list', '--game-report'):
        sys.exit(_incident_cli(argv))
    if argv[0] in ('--sessions', '--perf-report'):
        sys.exit(_report_cli(argv))
    if argv[0] == '--record':
        sys.exit(_record_cli(argv[1:]))
    if argv[0] != '--run':
        return

    def err(msg):
        print(f"drstool: {msg}", file=sys.stderr)
    if len(argv) > 2 and argv[2] == '--record':
        sys.exit(_record_cli([argv[1]] + argv[3:]))
    if len(argv) < 4 or '--' not in argv[2:]:
        err(tr(_RUN_USAGE))
        sys.exit(2)
    cut = argv.index('--', 2)
    options = argv[2:cut]
    strict, guard, pairs = False, False, []
    while options:
        flag = options.pop(0)
        if flag == '--strict':
            strict = True
        elif flag == '--guard':
            guard = True
        else:
            pairs.append((flag, options.pop(0) if options else None))
    if cut == len(argv) - 1 or (pairs and pairs[-1][1] is None):
        err(tr(_RUN_USAGE))
        sys.exit(2)
    overrides, layers, game_key = {}, [], ''
    for flag, assignment in pairs:
        if flag == '--with':
            layers.append(assignment)
            continue
        if flag == '--game-key':
            game_key = assignment
            continue
        key, separator, value = assignment.partition('=')
        if flag != '--env' or not separator or not _ENV_NAME_RX.fullmatch(key) or '\0' in value:
            err(tr('expected --env NAME=VALUE before --'))
            sys.exit(2)
        overrides[key] = value
    profiles = SettingsManager().get_profiles()
    name, game_key, status = _run_target(profiles, argv[1], game_key, strict, err)
    if status is not None:
        sys.exit(status)
    prof = profiles[name] if name else None
    for layer in layers:
        top = _resolve_profile(profiles, layer, err)
        if not top:
            sys.exit(2)
        prof = profiles[top] if prof is None else overlay_profile(prof, profiles[top])
    if guard and prof is not None and os.environ.get(launch_guard.SKIP_ENV) != '1':
        if game_key:
            status = _guarded_run(prof, profiles.get(name), overrides, name or layers[-1], game_key,
                                  argv[cut + 1:], err)
            if status is not None:
                sys.exit(status)
        else:
            err(tr('--guard needs to know the game (--game-key); starting without it'))
    env, cmd = run_argv(prof or {}, argv[cut + 1:])
    if game_key:
        env = {run_target.KEY_ENV: game_key, **env}
    if not cmd:
        err(tr('empty launch command'))
        sys.exit(2)
    try:
        os.execvpe(cmd[0], cmd, {**os.environ, **env, **overrides})
    except OSError as ex:
        err(tr('cannot run {value_1}: {value_2}').format(value_1=cmd[0],
               value_2=ex.strerror))
        sys.exit(2)

def _cli_wants(a) -> bool:
    return bool(a.list_profiles or a.print_env or a.lint or a.lint_all or a.apply or a.import_nip
                or a.share or a.import_share)


def _cli_dispatch(a) -> int:
    def err(msg):
        print(f"drstool: {msg}", file=sys.stderr)

    def dlg(kind):
        def f(*args, **_kw):
            err(f"{args[1] if len(args) > 1 else kind}: {args[2] if len(args) > 2 else ''}")
            return QMessageBox.No if kind == "question" else QMessageBox.Ok
        return staticmethod(f)
    for k in ("question", "critical", "warning", "information"):
        setattr(QMessageBox, k, dlg(k))          # a headless run must never block on a dialog

    sm = SettingsManager()
    profiles = sm.get_profiles()

    def resolve(name):
        return _resolve_profile(profiles, name, err)

    win_box: list = []

    def window(name):
        if not win_box:
            from .main_window import MainWindow      # only --apply needs it; --run starts a game
            win_box.append(MainWindow())
        w = win_box[0]
        w.settings_manager.load_profile(name)
        if w.settings_manager.get_current_profile() != name:
            return None
        w._on_profile_loaded(name)
        return w

    if a.list_profiles:
        for n, p in profiles.items():
            f = _flat_profile(p)
            print(f"{n}\tDRS={sum(1 for k in f if k[0] == 'DRS')}\tENV={sum(1 for k in f if k[0] == 'Env')}"
                  f"\tARCH={f.get(('Arch', 'GPU arch'), '-')}"
                  f"\tGAMESCOPE={'on' if ('Gamescope', 'enabled') in f else 'off'}")
        return 0

    if a.print_env:
        name = resolve(a.print_env)
        w = name and window(name)
        if not w:
            return 2
        p = w.collect_launch_payload()
        if a.format == "json":
            print(json.dumps(p, indent=2, ensure_ascii=False))
        elif a.format == "export":
            for k, v in p["env"].items():
                print(f"export {k}={shlex.quote(str(v))}")
            if p["gs_cmd"]:
                print(f"# gamescope: {p['gs_cmd']}")
        else:
            print(build_launch_line(p, "%command%" if a.format == "steam" else '"$@"', True))
        return 0

    if a.lint:
        name = resolve(a.lint)
        w = name and window(name)
        if not w:
            return 2
        loop = QEventLoop()                       # let the system probe finish so the lint sees this machine
        SYSHUB.info_changed.connect(lambda *_: loop.quit())
        QTimer.singleShot(8000, loop.quit)
        SYSHUB.refresh()
        loop.exec()
        p = w.collect_launch_payload()
        issues = lint_config(p["env"], p["drs"], p["arch"], p["gs_on"], p["gs_flags"], p["mangohud"], SYSHUB.info, tr=tr)
        for i in issues:
            print(f"{i.sev.upper():5} {i.code}: {i.msg}")
        n_err = sum(1 for i in issues if i.sev == "error")
        n_warn = sum(1 for i in issues if i.sev == "warn")
        err(tr('{value_1} error(s), {value_2} warning(s)').format(value_1=n_err,
               value_2=n_warn))
        return 1 if (n_err or (a.strict and n_warn)) else 0

    def probe():
        loop = QEventLoop()                       # let the system probe finish so the lint sees this machine
        SYSHUB.info_changed.connect(lambda *_: loop.quit())
        QTimer.singleShot(8000, loop.quit)
        SYSHUB.refresh()
        loop.exec()

    if a.lint_all:
        probe()
        worst = 0
        for n, prof in profiles.items():
            issues = lint_profile(prof, SYSHUB.info, tr=tr)
            ne = sum(1 for i in issues if i.sev == "error")
            nw = sum(1 for i in issues if i.sev == "warn")
            print(tr('{value_1}\t{value_2} error(s)\t{value_3} warning(s)\t').format(value_1=n,
                     value_2=ne,
                     value_3=nw) + ",".join(sorted({i.code for i in issues})))
            if ne or (a.strict and nw):
                worst = 1
        return worst

    targets = [t for t in ("lutris", "steam", "heroic", "bottles") if getattr(a, t)]
    if a.apply and targets and targets != ["lutris"]:
        if len(targets) > 1:
            err(tr("--apply takes one target"))
            return 2
        return _cli_apply_launcher(a, targets[0], resolve, window, err)

    if a.apply:
        if not a.lutris:
            err(tr("--apply needs --lutris, --steam, --heroic or --bottles"))
            return 2
        name = resolve(a.apply)
        w = name and window(name)
        if not w:
            return 2
        ls = w._lutris_sync_widget
        if a.lutris_dir:
            ls._games_dir = Path(a.lutris_dir).expanduser()
        ls.scan_now()
        if not ls._games:
            err(tr('no Lutris game configs found in {value_1}').format(value_1=ls._games_dir))
            return 2
        want = a.lutris.casefold()
        hit = [i for i, g in enumerate(ls._games) if want in (g.slug.casefold(), g.game_name.casefold())]
        hit = hit or [i for i, g in enumerate(ls._games) if want in g.slug.casefold() or want in g.game_name.casefold()]
        if len(hit) != 1:
            err(f'"{a.lutris}" ' + (tr("matches several games: ") + ", ".join(ls._games[i].slug for i in hit)
                                    if hit else tr("matches no game")))
            return 2
        ls._game_combo.blockSignals(True)
        ls._game_combo.setCurrentIndex(hit[0])
        ls._game_combo.blockSignals(False)
        ls._on_game_selected(hit[0])
        ls._live.setChecked(False)                 # --apply writes the profile itself
        entry = ls._games[hit[0]]
        system_keys, env_vars, warnings = ls._split_gamescope(ls._collect_all_env())
        original = entry.path.read_text(encoding="utf-8")
        try:
            new_text = ls._merge_yaml(original, system_keys, env_vars, ls._owned(entry.path))[0]
        except Exception as ex:                    # unreadable YAML, or a command prefix of the user's own
            err(tr('Could not merge: {value_1}').format(value_1=ex))
            return 2
        for wmsg in warnings:
            err(tr('warning: {value_1}').format(value_1=wmsg))
        if new_text == original:
            print(tr('{value_1}: already up to date').format(value_1=entry.path.name))
            return 0
        diff = "".join(difflib.unified_diff(original.splitlines(True), new_text.splitlines(True),
                                            str(entry.path), str(entry.path) + " (new)"))
        if a.dry_run:
            sys.stdout.write(diff)
            return 0
        if not a.yes:
            if not sys.stdin.isatty():
                err(tr("refusing to write without --yes (use --dry-run to preview)"))
                return 2
            sys.stdout.write(diff)
            if input(tr("Write these changes? [y/N] ")).strip().lower() not in ("y", "yes"):
                return 1
        trial = _trial_begin(a, entry.path, name, f"lutris:{entry.path.stem}", "lutris", err)
        if trial is False:
            return 1
        ok = ls._apply_to_game(confirm=False, expected_text=original)
        print(ls._status_label.text())
        return _trial_finish(trial, ok, err) if trial else (0 if ok else 1)

    if a.share:
        if _CORE_ERR:
            err(_CORE_ERR)
            return 2
        name = resolve(a.share)
        if not name:
            return 2
        try:
            print(profile_share_code(name, profiles[name]))
        except share_code.ShareCodeError as ex:
            err(tr('cannot share "{value_1}": {value_2}').format(value_1=name,
                   value_2=ex))
            return 1
        return 0

    if a.import_share:
        if _CORE_ERR:
            err(_CORE_ERR)
            return 2
        text = sys.stdin.read() if a.import_share == "-" else a.import_share
        try:
            sh = share_code.decode(text, home=str(Path.home()))
        except share_code.ShareCodeError as ex:
            err(str(ex))
            return 2
        for line in share_code.summary_lines(sh):
            print(line)
        for k, why in sh.flagged.items():
            err(tr('flagged: {value_1} — {value_2}').format(value_1=k,
                   value_2=why) + ("" if a.include_flagged else tr(" (left out; --include-flagged keeps it)")))
        for d in sh.dropped:
            err(tr('skipped: {value_1}').format(value_1=d))
        prof = sh.profile if a.include_flagged else sh.profile_without_flagged()
        loop = QEventLoop()                       # probe this machine so the lint result is meaningful
        SYSHUB.info_changed.connect(lambda *_: loop.quit())
        QTimer.singleShot(8000, loop.quit)
        SYSHUB.refresh()
        loop.exec()
        issues = lint_profile(prof, SYSHUB.info, tr=tr)
        for i in issues:
            print(f"{i.sev.upper():5} {i.code}: {i.msg}")
        if not a.save_as:
            err(tr("not saved (use --save-as NAME)"))
            return 0
        if a.save_as in profiles:
            err(tr('profile "{value_1}" already exists').format(value_1=a.save_as))
            return 2
        if not sm.import_profiles({a.save_as: prof}):
            return 1
        err(tr('saved profile "{value_1}"').format(value_1=a.save_as))
        return 0

    if a.import_nip:
        from .nip_import import decode_nip_bytes, NipImportWidget, parse_nip
        try:
            profs = parse_nip(decode_nip_bytes(Path(a.import_nip).expanduser().read_bytes()))
        except Exception as ex:
            err(tr('cannot read {value_1}: {value_2}').format(value_1=a.import_nip,
                   value_2=ex))
            return 2
        if not profs:
            err(tr("no profiles in that file"))
            return 2
        sel = next((p for p in profs if a.nip_profile and p["name"].casefold() == a.nip_profile.casefold()),
                   None if a.nip_profile else profs[0])
        if sel is None:
            err(tr('no profile "{value_1}" in the file; it has: ').format(value_1=a.nip_profile) + ", ".join(p["name"] for p in profs))
            return 2
        pairs, skipped = [], 0
        for s in sel["settings"]:
            if s["value"] is None:
                skipped += 1
                continue
            key = f'0x{s["id"]:08X}'
            known = drs_lookup(key)
            pairs.append((known.id if known else key, NipImportWidget._fmt_value(s["value"])))
        print("DXVK_NVAPI_DRS_SETTINGS=" + ",".join(f"{k}={v}" for k, v in pairs))
        if skipped:
            err(tr('{value_1} non-DWORD setting(s) skipped').format(value_1=skipped))
        if not (a.into or a.save_as):
            return 0
        saved: list = []
        sm.profile_saved.connect(saved.append)
        sm.profile_save_error.connect(err)
        if a.into:
            name = resolve(a.into)
            if not name:
                return 2
            sm.load_profile(name)
            cur = sm.get_settings_list()
            arch = sm.get_arch()
            env_vars = dict(sm.get_loaded_env_vars())
            gs_on, gs_flags = sm.get_loaded_gamescope_enabled(), dict(sm.get_loaded_gamescope_flags())
        else:
            name, cur, arch, env_vars, gs_on, gs_flags = a.save_as, {}, None, {}, False, {}
            if name in profiles:
                err(tr('profile "{value_1}" already exists — use --into to merge').format(value_1=name))
                return 2
        for k, v in pairs:
            cur[canonical_drs_key(k)] = canonical_drs_value(drs_lookup(k), v)
        sm.replace_state(cur, arch.code if arch else None)
        sm.save_profile(name, env_vars, gs_on, gs_flags)
        if not saved:
            return 1
        err(tr('saved profile "{value_1}" ({value_2} setting(s) merged)').format(value_1=name,
               value_2=len(pairs)))
        return 0
    return 0


def _trial_begin(a, path, profile, game_key, launcher, err):
    """--apply --trial: snapshot the launcher file first. None = no trial, False = refused."""
    if not a.trial:
        return None
    from drstool_core.profile_trial import TrialStore
    try:
        return TrialStore().begin(path, profile=profile, game_key=game_key, launcher=launcher)
    except (OSError, ValueError, RuntimeError) as ex:
        err(tr('cannot start a trial: {value_1}').format(value_1=ex))
        return False


def _trial_finish(trial, ok, err) -> int:
    from drstool_core.profile_trial import TrialStore
    store = TrialStore()
    if not ok:
        store.revert(trial["id"])
        return 1
    store.applied(trial)
    err(tr('trial {value_1}: written for the next launch only. Start the game with '
           '"drstool --trial-run {value_1} -- COMMAND", or end it with '
           '"drstool --trial-end {value_1} [--keep]"').format(value_1=trial["id"]))
    return 0


def _cli_apply_launcher(a, kind, resolve, window, err) -> int:
    """--apply PROFILE --steam/--heroic/--bottles X: same backends the GUI launcher tabs use."""
    from .launchers import BottlesBackend, HeroicBackend, SteamBackend
    be = {"steam": SteamBackend, "heroic": HeroicBackend, "bottles": BottlesBackend}[kind]()
    if be.unavailable():
        err(be.unavailable())
        return 2
    name = resolve(a.apply)
    w = name and window(name)
    if not w:
        return 2
    want = getattr(a, kind).casefold()
    entries = be.scan()
    if kind == "heroic" and want == "global":
        hit = [e for e in entries if e.key == "__global__"]
    else:
        hit = [e for e in entries if want == e.key.casefold()]
        hit = hit or [e for e in entries if want in e.title.casefold()]
    if len(hit) != 1:
        err(f'"{getattr(a, kind)}" ' + (tr("matches several targets: ") + ", ".join(e.key for e in hit)
                                        if hit else tr('matches no {value_1} target').format(value_1=be.name)))
        return 2
    e, payload = hit[0], w.collect_launch_payload()
    opts = {"use_env": True, "compat_tool": a.steam_proton or "" if kind == "steam" else ""}
    cur, new = be.current(e), be.proposed(e, payload, opts)
    preview = f"--- {e.title} (current)\n{cur or '(empty)'}\n+++ new\n{new or '(empty)'}\n"
    extra = be.extra_preview(e, opts)
    if extra:
        preview += extra + "\n"
    if a.dry_run:
        sys.stdout.write(preview)
        return 0
    busy = be.busy()
    if busy:
        err(busy)
        return 1
    if a.trial and kind == "steam" and a.steam_proton:
        err(tr("--trial cannot be combined with --steam-proton"))
        return 2
    if not a.yes:
        if not sys.stdin.isatty():
            err(tr("refusing to write without --yes (use --dry-run to preview)"))
            return 2
        sys.stdout.write(preview)
        if input(tr("Write these changes? [y/N] ")).strip().lower() not in ("y", "yes"):
            return 1
    trial = _trial_begin(a, Path(e.path), name, "", kind, err)
    if trial is False:
        return 1
    try:
        print(be.apply(e, payload, opts))
    except Exception as ex:                       # noqa: BLE001 - reported to the caller
        err(str(ex))
        return _trial_finish(trial, False, err) if trial else 1
    if trial:
        return _trial_finish(trial, True, err)
    w._on_game_written({"kind": kind, "key": e.key, "path": str(e.path), "title": e.title})   # link + fingerprint like the GUI
    return 0


def cli_run(a) -> int:
    _base._CLI_MODE = True
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication(sys.argv[:1])              # noqa: F841 - must stay alive
    app.setApplicationName(APP_TITLE)
    try:
        rc = _cli_dispatch(a)
    except Exception as ex:
        print(tr('drstool: {value_1}: {value_2}').format(value_1=type(ex).__name__,
                 value_2=ex), file=sys.stderr)
        rc = 1
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(rc)                                   # skip Qt teardown / probe threads
