"""Game card: the launch advisor tile (preflight, pacing and component versions). Read-only."""

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from drstool_core import display_info
from drstool_core.compatibility import assess as evaluate_compatibility
from drstool_core.display_info import cap_below_refresh
from drstool_core.launch_preflight import evaluate as evaluate_preflight
from drstool_core.pacing_advisor import advise as evaluate_pacing, cap_changes

from .diag_panels import display_source
from .i18n import caps, tr
from .state import state_from_profile, state_payload
from .sysinfo import SYSHUB
from .toasts import toast


class AdvisorMixin:
    """Launch advisor actions of GameCardWidget."""

    def _advice_payload(self):
        """Use the game's *linked* profile, not whatever happens to be in the editor."""
        if not self.game:
            return None
        name = self.link().get('profile')
        prof = self.sm.get_profiles().get(name) if name else None
        if not isinstance(prof, dict):
            QMessageBox.information(self, tr('Launch advisor'),
                                    tr('Link a saved profile to this game before running the checks.'))
            return None
        return state_payload(state_from_profile(prof))

    def _advice_show(self, title: str, report: str):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(760, 520)
        layout = QVBoxLayout(dialog)
        view = QPlainTextEdit(dialog)
        view.setReadOnly(True)
        view.setPlainText(report)
        layout.addWidget(view)
        buttons = QDialogButtonBox(QDialogButtonBox.Close, parent=dialog)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _advice_preflight(self):
        payload = self._advice_payload()
        if payload is None:
            return
        rt = self._info.get('runtime') or {}
        r = evaluate_preflight(payload, prefix=str(self.game.prefix or ''), runtime=rt, tr=tr)
        lines = [tr('Launch preflight: {status}').format(status=tr(r["status"])),
                 tr('No launch command is supplied by the game card; launcher executable is unverified.'),
                 tr('Checks never alter system or game files.'), '']
        for issue in r['findings']:
            lines += [f'[{caps(tr(issue["severity"]))}] {issue["code"]}: {issue["message"]}',
                      tr('  Evidence: {evidence}').format(evidence=issue["evidence"]),
                      tr('  Verify: {verification}').format(verification=issue["verify"]), '']
        self._advice_show(tr('Game launch preflight'), '\n'.join(lines))

    def _advice_pacing(self):
        payload = self._advice_payload()
        if payload is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(tr('VRR / MFG / frame pacing advisor'))
        dialog.resize(760, 620)
        layout = QVBoxLayout(dialog)
        note = QLabel(tr('Optional measured values: leave fields empty if unknown. '
                      'The report changes nothing. Base FPS means measured real rendered frames, not output FPS.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        form = QFormLayout()
        edits = {}
        for key, label in (('base_fps', tr('Measured base FPS')), ('refresh_hz', tr('Panel refresh (Hz)')),
                           ('vrr_min', tr('VRR min (Hz)')), ('vrr_max', tr('VRR max (Hz)'))):
            edit = QLineEdit(dialog)
            edit.setPlaceholderText(tr('Unknown'))
            edits[key] = edit
            form.addRow(tr(label), edit)
        mode = QComboBox(dialog)
        mode.addItems([tr('Unknown'), 'FIFO_KHR', 'FIFO_LATEST_READY_KHR', 'MAILBOX_KHR',
                       'IMMEDIATE_KHR', 'FIFO_RELAXED_KHR'])
        form.addRow(tr('Observed swapchain present mode'), mode)
        layout.addLayout(form)
        fill = self._pacing_displays(edits)
        if fill is not None:
            layout.addLayout(fill)
        view = QPlainTextEdit(dialog)
        view.setReadOnly(True)
        layout.addWidget(view, 1)

        def calculate():
            def number(key):
                value = edits[key].text().strip()
                if not value:
                    return None
                try:
                    return float(value)
                except ValueError:
                    return float('nan')
            kwargs = {key: number(key) for key in edits}
            r = evaluate_pacing(payload, **kwargs, present_mode=mode.currentText()
                                if mode.currentIndex() else '', tr=tr)
            lines = [tr('Read-only pacing report'), '', tr('Configured limiters: ')
                     + str(next((x['value'] for x in r['observations']
                                 if x['key'] == 'configured_caps'), {})), '']
            for item in r['findings']:
                lines += [f'[{caps(tr(item["severity"]))}] {item["code"]}: {item["message"]}', '']
            estimate = next((x['value'] for x in r['observations']
                             if x['key'] == 'estimated_display_fps'), None)
            if estimate is not None:
                lines += [tr('Hypothetical output: {fps:.1f} FPS (not a measurement)').format(fps=estimate)]
            view.setPlainText('\n'.join(lines))
        actions = QHBoxLayout()
        run = QPushButton(tr('Analyze'), dialog)
        run.clicked.connect(calculate)
        actions.addWidget(run)
        limit = QPushButton(dialog)
        limit.clicked.connect(lambda: self._pacing_apply_cap(limit.property('fps')))
        actions.addWidget(limit)
        actions.addStretch(1)

        def offer_limit():
            """Offered only when refresh rate and VRR range are filled in: a start value, not a verdict."""
            try:
                hz, low, high = (float(edits[k].text()) for k in ('refresh_hz', 'vrr_min', 'vrr_max'))
            except ValueError:
                hz = low = high = float('nan')
            fps = cap_below_refresh(hz, low, high)
            limit.setVisible(fps is not None)
            if fps is not None:
                limit.setProperty('fps', fps)
                limit.setText(tr('Limit to {fps} FPS…').format(fps=fps))
                limit.setToolTip(tr('A common start value for VRR, just below the refresh rate. '
                                    'You see the change to the linked profile before it is saved.'))
        for key in ('refresh_hz', 'vrr_min', 'vrr_max'):
            edits[key].textChanged.connect(offer_limit)
        offer_limit()
        close = QPushButton(tr('Close'), dialog)
        close.clicked.connect(dialog.reject)
        actions.addWidget(close)
        layout.addLayout(actions)
        calculate()
        dialog.exec()

    def _pacing_displays(self, edits: dict):
        """Row that fills the refresh and VRR fields from a detected display and names the source."""
        displays = SYSHUB.info.displays
        if not displays:
            return None
        row = QHBoxLayout()
        row.addWidget(QLabel(tr('Fill from display:')))
        combo = QComboBox()
        if len(displays) > 1:                    # never pick one silently
            combo.addItem(tr('— choose a display —'), None)
        for d in displays:
            combo.addItem(display_info.title(d), d)
        row.addWidget(combo)
        note = QLabel()
        note.setWordWrap(True)
        row.addWidget(note, 1)

        def fill():
            d = combo.currentData()
            if d is None:
                note.clear()
                return
            hz, hz_source = display_info.refresh(d)
            found = {'refresh_hz': (hz, hz_source), 'vrr_min': (d['vrr_min'], d['source']['vrr_min']),
                     'vrr_max': (d['vrr_max'], d['source']['vrr_max'])}
            for key, (value, _source) in found.items():
                edits[key].setText('' if value is None else f'{value:g}')
            note.setText(tr('Refresh: {refresh}. VRR range: {vrr}. You can change the values.').format(
                refresh=display_source(hz_source), vrr=display_source(d['source']['vrr_min'])))
        combo.currentIndexChanged.connect(lambda _i: fill())
        fill()
        return row

    def _pacing_apply_cap(self, fps: int):
        """Put an FPS limit into the game's linked profile, after the usual plan preview."""
        if self._change_linked_profile(tr('Limit to {fps} FPS').format(fps=fps), lambda env: [
                {'kind': 'env', 'key': key, 'value': value} for key, value in cap_changes(env, fps).items()]):
            toast(tr('Saved the FPS limit in “{name}”').format(name=self.link().get('profile')), 'ok')

    def _change_linked_profile(self, title: str, operations) -> bool:
        """Preview and save environment changes of the linked profile; `operations` gets its variables."""
        from .dialogs import PlanDialog
        name = self.link().get('profile')
        prof = self.sm.get_profiles().get(name) if name else None
        if not isinstance(prof, dict):
            return False
        state = state_from_profile(prof)
        ops = operations(state['env'])
        dialog = PlanDialog(state, mode='recipe', title=title,
                            subtitle=tr('Changes the profile “{name}”. Write it to the game afterwards.').format(name=name),
                            ops=ops, gs_replace=False, parent=self)
        if dialog.exec() != QDialog.Accepted or dialog.result_state is None:
            return False
        if self.sm.get_profiles().get(name) != prof:
            QMessageBox.warning(self, title, tr('The profile changed meanwhile; nothing was saved.'))
            return False
        return bool(self.sm.set_env(name, dialog.result_state['env']))

    def _advice_versions(self):
        payload = self._advice_payload()
        if payload is None:
            return
        dxvk, ok = QInputDialog.getText(self, tr('DXVK version'),
                                       tr('Known DXVK version (e.g. 2.7 or 3.0); leave empty if unknown:'))
        if not ok:
            return
        build, ok = QInputDialog.getItem(self, tr('DXVK build origin'),
                                         tr('Identify build only if known (forks are not upstream):'),
                                         ['unknown', 'upstream', 'fork'], 0, False)
        if not ok:
            return
        proton, ok = QInputDialog.getText(self, tr('Proton version'),
                                         tr('Known Proton version (optional):'))
        if not ok:
            return
        proton_build = 'unknown'
        if proton:
            proton_build, ok = QInputDialog.getItem(self, tr('Proton origin'), tr('Build origin:'),
                                                     ['unknown', 'upstream', 'fork'], 0, False)
            if not ok:
                return
        r = evaluate_compatibility(payload,
                                   versions={'dxvk': dxvk, 'proton': proton},
                                   builds={'dxvk': build, 'proton': proton_build}, tr=tr)
        summary = {tr(status): count for status, count in r["summary"].items()}
        lines = [tr('Version compatibility: {summary}').format(summary=summary),
                 tr('Evidence: built-in catalog, not a live upstream check.'),
                 tr('Unknown means unverified, NOT supported or unsupported.'), '']
        for item in r['items']:
            lines += [f'[{tr(item["status"]).upper()}] {item["key"]}: {item["reason"]}',
                      tr('  Evidence: {evidence}').format(evidence=item.get("source") or tr("no version metadata")), '']
        self._advice_show(tr('Version-aware profile settings'), '\n'.join(lines))
