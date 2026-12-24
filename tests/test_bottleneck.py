"""Bottleneck verdicts from synthetic and recorded captures (Qt-free)."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from drstool_core import bottleneck  # noqa: E402
from drstool_core.frametime_csv import load_plot_capture  # noqa: E402

DATA = Path(__file__).resolve().parent / "data" / "mangohud"
COLUMNS = ("fps,frametime,cpu_load,cpu_power,gpu_load,cpu_temp,gpu_temp,gpu_core_clock,gpu_mem_clock,"
           "gpu_vram_used,gpu_power,ram_used,swap_used,process_rss,cpu_mhz,elapsed")
JITTER = (0.0, 2.5, -2.0, 1.5, -2.5, 3.0, -1.0)         # ms: a frame rate nothing holds steady


def uneven(base, count=2400):
    return [base + JITTER[i % len(JITTER)] for i in range(count)]


def capture(frames, load, vram):
    """What the parser makes of a MangoHud log with these values."""
    rows = [f"{1000 / f:.1f},{f},30,60,{gpu},60,70,2700,1300,{mem},250,12,0,8,5000,{i}"
            for i, (f, gpu, mem) in enumerate(zip(frames, load, vram))]
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "game.csv"
        path.write_text("\n".join(["os,cpu,gpu,ram,kernel,driver,cpuscheduler", "Linux,c,g,1,2,3,",
                                   COLUMNS, *rows]) + "\n")
        return load_plot_capture(str(path))


def verdict(frames, load=50.0, vram=6.0, total=16.0, **caps):
    n = len(frames)
    data = capture(frames, load if isinstance(load, list) else [load] * n,
                   vram if isinstance(vram, list) else [vram] * n)
    return bottleneck.analyse_capture(data, vram_total_gib=total, caps=caps)


class VerdictTests(unittest.TestCase):
    def test_gpu_limit(self):
        r = verdict(uneven(14.0), load=98)
        self.assertEqual((r["code"], r["confidence"]), ("gpu", "high"))
        self.assertEqual(r["evidence"]["gpu_load"], 98)
        self.assertEqual(bottleneck.related_setting(r)["kind"], "drs")

    def test_a_flat_but_busy_gpu_is_still_the_limit(self):
        self.assertEqual(verdict([14.0] * 2400, load=99)["code"], "gpu")

    def test_configured_limiter(self):
        r = verdict([1000 / 60] * 1500, load=55, DXVK_FRAME_RATE=60.0)
        self.assertEqual((r["code"], r["confidence"], r["evidence"]["limiter"]), ("limiter", "high", "DXVK_FRAME_RATE"))
        self.assertIn("DXVK_FRAME_RATE", bottleneck.describe(r)[0])

    def test_steady_rate_without_a_known_limit_is_less_certain(self):
        r = verdict([1000 / 120] * 3000, load=55, DXVK_FRAME_RATE=60.0)
        self.assertEqual((r["code"], r["confidence"], r["evidence"]["limiter"]), ("limiter", "medium", ""))
        self.assertIsNone(bottleneck.related_setting(r))

    def test_vram_pressure(self):
        frames, vram = uneven(14.0), [15.6] * 2400
        for i in range(100, 2400, 100):
            frames[i] = 60.0
        r = verdict(frames, load=80, vram=vram)
        self.assertEqual((r["code"], r["confidence"]), ("vram", "high"))
        self.assertEqual(r["evidence"]["stutters_vram_full"], r["evidence"]["stutters"])
        # The same stutters say nothing about VRAM when the capacity is unknown or not reached.
        self.assertEqual(verdict(frames, load=80, vram=vram, total=None)["code"], "gpu-idle")
        self.assertEqual(verdict(frames, load=80, vram=vram, total=24.0)["code"], "gpu-idle")

    def test_full_vram_without_stutter_is_not_pressure(self):
        self.assertEqual(verdict(uneven(14.0), load=98, vram=15.8)["code"], "gpu")

    def test_idle_gpu_does_not_blame_the_cpu(self):
        r = verdict(uneven(14.0), load=60)
        self.assertEqual(r["code"], "gpu-idle")
        self.assertIn("not fully used", bottleneck.describe(r)[0])

    def test_contradicting_or_changing_evidence_is_unclear(self):
        r = verdict([1000 / 60] * 1500, load=99, DXVK_FRAME_RATE=60.0)
        self.assertEqual((r["code"], r["reason"]), ("unclear", "mixed"))
        half = verdict(uneven(14.0), load=[99.0] * 1200 + [40.0] * 1200)
        self.assertEqual((half["code"], half["reason"]), ("unclear", "mixed"))
        self.assertEqual(verdict(uneven(14.0), load=90)["code"], "unclear")

    def test_short_capture_is_unclear(self):
        self.assertEqual(verdict(uneven(14.0, 60), load=99)["reason"], "too-short")

    def test_every_conclusion_names_its_measurements(self):
        for r in (verdict(uneven(14.0), load=98), verdict(uneven(14.0), load=60),
                  verdict([10.0] * 2400, load=50)):
            lines = " ".join(bottleneck.describe(r)[1])
            self.assertIn("GPU load", lines)
            self.assertIn("time windows", lines)


class RecordedCaptureTests(unittest.TestCase):
    def test_sensors_logged_as_zero_are_missing_not_idle(self):
        for name in ("lavapipe-cap60", "lavapipe-cap30", "lavapipe-uncapped"):
            with self.subTest(name):
                data = load_plot_capture(str(DATA / f"{name}.csv"))
                self.assertNotIn("max GPU load %", data["extra"])
                r = bottleneck.analyse_capture(data, vram_total_gib=16, caps={"MANGOHUD_CONFIG": 60})
                self.assertEqual((r["code"], r["reason"]), ("unclear", "no-sensor"))

    def test_recorded_limits_are_recognised_once_the_load_is_known(self):
        for name, fps in (("lavapipe-cap60", 60), ("lavapipe-cap30", 30)):
            with self.subTest(name):
                frames = load_plot_capture(str(DATA / f"{name}.csv"))["ft"]
                r = bottleneck.analyse(frames, [40.0] * len(frames), caps={"MANGOHUD_CONFIG": fps})
                self.assertEqual(r["code"], "limiter")
                self.assertAlmostEqual(r["evidence"]["steady_fps"], fps, delta=1)

    def test_flm_capture_has_no_sensors(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "flm.csv"
            path.write_text("flip_ns,interval_ns,is_fake,is_hitch\n"
                            + "".join(f"{i},16666666,0,0\n" for i in range(600)))
            r = bottleneck.analyse_capture(load_plot_capture(str(path)), caps={"FLM_TARGET_FPS": 60})
        self.assertEqual((r["code"], r["reason"]), ("unclear", "no-sensor"))


class CapTests(unittest.TestCase):
    def test_configured_caps(self):
        caps = bottleneck.configured_caps({
            "env": {"DXVK_FRAME_RATE": "120", "FLM_TARGET_FPS": "90", "FLM_MODE": "off",
                    "DXVK_CONFIG": "dxvk.hud = fps; dxvk.maxFrameRate = 118", "VKD3D_FRAME_RATE": "x",
                    "MANGOHUD_CONFIG": "fps_limit=60,no_display"},
            "gs_on": True, "gs_flags": {"--framerate-limit": "100"}})
        self.assertEqual(caps, {"DXVK_FRAME_RATE": 120, "DXVK_CONFIG": 118, "MANGOHUD_CONFIG": 60,
                                "--framerate-limit": 100})
        self.assertEqual(bottleneck.configured_caps({"env": {"DXVK_FRAME_RATE": "0"}}), {})


if __name__ == "__main__":
    unittest.main()
