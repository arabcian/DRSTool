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


if __name__ == "__main__":
    unittest.main()
