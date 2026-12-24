"""The badge that says whether a setting can do anything in this configuration, and why."""

from typing import Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from drstool_core import driver_advisor, setting_effect as se

from .catalog_data import vkd3d_config_tokens
from .i18n import tr
from .lookup import canonical_drs_key, drs_lookup, env_def
from .sysinfo import drs_unavailable, env_unavailable, SYSHUB, vkd3d_flag_unavailable
from .theme import T
from .tool_ui import _tool_btn
from .widgets import _pack2_title


def driver_notes(st: dict) -> List[dict]:
    """Once per configuration; effect_of() picks the ones of a single entry."""
    return driver_advisor.evaluate(SYSHUB.info.nv_driver, st["env"], st["settings"])


def _unavailable(section: str, key: str, value: str) -> str:
    if section == "DRS":
        s = drs_lookup(key)
        return drs_unavailable(s) if s is not None else ""
    ev = env_def(key)
    why = env_unavailable(ev) if ev is not None else ""
    if not why and key == "VKD3D_CONFIG":
        bad = [(f, vkd3d_flag_unavailable(f)) for f in vkd3d_config_tokens(value)]
        why = "; ".join(f"{f}: {w}" for f, w in bad if w)
    return why


def effect_of(section: str, key: str, st: dict, notes: Optional[List[dict]] = None) -> Optional[se.Effect]:
    if section not in ("Env", "DRS"):
        return None
    if section == "Env":
        value = st["env"].get(key)
    else:                                                # an id has more than one spelling
        same = canonical_drs_key(key)
        value = next((v for k, v in st["settings"].items() if k == key or canonical_drs_key(k) == same), None)
    if value is None or not str(value).strip():
        return None
    why = _unavailable(section, key, str(value))
    return se.effect(section, key, st["env"], unavailable=tr(why) if why else "",
                     notes=driver_notes(st) if notes is None else notes, tr=tr)


def label(effect: se.Effect) -> str:
    """Sign and words: the state never depends on the colour alone."""
    return {se.UNSUPPORTED: tr("⛔ Not supported here"), se.OVERRIDDEN: tr("⛔ Overridden"),
            se.INACTIVE: tr("⛔ No effect"), se.NOTE: tr("⚠ Driver note"), se.UNKNOWN: tr("? Depends"),
            se.NO_OBSTACLE: tr("✓ No known obstacle")}[effect.status]


def color(effect: se.Effect) -> str:
    return T["danger"] if effect.blocked else T["warn"] if effect.status == se.NOTE else \
        T["muted"] if effect.status == se.UNKNOWN else T["accent"]


class EffectBadge(QPushButton):
    """Hidden while there is nothing to say. A click opens the reasons."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self._shown = None
        self.clicked.connect(self._open)
        self.hide()

    def show_for(self, section: str, key: str, st: Optional[dict]):
        effect = effect_of(section, key, st) if key and st is not None else None
        self._shown = (section, key, effect)
        self.setVisible(effect is not None)
        if effect is None:
            return
        text, col = label(effect), color(effect)
        self.setText(text)
        self.setStyleSheet(f"QPushButton{{ background:transparent; border:1px solid {col}; border-radius:6px;"
                           f" padding:3px 9px; color:{col}; font-size:11px; font-weight:700; }}"
                           f"QPushButton:hover, QPushButton:focus{{ background:{T['hover']}; }}")
        reasons = "\n".join(effect.reasons)
        self.setToolTip(reasons)
        self.setAccessibleName(tr("Effect: {status}").format(status=text))
        self.setAccessibleDescription(reasons)

    def _open(self):
        if self._shown and self._shown[2] is not None:
            open_effect(self.window(), *self._shown)


class EffectDialog(QDialog):
    def __init__(self, name: str, effect: se.Effect, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Effect of {name}").format(name=name))
        self.setMinimumWidth(520)
        self.add: Dict[str, str] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        lay.addWidget(_pack2_title(name, label(effect)))
        for title, lines in ((tr("Why"), effect.reasons), (tr("Source"), effect.evidence)):
            if not lines:
                continue
            text = QLabel(title + "\n" + "\n".join(f"  • {line}" for line in lines))
            text.setTextFormat(Qt.PlainText)
            text.setWordWrap(True)
            text.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
            text.setStyleSheet(f"color:{T['text2'] if title == tr('Why') else T['muted']}; font-size:12px;")
            lay.addWidget(text)
        row = QHBoxLayout()
        for var, value in effect.missing:
            b = _tool_btn(tr("Add {name}={value}…").format(name=var, value=value))
            b.setToolTip(tr("Shows the change first"))
            b.clicked.connect(lambda _=False, k=var, v=value: self._pick(k, v))
            row.addWidget(b)
        row.addStretch(1)
        close = _tool_btn(tr("Close"))
        close.clicked.connect(self.reject)
        row.addWidget(close)
        lay.addLayout(row)

    def _pick(self, key: str, value: str):
        self.add = {key: value}
        self.accept()


def open_effect(win, section: str, key: str, effect: se.Effect) -> bool:
    """Show the reasons; "Add …" goes through the usual plan preview. -> True if something changed."""
    from .dialogs import PlanDialog
    s = drs_lookup(key) if section == "DRS" else None
    name = tr(s.name) if s is not None else key
    dlg = EffectDialog(name, effect, win)
    if dlg.exec() != QDialog.Accepted or not dlg.add or not hasattr(win, "apply_state"):
        return False
    ops = [{"kind": "env", "key": k, "value": v} for k, v in dlg.add.items()]
    plan = PlanDialog(win.capture_state(), "recipe", tr("Add what {name} needs").format(name=name),
                      tr("Nothing changes until you press Apply. Ctrl+Z undoes it."), ops=ops, gs_replace=False, parent=win)
    if plan.exec() != QDialog.Accepted or plan.result_state is None:
        return False
    win.apply_state(plan.result_state, tr("Add what {name} needs").format(name=name))
    return True
