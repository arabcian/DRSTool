"""Game card: the launch advisor tile (preflight, pacing and component versions). Read-only."""

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from drstool_core.compatibility import assess as evaluate_compatibility
from drstool_core.launch_preflight import evaluate as evaluate_preflight
from drstool_core.pacing_advisor import advise as evaluate_pacing

from .i18n import caps, tr
from .state import state_from_profile, state_payload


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
                      'No changes are applied. Base FPS means measured real rendered frames, not output FPS.'))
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
        actions.addStretch(1)
        close = QPushButton(tr('Close'), dialog)
        close.clicked.connect(dialog.reject)
        actions.addWidget(close)
        layout.addLayout(actions)
        calculate()
        dialog.exec()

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
