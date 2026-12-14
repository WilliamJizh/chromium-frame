#!/usr/bin/env python3
"""Load a Vulkan driver the way Chromium's GPU process does and say whether it
works: vkCreateInstance, the physical devices, a logical device with one
graphics queue on the first of them (destroyed again), then vkDestroyInstance. The driver is chosen by the caller's environment
(VK_DRIVER_FILES). Prints `ok <api version> <device name>` and exits 0, or
prints why not and exits 1. No dependency beyond Python's ctypes.

  vulkan-probe.py [<libvulkan.so.1 to load>]
"""
import ctypes
import sys


class AppInfo(ctypes.Structure):
    _fields_ = [('sType', ctypes.c_uint32), ('pNext', ctypes.c_void_p),
                ('pApplicationName', ctypes.c_char_p), ('applicationVersion', ctypes.c_uint32),
                ('pEngineName', ctypes.c_char_p), ('engineVersion', ctypes.c_uint32),
                ('apiVersion', ctypes.c_uint32)]


class InstanceInfo(ctypes.Structure):
    _fields_ = [('sType', ctypes.c_uint32), ('pNext', ctypes.c_void_p), ('flags', ctypes.c_uint32),
                ('pApplicationInfo', ctypes.POINTER(AppInfo)),
                ('enabledLayerCount', ctypes.c_uint32), ('ppEnabledLayerNames', ctypes.c_void_p),
                ('enabledExtensionCount', ctypes.c_uint32), ('ppEnabledExtensionNames', ctypes.c_void_p)]


class QueueInfo(ctypes.Structure):
    _fields_ = [('sType', ctypes.c_uint32), ('pNext', ctypes.c_void_p), ('flags', ctypes.c_uint32),
                ('queueFamilyIndex', ctypes.c_uint32), ('queueCount', ctypes.c_uint32),
                ('pQueuePriorities', ctypes.POINTER(ctypes.c_float))]


class DeviceInfo(ctypes.Structure):
    _fields_ = [('sType', ctypes.c_uint32), ('pNext', ctypes.c_void_p), ('flags', ctypes.c_uint32),
                ('queueCreateInfoCount', ctypes.c_uint32), ('pQueueCreateInfos', ctypes.POINTER(QueueInfo)),
                ('enabledLayerCount', ctypes.c_uint32), ('ppEnabledLayerNames', ctypes.c_void_p),
                ('enabledExtensionCount', ctypes.c_uint32), ('ppEnabledExtensionNames', ctypes.c_void_p),
                ('pEnabledFeatures', ctypes.c_void_p)]


class QueueFamily(ctypes.Structure):  # VkQueueFamilyProperties
    _fields_ = [('queueFlags', ctypes.c_uint32), ('queueCount', ctypes.c_uint32),
                ('timestampValidBits', ctypes.c_uint32), ('granularity', ctypes.c_uint32 * 3)]


def version(v):
    return f'{v >> 22 & 0x7f}.{v >> 12 & 0x3ff}.{v & 0xfff}'


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else 'libvulkan.so.1'
    try:
        vk = ctypes.CDLL(path)
    except OSError as e:
        print(f'cannot load the Vulkan loader {path}: {e}')
        return 1
    app = AppInfo(0, None, b'chromium-frame-probe', 1, b'none', 0, (1 << 22) | (1 << 12))  # 1.1
    info = InstanceInfo(1, None, 0, ctypes.pointer(app), 0, None, 0, None)
    inst = ctypes.c_void_p()
    r = vk.vkCreateInstance(ctypes.byref(info), None, ctypes.byref(inst))
    if r != 0:
        print(f'vkCreateInstance failed: VkResult {r}')
        return 1
    try:
        n = ctypes.c_uint32(0)
        r = vk.vkEnumeratePhysicalDevices(inst, ctypes.byref(n), None)
        if r != 0 or n.value == 0:
            print(f'no physical device (VkResult {r}, count {n.value})')
            return 1
        devs = (ctypes.c_void_p * n.value)()
        r = vk.vkEnumeratePhysicalDevices(inst, ctypes.byref(n), devs)
        if r != 0 or n.value == 0 or not devs[0]:
            print(f'physical devices not listed (VkResult {r}, count {n.value})')
            return 1
        phys = ctypes.c_void_p(devs[0])
        # VkPhysicalDeviceProperties: apiVersion, driverVersion, vendorID,
        # deviceID, deviceType (uint32 each), then deviceName[256].
        props = ctypes.create_string_buffer(2048)
        vk.vkGetPhysicalDeviceProperties(phys, props)
        api = int.from_bytes(props.raw[0:4], 'little')
        name = props.raw[20:276].split(b'\0', 1)[0].decode(errors='replace')
        nq = ctypes.c_uint32(0)
        vk.vkGetPhysicalDeviceQueueFamilyProperties(phys, ctypes.byref(nq), None)
        fams = (QueueFamily * nq.value)()
        vk.vkGetPhysicalDeviceQueueFamilyProperties(phys, ctypes.byref(nq), fams)
        gfx = next((i for i in range(nq.value) if fams[i].queueFlags & 1 and fams[i].queueCount), None)
        if gfx is None:
            print(f'{name}: no graphics queue family')
            return 1
        prio = ctypes.c_float(1.0)
        q = QueueInfo(2, None, 0, gfx, 1, ctypes.pointer(prio))
        dinfo = DeviceInfo(3, None, 0, 1, ctypes.pointer(q), 0, None, 0, None, None)
        dev = ctypes.c_void_p()
        r = vk.vkCreateDevice(phys, ctypes.byref(dinfo), None, ctypes.byref(dev))
        if r != 0 or not dev:
            print(f'{name}: vkCreateDevice failed: VkResult {r}')
            return 1
        vk.vkDestroyDevice(dev, None)
        print(f'ok {version(api)} {name}')
        return 0
    finally:
        vk.vkDestroyInstance(inst, None)


if __name__ == '__main__':
    sys.exit(main())
