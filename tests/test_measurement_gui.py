"""Offscreen checks of the measurement features: bottleneck verdict, telemetry and display detection."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import _home  # noqa: E402,F401
from PySide6.QtWidgets import QApplication  # noqa: E402

from drstool_gui import frametime, sysinfo  # noqa: E402

APP = QApplication.instance() or QApplication([])


class BottleneckTests(unittest.TestCase):
    def test_verdict_under_the_graph_links_to_the_limiter(self):
        widget = frametime.FrametimeWidget()
        self.addCleanup(widget.deleteLater)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "game.csv"
            path.write_text("fps,frametime,gpu_load,gpu_vram_used\n" + "60,16.67,50,6\n" * 1500)
            widget.load_file(0, str(path), {"DXVK_FRAME_RATE": 60.0})
            self.assertTrue(widget._capture_loader.wait(5000))
            APP.processEvents()
        text = widget._verdict.text()
        self.assertFalse(widget._verdict.isHidden())
        self.assertIn('href="env:DXVK_FRAME_RATE"', text)
        self.assertIn("50%", text)
        window = mock.Mock()
        with mock.patch.object(widget, "window", return_value=window):
            widget._verdict.linkActivated.emit("env:DXVK_FRAME_RATE")
        window.navigate_to.assert_called_once_with({"kind": "env", "key": "DXVK_FRAME_RATE"})
        widget._clear_capture(0)
        self.assertTrue(widget._verdict.isHidden())


class VramCapacityTests(unittest.TestCase):
    def probe(self, output):
        with mock.patch.object(sysinfo.shutil, "which", side_effect=lambda t: t if t == "nvidia-smi" else None), \
                mock.patch.object(sysinfo, "_run", return_value=output):
            return sysinfo.probe_system()

    def test_capacity_from_nvidia_smi(self):
        info = self.probe("595.58.03, NVIDIA GeForce RTX 4080, 16376\n")
        self.assertEqual(info.nv_gpus, ["NVIDIA GeForce RTX 4080"])
        self.assertAlmostEqual(info.vram_total_gib, 16, delta=0.02)

    def test_unknown_or_different_capacities_give_none(self):
        self.assertIsNone(self.probe("595.58.03, NVIDIA A, [N/A]\n").vram_total_gib)
        self.assertIsNone(self.probe("595.58.03, NVIDIA A, 8192\n595.58.03, NVIDIA B, 16376\n").vram_total_gib)
        self.assertIsNone(self.probe("").vram_total_gib)


class TelemetryTests(unittest.TestCase):
    def test_session_tile_rows_and_event_lines(self):
        from drstool_gui.game_card_sessions import sample_lines, telemetry_rows
        rows = telemetry_rows({"telemetry": {"status": "ok", "gpus": [
            {"gpu": 0, "samples": 100, "temp_max_c": 87.0, "power_max_w": 320.0,
             "reasons": {"sw-thermal": 40, "idle": 10}}]}})
        self.assertIn("87 °C", rows[0][1])
        self.assertIn("40%", rows[1][1])
        self.assertEqual(telemetry_rows({}), [])
        self.assertEqual(len(telemetry_rows({"telemetry": {"status": "unavailable"}})), 1)
        samples = [{"time": 100.0 + i, "gpu": 0, "temp_c": 70.0, "power_w": None, "gpu_clock_mhz": 2500.0,
                    "vram_used_mib": 5000.0, "reasons": ["hw-thermal"] if i == 30 else []} for i in range(61)]
        lines = sample_lines(samples, 130.0)
        self.assertLess(len(lines), 25)
        self.assertTrue(any("overheating" in line and " ? " in line for line in lines))

    def test_record_without_a_card_keeps_the_exit_code(self):
        from drstool_gui import cli
        with mock.patch.object(cli, "SettingsManager") as manager, \
                mock.patch("drstool_core.gpu_telemetry.LIBRARY", "none"):
            manager.return_value.get_profiles.return_value = {"P": {}}
            rc = cli._record_cli(["P", "--game-key", "custom:telemetry", "--telemetry", "--", "sh", "-c", "exit 5"])
        self.assertEqual(rc, 5)
        from drstool_core.session_recorder import SessionStore
        self.assertEqual(SessionStore().recent(game_key="custom:telemetry")[0]["telemetry"]["status"], "unavailable")


class DisplayTests(unittest.TestCase):
    def displays(self, count=1):
        from drstool_core import display_info
        raw = (Path(__file__).parent / "data" / "edid" / "samsung-odyssey-g8-hdmi.bin").read_bytes()
        edid = display_info.parse_edid(raw)
        return display_info.combine([{"connector": f"DP-{i + 1}", "edid": edid} for i in range(count)],
                                    [{"connector": "DP-1", "width": 3840, "height": 2160, "refresh_hz": 239.99}])

    def test_system_page_lists_displays_with_their_sources(self):
        from drstool_gui.diag_panels import display_lines
        text = "\n".join(display_lines(self.displays()))
        for part in ("DP-1 · Odyssey G8", "3840×2160  (desktop)", "239.99 Hz  (desktop)", "48–120 Hz  (EDID)", "1015 nit"):
            self.assertIn(part, text)


if __name__ == "__main__":
    unittest.main()
