#!/usr/bin/env python3
"""Read-only: which formats Mesa's GBM accepts per usage, for every /dev/dri node."""
import ctypes, os, glob
g = ctypes.CDLL("libgbm.so.1")
g.gbm_create_device.restype = ctypes.c_void_p
g.gbm_create_device.argtypes = [ctypes.c_int]
g.gbm_device_is_format_supported.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
g.gbm_device_get_backend_name.restype = ctypes.c_char_p
g.gbm_device_get_backend_name.argtypes = [ctypes.c_void_p]
def fcc(s): return ord(s[0]) | ord(s[1])<<8 | ord(s[2])<<16 | ord(s[3])<<24
fmts = {"NV12":"NV12","P010":"P010","AR24":"AR24","XR24":"XR24","AB24":"AB24"}
flags = {"SCANOUT":1,"RENDERING":4,"TEXTURING":1<<5,"LINEAR":1<<4}
for node in sorted(glob.glob("/dev/dri/*")):
    try: fd = os.open(node, os.O_RDWR)
    except Exception as e: print(node, e); continue
    d = g.gbm_create_device(fd)
    if not d: print(node, "no gbm"); continue
    print(node, g.gbm_device_get_backend_name(d).decode())
    for n,f in fmts.items():
        print("  ", n, {k: g.gbm_device_is_format_supported(d, fcc(f), v) for k,v in flags.items()})
