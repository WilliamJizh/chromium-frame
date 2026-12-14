#!/usr/bin/env python3
"""Read-only Vulkan query: blit/filter features of the 8-bit swapchain formats
(B8G8R8A8/R8G8B8A8, SRGB and UNORM) in LINEAR, optimal and each DRM modifier
tiling. Creates only a VkInstance; no device, no image. For 0022 (blit support)."""
import ctypes as C, json
vk = C.CDLL('libvulkan.so.1')
class AppInfo(C.Structure): _fields_=[('sType',C.c_int32),('pNext',C.c_void_p),('pApplicationName',C.c_char_p),('applicationVersion',C.c_uint32),('pEngineName',C.c_char_p),('engineVersion',C.c_uint32),('apiVersion',C.c_uint32)]
class InstInfo(C.Structure): _fields_=[('sType',C.c_int32),('pNext',C.c_void_p),('flags',C.c_uint32),('pApplicationInfo',C.POINTER(AppInfo)),('enabledLayerCount',C.c_uint32),('ppEnabledLayerNames',C.c_void_p),('enabledExtensionCount',C.c_uint32),('ppEnabledExtensionNames',C.c_void_p)]
class FmtProps(C.Structure): _fields_=[('linear',C.c_uint32),('optimal',C.c_uint32),('buffer',C.c_uint32)]
class FmtProps2(C.Structure): _fields_=[('sType',C.c_int32),('pNext',C.c_void_p),('p',FmtProps)]
class ModProps(C.Structure): _fields_=[('modifier',C.c_uint64),('planeCount',C.c_uint32),('features',C.c_uint32)]
class ModList(C.Structure): _fields_=[('sType',C.c_int32),('pNext',C.c_void_p),('count',C.c_uint32),('p',C.POINTER(ModProps))]
app=AppInfo(0,None,b'vkblit',1,b'none',1,(1<<22)|(1<<12))
ci=InstInfo(1,None,0,C.pointer(app),0,None,0,None)
inst=C.c_void_p(); r=vk.vkCreateInstance(C.byref(ci),None,C.byref(inst)); assert r==0,r
n=C.c_uint32(); vk.vkEnumeratePhysicalDevices(inst,C.byref(n),None); devs=(C.c_void_p*n.value)(); vk.vkEnumeratePhysicalDevices(inst,C.byref(n),devs)
pd=C.c_void_p(devs[0])
FEAT={0x1:'SAMPLED',0x80:'COLOR_ATT',0x400:'BLIT_SRC',0x800:'BLIT_DST',0x1000:'FILTER_LINEAR',0x4000:'TRANSFER_SRC',0x8000:'TRANSFER_DST'}
names=lambda f:[v for k,v in FEAT.items() if f&k]
out={}
for fname,fmt in (('B8G8R8A8_SRGB',50),('B8G8R8A8_UNORM',44),('R8G8B8A8_SRGB',43),('R8G8B8A8_UNORM',37)):
    ml=ModList(1000158000,None,0,None); fp=FmtProps2(1000059002,C.cast(C.pointer(ml),C.c_void_p))
    vk.vkGetPhysicalDeviceFormatProperties2(pd,fmt,C.byref(fp))
    mods=(ModProps*ml.count)(); ml.p=mods; vk.vkGetPhysicalDeviceFormatProperties2(pd,fmt,C.byref(fp))
    out[fname]={'linear':names(fp.p.linear),'optimal':names(fp.p.optimal),
                'drmModifiers':[{'modifier':hex(m.modifier),'planes':m.planeCount,'features':names(m.features)} for m in mods]}
vk.vkDestroyInstance(inst,None)
print(json.dumps(out,indent=1))
