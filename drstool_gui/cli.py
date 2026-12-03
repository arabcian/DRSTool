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

from .i18n import tr
from . import base as _base
from .base import _CORE_ERR, APP_TITLE, share_code
from .launch_line import build_launch_line
from .lint import lint_config
from .lookup import _ENV_NAME_RX, canonical_drs_key, canonical_drs_value, drs_lookup
from .main_window import MainWindow
from .nip_import import decode_nip_bytes, NipImportWidget, parse_nip
from .profile_io import lint_profile, profile_share_code
from .settings_manager import SettingsManager
from .state import _flat_profile, state_from_profile, state_payload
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
    g.add_argument("--run", metavar="PROFILE", help=tr("run a command with a saved profile applied: "
                                                    "drstool --run PROFILE [--env NAME=VALUE]… -- COMMAND [ARG…] "
                                                    "(e.g. as Steam launch options: drstool --run NAME -- %%command%%)"))
    ap.add_argument("--profile", metavar="PROFILE", help=tr("GUI: start with this profile loaded"))
    a, rest = ap.parse_known_args(argv)
    if a.run:                                     # the valid form never gets here (cli_exec ran first)
        ap.error(tr(_RUN_USAGE))
    return a, rest


_RUN_USAGE = ("usage: drstool --run PROFILE [--env NAME=VALUE]… -- COMMAND [ARG…]\n"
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


def run_argv(profile, command) -> tuple:
    """(environment to add, argv) that runs `command` the way the profile's launch line would."""
    p = state_payload(state_from_profile(profile))
    env = {k: v for k, v in p["env"].items() if v != ""}      # like the editor: an empty value is "not set"
    return env, shlex.split(p["gs_cmd"]) + list(command)


def _record_cli(argv) -> int:
    """Opt-in supervisor. Other launch modes keep execvpe's original semantics."""
    from drstool_core.frametime_csv import load_frametime_metrics
    from drstool_core.game_links import LinkStore
    from drstool_core.session_recorder import SessionStore, supervise
    from .links import profile_fp

    parser = _ArgumentParser(prog='drstool --record', allow_abbrev=False)
    parser.add_argument('profile')
    parser.add_argument('--game-key', default='')
    parser.add_argument('--scene', default='')
    parser.add_argument('--capture', default='')
    parser.add_argument('--dxvk-version', default='', help=tr('user-supplied DXVK version (not verified)'))
    parser.add_argument('--vkd3d-version', default='', help=tr('user-supplied vkd3d-proton version (not verified)'))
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
    name = _resolve_profile(profiles, opts.profile, err)
    if not name:
        return 2
    env, cmd = run_argv(profiles[name], command)
    if not cmd:
        err(tr('empty launch command'))
        return 2
    store = SessionStore()
    environment = {**os.environ, **env}
    try:
        session = store.begin(profile=name, profile_fp=profile_fp(profiles[name]),
                              command=cmd, env=environment, game_key=opts.game_key,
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
    err(tr('session {value_1} recorded in {value_2}').format(value_1=session['id'],
           value_2=store.directory))
    try:
        rc, session = supervise(store, session, cmd, environment)
    except OSError as ex:
        err(tr('session could not be saved: {value_1}').format(value_1=ex))
        return 1
    if opts.capture:
        try:
            capture = Path(opts.capture).expanduser().resolve(strict=True)
            stat = capture.stat()
            if not capture.is_file() or stat.st_mtime < session['started_at'] - 2:
                raise ValueError('capture did not change during the recorded session')
            if stat.st_size > 512 * 1024 * 1024:
                raise ValueError('capture exceeds 512 MiB')
            kind, metrics = load_frametime_metrics(str(capture))
            perf = {'path': str(capture), 'mtime': stat.st_mtime,
                    'avg': metrics['average_fps'], 'low1': metrics['one_percent_low_fps'],
                    'low01': metrics['point_one_percent_low_fps'], 'p99': metrics['p99_ms'],
                    'stutters': metrics['stutters'],
                    'dur': metrics['duration_s'], 'kind': kind,
                    'scene': opts.scene, 'profile': name, 'fp': session['profile_fp'],
                    'session_id': session['id'],
                    'driver': session['runtime'].get('nvidia_driver', ''),
                    'proton': session['runtime'].get('proton', '') or session['runtime'].get('steam_compat_tool', ''),
                    'dxvk': session['runtime'].get('dxvk', ''), 'vkd3d': session['runtime'].get('vkd3d', '')}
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
        report = pacing(payload, base_fps=opts.base_fps, refresh_hz=opts.refresh,
                        vrr_min=opts.vrr_min, vrr_max=opts.vrr_max,
                        present_mode=opts.present_mode)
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
            print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
            return 0 if report['status'] == 'ok' else 1
        result = export_game(opts.game_key, output=opts.out, include_kernel=opts.include_kernel,
                             log_file=opts.log, session_id=opts.session_id)
        print(str(result))
        return 0
    except (OSError, ValueError, TypeError, KeyError) as ex:
        print(tr('drstool: {value_1}: {value_2}').format(value_1=mode,
                 value_2=ex), file=sys.stderr)
        return 2


def cli_exec(argv) -> None:
    """Non-GUI command paths; --run continues to use execvpe unchanged."""
    if not argv:
        return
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
    if cut == len(argv) - 1 or len(options) % 2:
        err(tr(_RUN_USAGE))
        sys.exit(2)
    overrides = {}
    for flag, assignment in zip(options[::2], options[1::2]):
        key, separator, value = assignment.partition('=')
        if flag != '--env' or not separator or not _ENV_NAME_RX.fullmatch(key) or '\0' in value:
            err(tr('expected --env NAME=VALUE before --'))
            sys.exit(2)
        overrides[key] = value
    profiles = SettingsManager().get_profiles()
    name = _resolve_profile(profiles, argv[1], err)
    if not name:
        sys.exit(2)
    env, cmd = run_argv(profiles[name], argv[cut + 1:])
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
            ls._scan_games()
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
        entry = ls._games[hit[0]]
        system_keys, env_vars, warnings = ls._split_gamescope(ls._collect_all_env())
        original = entry.path.read_text(encoding="utf-8")
        new_text = ls._merge_yaml(original, system_keys, env_vars, ls._owned(entry.path))[0]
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
        ok = ls._apply_to_game(confirm=False, expected_text=original)
        print(ls._status_label.text())
        return 0 if ok else 1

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
    if not a.yes:
        if not sys.stdin.isatty():
            err(tr("refusing to write without --yes (use --dry-run to preview)"))
            return 2
        sys.stdout.write(preview)
        if input(tr("Write these changes? [y/N] ")).strip().lower() not in ("y", "yes"):
            return 1
    try:
        print(be.apply(e, payload, opts))
    except Exception as ex:                       # noqa: BLE001 - reported to the caller
        err(str(ex))
        return 1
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
