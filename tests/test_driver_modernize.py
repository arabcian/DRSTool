"""Driver notes, outdated-setting steps and the what's-new list. No Qt required."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from drstool_core import catalog, driver_advisor, modernize  # noqa: E402
from drstool_core.i18n import translate  # noqa: E402


class DriverAdvisorTests(unittest.TestCase):
    def ids(self, driver, env=None, drs=None, **kw):
        return [n["id"] for n in driver_advisor.evaluate(driver, env, drs, **kw)]

    def test_version_boundaries(self):
        env = {"VKD3D_CONFIG": "dxr;descriptor_heap"}
        self.assertEqual(self.ids("590.48.01", env), [])
        self.assertEqual(self.ids("595.58.03", env), ["heap-hang"])
        self.assertEqual(self.ids("610.57.04", env), ["heap-crash"])
        self.assertEqual(self.ids("620.70.06", env), [])
        self.assertEqual(self.ids("615.71.08", {"NVPRESENT_ENABLE_SMOOTH_MOTION": "1"}), ["smooth-motion-hang"])
        self.assertEqual(self.ids("615.71.09", {"NVPRESENT_ENABLE_SMOOTH_MOTION": "1"}), [])

    def test_only_settings_that_are_in_use_count(self):
        self.assertEqual(self.ids("590.1", {"__VK_ENABLE_DEVICE_GROUPS": "0"}), [])
        self.assertEqual(self.ids("610.57.04", {}, {"0x10e41e04": "0x1"}), ["nr-override"])
        self.assertEqual(self.ids("610.57.04", {}, {"0x10E41E04": "0x0", "junk": "x"}), [])
        self.assertEqual(self.ids("610.57.04", {"DXVK_NVAPI_VKREFLEX": "1"}), [])       # needs Wayland too
        self.assertEqual(self.ids("610.57.04", {"DXVK_NVAPI_VKREFLEX": "1", "PROTON_ENABLE_WAYLAND": "1"}),
                         ["wayland-reflex"])

    def test_general_notes_are_opt_in_and_unknown_versions_say_nothing(self):
        self.assertEqual(self.ids("590.48.01"), [])
        self.assertIn("vkd3d-recommended", self.ids("590.48.01", general=True))
        self.assertEqual(self.ids("620.85.02", general=True), [])
        for bad in ("", "nouveau", "24.3.1"):
            self.assertEqual(self.ids(bad, general=True), [])

    def test_installed_driver_reads_the_kernel_module_version(self):
        with tempfile.TemporaryDirectory() as td:
            proc = Path(td) / "version"
            self.assertEqual(driver_advisor.installed_driver(proc), "")
            proc.write_text("NVRM version: NVIDIA UNIX Open Kernel Module for x86_64  615.71.09  Release Build\n"
                            "GCC version:  gcc version 15.2.1\n")
            self.assertEqual(driver_advisor.installed_driver(proc), "615.71.09")


class ModernizeTests(unittest.TestCase):
    def run_steps(self, env):
        todo = modernize.steps(env)
        result = modernize.apply(env, todo)
        self.assertEqual(modernize.steps(result), [], "a second pass finds nothing left to do")
        return [s["code"] for s in todo], result

    def test_current_settings_are_left_alone(self):
        env = {"DXVK_CONFIG": "dxvk.maxFrameRate = 60", "VKD3D_CONFIG": "dxr;fault", "PROTON_LOG": "1"}
        self.assertEqual(self.run_steps(env), ([], env))

    def test_steps_that_touch_the_same_variable_build_on_each_other(self):
        codes, env = self.run_steps({
            "DXVK_FRAME_RATE": "117", "DXVK_CONFIG": "d3d8.batching = True; dxvk.disableNvLowLatency2 = True"})
        self.assertEqual(codes, ["old-dxvk-keys", "old-dxvk-ll2", "old-frame-rate"])
        self.assertEqual(env, {"DXVK_CONFIG": "dxvk.enableNvLowLatency2 = False; dxvk.maxFrameRate = 117"})
        codes, env = self.run_steps({"PROTON_VKD3D_HEAP": "0", "VKD3D_CONFIG": "descriptor_heap,dxr"})
        self.assertEqual(env, {"VKD3D_CONFIG": "dxr,no_descriptor_heap"})

    def test_an_emptied_variable_is_removed(self):
        self.assertEqual(self.run_steps({"VKD3D_CONFIG": "descriptor_heap"})[1], {})
        self.assertEqual(self.run_steps({"DXVK_CONFIG": "d3d8.batching = True"})[1], {})

    def test_an_existing_limit_wins_over_the_old_variable(self):
        _, env = self.run_steps({"DXVK_FRAME_RATE": "60", "DXVK_CONFIG": "dxvk.maxFrameRate = 90"})
        self.assertEqual(env, {"DXVK_CONFIG": "dxvk.maxFrameRate = 90"})

    def test_settings_a_chosen_fork_still_reads_stay(self):
        for fork in ("PROTON_DXVK_LOWLATENCY", "PROTON_DXVK_SAREK"):
            env = {fork: "1", "DXVK_FRAME_RATE": "60", "DXVK_CONFIG": "dxvk.disableNvLowLatency2 = True"}
            self.assertEqual(self.run_steps(env), ([], env))

    def test_replaced_proton_switches(self):
        self.assertEqual(self.run_steps({"PROTON_FSR4_RDNA3_UPGRADE": "1", "PROTON_DXVK_LLASYNC": "1"})[1],
                         {"PROTON_FSR4_UPGRADE": "1", "PROTON_DXVK_LOWLATENCY": "1"})


class WhatsNewTests(unittest.TestCase):
    def test_every_listed_name_is_in_the_catalog(self):
        names = {v.name for group in catalog.env_var_groups().values() for v in group}
        for release in catalog.whats_new():
            self.assertLessEqual(set(release["env"]), names)
            self.assertLessEqual(set(release["dxvk_config"]), {k[0] for k in catalog.dxvk_config_keys()})
            self.assertLessEqual(set(release["drs"]), {s.id for s in catalog.drs_settings()})

    def test_messages_have_turkish_text(self):
        texts = [n["msg"] for n in driver_advisor.notes()]
        texts += [t for r in catalog.whats_new() for t in r["changed"]]
        texts += [s["reason"] for env in (
            {"PROTON_DXVK_LLASYNC": "1", "PROTON_FSR4_RDNA3_UPGRADE": "1", "PROTON_VKD3D_HEAP": "1",
             "VKD3D_CONFIG": "descriptor_heap"},
            {"DXVK_FRAME_RATE": "60", "DXVK_CONFIG": "d3d8.batching = True; dxvk.disableNvLowLatency2 = True"},
        ) for s in modernize.steps(env)]
        for text in texts:
            self.assertNotEqual(translate(text, "tr"), text)


if __name__ == "__main__":
    unittest.main()
