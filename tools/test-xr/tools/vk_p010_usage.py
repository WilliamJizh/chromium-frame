#!/usr/bin/env python3
"""Read-only Vulkan query: format features and DMA-BUF import support (DRM modifier
LINEAR) of P010/NV12 for usage sets. Creates only a VkInstance; no device, no image."""
import ctypes as C, json, sys
vk = C.CDLL('libvulkan.so.1')
VkResult = C.c_int32
class AppInfo(C.Structure): _fields_=[('sType',C.c_int32),('pNext',C.c_void_p),('pApplicationName',C.c_char_p),('applicationVersion',C.c_uint32),('pEngineName',C.c_char_p),('engineVersion',C.c_uint32),('apiVersion',C.c_uint32)]
class InstInfo(C.Structure): _fields_=[('sType',C.c_int32),('pNext',C.c_void_p),('flags',C.c_uint32),('pApplicationInfo',C.POINTER(AppInfo)),('enabledLayerCount',C.c_uint32),('ppEnabledLayerNames',C.c_void_p),('enabledExtensionCount',C.c_uint32),('ppEnabledExtensionNames',C.c_void_p)]
class FmtProps(C.Structure): _fields_=[('linear',C.c_uint32),('optimal',C.c_uint32),('buffer',C.c_uint32)]
class FmtProps2(C.Structure): _fields_=[('sType',C.c_int32),('pNext',C.c_void_p),('p',FmtProps)]
class ModProps(C.Structure): _fields_=[('modifier',C.c_uint64),('planeCount',C.c_uint32),('features',C.c_uint32)]
class ModList(C.Structure): _fields_=[('sType',C.c_int32),('pNext',C.c_void_p),('count',C.c_uint32),('p',C.POINTER(ModProps))]
class ImgInfo2(C.Structure): _fields_=[('sType',C.c_int32),('pNext',C.c_void_p),('format',C.c_int32),('type',C.c_int32),('tiling',C.c_int32),('usage',C.c_uint32),('flags',C.c_uint32)]
class ExtInfo(C.Structure): _fields_=[('sType',C.c_int32),('pNext',C.c_void_p),('handleType',C.c_uint32)]
class ModInfo(C.Structure): _fields_=[('sType',C.c_int32),('pNext',C.c_void_p),('modifier',C.c_uint64),('sharingMode',C.c_uint32),('qfiCount',C.c_uint32),('qfi',C.c_void_p)]
class Extent(C.Structure): _fields_=[('w',C.c_uint32),('h',C.c_uint32),('d',C.c_uint32)]
class ImgProps(C.Structure): _fields_=[('maxExtent',Extent),('maxMip',C.c_uint32),('maxLayers',C.c_uint32),('samples',C.c_uint32),('maxSize',C.c_uint64)]
class ExtMemProps(C.Structure): _fields_=[('features',C.c_uint32),('exportFrom',C.c_uint32),('compatible',C.c_uint32)]
class ExtImgProps(C.Structure): _fields_=[('sType',C.c_int32),('pNext',C.c_void_p),('p',ExtMemProps)]
class ImgProps2(C.Structure): _fields_=[('sType',C.c_int32),('pNext',C.c_void_p),('p',ImgProps)]
app=AppInfo(0,None,b'vkp010',1,b'none',1,(1<<22)|(1<<12)) # 1.1
ci=InstInfo(1,None,0,C.pointer(app),0,None,0,None)
inst=C.c_void_p(); r=vk.vkCreateInstance(C.byref(ci),None,C.byref(inst)); assert r==0,r
n=C.c_uint32(); vk.vkEnumeratePhysicalDevices(inst,C.byref(n),None); devs=(C.c_void_p*n.value)(); vk.vkEnumeratePhysicalDevices(inst,C.byref(n),devs)
pd=C.c_void_p(devs[0])
FEAT={0x1:'SAMPLED',0x2:'STORAGE',0x80:'COLOR_ATT',0x100:'COLOR_ATT_BLEND',0x400:'BLIT_SRC',0x800:'BLIT_DST',0x1000:'FILTER_LINEAR',0x4000:'TRANSFER_SRC',0x8000:'TRANSFER_DST',0x20000:'MIDPOINT_CHROMA',0x40000:'YCBCR_LINEAR_FILTER',0x80000:'YCBCR_SEP_FILTER',0x100000:'YCBCR_EXPLICIT',0x200000:'YCBCR_EXPLICIT_FORCE',0x400000:'DISJOINT',0x800000:'COSITED_CHROMA'}
names=lambda f:[v for k,v in FEAT.items() if f&k]
USAGE={'SAMPLED':0x4,'TRANSFER_SRC':0x1,'TRANSFER_DST':0x2,'COLOR_ATTACHMENT':0x10}
out={}
for fname,fmt in (('P010 G10X6_B10X6R10X6_2PLANE_420_UNORM_3PACK16',1000156013),('NV12 G8_B8R8_2PLANE_420_UNORM',1000156003)):
    ml=ModList(1000158000,None,0,None); fp=FmtProps2(1000059002,C.cast(C.pointer(ml),C.c_void_p))
    vk.vkGetPhysicalDeviceFormatProperties2(pd,fmt,C.byref(fp))
    mods=(ModProps*ml.count)(); ml.p=mods; vk.vkGetPhysicalDeviceFormatProperties2(pd,fmt,C.byref(fp))
    rec={'linearTilingFeatures':names(fp.p.linear),'optimalTilingFeatures':names(fp.p.optimal),
         'drmModifiers':[{'modifier':hex(m.modifier),'planes':m.planeCount,'features':names(m.features)} for m in mods],'import':{}}
    for label,u in (('SAMPLED',['SAMPLED']),('SAMPLED|TRANSFER_SRC',['SAMPLED','TRANSFER_SRC']),
                    ('SAMPLED|TRANSFER_SRC|TRANSFER_DST',['SAMPLED','TRANSFER_SRC','TRANSFER_DST']),
                    ('chromium x11: COLOR_ATTACHMENT|SAMPLED|TRANSFER_SRC|TRANSFER_DST',['COLOR_ATTACHMENT','SAMPLED','TRANSFER_SRC','TRANSFER_DST'])):
        usage=sum(USAGE[x] for x in u)
        mi=ModInfo(1000158002,None,0,0,0,None)
        ei=ExtInfo(1000071000,C.cast(C.pointer(mi),C.c_void_p),0x200)
        ii=ImgInfo2(1000059004,C.cast(C.pointer(ei),C.c_void_p),fmt,1,1000158000,usage,0)
        ep=ExtImgProps(1000071001,None); ip=ImgProps2(1000059003,C.cast(C.pointer(ep),C.c_void_p))
        r=vk.vkGetPhysicalDeviceImageFormatProperties2(pd,C.byref(ii),C.byref(ip))
        rec['import'][label]={'result':r,'importable':bool(ep.p.features&0x4) if r==0 else None,
                              'maxExtent':[ip.p.maxExtent.w,ip.p.maxExtent.h] if r==0 else None}
    out[fname]=rec
vk.vkDestroyInstance(inst,None)
print(json.dumps(out,indent=1))
