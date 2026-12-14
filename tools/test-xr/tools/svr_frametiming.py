#!/usr/bin/env python3
"""SteamVR compositor frame timing (OpenVR IVRCompositor::GetFrameTimings), read-only.

    svr_frametiming.py <seconds> <out.json>

Connects to the running SteamVR as an OpenVR *background* application (VR_Init with
VRApplication_Background: never starts SteamVR, submits nothing, changes no setting),
reads the compositor's per-frame timing ring every 0.25 s for <seconds>, and writes
one record per compositor frame (fields as in openvr.h Compositor_FrameTiming, times in ms
relative to the frame's vsync, see SteamVR's "Advanced Frame Timing" docs):
  newFrameReadyMs     when the app's frame became ready for the compositor
  clientFrameIntervalMs  time between the app's frames as the compositor saw them
  numFramePresents    times this app frame was shown (>1: reprojected/repeated)
  numMisPresented, numDroppedFrames, reprojectionFlags
  preSubmitGpuMs, postSubmitGpuMs, totalRenderGpuMs (the app's GPU time)
  compositorRenderGpuMs/CpuMs, waitGetPosesCalledMs, submitFrameMs, ...
SIGTERM ends the sampling early and still writes the file.
"""
import ctypes, json, os, signal, sys, time

LIB = '/opt/steamvr/bin/linuxarm64/libopenvr_api.so'
COMPOSITOR = b'FnTable:IVRCompositor_027'


class Pose(ctypes.Structure):
    _fields_ = [('m', ctypes.c_float * 12), ('v', ctypes.c_float * 3), ('w', ctypes.c_float * 3),
                ('result', ctypes.c_int), ('valid', ctypes.c_bool), ('connected', ctypes.c_bool)]


class FrameTiming(ctypes.Structure):
    _fields_ = [('size', ctypes.c_uint32), ('frameIndex', ctypes.c_uint32), ('numFramePresents', ctypes.c_uint32),
                ('numMisPresented', ctypes.c_uint32), ('numDroppedFrames', ctypes.c_uint32),
                ('reprojectionFlags', ctypes.c_uint32), ('systemTimeS', ctypes.c_double)] + \
               [(n, ctypes.c_float) for n in (
                   'preSubmitGpuMs', 'postSubmitGpuMs', 'totalRenderGpuMs', 'compositorRenderGpuMs',
                   'compositorRenderCpuMs', 'compositorIdleCpuMs', 'clientFrameIntervalMs', 'presentCallCpuMs',
                   'waitForPresentCpuMs', 'submitFrameMs', 'waitGetPosesCalledMs', 'newPosesReadyMs',
                   'newFrameReadyMs', 'compositorUpdateStartMs', 'compositorUpdateEndMs', 'compositorRenderStartMs')] + \
               [('hmdPose', Pose), ('numVSyncsReadyForUse', ctypes.c_uint32), ('numVSyncsToFirstView', ctypes.c_uint32)]


FN = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.POINTER(FrameTiming), ctypes.c_uint32)
FN_INDEX = 9  # GetFrameTimings in VR_IVRCompositor_FnTable (openvr_capi.h)


def main():
    secs, out = float(sys.argv[1]), sys.argv[2]
    stop = [False]
    signal.signal(signal.SIGTERM, lambda *_: stop.__setitem__(0, True))
    lib = ctypes.CDLL(LIB)
    lib.VR_InitInternal.restype = ctypes.c_void_p
    lib.VR_InitInternal.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.c_int]
    lib.VR_GetGenericInterface.restype = ctypes.c_void_p
    lib.VR_GetGenericInterface.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]
    err = ctypes.c_int(0)
    lib.VR_InitInternal(ctypes.byref(err), 3)  # VRApplication_Background
    res = {'structSize': ctypes.sizeof(FrameTiming), 'initError': err.value, 'frames': []}
    if err.value == 0:
        try:
            tbl = lib.VR_GetGenericInterface(COMPOSITOR, ctypes.byref(err))
            res['interfaceError'] = err.value
            if tbl:
                fn = FN(ctypes.cast(tbl, ctypes.POINTER(ctypes.c_void_p))[FN_INDEX])
                buf = (FrameTiming * 128)()
                seen = {}
                end = time.time() + secs
                while time.time() < end and not stop[0]:
                    buf[0].size = ctypes.sizeof(FrameTiming)
                    n = fn(buf, 128)
                    for i in range(n):
                        f = buf[i]
                        if f.frameIndex not in seen:
                            seen[f.frameIndex] = {k: (round(getattr(f, k), 3) if isinstance(getattr(f, k), float) else getattr(f, k))
                                                  for k, _ in FrameTiming._fields_ if k not in ('size', 'hmdPose')}
                    time.sleep(0.25)
                res['frames'] = [seen[k] for k in sorted(seen)]
        finally:
            lib.VR_ShutdownInternal()
    with open(out, 'w') as f:
        json.dump(res, f)
    print(f"svr_frametiming: {len(res['frames'])} frames, init {res['initError']}", file=sys.stderr)


if __name__ == '__main__':
    main()
