#!/usr/bin/env python3
"""V4L2 stateful decoder drain probe (no browser): replays, with raw ioctls on
one decoder session, what Chromium's V4L2StatefulVideoDecoder does at an MSE
rendition change, and prints the result of every V4L2_DEC_CMD_STOP/START.

  python3 drain_probe.py --codec h264|hevc A.annexb B.annexb [--scenario S]

Scenario (default `reinit`):
  reinit     stream A, STOP, LAST, START, then re-initialise like
             Initialize(): STREAMOFF OUTPUT and CAPTURE, free both queues,
             S_FMT/REQBUFS/STREAMON OUTPUT, stream B, CAPTURE set up again at
             B's source change, then STOP at B's end (the failing STOP).
  nostart    like reinit, without the START after A's LAST.
  interrupt  STOP during stream A, re-initialise before its LAST arrives
             (a seek during the flush), then B and its STOP.
  restart    like reinit, but CAPTURE is not freed: only OUTPUT is streamed
             off and on (no CAPTURE STREAMOFF).
  close      like reinit, but A's session is closed and B runs on a new fd
             (what patch 0040 does). --cycles N repeats A/B N times, each on
             a new session opened right after the drained one was closed.

Prints one JSON object: per step the ioctl, its errno and timing, the frames
decoded per stream and whether B stalled. Needs the device lock (it opens the
decoder); a run lasts a few seconds. Stdlib only.
"""
import argparse, ctypes as C, errno, fcntl, json, mmap, os, select, struct, sys, time

VIDEO_MAX_PLANES = 8
BUF_OUT, BUF_CAP = 10, 9
MEM_MMAP = 1
EV_SOURCE_CHANGE = 5
CID_MIN_BUFFERS_FOR_CAPTURE = 0x00980927
FLAG_LAST = 0x00100000
DEC_CMD_START, DEC_CMD_STOP = 0, 1


def fourcc(s): return struct.unpack('<I', s.encode())[0]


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


class DecoderCmdRaw(C.Structure):
    _fields_ = [('cmd', C.c_uint32), ('flags', C.c_uint32), ('raw', C.c_uint32 * 16)]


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
DECODER_CMD = IOWR(96, DecoderCmdRaw)


def ioctl(fd, req, arg):
    while True:
        try:
            return fcntl.ioctl(fd, req, arg)
        except InterruptedError:
            continue


def nal_starts(data):
    out, i = [], 0
    while True:
        j = data.find(b'\x00\x00\x01', i)
        if j < 0:
            return out
        out.append((j - 1 if j > 0 and data[j - 1] == 0 else j, j + 3))
        i = j + 3


def access_units(data, codec):
    """Annex B -> access units (a parameter set/SEI/AUD, or a slice that
    starts a picture, opens a new unit once the current one has a slice)."""
    st = nal_starts(data)
    nals = []
    for k, (s, p) in enumerate(st):
        e = st[k + 1][0] if k + 1 < len(st) else len(data)
        if codec == 'hevc':
            t = (data[p] >> 1) & 0x3f
            vcl, first = t < 32, (data[p + 2] >> 7) if p + 2 < e else 0
            starts_unit = t in (32, 33, 34, 35, 39)
        else:
            t = data[p] & 0x1f
            vcl, first = t in (1, 5), (data[p + 1] >> 7) if p + 1 < e else 0
            starts_unit = t in (6, 7, 8, 9)
        nals.append((s, e, vcl, first, starts_unit))
    units, cur, has_vcl = [], [], False
    for s, e, vcl, first, starts_unit in nals:
        if cur and has_vcl and ((not vcl and starts_unit) or (vcl and first)):
            units.append(b''.join(data[a:b] for a, b in cur))
            cur, has_vcl = [], False
        cur.append((s, e))
        has_vcl |= vcl
    if cur:
        units.append(b''.join(data[a:b] for a, b in cur))
    return units


class Session:
    def __init__(self, dev, codec, log):
        self.fd = os.open(dev, os.O_RDWR | os.O_NONBLOCK)
        self.codec, self.log = codec, log
        self.out_maps, self.cap_maps, self.free_out = [], [], []
        self.t0 = time.monotonic()

    def step(self, name, fn, *a, quiet=False):
        t = time.monotonic()
        try:
            r = fn(*a)
            err = 0
        except OSError as e:
            r, err = None, e.errno
        if not quiet or err:
            self.log.append({'t': round(t - self.t0, 4), 'step': name,
                             'errno': errno.errorcode.get(err, err) if err else 0})
        return r, err

    def cmd(self, c):
        return self.step('STOP' if c == DEC_CMD_STOP else 'START', ioctl, self.fd, DECODER_CMD, DecoderCmdRaw(cmd=c))[1]

    def setup_output(self, w, h):
        f = Format(type=BUF_OUT)
        ioctl(self.fd, G_FMT, f)
        f.fmt.pix_mp.pixelformat = fourcc('HEVC' if self.codec == 'hevc' else 'H264')
        f.fmt.pix_mp.width, f.fmt.pix_mp.height = w, h
        f.fmt.pix_mp.num_planes = 1
        f.fmt.pix_mp.plane_fmt[0].sizeimage = 2 << 20
        _, e = self.step(f'S_FMT OUTPUT {w}x{h}', ioctl, self.fd, S_FMT, f)
        if e:
            return e
        rb = RequestBuffers(count=16 if self.codec == 'h264' else 8, type=BUF_OUT, memory=MEM_MMAP)
        _, e = self.step('REQBUFS OUTPUT', ioctl, self.fd, REQBUFS, rb)
        if e:
            return e
        self.out_maps = []
        for i in range(rb.count):
            pl = (Plane * 1)()
            b = Buffer(index=i, type=BUF_OUT, memory=MEM_MMAP, length=1)
            b.m.planes = pl
            ioctl(self.fd, QUERYBUF, b)
            self.out_maps.append((mmap.mmap(self.fd, pl[0].length, mmap.MAP_SHARED,
                                            mmap.PROT_READ | mmap.PROT_WRITE, offset=pl[0].m.mem_offset),
                                  pl[0].length))
        self.free_out = list(range(rb.count))
        return self.step('STREAMON OUTPUT', ioctl, self.fd, STREAMON, C.c_int(BUF_OUT))[1]

    def queue_unit(self, unit, ts):
        i = self.free_out.pop(0)
        mm, length = self.out_maps[i]
        mm.seek(0)
        mm.write(unit)
        pl = (Plane * 1)()
        pl[0].bytesused, pl[0].length = len(unit), length
        b = Buffer(index=i, type=BUF_OUT, memory=MEM_MMAP, length=1)
        b.m.planes = pl
        b.timestamp.tv_sec, b.timestamp.tv_usec = 1 + ts // 1000000, ts % 1000000
        ioctl(self.fd, QBUF, b)

    def reclaim_out(self):
        while True:
            pl = (Plane * 1)()
            b = Buffer(type=BUF_OUT, memory=MEM_MMAP, length=1)
            b.m.planes = pl
            try:
                ioctl(self.fd, DQBUF, b)
            except BlockingIOError:
                return
            except OSError as e:
                self.log.append({'step': 'DQBUF OUTPUT', 'errno': errno.errorcode.get(e.errno, e.errno)})
                return
            self.free_out.append(b.index)

    def events(self):
        n = 0
        while True:
            e = Event()
            try:
                ioctl(self.fd, DQEVENT, e)
            except (BlockingIOError, OSError):
                return n
            if e.type == EV_SOURCE_CHANGE:
                n += 1

    def setup_capture(self):
        cf = Format(type=BUF_CAP)
        ioctl(self.fd, G_FMT, cf)
        ctl = Control(id=CID_MIN_BUFFERS_FOR_CAPTURE)
        try:
            ioctl(self.fd, G_CTRL, ctl)
        except OSError:
            ctl.value = 4
        rb = RequestBuffers(count=max(ctl.value, 4) + 2, type=BUF_CAP, memory=MEM_MMAP)
        _, e = self.step(f'REQBUFS CAPTURE {cf.fmt.pix_mp.width}x{cf.fmt.pix_mp.height}', ioctl, self.fd, REQBUFS, rb)
        if e:
            return e
        self.cap_maps = []
        for i in range(rb.count):
            pl = (Plane * 1)()
            b = Buffer(index=i, type=BUF_CAP, memory=MEM_MMAP, length=1)
            b.m.planes = pl
            ioctl(self.fd, QUERYBUF, b)
            ioctl(self.fd, QBUF, b)
        return self.step('STREAMON CAPTURE', ioctl, self.fd, STREAMON, C.c_int(BUF_CAP))[1]

    def dq_capture(self):
        """Dequeues CAPTURE buffers, requeues them; returns (pictures, last)."""
        pics, last = 0, False
        while True:
            pl = (Plane * 1)()
            b = Buffer(type=BUF_CAP, memory=MEM_MMAP, length=1)
            b.m.planes = pl
            try:
                ioctl(self.fd, DQBUF, b)
            except BlockingIOError:
                return pics, last
            except OSError as e:
                if e.errno == errno.EPIPE:
                    return pics, True
                self.log.append({'step': 'DQBUF CAPTURE', 'errno': errno.errorcode.get(e.errno, e.errno)})
                return pics, last
            if pl[0].bytesused > pl[0].data_offset:
                pics += 1
            if b.flags & FLAG_LAST:
                last = True
                self.log.append({'t': round(time.monotonic() - self.t0, 4), 'step': 'LAST',
                                 'payload': pl[0].bytesused > pl[0].data_offset})
                return pics, last
            pl[0].bytesused = 0
            ioctl(self.fd, QBUF, b)

    def free_queues(self, capture=True, output=True):
        for m, _ in self.out_maps:
            m.close()
        if capture:
            self.step('REQBUFS CAPTURE 0', ioctl, self.fd, REQBUFS, RequestBuffers(count=0, type=BUF_CAP, memory=MEM_MMAP))
        if output:
            self.step('REQBUFS OUTPUT 0', ioctl, self.fd, REQBUFS, RequestBuffers(count=0, type=BUF_OUT, memory=MEM_MMAP))
        self.out_maps = []

    def close(self):
        for m, _ in self.out_maps:
            try:
                m.close()
            except Exception:  # noqa: BLE001
                pass
        os.close(self.fd)


def play(s, units, rep, key, stop_after=None, capture_ready=False, wait_last=True, timeout=8.0):
    """Feeds |units|; sets CAPTURE up at the source change; sends STOP after
    the last unit (or after |stop_after| units) and waits for LAST."""
    r = {'units': len(units), 'pictures': 0, 'sourceChanges': 0}
    nxt, stop_sent, t0, last_progress = 0, False, time.monotonic(), time.monotonic()
    cap = capture_ready
    limit = len(units) if stop_after is None else stop_after
    while time.monotonic() - t0 < timeout:
        s.reclaim_out()
        while s.free_out and nxt < limit:
            s.queue_unit(units[nxt], nxt * 33333)
            nxt += 1
        p = select.poll()
        p.register(s.fd, select.POLLIN | select.POLLPRI | select.POLLOUT)
        p.poll(20)
        sc = s.events()
        if sc:
            r['sourceChanges'] += sc
            if not cap:
                e = s.setup_capture()
                if e:
                    r['error'] = 'capture setup'
                    break
                cap = True
        if cap:
            pics, last = s.dq_capture()
            if pics:
                last_progress = time.monotonic()
            r['pictures'] += pics
            if last:
                r['last'] = True
                break
        if nxt >= limit and not stop_sent and cap:
            r['stopErrno'] = s.cmd(DEC_CMD_STOP)
            r['stopErrno'] = errno.errorcode.get(r['stopErrno'], r['stopErrno']) if r['stopErrno'] else 0
            stop_sent = True
            if r['stopErrno'] or not wait_last:
                break
        if time.monotonic() - last_progress > 3.0:
            r['stalled'] = True
            break
    rep[key] = r
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('a')
    ap.add_argument('b')
    ap.add_argument('--codec', choices=['h264', 'hevc'], required=True)
    ap.add_argument('--scenario', default='reinit', choices=['reinit', 'nostart', 'interrupt', 'restart', 'close'])
    ap.add_argument('--a-size', default='1280x720')
    ap.add_argument('--b-size', default='854x480')
    ap.add_argument('--device', default='/dev/video-dec0')
    ap.add_argument('--cycles', type=int, default=1, help='close: A/B switches')
    a = ap.parse_args()
    ua = access_units(open(a.a, 'rb').read(), a.codec)
    ub = access_units(open(a.b, 'rb').read(), a.codec)
    aw, ah = (int(v) for v in a.a_size.split('x'))
    bw, bh = (int(v) for v in a.b_size.split('x'))
    log = []
    rep = {'codec': a.codec, 'scenario': a.scenario, 'log': log}
    s = Session(a.device, a.codec, log)
    try:
        ioctl(s.fd, SUBSCRIBE_EVENT, EventSubscription(type=EV_SOURCE_CHANGE))
        if s.setup_output(aw, ah):
            raise RuntimeError('OUTPUT setup A')
        if a.scenario == 'interrupt':
            # STOP after part of A, then re-initialise at once (no LAST wait).
            play(s, ua, rep, 'A', stop_after=min(len(ua), 20), wait_last=False)
        else:
            ra = play(s, ua, rep, 'A')
            if ra.get('last'):
                s.reclaim_out()
                if a.scenario != 'nostart':
                    rep['startErrno'] = s.cmd(DEC_CMD_START)
        # Re-initialise as V4L2StatefulVideoDecoder::Initialize() does.
        if a.scenario == 'close':
            s.step('STREAMOFF OUTPUT', ioctl, s.fd, STREAMOFF, C.c_int(BUF_OUT))
            s.step('STREAMOFF CAPTURE', ioctl, s.fd, STREAMOFF, C.c_int(BUF_CAP))
            s.free_queues()
            s.close()
            s = Session(a.device, a.codec, log)
            ioctl(s.fd, SUBSCRIBE_EVENT, EventSubscription(type=EV_SOURCE_CHANGE))
            cap_ready = False
        elif a.scenario == 'restart':
            s.step('STREAMOFF OUTPUT', ioctl, s.fd, STREAMOFF, C.c_int(BUF_OUT))
            s.free_queues(capture=False)
            cap_ready = True
        else:
            s.step('STREAMOFF OUTPUT', ioctl, s.fd, STREAMOFF, C.c_int(BUF_OUT))
            s.step('STREAMOFF CAPTURE', ioctl, s.fd, STREAMOFF, C.c_int(BUF_CAP))
            s.free_queues()
            rep['staleEvents'] = s.events()
            cap_ready = False
        if s.setup_output(bw, bh):
            raise RuntimeError('OUTPUT setup B')
        rb = play(s, ub, rep, 'B', capture_ready=cap_ready)
        if rb.get('last'):
            s.reclaim_out()
            rep['startErrnoB'] = s.cmd(DEC_CMD_START)
        cycles = []
        for n in range(1, a.cycles if a.scenario == 'close' else 1):
            # Next switch: close the drained session, open one, play A or B.
            s.step('STREAMOFF OUTPUT', ioctl, s.fd, STREAMOFF, C.c_int(BUF_OUT), quiet=True)
            s.step('STREAMOFF CAPTURE', ioctl, s.fd, STREAMOFF, C.c_int(BUF_CAP), quiet=True)
            s.free_queues()
            s.close()
            s = Session(a.device, a.codec, log)
            ioctl(s.fd, SUBSCRIBE_EVENT, EventSubscription(type=EV_SOURCE_CHANGE))
            units, (w, h) = (ua, (aw, ah)) if n % 2 == 0 else (ub, (bw, bh))
            if s.setup_output(w, h):
                raise RuntimeError(f'OUTPUT setup cycle {n}')
            c = {}
            r = play(s, units, c, 'r')
            if r.get('last'):
                s.reclaim_out()
                r['start'] = s.cmd(DEC_CMD_START)
            cycles.append({k: r.get(k) for k in ('pictures', 'stopErrno', 'last', 'stalled', 'start')})
            if not r.get('last'):
                break
        if cycles:
            rep['cycles'] = cycles
            rep['cyclesOk'] = sum(1 for c in cycles if c['last'] and not c['stopErrno'])
        for t in (BUF_CAP, BUF_OUT):
            try:
                ioctl(s.fd, STREAMOFF, C.c_int(t))
            except OSError:
                pass
    except Exception as e:  # noqa: BLE001
        rep['error'] = f'{type(e).__name__}: {e}'
    finally:
        s.close()
    for k in ('startErrno', 'startErrnoB'):
        if isinstance(rep.get(k), int) and rep[k]:
            rep[k] = errno.errorcode.get(rep[k], rep[k])
    print(json.dumps(rep))
    return 0


if __name__ == '__main__':
    sys.exit(main())
