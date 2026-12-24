"""Game card: recorded sessions, kernel events and the diagnosis export."""

from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from drstool_core import gpu_telemetry
from drstool_core.game_report import export_game
from drstool_core.kernel_events import collect as collect_kernel_events, correlate as correlate_kernel_events
from drstool_core.session_recorder import SessionStore, session_comparison

from .game_card_common import _esc, _rows_html, _when
from .i18n import tr
from .tasks import TASKS
from .theme import T


class _KernelEventsWorker(QThread):
    done = Signal(str, object)

    def __init__(self, game_key: str, session: dict, parent=None):
        super().__init__(parent)
        self.key, self.session = game_key, dict(session)

    def run(self):
        try:
            result = correlate_kernel_events(self.session, collector=partial(collect_kernel_events, tr=tr))
            result = gpu_telemetry.attach_to_events(result, SessionStore().directory, self.session)
        except (OSError, ValueError) as ex:
            result = {'status': 'unavailable', 'reason': str(ex), 'events': [], 'count': 0}
        self.done.emit(self.key, result)


class _GameReportWorker(QThread):
    done = Signal(str, str, str)

    def __init__(self, game_key: str, dest: Path, include_kernel: bool, log_file: Optional[Path], parent=None,
                 include_telemetry: bool = False):
        super().__init__(parent)
        self.key, self.dest = game_key, dest
        self.include_kernel, self.log_file = include_kernel, log_file
        self.include_telemetry = include_telemetry

    def run(self):
        try:
            result = export_game(self.key, output=self.dest, include_kernel=self.include_kernel,
                                 log_file=self.log_file, include_telemetry=self.include_telemetry)
            self.done.emit(self.key, str(result), '')
        except (OSError, ValueError, TypeError) as ex:
            self.done.emit(self.key, '', str(ex))


def _reason_text(reason: str) -> str:
    return {'power-limit': tr('power limit'), 'board-limit': tr('power limit of the board'),
            'power-brake': tr('external power brake'), 'sw-thermal': tr('temperature limit'),
            'hw-thermal': tr('overheating (hardware limit)'), 'hw-slowdown': tr('hardware slowdown'),
            'reliability': tr('voltage limit')}.get(reason, reason)


def telemetry_rows(session: dict) -> list:
    """Rows of the session tile for a session recorded with --telemetry."""
    data = session.get('telemetry') or {}
    if not data:
        return []
    if data.get('status') != 'ok':
        return [(tr('GPU telemetry'), tr('unavailable'), T['muted'])]
    rows = []
    for gpu in data.get('gpus') or []:
        parts = [text.format(gpu[key]) for key, text in (
            ('temp_max_c', '{:.0f} °C'), ('power_max_w', '{:.0f} W'), ('gpu_clock_median_mhz', '{:.0f} MHz'))
            if key in gpu]
        rows.append((tr('GPU {number}, highest').format(number=gpu['gpu']), '  ·  '.join(parts) or '—', ''))
        slowed = sorted(gpu_telemetry.slowed_share(gpu).items(), key=lambda kv: -kv[1])
        if slowed:
            hot = any(r in ('sw-thermal', 'hw-thermal', 'hw-slowdown', 'power-brake') for r, _s in slowed)
            rows.append((tr('Clocks held down by'), ', '.join(
                tr('{reason} ({share:.0f}% of the time)').format(reason=_reason_text(r), share=100 * s)
                for r, s in slowed[:3]), T['warn'] if hot else ''))
    return rows


def sample_lines(samples: list, when: float) -> list:
    """The samples around an event as fixed-width lines, one every 3 seconds."""
    if not samples:
        return []
    out = ['    ' + tr('GPU readings around this event (seconds, °C, W, MHz, VRAM MiB):')]
    last = None
    for s in samples:
        at = s['time'] - when
        if last is not None and s['gpu'] == last[1] and at - last[0] < 2.5 and abs(at) > 1:
            continue
        last = (at, s['gpu'])
        cells = [f'{s[k]:.0f}' if s.get(k) is not None else '?' for k in ('temp_c', 'power_w', 'gpu_clock_mhz', 'vram_used_mib')]
        held = ', '.join(_reason_text(r) for r in s.get('reasons') or () if r in gpu_telemetry.SLOWED)
        out.append('    {:>+6.0f}  {:>4} {:>5} {:>6} {:>7}  {}'.format(at, *cells, held).rstrip())
    return out


class SessionsMixin:
    """Recorded-session tile and dialogs of GameCardWidget."""

    def _render_sessions(self, sessions: list):
        if isinstance(sessions, dict) and sessions.get('error'):
            self.t_sessions.set(tr('unavailable'), _esc(sessions['error']), T['warn'])
            return
        if not isinstance(sessions, list) or not sessions:
            self.t_sessions.set(tr('No recordings'),
                tr('Use drstool --record PROFILE -- COMMAND (Steam launch options supported). '
                'A game key is inferred for Steam or supplied with --game-key.'), T['muted'])
            return
        most = sessions[0]
        rows = [(tr('Last session'), _when(most.get('started_at') or 0), ''),
                (tr('Exit'), tr(most.get('status', '?')) +
                 (" (" + tr('code {value_1}').format(value_1=most['exit_code']) + ")" if most.get('exit_code') is not None else ''),
                 T['danger'] if most.get('status') in ('launch_failed', 'nonzero_exit', 'signaled', 'interrupted') else '')]
        if most.get('scene'):
            rows.append((tr('Scene'), most['scene'], ''))
        rows += telemetry_rows(most)
        self.t_sessions.set(tr('{count} recent').format(count=len(sessions)), _rows_html(rows))

    def _show_sessions(self):
        if self.game is None:
            return
        ss = self._info.get('sessions') or []
        if not isinstance(ss, list) or not ss:
            QMessageBox.information(self, tr('Game sessions'), tr('No recorded session for this game yet.'))
            return
        lines = []
        for e in ss[:12]:
            code = e.get('exit_code')
            lines.append(f"{_when(e.get('started_at') or 0)}  {tr(e.get('status', '?'))}"
                         + (' · ' + tr('code {value_1}').format(value_1=code) if code is not None else '')
                         + (f" · {e.get('scene')}" if e.get('scene') else '')
                         + "\n  " + tr("profile: {value_1}").format(value_1=e.get('profile')) + f" [{str(e.get('profile_fp') or '')[:8]}]"
                         + f"\n  id: {e.get('id')}")
        QMessageBox.information(self, tr('Game sessions'), '\n\n'.join(lines))

    def _mark_good_session(self):
        if self.game is None:
            return
        key = self.game.key
        store = SessionStore()
        title = tr('Mark good session')
        sessions = [e for e in store.recent(game_key=key) if e.get('status') == 'completed']
        if not sessions:
            QMessageBox.information(self, title, tr('No completed recording for this game.'))
            return
        choices = [f"{_when(e.get('started_at') or 0)} · {e.get('profile') or '?'} · {e['id'][:8]}"
                   for e in sessions]
        choice, accepted = QInputDialog.getItem(self, title, tr('Select a session that worked well:'),
                                                choices, 0, False)
        if not accepted:
            return
        try:
            store.set_reference(key, sessions[choices.index(choice)]['id'])
        except (OSError, ValueError) as ex:
            QMessageBox.warning(self, title, _esc(str(ex)))
            return
        QMessageBox.information(self, title, tr('Reference session saved for this game.'))

    def _compare_good_session(self):
        if self.game is None:
            return
        key = self.game.key
        store = SessionStore()
        title = tr('Compare with last good session')
        try:
            reference = store.reference(key)
        except (OSError, ValueError) as ex:
            QMessageBox.warning(self, title, _esc(str(ex)))
            return
        if reference is None:
            QMessageBox.information(self, title, tr('Mark a completed session as good first.'))
            return
        started = reference.get('started_at') or 0
        latest = max(store.recent(game_key=key),
                     key=lambda e: e.get('started_at') or 0, default=None)
        if latest is None or (latest.get('started_at') or 0) <= started:
            QMessageBox.information(self, title, tr('No newer recording for this game.'))
            return
        lines = [tr("Reference: {value_1}").format(value_1=_when(started)),
                 tr("Latest: {value_1}").format(
                     value_1=f"{_when(latest['started_at'])} · {tr(latest.get('status', '?'))}"), '']
        for label, old, new in session_comparison(reference, latest):
            status = tr('unknown') if not old or not new else tr('same') if old == new else tr('changed')
            lines.append(f"{tr(label)}: {old or tr('unknown')} → {new or tr('unknown')} ({status})")
        dialog = QMessageBox(self)
        dialog.setWindowTitle(title)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText('\n'.join(lines))
        dialog.exec()

    def _show_kernel_events(self):
        if self.game is None:
            return
        ss = self._info.get('sessions') or []
        if not isinstance(ss, list) or not ss:
            QMessageBox.information(self, tr('Kernel events'),
                                    tr('No recorded game session. Start with drstool --record to associate events.'))
            return
        worker = _KernelEventsWorker(self.game.key, ss[0], self)
        self._threads = [t for t in self._threads if t.isRunning()] + [worker]
        worker.done.connect(self._on_kernel_events)
        TASKS.track(worker, f'Kernel events: {self.game.name}')
        worker.start()

    def _on_kernel_events(self, game_key: str, report: dict):
        if self.game is None or self.game.key != game_key:
            return
        if report['status'] != 'ok':
            QMessageBox.warning(self, tr('Kernel events'),
                                tr('Kernel events could not be read: {reason}').format(reason=report.get('reason') or tr('unknown')))
            return
        lines = [tr('Temporal correlation only — not proof that this game caused an event.'), '']
        for e in report.get('events', [])[:50]:
            lines.append(f"{datetime.fromtimestamp(e['timestamp']):%H:%M:%S} "
                         f"[{tr(e['relation'])}] {e['category']} "
                         + (f"Xid {e['xid']} " if e.get('xid') is not None else '')
                         + str(e['message'])[:250])
            lines += sample_lines(e.get('telemetry') or [], e['timestamp'])
        if not report['events']:
            lines.append(tr('No matching events in the available journal window.'))
        if any(e.get('telemetry') for e in report.get('events', [])[:50]):       # a table needs room and a fixed-width font
            self._advice_show(tr('Kernel event correlation'), '\n'.join(lines))
            return
        QMessageBox.information(self, tr('Kernel event correlation'), '\n'.join(lines))

    def _export_diagnosis(self):
        if self.game is None:
            return
        from drstool_core.game_report import default_report_path
        suggested = default_report_path(game_key=self.game.key)
        path, _ = QFileDialog.getSaveFileName(self, tr('Export game diagnostic report'),
                                              str(Path.home() / suggested.name),
                                              'ZIP archives (*.zip)')
        if not path:
            return
        if not path.endswith('.zip'):
            path += '.zip'
        if Path(path).exists():
            QMessageBox.warning(self, tr('Diagnostic report'), tr('Destination already exists. Choose a new name.'))
            return
        ask = QMessageBox.question(self, tr('Include kernel events?'),
                                   tr('Read kernel errors from the system journal around the last recorded session? '
                                   'This is optional; entries can contain hardware identifiers.'),
                                   QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                                   QMessageBox.No)
        if ask == QMessageBox.Cancel:
            return
        include_kernel = ask == QMessageBox.Yes
        log_path = (self._info.get('log') or {}).get('path')
        include_log = False
        if log_path:
            ask_log = QMessageBox.question(self, tr('Include game log?'),
                                           tr('Include a redacted excerpt (up to 128 KiB) of the latest game log? '
                                           'Review the ZIP before sharing.'),
                                           QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                                           QMessageBox.No)
            if ask_log == QMessageBox.Cancel:
                return
            include_log = ask_log == QMessageBox.Yes
        include_telemetry = False
        sessions = self._info.get('sessions')
        if isinstance(sessions, list) and any((s.get('telemetry') or {}).get('status') == 'ok' for s in sessions):
            include_telemetry = QMessageBox.question(
                self, tr('Include GPU telemetry?'),
                tr('Include the second-by-second GPU readings of the last measured session? '
                   'The report always contains their summary.'),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes
        worker = _GameReportWorker(self.game.key, Path(path), include_kernel,
                                   Path(log_path) if include_log else None, self, include_telemetry)
        self._threads = [t for t in self._threads if t.isRunning()] + [worker]
        worker.done.connect(self._on_diagnosis_exported)
        TASKS.track(worker, f'Export diagnosis: {self.game.name}')
        worker.start()

    def _on_diagnosis_exported(self, game_key: str, dest: str, error: str):
        if self.game is None or self.game.key != game_key:
            return
        if error:
            QMessageBox.warning(self, tr('Diagnostic report'), tr('Export failed: {error}').format(error=error))
        else:
            QMessageBox.information(self, tr('Diagnostic report'),
                                    tr('Report saved to:\n{path}\n\nReview its contents before sharing.').format(path=dest))
