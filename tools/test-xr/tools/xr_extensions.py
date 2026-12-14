#!/usr/bin/env python3
"""List the OpenXR instance extensions the active runtime (SteamVR) offers.

Uses SteamVR's own libopenxr_loader.so through ctypes; creates no instance and
no session, so it does not disturb a running VR app.
  python3 tools/xr_extensions.py [--loader /opt/steamvr/bin/linuxarm64/libopenxr_loader.so]
"""
import argparse, ctypes, json, os


class XrExtensionProperties(ctypes.Structure):
    _fields_ = [('type', ctypes.c_int), ('next', ctypes.c_void_p),
                ('extensionName', ctypes.c_char * 128), ('extensionVersion', ctypes.c_uint32)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--loader', default='/opt/steamvr/bin/linuxarm64/libopenxr_loader.so')
    a = ap.parse_args()
    lib = ctypes.CDLL(a.loader)
    fn = lib.xrEnumerateInstanceExtensionProperties
    fn.argtypes = [ctypes.c_char_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(XrExtensionProperties)]
    fn.restype = ctypes.c_int
    n = ctypes.c_uint32(0)
    r = fn(None, 0, ctypes.byref(n), None)
    if r != 0:
        print(json.dumps({'error': f'xrEnumerateInstanceExtensionProperties -> {r}'}))
        return
    arr = (XrExtensionProperties * n.value)()
    for e in arr:
        e.type = 2  # XR_TYPE_EXTENSION_PROPERTIES
    r = fn(None, n.value, ctypes.byref(n), arr)
    exts = sorted((e.extensionName.decode(), e.extensionVersion) for e in arr[:n.value])
    runtime = os.path.expanduser('~/.config/openxr/1/active_runtime.json')
    print(json.dumps({'result': r, 'runtimeManifest': open(runtime).read() if os.path.exists(runtime) else None,
                      'extensions': exts}, indent=1))


if __name__ == '__main__':
    main()
