"""Regression checks for the prefix, diagnostics, and tool-manager workflows."""
import hashlib
import io
import json
import os
import tarfile
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from drstool_core import launch_preflight, proc_threads, wayland_probe, winetricks

try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None


class CoreUtilitiesTests(unittest.TestCase):
    def test_lutris_actions_share_the_configured_runner(self):
        with TemporaryDirectory() as td, patch.dict(os.environ, {}, clear=True):
            home = Path(td)
            prefix = home / "prefix"
            (prefix / "drive_c/windows").mkdir(parents=True)
            config = home / ".config/lutris"
            (config / "games").mkdir(parents=True)
            (config / "runners").mkdir()
            (config / "runners/wine.yml").write_text("wine:\n  version: inherited-build\n")
            game_config = config / "games/example.yml"
            game_config.write_text("wine:\n  version: selected-build\n")
            root = home / ".local/share/lutris/runners/wine"
            for build in ("inherited-build", "selected-build"):
                bin_path = root / build / "bin"
                bin_path.mkdir(parents=True)
                for binary in ("wine", "wineserver"):
                    exe = bin_path / binary
                    exe.touch(mode=0o700)
            game = SimpleNamespace(launcher="Lutris", key="lutris:example")
            name, runner, _, _ = winetricks.lutris_runners(game, home)
            self.assertEqual(name, "selected-build")
            self.assertEqual(runner.wine, str(root / name / "bin/wine"))
            with patch.object(winetricks.shutil, "which", return_value="/usr/bin/winetricks"):
                install = winetricks.plan(prefix, ["vcrun2019"], runner=runner)
            winecfg = winetricks.prefix_command(prefix, "winecfg", runner=runner)
            self.assertEqual(install.env, winecfg.env)
            self.assertEqual(install.env["WINESERVER"], runner.wineserver)
            self.assertEqual(winecfg.argv, [runner.wine, "winecfg"])
            game_config.write_text("wine:\n  version: unavailable-build\n")
            name, runner, choices, _ = winetricks.lutris_runners(game, home)
            self.assertEqual(name, "unavailable-build")
            self.assertIsNone(runner)
            self.assertIn("selected-build", dict(choices))

    def test_lutris_proton_plan_pins_one_umu_build_for_both_actions(self):
        runner = winetricks.WineRunner("/tool/files/bin/wine", "/tool/files/bin/wineserver",
                                     "/tool", "/usr/bin/umu-run")
        with TemporaryDirectory() as td:
            prefix = Path(td)
            (prefix / "drive_c/windows").mkdir(parents=True)
            with patch.object(winetricks.shutil, "which", return_value=None):
                install = winetricks.plan(prefix, ["vcrun2019"], runner=runner)
                config = winetricks.prefix_command(prefix, "winecfg", runner=runner)
            self.assertEqual(install.env, config.env)
            self.assertEqual(install.env["PROTONPATH"], "/tool")
            self.assertEqual(install.argv[:2], [runner.umu, "winetricks"])
            self.assertEqual(config.argv, [runner.umu, "winecfg.exe"])

    def test_lutris_proton_in_steam_folder_without_a_steam_install(self):
        # Lutris downloads GE-Proton into $XDG_DATA_HOME/Steam/compatibilitytools.d even when
        # no Steam library (steamapps) exists.
        with TemporaryDirectory() as td, patch.dict(os.environ, {}, clear=True):
            home = Path(td)
            config = home / ".config/lutris"
            (config / "games").mkdir(parents=True)
            (config / "games/example.yml").write_text("wine:\n  version: GE-Proton9-20\n")
            build = home / ".local/share/Steam/compatibilitytools.d/GE-Proton9-20"
            (build / "files/bin").mkdir(parents=True)
            (build / "proton").touch()
            for binary in ("wine", "wineserver"):
                (build / "files/bin" / binary).touch(mode=0o700)
            game = SimpleNamespace(launcher="Lutris", key="lutris:example")
            with patch.object(winetricks.shutil, "which",
                              side_effect=lambda name: "/usr/bin/umu-run" if name == "umu-run" else None):
                name, runner, choices, _ = winetricks.lutris_runners(game, home)
            self.assertEqual(name, "GE-Proton9-20")
            self.assertEqual(runner.proton, str(build))
            self.assertIn("GE-Proton9-20", dict(choices))

    def test_preflight_reports_both_hdr_manifests_and_resolved_library(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            for directory in ("usr-share", "usr-local"):
                folder = root / directory / "vulkan/implicit_layer.d"
                folder.mkdir(parents=True)
                (folder / "hdr.json").write_text(json.dumps({
                    "layer": {"name": "VK_LAYER_hdr_wsi", "library_path": "../libhdr.so"},
                }))
                if directory == "usr-share":
                    (folder.parent / "libhdr.so").touch()
            env = {"HOME": td, "XDG_DATA_DIRS": os.pathsep.join(
                str(root / directory) for directory in ("usr-share", "usr-local")),
                "VK_LAYER_PATH": str(root / "absent"), "VK_ADD_LAYER_PATH": str(root / "ignored")}
            result = launch_preflight.evaluate({}, env_base=env)
            finding = next(f for f in result["findings"] if f["code"] == "layer-manifest-duplicate"
                           and "VK_LAYER_hdr_wsi" in f["message"])
            for directory in ("usr-share", "usr-local"):
                self.assertIn(str(root / directory / "vulkan/implicit_layer.d/hdr.json"), finding["evidence"])
                self.assertIn(str(root / directory / "vulkan/libhdr.so"), finding["evidence"])
            self.assertEqual(finding["severity"], "warn")
            self.assertFalse(any("ignored" in f["evidence"] for f in result["findings"]))

    def test_cpu_samples_ignore_reused_tid_and_reject_reused_pid(self):
        ticks = os.sysconf("SC_CLK_TCK")
        first = (1, 10.0, {11: ("worker", 91, 3), 12: ("old", 92, 4)})
        second = (1, 11.0, {11: ("worker", 91, 3 + ticks), 12: ("new", 93, 9)})
        self.assertEqual(proc_threads.usage(first, second), [(11, "worker", 100.0)])
        with self.assertRaises(ProcessLookupError):
            proc_threads.usage(first, (2, *second[1:]))
        self.assertIn(os.getpid(), proc_threads.snapshot(os.getpid())[2])

    def test_wayland_probe_reports_connection_failure_separately(self):
        with patch.object(wayland_probe, "_probe",
                          side_effect=wayland_probe.ProbeError("wayland-connection")):
            result = wayland_probe.probe(0, "GPU")
        self.assertEqual(result["status"], "wayland-connection")


@unittest.skipUnless(QApplication, "PySide6 required")
class GuiUtilitiesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_switching_gpus_changes_the_device_extensions(self):
        from drstool_gui.diag_panels import SystemInfoWidget
        from drstool_gui.sysinfo import SysInfo, VkGpu

        widget = SystemInfoWidget()
        self.addCleanup(widget.close)
        widget.update_info(SysInfo(probed=True, vk_ok=True,
                                   vk_gpus=[VkGpu(name="iGPU"), VkGpu(name="NVIDIA", exts={"VK_NV_low_latency2"})],
                                   vk_instance_exts={"VK_EXT_swapchain_colorspace"}))
        self.assertIn("✔  VK_NV_low_latency2", widget._text.toPlainText())
        widget._gpu.setCurrentIndex(0)
        self.assertIn("✘  VK_NV_low_latency2", widget._text.toPlainText())
        self.assertIn("✔  VK_EXT_swapchain_colorspace", widget._text.toPlainText())

    def test_vulkan_without_parsed_gpus_is_not_reported_as_unknown(self):
        from drstool_gui.diag_panels import SystemInfoWidget
        from drstool_gui.sysinfo import SysInfo

        widget = SystemInfoWidget()
        self.addCleanup(widget.close)
        widget.update_info(SysInfo(probed=True, vk_ok=True, vk_gpus=[]))
        text = widget._text.toPlainText()
        self.assertIn("no GPU found in the vulkaninfo output", text)
        self.assertNotIn("Vulkan        : unknown", text)

    def test_wayland_probe_process_runs_outside_the_source_tree(self):
        import subprocess
        import sys
        from drstool_gui import diag_panels

        captured = {}
        with patch.object(diag_panels.QProcess, "start",
                          lambda _self, program, args: captured.update(program=program, args=args)):
            dialog = diag_panels.WaylandProbeDialog(0, "GPU")
        self.addCleanup(dialog.close)
        # Same command from a directory where drstool_core is not importable, with an
        # empty PATH so that no Wayland or Vulkan session can be reached.
        with TemporaryDirectory() as td:
            result = subprocess.run([captured["program"], *captured["args"]], cwd=td,
                                    env={"PATH": "", "XDG_RUNTIME_DIR": td},
                                    capture_output=True, text=True, timeout=30)
        self.assertEqual(captured["program"], sys.executable)
        self.assertNotIn("ModuleNotFoundError", result.stderr)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("status", json.loads(result.stdout))

    def test_log_finding_can_open_filtered_and_old_matches(self):
        from drstool_gui.logs import LogViewerWidget

        widget = LogViewerWidget()
        self.addCleanup(widget.close)
        widget._ingest(["earlier context", "VK_ERROR_DEVICE_LOST", "later context"]
                       + ["unrelated"] * widget.MAX_SHOW + ["device lost"])
        widget._render()
        row = next(i for i in range(widget._rules.rowCount())
                   if widget._rules.item(i, 0).text().casefold().find("device lost") >= 0)
        widget._jump_to_rule(row, 0)
        self.assertEqual(widget._view.textCursor().selectedText(), "VK_ERROR_DEVICE_LOST")
        self.assertIn("earlier context", widget._context_lines)
        widget._next_match.click()
        self.assertEqual(widget._view.textCursor().selectedText(), "device lost")
        widget._previous_match.click()
        self.assertIn("later context", widget._context_lines)

    def test_ge_proton_prefers_the_x86_64_archive(self):
        from drstool_gui import tool_manager as tm

        tool = next(t for t in tm.TM_TOOLS if t.id == "ge-proton")
        names = ["GE-Proton11-19-x86_64.tar.gz", "GE-Proton11-19.tar.gz", "GE-Proton11-19-aarch64.tar.gz"]
        for order in (names, names[::-1]):
            rel = {"tag_name": "GE-Proton11-19",
                   "assets": [{"name": n, "browser_download_url": f"https://example.invalid/{n}"} for n in order]}
            self.assertEqual([v.name for v in tm._tm_release_versions(tool, rel)], [names[0]])
        old = {"tag_name": "GE-Proton10-1", "assets": [
            {"name": "GE-Proton10-1.tar.gz", "browser_download_url": "https://example.invalid/old"}]}
        self.assertEqual([v.name for v in tm._tm_release_versions(tool, old)], ["GE-Proton10-1.tar.gz"])

    def test_offline_install_rechecks_digest_and_never_uses_network(self):
        from drstool_gui import tool_manager as tm

        with TemporaryDirectory() as td:
            root = Path(td)
            cache = root / "cache"
            cache.mkdir()
            tool = tm.TMTool("test-wine", "Test Wine", "wine", "", "", "github")
            ver = tm.TMVer("1.0", url="https://example.invalid/tool.tar.gz",
                           name="tool.tar.gz", csum="https://example.invalid/tool.sha512")
            buffer = io.BytesIO()
            with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
                member = tarfile.TarInfo("test-wine/run")
                member.size = 4
                archive.addfile(member, io.BytesIO(b"wine"))
            data = buffer.getvalue()
            checksum = hashlib.sha512(data).hexdigest().encode()
            download = lambda _url, target, *_a: target.write_bytes(data)
            cancel = threading.Event()
            log, prog = lambda *_a: None, lambda *_a: None
            with patch.object(tm, "_tm_cache_dir", return_value=cache):
                first = tm.TMLauncher("custom", "First", root / "first")
                with (patch.object(tm, "_tm_download", side_effect=download),
                      patch.object(tm, "_tm_get", return_value=checksum)):
                    tm.tm_install(tool, ver, first, False, cancel, log, prog, keep_archive=True)
                saved, = tm._tm_saved_versions(tool)
                self.assertEqual(saved.size, len(data))
                self.assertTrue(saved.publisher_verified)
                second = tm.TMLauncher("lutris", "Second", root / "second")
                no_network = AssertionError("offline installation attempted network access")
                with (patch.object(tm, "_tm_get", side_effect=no_network),
                      patch.object(tm, "_tm_download", side_effect=no_network)):
                    result = tm.tm_install(tool, saved.version, second, False, cancel, log, prog, saved=saved)
                    self.assertEqual((result["path"] / "run").read_bytes(), b"wine")
                    saved.path.write_bytes(bytes(len(data)))
                    with self.assertRaisesRegex(RuntimeError, "SHA-512 mismatch"):
                        tm.tm_install(tool, saved.version, second, True, cancel, log, prog, saved=saved)
                    self.assertEqual((result["path"] / "run").read_bytes(), b"wine")
