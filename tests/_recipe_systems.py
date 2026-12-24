"""Sample systems for the built-in recipes; tests/data/recipes_golden.json holds what the recipes
gave on each of them while they were still Python code."""
from drstool_gui.sysinfo import SysInfo, VkGpu

NV, INTEL, AMD = 0x10DE, 0x8086, 0x1002
REFLEX = {"VK_NV_low_latency2"}


def nvidia(name, exts=REFLEX):
    return VkGpu(name, NV, "NVIDIA", set(exts))


def systems() -> dict:
    return {
        "not-probed": SysInfo(),
        "amd": SysInfo(probed=True, vk_ok=True, vk_gpus=[VkGpu("AMD Radeon RX 7800 XT", AMD, "radv", set())],
                       session="wayland", ntsync_dev=True),
        "rtx5080-595-wayland": SysInfo(probed=True, nv_driver="595.58.03", nv_gpus=["NVIDIA GeForce RTX 5080"],
                                       vk_ok=True, vk_gpus=[nvidia("NVIDIA GeForce RTX 5080")], session="wayland",
                                       ntsync_dev=True),
        "rtx4090-590-x11": SysInfo(probed=True, nv_driver="590.48.01", nv_gpus=["NVIDIA GeForce RTX 4090"],
                                   vk_ok=True, vk_gpus=[nvidia("NVIDIA GeForce RTX 4090")], session="x11"),
        "gtx1080-580-wayland": SysInfo(probed=True, nv_driver="580.105.08", nv_gpus=["NVIDIA GeForce GTX 1080"],
                                       vk_ok=True, vk_gpus=[nvidia("NVIDIA GeForce GTX 1080", {"VK_KHR_swapchain"})],
                                       session="wayland", ntsync_dev=True),
        "laptop-rtx3060": SysInfo(probed=True, nv_driver="594.10", nv_gpus=["NVIDIA GeForce RTX 3060 Laptop GPU"],
                                  vk_ok=True, vk_gpus=[VkGpu("Intel(R) Graphics", INTEL, "anv", set()),
                                                       nvidia("NVIDIA GeForce RTX 3060 Laptop GPU")],
                                  session="KDE wayland", ntsync_dev=True),
        "driver-unknown": SysInfo(probed=True, vk_ok=False, session="wayland"),
    }
