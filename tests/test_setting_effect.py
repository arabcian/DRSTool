"""drstool_core.setting_effect: one result per setting (no Qt needed)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from drstool_core import driver_advisor, setting_effect as se  # noqa: E402
from drstool_core.setting_effect import effect  # noqa: E402


class EffectTests(unittest.TestCase):
    def status(self, key, env, section="Env", **kw):
        e = effect(section, key, env, **kw)
        return e and e.status

    def test_no_rule_no_result(self):
        self.assertIsNone(effect("Env", "MY_OWN_VARIABLE", {"MY_OWN_VARIABLE": "1"}))
        self.assertIsNone(effect("Env", "FLM_MODE", {}))                 # not set
        self.assertIsNone(effect("Gamescope", "-W", {"-W": "1"}))

    def test_missing_requirement_can_be_added(self):
        e = effect("Env", "FLM_MODE", {"FLM_MODE": "auto"})
        self.assertEqual((e.status, e.missing, e.blocked), (se.INACTIVE, [("ENABLE_LAYER_cpu_flip_meter", "1")], True))
        self.assertTrue(e.evidence)
        self.assertEqual(effect("Env", "DXVK_NVAPI_LOG_PATH", {"DXVK_NVAPI_LOG_PATH": "/x", "DXVK_NVAPI_LOG_LEVEL": "none"}).missing,
                         [("DXVK_NVAPI_LOG_LEVEL", "info")])

    def test_drs_needs_nvapi(self):
        def drs(env):
            return self.status("0x10E41DF3", env, "DRS")
        self.assertEqual(drs({}), se.NO_OBSTACLE)
        self.assertEqual(drs({"PROTON_DISABLE_NVAPI": "1"}), se.OVERRIDDEN)
        self.assertEqual(drs({"PROTON_DISABLE_NVAPI": "0"}), se.NO_OBSTACLE)
        self.assertEqual(drs({"PROTON_DISABLE_NVAPI": "1", "PROTON_FORCE_NVAPI": "1"}), se.UNKNOWN)
        self.assertEqual(drs({"DXVK_ENABLE_NVAPI": "0"}), se.UNKNOWN)     # depends on the build: no claim
        self.assertEqual(drs({"DXVK_ENABLE_NVAPI": "1"}), se.NO_OBSTACLE)

    def test_switches_that_work_by_being_off(self):
        env = {"__GL_SHADER_DISK_CACHE_SIZE": "1"}
        self.assertEqual(self.status("__GL_SHADER_DISK_CACHE_SIZE", env), se.NO_OBSTACLE)      # on by default
        self.assertEqual(self.status("__GL_SHADER_DISK_CACHE_SIZE", {**env, "__GL_SHADER_DISK_CACHE": "0"}), se.OVERRIDDEN)
        self.assertEqual(self.status("WINEESYNC", {"WINEESYNC": "1", "WINEFSYNC": "1"}), se.UNKNOWN)

    def test_probe_and_driver_notes_are_merged(self):
        env = {"NVPRESENT_ENABLE_SMOOTH_MOTION": "1", "PROTON_ENABLE_WAYLAND": "1", "DXVK_NVAPI_VKREFLEX": "1"}
        notes = driver_advisor.evaluate("610.43.02", env)
        e = effect("Env", "NVPRESENT_ENABLE_SMOOTH_MOTION", env, notes=notes)
        self.assertEqual(e.status, se.NOTE)
        self.assertEqual(len(e.reasons), 2)                              # the rule's condition and the note
        e = effect("Env", "DXVK_NVAPI_VKREFLEX", {**env, "DISABLE_DXVK_NVAPI_VKREFLEX": "1"}, notes=notes, unavailable="no GPU")
        self.assertEqual((e.status, e.reasons[0], len(e.reasons)), (se.UNSUPPORTED, "no GPU", 3))
        drs = {"0x10e41e04": "0x1"}
        notes = driver_advisor.evaluate("610.43.02", {}, drs)
        self.assertEqual(self.status("0x10e41e04", {}, "DRS", notes=notes), se.NOTE)
        self.assertEqual(self.status("0x10e41df3", {}, "DRS", notes=notes), se.NO_OBSTACLE)

    def test_text_is_translated_before_it_is_joined(self):
        e = effect("Env", "WINE_FULLSCREEN_FSR_MODE", {"WINE_FULLSCREEN_FSR_MODE": "quality"}, tr=lambda s: s.upper().replace("{NAME}", "{name}"))
        self.assertEqual(e.reasons, ["IT NEEDS WINE_FULLSCREEN_FSR"])


if __name__ == "__main__":
    unittest.main()
