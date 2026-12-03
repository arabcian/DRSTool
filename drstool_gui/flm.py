"""vk_flip_meter page: settings, live tuning and installer."""

import os
import re
import shutil
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import QProcess, Qt
from PySide6.QtWidgets import (
    QCheckBox, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QVBoxLayout, QWidget,
)

from drstool_core.fsutil import atomic_write

from .base import (
    default_flm_conf_path, detect_libdir, find_bundled_dir, pkexec_auth_failed, user_cache_dir,
)
from .tool_ui import _tool_btn, FLM_FIELD_SS
from .i18n import tr
from .widgets import ElidedLabel


# FLM v2.x variables removed in v3.0 (mirrors k_legacy_keys in
# flip_meter.cpp). Owned by DRSTool → deleted from game YAMLs on Apply.
FLM_LEGACY_ENV_KEYS = (
    "FLM_PACE_POINT", "FLM_PACE_FIFO", "FLM_PRESENT_LEAD_NS", "FLM_SPIN_NS",
    "FLM_SPIN_ADAPT", "FLM_DRIFT_TOLERANCE_NS", "FLM_FLOOR_PACING",
    "FLM_FLOOR_MFG_ADAPT", "FLM_FLOOR_MFG_STEP", "FLM_FLOOR_AUTOTUNE",
    "FLM_FLOOR_AUTOTUNE_MAX", "FLM_WARMUP_FRAMES", "FLM_HITCH_RECOVERY",
    "FLM_HITCH_THRESHOLD_MS", "FLM_PROBE_PERIOD_S", "FLM_PROBE_FLIPS",
    "FLM_STATS_INTERVAL", "FLM_CSV_SYNC_S", "FLM_VERBOSE",
)

# Supported file keys, including the legacy FLM_PROFILE alias.
FLM_CONFIG_KEYS = (
    "FLM_MODE", "FLM_PROFILE", "FLM_TARGET_FPS", "FLM_FLOOR_RATIO", "FLM_LOG_LEVEL",
    "FLM_MFG_MULTIPLIER", "FLM_RT_PRIORITY", "FLM_MEASURE_CPU", "FLM_STATS",
    "FLM_CSV", "FLM_LOG_FILE",
)


class FlmInstallWidget(QWidget):
    """
    Right-panel build/install widget for vk_flip_meter.
    Source is bundled at _SCRIPT_DIR/vk-flip-meter-main — no picker needed.
    Unprivileged: cmake configure, cmake --build, cmake --install into a staging dir.
    Privileged (pkexec, graphical password prompt): copying the two staged files.
    """

    _STEPS = ("configure", "build", "install", "verify")

    # Bundled source path (repo layout: DRSTool/vk-flip-meter-main/)
    _BUNDLED_SRC = find_bundled_dir("vk-flip-meter-main", "CMakeLists.txt")
    _out_buf: str = ""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._proc: Optional[QProcess] = None
        self._phase: str = ""
        self._build_dir: str = ""
        self._prefix_used: str = ""
        self._libdir_used: str = "lib64"

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        header = QLabel(tr("vk_flip_meter — Build & Install"))
        header.setStyleSheet("color:#eceff4; font-size:18px; font-weight:700;")
        layout.addWidget(header)

        desc = QLabel(tr(
            "Source is bundled in the repository at <code>vk-flip-meter-main/</code>.  "
            "Build and <code>cmake --install</code> (into a staging folder) run as a normal user.  "
            "Only copying the layer and its manifest to <code>/usr/local</code> "
            "runs through pkexec with a graphical password prompt."
        ))
        desc.setWordWrap(True)
        desc.setTextFormat(Qt.RichText)
        desc.setStyleSheet("color:#b3bac7; font-size:13px; line-height:140%;")
        layout.addWidget(desc)

        # Source path banner (read-only, bundled)
        src_row = QHBoxLayout()
        src_row.setSpacing(6)
        src_icon = QLabel("📁")
        src_lbl = QLabel(tr("Source:"))
        src_lbl.setStyleSheet("color:#8f9bb0; font-size:12px; font-weight:600;")
        # A pipx / distro path is long: elide it instead of widening the page.
        self._src_path_lbl = ElidedLabel(str(self._BUNDLED_SRC), elide=Qt.ElideMiddle)
        self._src_path_lbl.setStyleSheet(
            "color:#76b900; font-size:12px; font-family:monospace;"
        )
        src_ok = (self._BUNDLED_SRC / "CMakeLists.txt").is_file()
        self._src_status = QLabel(tr("✔ found") if src_ok else tr("✘ not found"))
        self._src_status.setStyleSheet(
            f"color:{'#76b900' if src_ok else '#c04040'}; font-size:12px; font-weight:700;"
        )
        src_row.addWidget(src_icon)
        src_row.addWidget(src_lbl)
        src_row.addWidget(self._src_path_lbl, 1)
        src_row.addWidget(self._src_status)
        layout.addLayout(src_row)

        form = QGridLayout()
        form.setSpacing(8)

        prefix_lbl = QLabel(tr("Install prefix:"))
        prefix_lbl.setStyleSheet("color:#8f9bb0; font-size:12px; font-weight:600;")
        self._prefix_edit = QLineEdit("/usr/local")
        self._prefix_edit.setStyleSheet(FLM_FIELD_SS)
        form.addWidget(prefix_lbl, 0, 0)
        form.addWidget(self._prefix_edit, 0, 1)

        layout.addLayout(form)

        self._native_chk = QCheckBox(
            tr("FLM_NATIVE_BUILD  (-O3 -march=native -mtune=native -flto — specific to this machine, not portable)")
        )
        self._native_chk.setStyleSheet("""
QCheckBox{ color:#dfe3ea; font-size:12px; spacing:8px; }
QCheckBox::indicator{ width:14px; height:14px; border:1px solid #2a313d; border-radius:3px; background:#181c24; }
QCheckBox::indicator:checked{ background:#76b900; border:1px solid #76b900; }
""")
        layout.addWidget(self._native_chk)

        native_warn = QLabel(
            tr("If enabled: the .so is tuned for this computer's CPU and may not run on a different CPU (another machine).")
        )
        native_warn.setWordWrap(True)
        native_warn.setStyleSheet("color:#7b8496; font-size:13px; font-style:italic;")
        layout.addWidget(native_warn)

        btn_row = QHBoxLayout()
        self._build_btn = _tool_btn(tr("Build & Install (pkexec)"), "#76b900", "#76b900", "#0c0e12", bold=True)
        self._build_btn.clicked.connect(self._on_build_clicked)

        self._verify_btn = _tool_btn(tr("Verify Installation"))
        self._verify_btn.clicked.connect(self._on_verify_clicked)

        clear_btn = _tool_btn(tr("Clear Console"))
        clear_btn.clicked.connect(lambda: self._console.clear())

        btn_row.addWidget(self._build_btn)
        btn_row.addWidget(self._verify_btn)
        btn_row.addWidget(clear_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        self._status_lbl = QLabel(tr("Ready."))
        self._status_lbl.setStyleSheet("color:#7b8496; font-size:13px;")
        layout.addWidget(self._status_lbl)

        live_group = QGroupBox(tr("FLM Configuration"))
        live_group.setStyleSheet("""
QGroupBox{ color:#8f9bb0; font-size:12px; font-weight:700;
    border:1px solid #1d222c; border-radius:6px;
    margin-top:8px; padding-top:12px; }
QGroupBox::title{ subcontrol-origin: margin; left:8px; padding:0 4px; }
""")
        live_layout = QGridLayout(live_group)
        live_layout.setSpacing(6)

        conf_lbl = QLabel(tr("Config file:"))
        conf_lbl.setStyleSheet("color:#8f9bb0; font-size:13px; font-weight:600;")
        self._conf_edit = QLineEdit(str(default_flm_conf_path()))
        self._conf_edit.setStyleSheet(FLM_FIELD_SS)
        self._write_conf_btn = _tool_btn(tr("Write .conf"))
        self._write_conf_btn.clicked.connect(self._on_write_conf)
        live_layout.addWidget(conf_lbl, 0, 0)
        live_layout.addWidget(self._conf_edit, 0, 1)
        live_layout.addWidget(self._write_conf_btn, 0, 2)

        live_hint = QLabel(tr(
            "Write the selected FLM settings from Env Vars. This replaces the file. "
            "The default file is shared by all "
            "games that load the layer. For a per-game file, set FLM_CONFIG to "
            "its path at launch. Live settings reload automatically. Capture and "
            "thread settings apply at the next launch."
        ))
        live_hint.setWordWrap(True)
        live_hint.setStyleSheet("color:#7b8496; font-size:13px; font-style:italic;")
        live_layout.addWidget(live_hint, 1, 0, 1, 3)

        layout.addWidget(live_group)

        self._console = QPlainTextEdit()
        self._console.setReadOnly(True)
        self._console.setStyleSheet("""
QPlainTextEdit{
    background:#08090c;
    border:1px solid #1d222c;
    border-radius:6px;
    color:#9be238;
    font-family:monospace;
    font-size:13px;
    padding:6px;
}
""")
        layout.addWidget(self._console, 1)

        self._autocheck_src()

    # ── bundled source check ─────────────────────────────────────────────────

    def _autocheck_src(self):
        """Update the source status banner for the bundled path."""
        src_ok = (self._BUNDLED_SRC / "CMakeLists.txt").is_file()
        self._src_status.setText(tr("✔ found") if src_ok else tr("✘ not found"))
        self._src_status.setStyleSheet(
            f"color:{'#76b900' if src_ok else '#c04040'}; font-size:12px; font-weight:700;"
        )

    # ── console ──────────────────────────────────────────────────────────────

    def _log(self, text: str):
        self._console.appendPlainText(text)
        self._console.verticalScrollBar().setValue(self._console.verticalScrollBar().maximum())

    def _set_busy(self, busy: bool, status: str = ""):
        self._build_btn.setEnabled(not busy)
        self._verify_btn.setEnabled(not busy)
        self._status_lbl.setText(status or (tr("Working...") if busy else tr("Ready.")))

    # ── configuration export ────────────────────────────────────────────

    def _collect_flm_values(self) -> Dict[str, str]:
        """Currently-set FLM_* env vars from the shared Env Vars tab."""
        win = self.window()
        if win and hasattr(win, "_env_widget"):
            return {k: v for k, v in win._env_widget.get_env_dict().items()
                    if k.startswith("FLM_")}
        return {}

    def _on_write_conf(self):
        path_str = self._conf_edit.text().strip()
        if not path_str:
            self._log(tr("ERROR: config file path is empty."))
            return

        values = self._collect_flm_values()
        settings = {key: " ".join(str(values[key]).splitlines())
                    for key in FLM_CONFIG_KEYS if key in values}
        if not settings:
            self._log(tr("Nothing to export — no FLM settings are set on the Env Vars tab."))
            return

        try:
            path = Path(path_str).expanduser()
            lines = ["# vk_flip_meter configuration — written by DRSTool"]
            lines.extend(f"{key}={value}" for key, value in settings.items())
            atomic_write(path, "\n".join(lines) + "\n")
        except (OSError, RuntimeError, ValueError) as e:
            self._log(tr("ERROR: could not write {path}: {error}").format(path=path_str, error=e))
            return

        self._log(tr("Wrote {count} FLM setting(s) to {path}.").format(count=len(settings), path=path.absolute()))
        cfg = values.get("FLM_CONFIG")
        if cfg and Path(cfg).absolute() != path.absolute():
            self._log(tr("FLM_CONFIG on the Env Vars tab points to {path}.").format(path=cfg))
        elif not cfg and path.absolute() != default_flm_conf_path().absolute():
            self._log(tr("For this file, launch the game with FLM_CONFIG={path}.").format(path=path.absolute()))

    # ── build / install pipeline ─────────────────────────────────────────────

    def _on_build_clicked(self):
        src = str(self._BUNDLED_SRC)
        prefix = self._prefix_edit.text().strip() or "/usr/local"

        if not (Path(src) / "CMakeLists.txt").is_file():
            QMessageBox.warning(
                self, tr("Bundled source not found"),
                tr('CMakeLists.txt not found at:\n  {value_1}\n\nMake sure the vk-flip-meter-main/ directory is present next to DRSTool.py (it is part of the DRSTool repository).').format(value_1=src)
            )
            return

        self._prefix_used = prefix
        # Out-of-tree build in the user's cache: the bundled source may be
        # read-only (/usr/share/drstool) and must stay clean when it is not.
        self._build_dir = str(self._prepare_build_dir(Path(src)))
        native = "ON" if self._native_chk.isChecked() else "OFF"
        generator = "Ninja" if shutil.which("ninja") else "Unix Makefiles"

        self._console.clear()
        self._log(tr('==> Source: {value_1}').format(value_1=src))
        self._log(tr('==> Configuring  (generator={value_1}, FLM_NATIVE_BUILD={value_2}, prefix={value_3})').format(value_1=generator,
                     value_2=native,
                     value_3=prefix))
        self._set_busy(True, tr("Configuring (cmake configure)..."))
        self._phase = "configure"

        # FLM_LIB_PATH is injected so the manifest template gets the correct
        # lib64 path; CMake's configure_file handles the manifest (FIX-52/61).
        libdir = detect_libdir()
        self._libdir_used = libdir
        flm_lib_path = f"{prefix}/{libdir}/libvk_flip_meter.so"
        args = [
            "-S", src, "-B", self._build_dir,
            "-DCMAKE_BUILD_TYPE=Release",
            f"-DCMAKE_INSTALL_PREFIX={prefix}",
            f"-DCMAKE_INSTALL_LIBDIR={libdir}",
            f"-DFLM_NATIVE_BUILD={native}",
            f"-DFLM_LIB_PATH={flm_lib_path}",
            "-G", generator,
        ]
        self._run_process("cmake", args, use_pkexec=False)

    @staticmethod
    def _prepare_build_dir(src: Path) -> Path:
        build = user_cache_dir() / "flm-build"
        cache = build / "CMakeCache.txt"
        try:
            if cache.is_file():
                m = re.search(r"^CMAKE_HOME_DIRECTORY:INTERNAL=(.*)$",
                              cache.read_text(errors="replace"), re.M)
                # A cache from a different source path makes cmake refuse to configure.
                if m and Path(m.group(1)) != src:
                    shutil.rmtree(build, ignore_errors=True)
        except OSError:
            pass
        build.mkdir(parents=True, exist_ok=True)
        return build

    def _on_verify_clicked(self):
        self._console.clear()
        self._log(tr("==> vulkaninfo --summary | grep -i flip_meter"))
        self._set_busy(True, tr("Verifying..."))
        self._phase = "verify"
        cmd = "vulkaninfo --summary 2>/dev/null | grep -i flip_meter || echo 'flip_meter not found — check whether the layer is loaded / vulkaninfo is installed.'"
        self._run_process("bash", ["-c", cmd], use_pkexec=False)

    def _run_process(self, program: str, args: List[str], use_pkexec: bool):
        if self._proc is not None and self._proc.state() != QProcess.NotRunning:
            self._log(tr("A step is already running — please wait."))
            return
        self._out_buf = ""
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(lambda p=proc: self._on_output(p))
        proc.finished.connect(self._on_proc_finished)
        # QProcess.finished NEVER fires on FailedToStart (binary not found /
        # not executable) — without this handler a missing cmake, ninja, or
        # pkexec left the whole widget stuck on "Working..." with both
        # buttons disabled until app restart.
        proc.errorOccurred.connect(lambda err, p=proc: self._on_proc_error(err, p))
        self._proc = proc
        if use_pkexec:
            proc.start("pkexec", [program] + args)
        else:
            proc.start(program, args)

    def _on_output(self, proc: QProcess):
        data = bytes(proc.readAllStandardOutput()).decode(errors="replace")
        if data:
            self._out_buf = (self._out_buf + data)[-4000:]
            self._log(data.rstrip("\n"))

    def _on_proc_error(self, error, proc: QProcess):
        if error == QProcess.FailedToStart:
            self._log(tr("ERROR: could not start '{value_1}' — is it installed and in PATH?").format(value_1=proc.program()))
            self._set_busy(False, tr("Error: '{value_1}' failed to start.").format(value_1=proc.program()))
        # Crashed is followed by finished(CrashExit) — handled there.

    def _on_proc_finished(self, exit_code: int, exit_status):
        if exit_status == QProcess.CrashExit:
            self._log(tr("ERROR: step '{value_1}' crashed (killed by a signal).").format(value_1=self._phase))
            self._set_busy(False, tr("Error: step '{value_1}' crashed.").format(value_1=self._phase))
            return
        if exit_code != 0:
            # 126/127 only mean "auth cancelled" when pkexec says so (a missing
            # program exits 127 as well).
            if self._phase == "install" and pkexec_auth_failed(exit_code, self._out_buf):
                self._log(tr("Authorization cancelled/denied — installation aborted (build output kept)."))
                self._set_busy(False, tr("Install cancelled (pkexec authorization)."))
                return
            self._log(tr("ERROR: step '{value_1}' failed (exit code {value_2}).").format(value_1=self._phase,
                         value_2=exit_code))
            self._set_busy(False, tr("Error: step '{value_1}' failed.").format(value_1=self._phase))
            return

        if self._phase == "configure":
            self._log(tr("==> Building..."))
            self._set_busy(True, tr("Building (cmake --build)..."))
            self._phase = "build"
            nproc = str(os.cpu_count() or 4)
            self._run_process("cmake", ["--build", self._build_dir, "-j", nproc], use_pkexec=False)

        elif self._phase == "build":
            # Stage as the user: cmake_install.cmake lives in the user-writable
            # build dir, so root must never execute it. The manifest still gets
            # the FLM_LIB_PATH baked in at configure time (FIX-52/61).
            self._log(tr("==> Staging install files..."))
            self._phase = "stage"
            stage = Path(self._build_dir) / "stage"
            shutil.rmtree(stage, ignore_errors=True)
            self._run_process("cmake", ["-E", "env", f"DESTDIR={stage}", "cmake", "--install", self._build_dir],
                              use_pkexec=False)

        elif self._phase == "stage":
            self._log(tr("==> Requesting pkexec authorization for install (root required)..."))
            self._set_busy(True, tr("Waiting for pkexec password..."))
            self._phase = "install"
            # root only copies the two staged files, through a fixed script.
            stage = Path(self._build_dir) / "stage"
            lib = f"{self._prefix_used}/{self._libdir_used}/libvk_flip_meter.so"
            man = f"{self._prefix_used}/share/vulkan/implicit_layer.d/VkLayer_cpu_flip_meter.json"
            self._run_process("/bin/sh", [
                "-c", 'set -e; install -D -m 0755 -- "$1" "$2"; install -D -m 0644 -- "$3" "$4"', "sh",
                f"{stage}{lib}", lib, f"{stage}{man}", man], use_pkexec=True)

        elif self._phase == "install":
            self._log(tr("==> Installation complete."))
            self._log(tr('    Layer installed to: {value_1}/{value_2}/libvk_flip_meter.so').format(value_1=self._prefix_used,
                         value_2=self._libdir_used))
            self._log(tr("    Manifest: share/vulkan/implicit_layer.d/VkLayer_cpu_flip_meter.json"))
            self._log(tr("    Verify: vulkaninfo --summary | grep -i flip_meter"))
            self._set_busy(False, tr("Installation complete."))

        elif self._phase == "verify":
            self._set_busy(False, tr("Ready."))
