"""Linter and System info pages."""

import json
import sys
from typing import List

from PySide6.QtCore import QProcess, QSignalBlocker, QTimer, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from drstool_core import display_info, wayland_probe

from .i18n import caps, tr
from .lint import LintIssue
from .sysinfo import SYSHUB, SysInfo
from .theme import T
from .tool_ui import _tool_btn
from .widgets import _MONO_BOX_QSS


# ============================================================================
# Linter / System panels
# ============================================================================

_SEV_STYLE = {"error": ("●", "#d05050"), "warn": ("▲", "#d2a03c"), "info": ("ℹ", "#7d8597")}


class LinterWidget(QWidget):
    fix_requested = Signal(object)          # LintIssue

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 8, 4, 4)
        lay.setSpacing(8)
        head = QHBoxLayout()
        self._summary = QLabel(tr("Consistency check"))
        self._summary.setStyleSheet(f"color:{T['text']}; font-size:15px; font-weight:700;")
        head.addWidget(self._summary, 1)
        b = _tool_btn(tr("Re-run"))
        b.clicked.connect(lambda: hasattr(self.window(), "_run_lint") and self.window()._run_lint())
        head.addWidget(b)
        lay.addLayout(head)
        self._risk = QLabel(tr("Profile risk: not evaluated"))
        self._risk.setStyleSheet(f"color:{T['muted']}; font-size:12px;")
        self._risk.setWordWrap(True)
        lay.addWidget(self._risk)
        d = QLabel(tr("Looks for combinations that contradict each other or can't work on this "
                   "system (PROTON_NVIDIA_LIBS + WoW64, FSR4 on NVIDIA, ENABLE_HDR_WSI on drivers ≥ 595, "
                   "double latency stacks, …). Runs automatically whenever the configuration changes."))
        d.setWordWrap(True)
        d.setStyleSheet(f"color:{T['muted']}; font-size:12px;")
        lay.addWidget(d)
        self._table = QTableWidget(0, 3)
        self._table.setHorizontalHeaderLabels(["", tr("Finding"), ""])
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QTableWidget.NoEditTriggers)
        self._table.setSelectionMode(QTableWidget.NoSelection)
        self._table.setWordWrap(True)
        hh = self._table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.Fixed)      # sized to the buttons in set_issues
        self._table.setStyleSheet(
            f"QTableWidget{{background:{T['surface']};border:1px solid {T['border']};color:{T['text2']};"
            f"gridline-color:{T['border']};}}QHeaderView::section{{background:{T['raised']};"
            f"color:{T['muted']};border:none;padding:4px;}}")
        lay.addWidget(self._table, 1)

    def set_risk(self, level, findings):
        details = "; ".join(f"{f.key}: {tr(f.reason)}" for f in findings[:5])
        tail = tr(" (+{count} more)").format(count=len(findings)-5) if len(findings) > 5 else ""
        self._risk.setText(tr("Profile risk: {level}").format(level=caps(tr(level))) +
                           (f" — {details}{tail}" if details else
                            tr(" — no special risk indicators found; not a safety guarantee")))

    def set_issues(self, issues: List[LintIssue]):
        t = self._table
        t.setRowCount(0)
        n_e = sum(1 for i in issues if i.sev == "error")
        n_w = sum(1 for i in issues if i.sev == "warn")
        n_i = len(issues) - n_e - n_w
        self._summary.setText(tr("Consistency check — {result}").format(result=(
            tr("all clear ✔") if not issues else
            tr("{errors} error(s), {warnings} warning(s), {notes} note(s)").format(
                errors=n_e, warnings=n_w, notes=n_i))))
        fix_w = 0
        for row, iss in enumerate(issues):
            t.insertRow(row)
            sym, col = _SEV_STYLE.get(iss.sev, ("•", T["muted"]))
            s = QTableWidgetItem(sym)
            s.setForeground(QColor(col))
            s.setTextAlignment(Qt.AlignCenter)
            t.setItem(row, 0, s)
            txt = iss.msg + (f"\n  → {', '.join(iss.involved)}" if iss.involved else "")
            m = QTableWidgetItem(txt)
            t.setItem(row, 1, m)
            if iss.fixes:
                b = _tool_btn(tr(iss.fix_label or "Fix"))
                b.clicked.connect(lambda _c=False, i=iss: self.fix_requested.emit(i))
                t.setCellWidget(row, 2, b)
                b.ensurePolished()
                fix_w = max(fix_w, b.sizeHint().width())
        t.setColumnWidth(2, fix_w + 16)      # item padding from the application sheet
        t.resizeRowsToContents()


class WaylandProbeDialog(QDialog):
    STATUS = {
        "wayland-connection": "Could not connect to Wayland.",
        "wayland-surface": "Could not create the Wayland surface.",
        "vulkan-surface": "Could not create the Vulkan Wayland surface.",
        "vulkan-instance": "Could not create the Vulkan instance.",
        "gpu-unavailable": "The selected GPU is unavailable to the probe.",
        "surface-query": "Vulkan could not query the Wayland surface.",
        "libraries-unavailable": "The Wayland or Vulkan loader library is unavailable.",
        "no-presentation": "No queue family on this GPU can present to the Wayland surface.",
        "no-hdr": "Wayland presentation is supported. No HDR color space was listed.",
        "hdr": "Wayland presentation is supported. The surface listed HDR color spaces.",
    }

    def __init__(self, index, name, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Wayland and HDR surface test"))
        self.resize(680, 360)
        layout = QVBoxLayout(self)
        self._output = QPlainTextEdit()
        self._output.setReadOnly(True)
        self._output.setStyleSheet(_MONO_BOX_QSS)
        self._name = name or tr("Default Vulkan GPU")
        self._output.setPlainText(self._name + "\n" + tr("Creating a Wayland Vulkan surface…"))
        layout.addWidget(self._output)
        button = _tool_btn(tr("Close"))
        button.clicked.connect(self.close)
        layout.addWidget(button)
        self._timed_out = False
        self._process = QProcess(self)
        self._process.finished.connect(self._result)
        self._process.errorOccurred.connect(self._process_error)
        self._timeout = QTimer(self, singleShot=True, interval=12000)
        self._timeout.timeout.connect(self._expire)
        self.finished.connect(self._stop)
        # Run the file directly: the child does not inherit the GUI's sys.path,
        # and the probe imports only the standard library.
        self._process.start(sys.executable, [wayland_probe.__file__, str(index), name])
        self._timeout.start()

    def _stop(self):
        self._timeout.stop()
        if self._process.state() != QProcess.NotRunning:
            self._process.kill()
            self._process.waitForFinished(250)

    def _expire(self):
        self._timed_out = True
        self._output.setPlainText(tr("The Wayland surface test timed out."))
        self._process.kill()

    def _process_error(self, error):
        if error == QProcess.FailedToStart:
            self._timeout.stop()
            self._output.setPlainText(self._process.errorString())

    def _result(self, code, _status):
        self._timeout.stop()
        if self._timed_out:
            return
        stderr = bytes(self._process.readAllStandardError()).decode("utf-8", "replace").strip()
        try:
            result = json.loads(bytes(self._process.readAllStandardOutput())) if code == 0 else {}
        except (ValueError, UnicodeError):
            result = {}
        message = self.STATUS.get(result.get("status"), "The Wayland surface test failed.")
        lines = [self._name, tr(message)]
        if result.get("detail"):
            lines.append(result["detail"])
        if result.get("queues"):
            lines.append(tr("Present-capable queue families: {queues}").format(
                queues=", ".join(map(str, result["queues"]))))
        lines.extend(f"{fmt}  ·  {space}" for fmt, space in result.get("formats", ()))
        if stderr:
            lines.extend(("", stderr[-3000:]))
        self._output.setPlainText("\n".join(lines))


def display_source(source: str) -> str:
    return {"desktop": tr("desktop"), "edid": "EDID"}.get(source, tr("unknown"))


def display_lines(displays: list) -> list:
    """The connected displays as a fixed-width table; every value names its source."""
    out = []
    for d in displays:
        def cell(text, field):
            return f"{text}  ({display_source(d['source'][field])})"
        hz, hz_source = display_info.refresh(d)
        rows = [(tr("Mode"), f"{d['width']}×{d['height']}  ({display_source(d['source']['width'])})"
                 if d["width"] else tr("unknown")),
                (tr("Refresh rate"), f"{hz:g} Hz  ({display_source(hz_source)})" if hz else tr("unknown")),
                (tr("VRR range"), cell(f"{d['vrr_min']}–{d['vrr_max'] or '?'} Hz", "vrr_min")
                 if d["vrr_min"] else tr("unknown")),
                (tr("VRR setting"), cell({"never": tr("never"), "always": tr("always"),
                                          "automatic": tr("automatic")}[d["vrr_policy"]], "vrr_policy")
                 if d["vrr_policy"] else tr("unknown")),
                ("HDR", tr("unknown") if d["hdr"] is None else
                 cell((tr("supported") if d["hdr"] else tr("not supported"))
                      + (f", {d['hdr_max_nits']} nit" if d["hdr_max_nits"] else ""), "hdr"))]
        if d["hdr_on"] is not None:
            rows.append((tr("HDR now"), cell(tr("on") if d["hdr_on"] else tr("off"), "hdr_on")))
        out.append(display_info.title(d))
        out += [f"  {label:<18} {value}" for label, value in rows]
    return out


class SystemInfoWidget(QWidget):
    WATCH = [("VK_NV_low_latency2", "Reflex / DXVK low-latency"),
             ("VK_EXT_descriptor_heap", "descriptor heap (DXVK / VKD3D flag)"),
             ("VK_EXT_descriptor_buffer", "descriptor buffer"),
             ("VK_EXT_hdr_metadata", "HDR metadata"),
             ("VK_EXT_swapchain_colorspace", "HDR colour spaces (instance)"),
             ("VK_NV_present_barrier", "present barrier"),
             ("VK_KHR_present_wait", "present wait"),
             ("VK_KHR_present_id", "present id"),
             ("VK_EXT_swapchain_maintenance1", "swapchain maintenance"),
             ("VK_NV_optical_flow", "optical flow (frame gen)"),
             ("VK_NV_cooperative_matrix2", "cooperative matrix 2"),
             ("VK_EXT_mesh_shader", "mesh shaders")]

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 8, 4, 4)
        lay.setSpacing(8)
        t = QLabel(tr("System"))
        t.setStyleSheet(f"color:{T['text']}; font-size:15px; font-weight:700;")
        lay.addWidget(t)
        self._grey = QCheckBox(tr("Grey out options this system can't run (you can still force them with “Edit anyway”)"))
        self._grey.setChecked(SYSHUB.enabled)
        self._grey.setStyleSheet(f"color:{T['text2']};")
        self._grey.toggled.connect(SYSHUB.set_enabled)
        lay.addWidget(self._grey)
        row = QHBoxLayout()
        b = _tool_btn(tr("Re-probe"))
        b.clicked.connect(lambda: SYSHUB.refresh(force=True))
        row.addWidget(b)
        self._gpu = QComboBox()
        self._gpu.setAccessibleName(tr("Vulkan GPU"))
        self._gpu.currentIndexChanged.connect(lambda _index: self._render_info())
        row.addWidget(self._gpu, 1)
        self._test = _tool_btn(tr("Test Wayland / HDR surface"))
        self._test.clicked.connect(self._test_surface)
        row.addWidget(self._test)
        lay.addLayout(row)
        self._text = QPlainTextEdit()
        self._text.setReadOnly(True)
        self._text.setStyleSheet(_MONO_BOX_QSS)
        lay.addWidget(self._text, 1)
        SYSHUB.info_changed.connect(self.update_info)
        self.update_info(SYSHUB.info)

    def update_info(self, si: SysInfo):
        self._info = si
        selected = self._gpu.currentText()
        with QSignalBlocker(self._gpu):
            self._gpu.clear()
            for row, gpu in enumerate(si.vk_gpus):
                index = gpu.index if gpu.index is not None else row
                self._gpu.addItem(f"GPU {index} · {gpu.name}")
            index = self._gpu.findText(selected)
            if index < 0:
                index = next((i for i, gpu in enumerate(si.vk_gpus) if gpu.is_nvidia), 0)
            self._gpu.setCurrentIndex(index if self._gpu.count() else -1)
        self._render_info()

    def _test_surface(self):
        row = self._gpu.currentIndex()
        if row >= 0:
            gpu = self._info.vk_gpus[row]
            index, name = gpu.index if gpu.index is not None else row, gpu.name
        else:
            index, name = 0, ""
        dialog = WaylandProbeDialog(index, name, self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.show()

    def _render_info(self):
        si = self._info
        row = self._gpu.currentIndex()
        self._gpu.setEnabled(row >= 0)
        self._test.setEnabled(si.probed)
        L = []
        if not si.probed:
            L.append(tr("Probing…"))
        else:
            L.append(tr("NVIDIA driver : {driver}").format(driver=si.nv_driver or tr("not detected"))
                     + (f"   ({si.nv_kernel_flavor})" if si.nv_kernel_flavor else ""))
            if si.nv_gpus:
                L.append("nvidia-smi    : " + "; ".join(si.nv_gpus))
            L.append(tr("Session       : {session}").format(session=si.session or tr("unknown")))
            L.append(tr("/dev/ntsync   : {status}").format(status=tr("present") if si.ntsync_dev else tr("missing")))
            for tname in ("gamescope", "mangohud", "vulkaninfo", "nvidia-smi", "wine", "zstd"):
                L.append(f"{tname:<13} : {si.tools.get(tname, '—')}")
            L += ["", tr("Displays"), *(f"  {line}" for line in display_lines(si.displays) or [tr("none found")])]
            if si.displays:
                L.append("  " + tr("The VRR range is what the display reports; it does not prove that VRR is on."))
            L.append("")
            if si.vk_ok:
                for i, g in enumerate(si.vk_gpus):
                    L.append(tr("Vulkan GPU{index}   : {name}  [{driver}]  {count} device exts").format(
                        index=g.index if g.index is not None else i, name=g.name, driver=g.driver or tr("driver ?"), count=len(g.exts)))
                if row < 0:
                    L.append(tr("Vulkan        : no GPU found in the vulkaninfo output"))
                else:
                    L.append("")
                    gpu = si.vk_gpus[row]
                    L.append(tr("Watched extensions for {gpu}").format(gpu=gpu.name))
                    for ext, what in self.WATCH:
                        v = ext in (si.vk_instance_exts if ext == "VK_EXT_swapchain_colorspace" else gpu.exts)
                        L.append(f"  {'✔' if v else '✘'}  {ext:<34} {tr(what)}")
            else:
                L.append(f"Vulkan        : {si.vulkaninfo_error or tr('unknown')}")
                L.append(tr("  (nothing is greyed out while Vulkan data is unavailable)"))
        self._text.setPlainText("\n".join(L))
