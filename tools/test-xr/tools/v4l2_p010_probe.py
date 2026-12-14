#!/usr/bin/env python3
"""Decode the first frames of an HEVC Annex B stream on the V4L2 stateful decoder
(iris) into a chosen CAPTURE format and dump one CAPTURE buffer, to learn the real
memory layout (where the UV plane starts) of single-memory-plane P010/NV12.

  python3 tools/v4l2_p010_probe.py <in.hevc (Annex B)> <out.raw> [--fmt P010|NV12] [--frames 3]

Writes <out.raw> (the whole CAPTURE buffer as dequeued, `bytesused` bytes) and
prints one JSON line: out-of-the-box CAPTURE format after the source change, the
format after S_FMT, bytesused, min buffers, frames dequeued. No device settings
change; the session lasts a second. Run it under the device lock:
  flock -w 900 ~/chromium-frame/lock python3 tools/v4l2_p010_probe.py ...
"""
import argparse, ctypes as C, errno, fcntl, json, mmap, os, select, struct, sys, time

# ---- videodev2.h subset (arm64 / LP64) ----
VIDEO_MAX_PLANES = 8
BUF_OUT, BUF_CAP = 10, 9            # V4L2_BUF_TYPE_VIDEO_OUTPUT_MPLANE / CAPTURE_MPLANE
MEM_MMAP = 1
EV_SOURCE_CHANGE = 5
CID_MIN_BUFFERS_FOR_CAPTURE = 0x00980927


def fourcc(s): return struct.unpack('<I', s.encode())[0]
def fourcc_str(v): return struct.pack('<I', v).decode(errors='replace')


class PlanePixFormat(C.Structure):
    _pack_ = 1
    _layout_ = 'ms'
    _fields_ = [('sizeimage', C.c_uint32), ('bytesperline', C.c_uint32), ('reserved', C.c_uint16 * 6)]


class PixFormatMplane(C.Structure):
    _pack_ = 1
    _layout_ = 'ms'
    _fields_ = [('width', C.c_uint32), ('height', C.c_uint32), ('pixelformat', C.c_uint32),
                ('field', C.c_uint32), ('colorspace', C.c_uint32),
                ('plane_fmt', PlanePixFormat * VIDEO_MAX_PLANES), ('num_planes', C.c_uint8),
                ('flags', C.c_uint8), ('ycbcr_enc', C.c_uint8), ('quantization', C.c_uint8),
                ('xfer_func', C.c_uint8), ('reserved', C.c_uint8 * 7)]


class FmtUnion(C.Union):
    _fields_ = [('pix_mp', PixFormatMplane), ('raw', C.c_uint8 * 200), ('_align', C.c_void_p)]


class Format(C.Structure):
    _fields_ = [('type', C.c_uint32), ('fmt', FmtUnion)]


class RequestBuffers(C.Structure):
    _fields_ = [('count', C.c_uint32), ('type', C.c_uint32), ('memory', C.c_uint32),
                ('capabilities', C.c_uint32), ('flags', C.c_uint8), ('reserved', C.c_uint8 * 3)]


class PlaneM(C.Union):
    _fields_ = [('mem_offset', C.c_uint32), ('userptr', C.c_ulong), ('fd', C.c_int32)]


class Plane(C.Structure):
    _fields_ = [('bytesused', C.c_uint32), ('length', C.c_uint32), ('m', PlaneM),
                ('data_offset', C.c_uint32), ('reserved', C.c_uint32 * 11)]


class Timeval(C.Structure):
    _fields_ = [('tv_sec', C.c_long), ('tv_usec', C.c_long)]


class Timecode(C.Structure):
    _fields_ = [('type', C.c_uint32), ('flags', C.c_uint32), ('frames', C.c_uint8), ('seconds', C.c_uint8),
                ('minutes', C.c_uint8), ('hours', C.c_uint8), ('userbits', C.c_uint8 * 4)]


class BufM(C.Union):
    _fields_ = [('offset', C.c_uint32), ('userptr', C.c_ulong), ('planes', C.POINTER(Plane)), ('fd', C.c_int32)]


class Buffer(C.Structure):
    _fields_ = [('index', C.c_uint32), ('type', C.c_uint32), ('bytesused', C.c_uint32), ('flags', C.c_uint32),
                ('field', C.c_uint32), ('timestamp', Timeval), ('timecode', Timecode), ('sequence', C.c_uint32),
                ('memory', C.c_uint32), ('m', BufM), ('length', C.c_uint32), ('reserved2', C.c_uint32),
                ('request_fd', C.c_int32)]


class EventSubscription(C.Structure):
    _fields_ = [('type', C.c_uint32), ('id', C.c_uint32), ('flags', C.c_uint32), ('reserved', C.c_uint32 * 5)]


class Timespec(C.Structure):
    _fields_ = [('tv_sec', C.c_long), ('tv_nsec', C.c_long)]


class EventU(C.Union):
    _fields_ = [('data', C.c_uint8 * 64), ('_align', C.c_int64)]


class Event(C.Structure):
    _fields_ = [('type', C.c_uint32), ('u', EventU), ('pending', C.c_uint32), ('sequence', C.c_uint32),
                ('timestamp', Timespec), ('id', C.c_uint32), ('reserved', C.c_uint32 * 8)]


class Control(C.Structure):
    _fields_ = [('id', C.c_uint32), ('value', C.c_int32)]


def _IOC(d, nr, size): return (d << 30) | (size << 16) | (ord('V') << 8) | nr
def IOWR(nr, t): return _IOC(3, nr, C.sizeof(t))
def IOW(nr, t): return _IOC(1, nr, C.sizeof(t))
def IOR(nr, t): return _IOC(2, nr, C.sizeof(t))


G_FMT, S_FMT = IOWR(4, Format), IOWR(5, Format)
REQBUFS, QUERYBUF = IOWR(8, RequestBuffers), IOWR(9, Buffer)
QBUF, DQBUF = IOWR(15, Buffer), IOWR(17, Buffer)
STREAMON, STREAMOFF = IOW(18, C.c_int), IOW(19, C.c_int)
G_CTRL = IOWR(27, Control)
DQEVENT, SUBSCRIBE_EVENT = IOR(89, Event), IOW(90, EventSubscription)
NAMES_ = dict(G_FMT=G_FMT, S_FMT=S_FMT, REQBUFS=REQBUFS, QUERYBUF=QUERYBUF, QBUF=QBUF, DQBUF=DQBUF,
              STREAMON=STREAMON, STREAMOFF=STREAMOFF, G_CTRL=G_CTRL, DQEVENT=DQEVENT, SUBSCRIBE_EVENT=SUBSCRIBE_EVENT)


NAMES = {}
STEP = ['']


def ioctl(fd, req, arg):
    STEP[0] = NAMES.get(req, hex(req))
    while True:
        try:
            return fcntl.ioctl(fd, req, arg)
        except InterruptedError:
            continue


def access_units(data):
    """Split an HEVC Annex B stream into access units (parameter sets/SEI/AUD start
    a new unit when the current one already has a picture; a VCL NAL with
    first_slice_segment_in_pic_flag starts one too)."""
    starts = []
    i = 0
    while True:
        j = data.find(b'\x00\x00\x01', i)
        if j < 0:
            break
        s = j - 1 if j > 0 and data[j - 1] == 0 else j
        starts.append((s, j + 3))
        i = j + 3
    nals = []
    for k, (s, p) in enumerate(starts):
        e = starts[k + 1][0] if k + 1 < len(starts) else len(data)
        nals.append((s, e, (data[p] >> 1) & 0x3f, data[p + 2] >> 7 if p + 2 < len(data) else 0))
    units, cur, cur_has_vcl = [], [], False
    for s, e, t, first in nals:
        vcl = t < 32
        if cur and cur_has_vcl and ((not vcl and t in (32, 33, 34, 35, 39)) or (vcl and first)):
            units.append(b''.join(data[a:b] for a, b in cur))
            cur, cur_has_vcl = [], False
        cur.append((s, e))
        cur_has_vcl |= vcl
    if cur:
        units.append(b''.join(data[a:b] for a, b in cur))
    return units


def fmt_dict(f):
    p = f.fmt.pix_mp
    return {'fourcc': fourcc_str(p.pixelformat), 'width': p.width, 'height': p.height, 'num_planes': p.num_planes,
            'planes': [{'bytesperline': p.plane_fmt[i].bytesperline, 'sizeimage': p.plane_fmt[i].sizeimage}
                       for i in range(p.num_planes)],
            'colorspace': p.colorspace, 'ycbcr_enc': p.ycbcr_enc, 'quantization': p.quantization, 'xfer_func': p.xfer_func}


def main():
    NAMES.update({v: k for k, v in NAMES_.items()})
    ap = argparse.ArgumentParser()
    ap.add_argument('stream')
    ap.add_argument('out')
    ap.add_argument('--fmt', default='P010')
    ap.add_argument('--frames', type=int, default=3, help='dump the Nth decoded frame')
    ap.add_argument('--device', default='/dev/video-dec0')
    ap.add_argument('--size', default='1920x1080', help='coded size declared on OUTPUT (Chromium declares the real one)')
    a = ap.parse_args()
    units = access_units(open(a.stream, 'rb').read())
    rep = {'accessUnits': len(units), 'requested': a.fmt}
    fd = os.open(a.device, os.O_RDWR | os.O_NONBLOCK)
    maps = []
    try:
        # OUTPUT (bitstream)
        f = Format(type=BUF_OUT)
        ioctl(fd, G_FMT, f)
        f.fmt.pix_mp.pixelformat = fourcc('HEVC')
        f.fmt.pix_mp.width, f.fmt.pix_mp.height = (int(v) for v in a.size.split('x'))
        f.fmt.pix_mp.num_planes = 1
        f.fmt.pix_mp.plane_fmt[0].sizeimage = 16 << 20
        ioctl(fd, S_FMT, f)
        ioctl(fd, SUBSCRIBE_EVENT, EventSubscription(type=EV_SOURCE_CHANGE))
        rb = RequestBuffers(count=4, type=BUF_OUT, memory=MEM_MMAP)
        ioctl(fd, REQBUFS, rb)
        out_bufs = []
        for i in range(rb.count):
            pl = (Plane * 1)()
            b = Buffer(index=i, type=BUF_OUT, memory=MEM_MMAP, length=1)
            b.m.planes = pl
            ioctl(fd, QUERYBUF, b)
            mm = mmap.mmap(fd, pl[0].length, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE, offset=pl[0].m.mem_offset)
            maps.append(mm)
            out_bufs.append((i, mm, pl[0].length))
        free_out = list(range(len(out_bufs)))
        ioctl(fd, STREAMON, C.c_int(BUF_OUT))
        next_unit = 0

        def queue_units():
            nonlocal next_unit
            while free_out and next_unit < len(units):
                i = free_out.pop(0)
                _, mm, length = out_bufs[i]
                u = units[next_unit]
                if len(u) > length:
                    raise RuntimeError(f'access unit {next_unit} ({len(u)} B) larger than OUTPUT buffer ({length} B)')
                mm.seek(0)
                mm.write(u)
                pl = (Plane * 1)()
                pl[0].bytesused = len(u)
                pl[0].length = length
                b = Buffer(index=i, type=BUF_OUT, memory=MEM_MMAP, length=1)
                b.m.planes = pl
                b.timestamp.tv_usec = next_unit
                ioctl(fd, QBUF, b)
                next_unit += 1

        def reclaim_out():
            while True:
                pl = (Plane * 1)()
                b = Buffer(type=BUF_OUT, memory=MEM_MMAP, length=1)
                b.m.planes = pl
                try:
                    ioctl(fd, DQBUF, b)
                except BlockingIOError:
                    return
                free_out.append(b.index)

        STEP[0] = 'initial OUTPUT queueing'
        queue_units()
        # wait for the source change event
        t0 = time.time()
        got_event = False
        while time.time() - t0 < 10 and not got_event:
            r = select.poll()
            r.register(fd, select.POLLPRI | select.POLLOUT)
            for _, ev in r.poll(200):
                if ev & select.POLLPRI:
                    e = Event()
                    try:
                        ioctl(fd, DQEVENT, e)
                        got_event = e.type == EV_SOURCE_CHANGE
                    except BlockingIOError:
                        pass
            reclaim_out()
            queue_units()
        if not got_event:
            raise RuntimeError('no source change event')
        cf = Format(type=BUF_CAP)
        ioctl(fd, G_FMT, cf)
        rep['outOfTheBox'] = fmt_dict(cf)
        cf.fmt.pix_mp.pixelformat = fourcc(a.fmt)
        ioctl(fd, S_FMT, cf)
        cf2 = Format(type=BUF_CAP)
        ioctl(fd, G_FMT, cf2)
        rep['negotiated'] = fmt_dict(cf2)
        ctl = Control(id=CID_MIN_BUFFERS_FOR_CAPTURE)
        try:
            ioctl(fd, G_CTRL, ctl)
            rep['minCaptureBuffers'] = ctl.value
        except OSError:
            ctl.value = 4
        rb = RequestBuffers(count=max(ctl.value, 4) + 1, type=BUF_CAP, memory=MEM_MMAP)
        ioctl(fd, REQBUFS, rb)
        cap_maps = []
        for i in range(rb.count):
            pl = (Plane * 1)()
            b = Buffer(index=i, type=BUF_CAP, memory=MEM_MMAP, length=1)
            b.m.planes = pl
            ioctl(fd, QUERYBUF, b)
            mm = mmap.mmap(fd, pl[0].length, mmap.MAP_SHARED, mmap.PROT_READ, offset=pl[0].m.mem_offset)
            maps.append(mm)
            cap_maps.append((mm, pl[0].length))
            ioctl(fd, QBUF, b)
        rep['captureBufferLength'] = cap_maps[0][1]
        ioctl(fd, STREAMON, C.c_int(BUF_CAP))
        got = 0
        t0 = time.time()
        while got < a.frames and time.time() - t0 < 15:
            reclaim_out()
            queue_units()
            p = select.poll()
            p.register(fd, select.POLLIN | select.POLLPRI)
            p.poll(200)
            pl = (Plane * 1)()
            b = Buffer(type=BUF_CAP, memory=MEM_MMAP, length=1)
            b.m.planes = pl
            try:
                ioctl(fd, DQBUF, b)
            except BlockingIOError:
                continue
            STEP[0] = 'capture loop'
            used = pl[0].bytesused
            if used <= pl[0].data_offset:
                ioctl(fd, QBUF, b)
                continue
            got += 1
            if got == a.frames:
                mm, _ = cap_maps[b.index]
                mm.seek(0)
                with open(a.out, 'wb') as o:
                    o.write(mm.read(used))
                rep.update({'dumpedFrame': got, 'bytesused': used, 'dataOffset': pl[0].data_offset,
                            'flags': hex(b.flags), 'sequence': b.sequence})
            else:
                pl[0].bytesused = 0
                ioctl(fd, QBUF, b)
        rep['framesDequeued'] = got
        for t in (BUF_CAP, BUF_OUT):
            try:
                ioctl(fd, STREAMOFF, C.c_int(t))
            except OSError:
                pass
    except Exception as e:  # noqa: BLE001
        rep['error'] = f'{type(e).__name__}: {e} (last ioctl {STEP[0]})'
    finally:
        for m in maps:
            try:
                m.close()
            except Exception:  # noqa: BLE001
                pass
        os.close(fd)
    print(json.dumps(rep))
    return 0 if 'error' not in rep and rep.get('framesDequeued') else 1


if __name__ == '__main__':
    sys.exit(main())
