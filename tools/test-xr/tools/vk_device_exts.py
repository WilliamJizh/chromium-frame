#!/usr/bin/env python3
"""Read-only: does the physical device offer the queue-family / external-memory
extensions the OpenXR Vulkan context uses? Instance only; no device."""
import ctypes as C, json
vk = C.CDLL('libvulkan.so.1')
class AppInfo(C.Structure): _fields_=[('sType',C.c_int32),('pNext',C.c_void_p),('a',C.c_char_p),('av',C.c_uint32),('e',C.c_char_p),('ev',C.c_uint32),('api',C.c_uint32)]
class InstInfo(C.Structure): _fields_=[('sType',C.c_int32),('pNext',C.c_void_p),('flags',C.c_uint32),('app',C.POINTER(AppInfo)),('lc',C.c_uint32),('l',C.c_void_p),('ec',C.c_uint32),('e',C.c_void_p)]
class ExtProps(C.Structure): _fields_=[('name',C.c_char*256),('spec',C.c_uint32)]
app=AppInfo(0,None,b'vkext',1,b'none',1,(1<<22)|(1<<12)); ci=InstInfo(1,None,0,C.pointer(app),0,None,0,None)
inst=C.c_void_p(); assert vk.vkCreateInstance(C.byref(ci),None,C.byref(inst))==0
n=C.c_uint32(); vk.vkEnumeratePhysicalDevices(inst,C.byref(n),None); devs=(C.c_void_p*n.value)(); vk.vkEnumeratePhysicalDevices(inst,C.byref(n),devs)
pd=C.c_void_p(devs[0]); m=C.c_uint32(); vk.vkEnumerateDeviceExtensionProperties(pd,None,C.byref(m),None)
ex=(ExtProps*m.value)(); vk.vkEnumerateDeviceExtensionProperties(pd,None,C.byref(m),ex)
names={e.name.decode() for e in ex}
want=['VK_EXT_queue_family_foreign','VK_KHR_external_memory_fd','VK_EXT_external_memory_dma_buf','VK_EXT_image_drm_format_modifier','VK_KHR_external_semaphore_fd']
print(json.dumps({w: w in names for w in want}, indent=1))
vk.vkDestroyInstance(inst,None)
