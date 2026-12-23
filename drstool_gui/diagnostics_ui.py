"""Read-only diagnostic panel; no privileged operations or system changes."""
import json

from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from drstool_core.diagnostics import gather
from .sysinfo import SYSHUB
from .theme import T, TITLE_SS
from .widgets import _MONO_BOX_QSS
from .i18n import tr


class DiagnosticsWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        title = QLabel(tr('System compatibility / diagnostic report'))
        title.setStyleSheet(TITLE_SS)
        lay.addWidget(title)
        note = QLabel(tr('Read-only information. The report excludes usernames, tokens and full paths; review before sharing.'))
        note.setWordWrap(True)
        lay.addWidget(note)
        self._transaction_alert = QLabel()
        self._transaction_alert.setWordWrap(True)
        lay.addWidget(self._transaction_alert)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setStyleSheet(_MONO_BOX_QSS)
        lay.addWidget(self.output)
        row = QHBoxLayout()
        refresh = QPushButton(tr('Refresh'))
        refresh.clicked.connect(self.refresh)
        row.addWidget(refresh)
        copy = QPushButton(tr('Copy report'))
        copy.clicked.connect(lambda: QApplication.clipboard().setText(self.output.toPlainText()))
        row.addWidget(copy)
        row.addStretch(1)
        lay.addLayout(row)
        self.refresh()

    def refresh(self):
        result = gather(si=SYSHUB.info)
        pending = result['transactions_need_attention']
        self._transaction_alert.setText(
            (tr('⚠ {count} DLL transaction(s) need manual attention; inspect backup journals before restoring.').format(count=pending)
             if pending else tr('No incomplete DLL transactions detected in the managed backup directory.')))
        self._transaction_alert.setStyleSheet(
            f"color:{T['warn'] if pending else T['muted']};font-size:12px;")
        self.output.setPlainText(json.dumps(result, indent=2, ensure_ascii=False))
