"""Display detection from EDIDs of real displays and kscreen-doctor output (Qt-free)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from drstool_core import display_info as di  # noqa: E402

DATA = Path(__file__).resolve().parent / "data" / "edid"


def edid(name):
    return (DATA / f"{name}.bin").read_bytes()


def kscreen(*outputs):
    """What `kscreen-doctor --json` prints (libkscreen's ConfigSerializer)."""
    return json.dumps({"outputs": [
        {"id": i, "name": name, "connected": True, "enabled": True, "currentModeId": "2", "vrrPolicy": 2, "hdr": True,
         "modes": [{"id": "1", "name": "a", "size": {"width": 1920, "height": 1080}, "refreshRate": 60.0},
                   {"id": "2", "name": "b", "size": {"width": w, "height": h}, "refreshRate": hz}], **more}
        for i, (name, w, h, hz, more) in enumerate(outputs, 1)]})


class FakeDrm:
    def __init__(self, test, **connectors):
        tmp = tempfile.TemporaryDirectory()
        test.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name, (status, raw) in connectors.items():
            folder = self.root / name.replace("_", "-")
            folder.mkdir()
            (folder / "status").write_text(status + "\n")
            if raw is not None:
                (folder / "edid").write_bytes(raw)
        (self.root / "version").write_text("drm")


def runner(text="", code=0, error=None):
    def run(command, **_kw):
        if error:
            raise error
        return subprocess.CompletedProcess(command, code, text, "")
    return run


class EdidTests(unittest.TestCase):
    """Expected values were checked with edid-decode."""

    def test_real_displays(self):
        for name, expected in {
                "asus-pg279qm-dp": ("ROG PG279QM", 2560, 1440, 239.97, 1, 240, True, 446),
                "lg-tv-hdmi": ("LG TV SSCR2", 3840, 2160, 120.0, 40, 120, True, None),
                "samsung-odyssey-g8-hdmi": ("Odyssey G8", 3840, 2160, 120.0, 48, 120, True, 1015),
                "laptop-auo-90hz": (None, 2560, 1600, 90.0, 40, 90, None, None),
                "asus-vp228-60hz": ("ASUS VP228", 1920, 1080, 60.0, None, None, None, None)}.items():
            with self.subTest(name):
                e = di.parse_edid(edid(name))
                self.assertEqual(tuple(e.get(k) for k in ("name", "width", "height", "refresh_max_hz", "vrr_min",
                                                          "vrr_max", "hdr", "hdr_max_nits")), expected)

    def test_fixtures_carry_no_serial_number(self):
        for path in DATA.glob("*.bin"):
            raw = path.read_bytes()
            self.assertEqual(raw[12:17], bytes(5), path.name)

    def test_displayid_adaptive_sync(self):
        base = bytearray(edid("asus-vp228-60hz")[:128])
        base[126], base[127] = 1, 0
        base[127] = -sum(base) & 0xFF
        block = bytes([0x2B, 0, 6, 1, 0, 48, 0x67, 1, 0])
        ext = bytearray(128)
        ext[:5] = bytes([0x70, 0x20, len(block), 2, 0])
        ext[5:5 + len(block)] = block
        ext[127] = -sum(ext) & 0xFF
        e = di.parse_edid(bytes(base + ext))
        self.assertEqual((e["vrr_min"], e["vrr_max"]), (48, 360))

    def test_damaged_input_gives_nothing_and_never_raises(self):
        good = edid("samsung-odyssey-g8-hdmi")
        for raw in (b"", b"\0" * 128, good[:100], bytes([good[0] ^ 1]) + good[1:], good[:60] + b"\xff" + good[61:]):
            self.assertEqual(di.parse_edid(raw), {})
        self.assertEqual(di.parse_edid(good[:128])["width"], 3840)       # extensions cut off
        for name in ("samsung-odyssey-g8-hdmi", "asus-pg279qm-dp"):      # valid checksums around broken content
            raw = edid(name)
            for at in range(8, len(raw)):
                if at % 128 == 127:
                    continue
                for value in (0, 0x7F, 0xFF):
                    bad = bytearray(raw)
                    bad[at] = value
                    end = at // 128 * 128
                    bad[end + 127] = -sum(bad[end:end + 127]) & 0xFF
                    di.parse_edid(bytes(bad))


class DetectTests(unittest.TestCase):
    def test_desktop_mode_wins_and_every_value_names_its_source(self):
        drm = FakeDrm(self, card1_DP_1=("connected", edid("samsung-odyssey-g8-hdmi")), card1_DP_2=("disconnected", b""))
        [d] = di.detect(drm.root, runner(kscreen(("DP-1", 3840, 2160, 239.99, {}))))
        self.assertEqual((d["connector"], d["refresh_hz"], d["hdr_on"], d["vrr_policy"]), ("DP-1", 239.99, True, "automatic"))
        self.assertEqual({k: d["source"][k] for k in ("refresh_hz", "vrr_max", "hdr")},
                         {"refresh_hz": "desktop", "vrr_max": "edid", "hdr": "edid"})
        self.assertEqual(di.refresh(d), (239.99, "desktop"))
        self.assertEqual(di.title(d), "DP-1 · Odyssey G8")

    def test_without_a_desktop_tool_the_edid_is_used(self):
        drm = FakeDrm(self, card0_eDP_1=("connected", edid("laptop-auo-90hz")))
        for run in (runner(error=OSError()), runner("no json"), runner(error=subprocess.TimeoutExpired("x", 5))):
            [d] = di.detect(drm.root, run)
            self.assertIsNone(d["refresh_hz"])
            self.assertEqual(di.refresh(d), (90.0, "edid"))
            self.assertEqual(d["source"]["hdr"], "unknown")

    def test_an_unreadable_edid_leaves_values_unknown(self):
        drm = FakeDrm(self, card1_DP_1=("connected", b""), card1_HDMI_A_1=("connected", None))
        found = di.detect(drm.root, runner())
        self.assertEqual([d["connector"] for d in found], ["DP-1", "HDMI-A-1"])
        for d in found:
            self.assertTrue(all(d[f] is None and d["source"][f] == "unknown" for f in di.FIELDS))
            self.assertEqual(di.refresh(d), (None, "unknown"))
            self.assertIsNone(di.suggested_cap(d))

    def test_outputs_named_differently(self):
        drm = FakeDrm(self, card0_DP_1=("connected", edid("asus-pg279qm-dp")))
        [d] = di.detect(drm.root, runner(kscreen(("DP-0", 2560, 1440, 240.0, {}))))
        self.assertEqual((d["connector"], d["name"], d["refresh_hz"]), ("DP-1", "ROG PG279QM", 240.0))
        found = di.detect(drm.root, runner(kscreen(("DP-0", 2560, 1440, 240.0, {}), ("DP-2", 1920, 1080, 60.0, {}))))
        self.assertEqual([d["connector"] for d in found], ["DP-1", "DP-0", "DP-2"])       # not guessed

    def test_disabled_outputs_are_left_out(self):
        text = kscreen(("DP-1", 1, 1, 60.0, {"enabled": False}), ("DP-2", 1920, 1080, 60.0, {"connected": False}))
        self.assertEqual(di.parse_kscreen(text), [])

    def test_several_displays_have_to_be_named(self):
        drm = FakeDrm(self, card1_DP_1=("connected", edid("asus-pg279qm-dp")),
                      card1_HDMI_A_1=("connected", edid("lg-tv-hdmi")))
        found = di.detect(drm.root, runner())
        with self.assertRaisesRegex(ValueError, "DP-1 · ROG PG279QM, HDMI-A-1"):
            di.choose(found)
        self.assertEqual(di.choose(found, "hdmi-a-1")["name"], "LG TV SSCR2")
        self.assertEqual(di.choose(found, "ROG PG279QM")["connector"], "DP-1")
        with self.assertRaises(ValueError):
            di.choose(found, "DP-9")
        with self.assertRaises(ValueError):
            di.choose([])
        self.assertEqual(di.choose(found[:1])["connector"], "DP-1")

    def test_suggested_cap(self):
        drm = FakeDrm(self, card1_DP_1=("connected", edid("asus-pg279qm-dp")), card1_DP_2=("connected", edid("asus-vp228-60hz")))
        vrr, fixed = di.detect(drm.root, runner())
        self.assertEqual(di.suggested_cap(vrr), 223)
        self.assertIsNone(di.suggested_cap(fixed))

    def test_cap_needs_a_real_range(self):
        nan = float("nan")
        for hz, low, high in ((0, 48, 120), (144, 120, 48), (144, nan, 144), (nan, 48, 144), (50, 50, 120)):
            self.assertIsNone(di.cap_below_refresh(hz, low, high), (hz, low, high))
        self.assertEqual(di.cap_below_refresh(240, 48, 120), 116)

    def test_cap_changes_the_limits_a_profile_has(self):
        from drstool_core.pacing_advisor import cap_changes
        self.assertEqual(cap_changes({"FLM_TARGET_FPS": "60", "DXVK_FRAME_RATE": "0"}, 116), {"FLM_TARGET_FPS": "116"})
        self.assertEqual(cap_changes({"DXVK_CONFIG": "dxvk.maxFrameRate = 60; dxgi.syncInterval = 0"}, 116),
                         {"DXVK_CONFIG": "dxgi.syncInterval = 0; dxvk.maxFrameRate = 116"})
        self.assertEqual(cap_changes({"DXVK_CONFIG": "dxgi.syncInterval = 0"}, 116),
                         {"DXVK_CONFIG": "dxgi.syncInterval = 0; dxvk.maxFrameRate = 116", "VKD3D_FRAME_RATE": "116"})


if __name__ == "__main__":
    unittest.main()
