"""Probe a real Wayland VkSurfaceKHR in a disposable subprocess.

The probe never creates a logical device, swapchain, or visible window. Its
surface is used to query WSI and is destroyed before the Wayland connection.
"""
import ctypes as c
import json
import sys
from contextlib import ExitStack

Ptr, Uint, Result, Surface = c.c_void_p, c.c_uint32, c.c_int32, c.c_uint64
Str = c.c_char_p
P = c.POINTER
VK_SUCCESS, VK_INCOMPLETE = 0, 5


class ProbeError(Exception):
    pass


class WlInterface(c.Structure):
    _fields_ = [("name", Str), ("version", c.c_int), ("method_count", c.c_int),
                ("methods", Ptr), ("event_count", c.c_int), ("events", Ptr)]


class InstanceInfo(c.Structure):
    _fields_ = [("type", Uint), ("next", Ptr), ("flags", Uint), ("app", Ptr),
                ("layer_count", Uint), ("layers", P(Str)),
                ("extension_count", Uint), ("extensions", P(Str))]


class Extension(c.Structure):
    _fields_ = [("name", c.c_char * 256), ("version", Uint)]


class WaylandSurfaceInfo(c.Structure):
    _fields_ = [("type", Uint), ("next", Ptr), ("flags", Uint), ("display", Ptr), ("surface", Ptr)]


class QueueProperties(c.Structure):
    _fields_ = [("flags", Uint), ("count", Uint), ("timestamp_bits", Uint),
                ("transfer_granularity", Uint * 3)]


class SurfaceFormat(c.Structure):
    _fields_ = [("format", Result), ("color_space", Result)]


# Enum values are defined by Vulkan and VK_EXT_swapchain_colorspace.
FORMATS = {
    0: "VK_FORMAT_UNDEFINED", 37: "VK_FORMAT_R8G8B8A8_UNORM", 43: "VK_FORMAT_R8G8B8A8_SRGB",
    44: "VK_FORMAT_B8G8R8A8_UNORM", 50: "VK_FORMAT_B8G8R8A8_SRGB",
    58: "VK_FORMAT_A2R10G10B10_UNORM_PACK32", 64: "VK_FORMAT_A2B10G10R10_UNORM_PACK32",
    97: "VK_FORMAT_R16G16B16A16_SFLOAT",
}
_COLOR_NAMES = ("SRGB_NONLINEAR_KHR", "DISPLAY_P3_NONLINEAR_EXT", "EXTENDED_SRGB_LINEAR_EXT",
                "DISPLAY_P3_LINEAR_EXT", "DCI_P3_NONLINEAR_EXT", "BT709_LINEAR_EXT",
                "BT709_NONLINEAR_EXT", "BT2020_LINEAR_EXT", "HDR10_ST2084_EXT", "DOLBYVISION_EXT",
                "HDR10_HLG_EXT", "ADOBERGB_LINEAR_EXT", "ADOBERGB_NONLINEAR_EXT",
                "PASS_THROUGH_EXT", "EXTENDED_SRGB_NONLINEAR_EXT")
COLORS = {0: "VK_COLOR_SPACE_" + _COLOR_NAMES[0], 1000213000: "VK_COLOR_SPACE_DISPLAY_NATIVE_AMD",
          **{1000104000 + i: "VK_COLOR_SPACE_" + name for i, name in enumerate(_COLOR_NAMES) if i}}
HDR_COLORS = {1000104002, 1000104008, 1000104009, 1000104010}


def _function(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.restype = result
    fn.argtypes = args
    return fn


def _wayland_display(wl, cleanup):
    connect = _function(wl, "wl_display_connect", Ptr, Str)
    disconnect = _function(wl, "wl_display_disconnect", None, Ptr)
    display = connect(None)
    if not display:
        raise ProbeError("wayland-connection")
    cleanup.callback(disconnect, display)
    return display


def _wayland_surface(wl, display, cleanup):
    marshal = _function(wl, "wl_proxy_marshal_flags", Ptr, Ptr, Uint, P(WlInterface), Uint, Uint)
    version = _function(wl, "wl_proxy_get_version", Uint, Ptr)
    destroy = _function(wl, "wl_proxy_destroy", None, Ptr)
    add_listener = _function(wl, "wl_proxy_add_listener", c.c_int, Ptr, P(Ptr), Ptr)
    roundtrip = _function(wl, "wl_display_roundtrip", c.c_int, Ptr)
    registry_iface = WlInterface.in_dll(wl, "wl_registry_interface")
    compositor_iface = WlInterface.in_dll(wl, "wl_compositor_interface")
    surface_iface = WlInterface.in_dll(wl, "wl_surface_interface")
    registry = marshal(display, 1, c.byref(registry_iface), version(display), 0, Ptr())
    if not registry:
        raise ProbeError("wayland-surface", "wl_display.get_registry")
    compositor = None

    @c.CFUNCTYPE(None, Ptr, Ptr, Uint, Str, Uint)
    def on_global(_data, proxy, name, interface, _version):
        nonlocal compositor
        if interface == b"wl_compositor" and compositor is None:
            compositor = marshal(proxy, 0, c.byref(compositor_iface), 1, 0,
                                 Uint(name), Str(compositor_iface.name), Uint(1), Ptr())

    @c.CFUNCTYPE(None, Ptr, Ptr, Uint)
    def on_remove(_data, _proxy, _name):
        pass

    callbacks = (Ptr * 2)(c.cast(on_global, Ptr), c.cast(on_remove, Ptr))
    # Keep the listener and callbacks alive until the registry proxy is destroyed.
    cleanup.callback(lambda _keepalive: destroy(registry), (callbacks, on_global, on_remove))
    if add_listener(registry, callbacks, None) != 0 or roundtrip(display) < 0 or not compositor:
        raise ProbeError("wayland-surface", "wl_compositor")
    cleanup.callback(destroy, compositor)
    surface = marshal(compositor, 0, c.byref(surface_iface), 1, 0, Ptr())
    if not surface:
        raise ProbeError("wayland-surface", "wl_compositor.create_surface")
    cleanup.callback(destroy, surface)
    return surface


def _check(ret, status, operation):
    if ret != VK_SUCCESS:
        raise ProbeError(status, f"{operation}: VkResult {ret}")


def _enumerate(fn, item, status, *args):
    for _ in range(3):
        count = Uint()
        _check(fn(*args, c.byref(count), None), status, fn.__name__)
        if not count.value:
            return []
        values = (item * count.value)()
        ret = fn(*args, c.byref(count), values)
        if ret != VK_INCOMPLETE:
            _check(ret, status, fn.__name__)
            return values[:count.value]
    raise ProbeError(status, f"{fn.__name__}: VK_INCOMPLETE")


def _selected_physical_device(vk, instance, gpu_index, gpu_name):
    enumerate_devices = _function(vk, "vkEnumeratePhysicalDevices", Result, Ptr, P(Uint), P(Ptr))
    properties = _function(vk, "vkGetPhysicalDeviceProperties", None, Ptr, Ptr)
    devices = _enumerate(enumerate_devices, Ptr, "gpu-unavailable", instance)
    names = []
    for device in devices:
        # VkPhysicalDeviceProperties begins with five uint32 fields followed by
        # deviceName[256]. Reserve aligned storage for the complete output struct.
        storage = (c.c_uint64 * 512)()
        properties(device, storage)
        names.append(c.string_at(c.addressof(storage) + 20, 256).split(b"\0", 1)[0].decode("utf-8", "replace"))
    if not gpu_name and devices:
        return devices[0]
    if 0 <= gpu_index < len(names) and names[gpu_index] == gpu_name:
        return devices[gpu_index]
    matching = [device for device, name in zip(devices, names) if name == gpu_name]
    if len(matching) == 1:
        return matching[0]
    raise ProbeError("gpu-unavailable", gpu_name)


def _probe(gpu_index, gpu_name):
    with ExitStack() as cleanup:
        wl = c.CDLL("libwayland-client.so.0")
        display = _wayland_display(wl, cleanup)
        window = _wayland_surface(wl, display, cleanup)
        vk = c.CDLL("libvulkan.so.1")
        extensions_fn = _function(vk, "vkEnumerateInstanceExtensionProperties", Result, Str, P(Uint), P(Extension))
        extensions = {ext.name for ext in _enumerate(extensions_fn, Extension, "vulkan-instance", None)}
        enabled = [b"VK_KHR_surface", b"VK_KHR_wayland_surface"]
        if any(ext not in extensions for ext in enabled):
            raise ProbeError("vulkan-surface", "VK_KHR_surface / VK_KHR_wayland_surface")
        if b"VK_EXT_swapchain_colorspace" in extensions:
            enabled.append(b"VK_EXT_swapchain_colorspace")
        ext_array = (Str * len(enabled))(*enabled)
        info = InstanceInfo(type=1, extension_count=len(enabled), extensions=ext_array)
        create = _function(vk, "vkCreateInstance", Result, P(InstanceInfo), Ptr, P(Ptr))
        destroy = _function(vk, "vkDestroyInstance", None, Ptr, Ptr)
        instance = Ptr()
        _check(create(c.byref(info), None, c.byref(instance)), "vulkan-instance", "vkCreateInstance")
        cleanup.callback(destroy, instance, None)

        get_proc = _function(vk, "vkGetInstanceProcAddr", Ptr, Ptr, Str)

        def wsi(name, result, *args):
            addr = get_proc(instance, name.encode())
            if not addr:
                raise ProbeError("vulkan-surface", name)
            fn = c.CFUNCTYPE(result, *args)(addr)
            fn.__name__ = name
            return fn

        create_surface = wsi("vkCreateWaylandSurfaceKHR", Result, Ptr, P(WaylandSurfaceInfo), Ptr, P(Surface))
        destroy_surface = wsi("vkDestroySurfaceKHR", None, Ptr, Surface, Ptr)
        surface = Surface()
        surface_info = WaylandSurfaceInfo(type=1000006000, display=display, surface=window)
        _check(create_surface(instance, c.byref(surface_info), None, c.byref(surface)),
               "vulkan-surface", "vkCreateWaylandSurfaceKHR")
        cleanup.callback(destroy_surface, instance, surface, None)

        device = _selected_physical_device(vk, instance, gpu_index, gpu_name)
        queues = _function(vk, "vkGetPhysicalDeviceQueueFamilyProperties", None, Ptr, P(Uint), P(QueueProperties))
        support = wsi("vkGetPhysicalDeviceSurfaceSupportKHR", Result, Ptr, Uint, Surface, P(Uint))
        count = Uint()
        queues(device, c.byref(count), None)
        presenting = []
        for index in range(count.value):
            present = Uint()
            _check(support(device, index, surface, c.byref(present)), "surface-query", support.__name__)
            if present.value:
                presenting.append(index)
        if not presenting:
            return {"status": "no-presentation", "queues": [], "formats": []}
        query_formats = wsi("vkGetPhysicalDeviceSurfaceFormatsKHR", Result, Ptr, Surface, P(Uint), P(SurfaceFormat))
        pairs = _enumerate(query_formats, SurfaceFormat, "surface-query", device, surface)
        return {"status": "hdr" if any(pair.color_space in HDR_COLORS for pair in pairs) else "no-hdr",
                "queues": presenting, "formats": [
                    [FORMATS.get(pair.format, str(pair.format)), COLORS.get(pair.color_space, str(pair.color_space))]
                    for pair in pairs]}


def probe(gpu_index, gpu_name):
    try:
        return _probe(gpu_index, gpu_name)
    except ProbeError as ex:
        status, *detail = ex.args
        return {"status": status, "detail": detail[0] if detail else ""}
    except (OSError, AttributeError) as ex:
        return {"status": "libraries-unavailable", "detail": str(ex)}


if __name__ == "__main__":
    print(json.dumps(probe(int(sys.argv[1]), sys.argv[2])))
