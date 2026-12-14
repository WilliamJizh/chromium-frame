#!/usr/bin/env python3
"""test-xr: WebXR video measurement on the Steam Frame (runs ON THE HEADSET, stdlib only).

For each clip x variant it starts the given Chromium with a throwaway profile on
gamescope's X display (every launch wrapped in flock on the shared device lock),
loads page/index.html from a localhost server, enters an immersive-vr session
over DevTools (Runtime.evaluate with userGesture), plays the clip on a 360 sphere
and records 25 s of XR frame pacing, upload cost, the video cadence that reaches
the texture (frame counter read back from the texture), rVFC and playback
quality; meanwhile it samples the system (GPU busy time per process from DRM
fdinfo, GPU clock, CPU per thread) and afterwards cuts the SteamVR logs for the
same window (vrcompositor's per-process presents / dropped / reprojected and app
CPU/GPU ms). One JSON per run in --out.

  python3 run.py --chrome <path to chrome>                               # full matrix
  python3 run.py --chrome <path> --clips ctr_hevc_8192x4096_60.mp4 --variants tex rvfc
  python3 run.py ... --page-args 'aa=0&fbs=0.8'                          # extra page params
  python3 run.py ... --wait-worn                                          # wait until the headset is worn
  python3 run.py --preset frame --chrome <chromium-frame chrome> --cc     # colour check, PASS/FAIL lines
  python3 run.py --preset frame --chrome <chrome> --variants input --clips ctr_h264_1920x960_30.mp4 --secs 90
                                                                          # controller check (someone presses A/B/X/Y)

--preset frame (the default) starts the browser with the switches of the project's
launcher (tools/chromium-frame.sh), sandbox on. --cc plays the cc_ clips (eight
colour patches of known sRGB value, tools/make-cc-clips.sh) and checks the
patches in the WebGL texture, through a 2D canvas (drawImage+getImageData) and
in a DevTools screenshot of the 2D page; one PASS/FAIL line per check, all of
them in <out>/cc-summary.json.

Every run records the page's input report (rec['input']: per controller its
handedness, profiles, button/axis counts, per-slot pressed/touched/max value/
presses, axis ranges, and every press with its slot number). --variants input
runs no video: the headset shows live button state and asks for the right
controller's A, B, X, Y in turn; one PASS/FAIL line per check (input_verdicts),
all of them in <out>/input-summary.json.

Exit 0 if every run produced a result (and, with --cc, every colour check
passed; with variant input, every input check), 1 otherwise, 2 if no browser
started.
"""
import argparse, base64, collections, fcntl, glob, http.server, json, mmap, os, re, shutil, signal, socket, struct
import subprocess, sys, tempfile, threading, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
# The device lock every browser launch on the headset takes (flock(2)); --lock or $TEST_XR_LOCK.
LOCK = os.path.expanduser(os.environ.get('TEST_XR_LOCK') or '~/chromium-frame/lock')
STEAM_LOGS = os.path.expanduser(os.environ.get('TEST_XR_STEAM_LOGS') or '~/.local/share/Steam/logs')
VRCMD = '/opt/steamvr/bin/linuxarm64/vrcmd'
GPU_DEVFREQ = '/sys/class/devfreq/3d00000.gpu'
# Per-app SteamVR settings changed for one run (--steamvr-refresh/--steamvr-height):
# originals kept here while changed, so a later invocation can put them back.
SVR_STATE = os.path.join(os.path.dirname(LOCK), 'steamvr-settings.state')  # next to the lock
VRSETTINGS = os.path.expanduser('~/.config/openvr/config/steamvr.vrsettings')
# SteamVR writes an app's input-binding files here at its first session: <app key>_<profile>_binding.json
OPENXR_BINDINGS = os.path.expanduser('~/.config/openvr/config/openxr')
# The browser's own SteamVR key with patch 0029 (fixed OpenXR application name
# "Chromium Frame"; the sandboxed XR process gives SteamVR no executable name). --app-name.
PRODUCT_APP_NAME = 'Chromium Frame'
SVR_NAMES = {'refresh': 'preferredRefreshRate', 'height': 'resolutionOverride'}

PRESETS = {
    # The switches of an earlier Chromium 157 OpenXR build's launch script (minus window
    # size/profile, which the harness sets): sandbox off, --test-type. For comparisons.
    'xr': [
        '--enable-features=OpenXR,Vulkan,DefaultANGLEVulkan,VulkanFromANGLE,AcceleratedVideoDecoder,PreferV4L2VideoAcceleration',
        '--use-angle=vulkan',
        '--disable-gl-extensions=GL_EXT_multisampled_render_to_texture GL_EXT_multisampled_render_to_texture2 GL_OVR_multiview_multisampled_render_to_texture',
        '--disable-blink-features=WebXRLayers',
        '--disable-seccomp-filter-sandbox', '--test-type',
    ],
    # What tools/chromium-frame.sh passes to the chromium-frame build (keep
    # in step with it): the 'xr' set with the seccomp sandbox ON and
    # without --test-type. Window, profile, ozone, first-run and logging
    # switches are set by run_one() as for every preset.
    'frame': [
        '--enable-features=OpenXR,Vulkan,DefaultANGLEVulkan,VulkanFromANGLE,AcceleratedVideoDecoder,PreferV4L2VideoAcceleration',
        '--use-angle=vulkan',
        '--disable-gl-extensions=GL_EXT_multisampled_render_to_texture GL_EXT_multisampled_render_to_texture2 GL_OVR_multiview_multisampled_render_to_texture',
        '--disable-blink-features=WebXRLayers',
    ],
    'plain': ['--enable-features=OpenXR'],
}
DEFAULT_CLIPS = ['ctr_h264_1920x960_30.mp4', 'ctr_hevc_1920x960_30.mp4', 'ctr_hevc_3840x1920_60.mp4',
                 'ctr_hevc_5760x2880_60_10bit.mp4', 'ctr_hevc_8192x4096_60.mp4']
DEFAULT_VARIANTS = ['tex', 'rvfc', 'three']

# Colour patches of the cc_ clips: same list as page/cc.js and
# tools/make-cc-clips.sh. Patch k: x = (4+7k)/64*W .. +5/64*W, y = 22/32*H .. 25/32*H.
CC_PATCHES = [('red', (200, 32, 32)), ('green', (32, 200, 32)), ('blue', (32, 32, 200)),
              ('yellow', (224, 200, 32)), ('cyan', (32, 200, 224)), ('magenta', (200, 32, 200)),
              ('grey', (128, 128, 128)), ('light', (224, 224, 224))]
XR_VARIANTS = ('tex', 'sub', 'rvfc', 'three')


# ---------------------------------------------------------------- colour check
def png_decode(data):
    """(width, height, channels, rows) of an 8-bit RGB/RGBA non-interlaced PNG (what DevTools sends)."""
    import zlib
    if data[:8] != b'\x89PNG\r\n\x1a\n':
        raise ValueError('not a PNG')
    pos, idat, w = 8, b'', None
    while pos < len(data):
        n, typ = struct.unpack('>I4s', data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        pos += 12 + n
        if typ == b'IHDR':
            w, h, depth, ctype, _, _, interlace = struct.unpack('>IIBBBBB', body)
            if depth != 8 or ctype not in (2, 6) or interlace:
                raise ValueError(f'unsupported PNG depth={depth} type={ctype} interlace={interlace}')
            ch = 3 if ctype == 2 else 4
        elif typ == b'IDAT':
            idat += body
        elif typ == b'IEND':
            break
    raw = zlib.decompress(idat)
    stride = w * ch
    rows, prev = [], bytearray(stride)
    for y in range(h):
        f = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        if f == 1:
            for i in range(ch, stride):
                line[i] = (line[i] + line[i - ch]) & 255
        elif f == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 255
        elif f == 3:
            for i in range(stride):
                line[i] = (line[i] + ((line[i - ch] if i >= ch else 0) + prev[i]) // 2) & 255
        elif f == 4:
            for i in range(stride):
                a_ = line[i - ch] if i >= ch else 0
                b_ = prev[i]
                c_ = prev[i - ch] if i >= ch else 0
                p_ = a_ + b_ - c_
                pa, pb, pc = abs(p_ - a_), abs(p_ - b_), abs(p_ - c_)
                line[i] = (line[i] + (a_ if pa <= pb and pa <= pc else b_ if pb <= pc else c_)) & 255
        rows.append(line)
        prev = line
    return w, h, ch, rows


def cc_sample_rows(w, h, ch, rows, y_frac, r=2):
    """Mean RGB around each patch centre; the rows show the video's full width, y_frac = centre row / h."""
    out = []
    cy = min(h - 1, max(0, round(y_frac * h)))
    for k, (name, want) in enumerate(CC_PATCHES):
        cx = round((4 + 7 * k + 2.5) / 64 * w)
        acc, n = [0, 0, 0], 0
        for y in range(max(0, cy - r), min(h - 1, cy + r) + 1):
            for x in range(max(0, cx - r), min(w - 1, cx + r) + 1):
                for c in range(3):
                    acc[c] += rows[y][x * ch + c]
                n += 1
        out.append({'name': name, 'want': list(want), 'got': [round(v / max(1, n)) for v in acc]})
    return out


def cc_page_shot(ws, out_path):
    """The <video> element's patch band as the compositor drew the 2D page (DevTools screenshot)."""
    rect = json.loads(ws.eval("JSON.stringify((r => ({x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height}))"
                              "(document.getElementById('v').getBoundingClientRect()))") or 'null')
    if not rect or rect['w'] < 64 or rect['h'] < 32:
        return {'error': f'video element not visible: {rect}'}
    # Rows 21.5/32 .. 25.5/32 of the video: the patch centres are in the middle of the band.
    clip = {'x': rect['x'], 'y': rect['y'] + rect['h'] * 21.5 / 32, 'width': rect['w'], 'height': rect['h'] * 4 / 32, 'scale': 1}
    png = base64.b64decode(ws.call('Page.captureScreenshot', {'format': 'png', 'clip': clip, 'captureBeyondViewport': True},
                                   timeout=20)['data'])
    with open(out_path, 'wb') as f:
        f.write(png)
    w, h, ch, rows = png_decode(png)
    return {'w': w, 'h': h, 'rect': rect, 'file': os.path.basename(out_path), 'patches': cc_sample_rows(w, h, ch, rows, 0.5)}


def cc_tone_curve(patches, spread=6):
    """{want level: got level} if every patch channel of the same wanted level came out the same
    (within `spread`) and the levels stay in order: a transfer-function difference (how a
    compositor maps BT.709 video to the screen), not a matrix or decode error, which moves
    channels of the same level apart. None otherwise."""
    by = {}
    for p in patches:
        for w, g in zip(p['want'], p['got']):
            by.setdefault(w, []).append(g)
    curve = {}
    for w, gs in by.items():
        if max(gs) - min(gs) > spread:
            return None
        curve[w] = round(sum(gs) / len(gs))
    levels = sorted(curve)
    if any(curve[a] >= curve[b] for a, b in zip(levels, levels[1:])):
        return None
    return curve


def cc_verdicts(rec, tol):
    """[(check, verdict)] for one run: webgl (XR variants only), canvas, page."""
    cc = dict((rec.get('result') or {}).get('cc') or {})
    cc['page'] = rec.get('ccPage') or {'error': 'no page screenshot'}
    checks = (['webgl'] if rec['variant'] in XR_VARIANTS else []) + ['canvas', 'page']
    out = []
    for name in checks:
        d = cc.get(name) or {'error': 'no data (did the video play / the XR session start?)'}
        patches = d.get('patches') or []
        v = {'pass': False, 'tol': tol}
        if not patches:
            v['why'] = d.get('error') or 'no patches'
        else:
            errs = [max(abs(g - w) for g, w in zip(p['got'], p['want'])) for p in patches]
            k = max(range(len(errs)), key=errs.__getitem__)
            v.update(maxErr=errs[k], worst=patches[k], patches=patches, **{x: d[x] for x in ('w', 'h', 'file', 'err') if x in d})
            v['pass'] = errs[k] <= tol
            if not v['pass'] and name == 'page':
                # The compositor may convert BT.709's transfer to the display's (headless Chrome on
                # macOS: 128 -> 139); the WebGL and canvas paths must give the codes back as they are.
                curve = cc_tone_curve(patches)
                if curve:
                    v['pass'] = True
                    v['toneCurve'] = curve
                    v['why'] = 'consistent tone curve ' + ' '.join(f'{a}->{b}' for a, b in sorted(curve.items()))
            if not v['pass']:
                v['why'] = f"{patches[k]['name']} want {','.join(map(str, patches[k]['want']))} got {','.join(map(str, patches[k]['got']))}"
        out.append((name, v))
    return out


# ---------------------------------------------------------------- web server
# Steam Frame controllers with the fork's patches 0035/0036 (the 157 build's
# IWFDK 0004 + FramePlayer 0006): profiles and the slot each right-hand face
# button must reach. X/Y also reach the left gamepad's slots 4/5 (Touch's X/Y).
INPUT_PROFILES = ['valve-frame', 'oculus-touch-v3', 'oculus-touch']
INPUT_STEPS = {'A': ['right:4'], 'B': ['right:5'], 'X': ['left:4', 'right:7'], 'Y': ['left:5', 'right:8']}
INPUT_MIN_BUTTONS = {'right': 11, 'left': 13}


def input_verdicts(rec):
    """[(check, verdict)] for one variant=input run (page/input.js)."""
    inp = rec.get('input') or {}
    srcs = list((inp.get('sources') or {}).values())
    out = []
    for hand in ('right', 'left'):
        s = [x for x in srcs if x.get('hand') == hand and x.get('profiles')]
        if not s:
            out.append((f'{hand}-profiles', {'pass': False, 'why': f'no {hand} source with profiles'}))
            continue
        x = s[-1]
        prof = x['profiles']
        ok = prof[:2] == INPUT_PROFILES[:2] and INPUT_PROFILES[2] in prof
        out.append((f'{hand}-profiles', {'pass': ok, 'got': prof}))
        n = x.get('buttons') or 0
        out.append((f'{hand}-buttons', {'pass': n >= INPUT_MIN_BUTTONS[hand], 'got': n, 'want': f'>= {INPUT_MIN_BUTTONS[hand]}'}))
    steps = {st.get('key'): st for st in inp.get('steps') or []}
    for key, want in INPUT_STEPS.items():
        st = steps.get(key) or {}
        got = st.get('slots')
        if got is None:
            out.append((f'press-{key}', {'pass': False, 'want': want, 'why': 'not pressed (run ended first)'}))
        else:
            out.append((f'press-{key}', {'pass': sorted(got) == want, 'got': got, 'want': want}))
    return out


class RangeHandler(http.server.SimpleHTTPRequestHandler):
    """Static files with single-range support (video seeking needs it)."""
    def log_message(self, *a):
        pass

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')
        super().end_headers()

    def send_head(self):
        rng = self.headers.get('Range')
        path = self.translate_path(self.path)
        if not rng or not os.path.isfile(path):
            return super().send_head()
        size = os.path.getsize(path)
        try:
            a, b = rng.split('=')[1].split('-')
            start = int(a) if a else max(0, size - int(b))
            end = min(int(b), size - 1) if a and b else size - 1
        except ValueError:
            return super().send_head()
        if start >= size:
            self.send_error(416)
            return None
        f = open(path, 'rb')
        f.seek(start)
        self.send_response(206)
        self.send_header('Content-Type', self.guess_type(path))
        self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.send_header('Content-Length', str(end - start + 1))
        self.send_header('Accept-Ranges', 'bytes')
        self.end_headers()
        self._left = end - start + 1
        return f

    def copyfile(self, src, dst):
        left = getattr(self, '_left', None)
        if left is None:
            return super().copyfile(src, dst)
        while left > 0:
            buf = src.read(min(1 << 16, left))
            if not buf:
                break
            dst.write(buf)
            left -= len(buf)
        self._left = None


# ---------------------------------------------------------------- DevTools
class WS:
    """Just enough WebSocket for DevTools."""
    def __init__(self, url):
        rest = url.split('://', 1)[1]
        hostport, path = rest.split('/', 1)
        host, port = hostport.split(':')
        self.s = socket.create_connection((host, int(port)), timeout=10)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f'GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\n'
                        f'Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n'
                        f'Sec-WebSocket-Version: 13\r\n\r\n').encode())
        buf = b''
        while b'\r\n\r\n' not in buf:
            chunk = self.s.recv(4096)
            if not chunk:
                raise RuntimeError('DevTools closed the connection')
            buf += chunk
        if b' 101 ' not in buf.split(b'\r\n', 1)[0]:
            raise RuntimeError('DevTools refused: ' + buf[:200].decode(errors='replace'))
        self.buf = buf.split(b'\r\n\r\n', 1)[1]
        self.id = 0
        self.events = []

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.s.recv(1 << 16)
            if not chunk:
                raise RuntimeError('DevTools closed the connection')
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send(self, text):
        data = text.encode()
        mask = os.urandom(4)
        n = len(data)
        head = bytes([0x81])
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack('>H', n)
        else:
            head += bytes([0x80 | 127]) + struct.pack('>Q', n)
        self.s.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _recv(self, timeout):
        self.s.settimeout(timeout)
        msg = b''
        while True:
            try:
                b0, b1 = self._read(2)
            except socket.timeout:
                return None
            self.s.settimeout(30)
            n = b1 & 0x7f
            if n == 126:
                n = struct.unpack('>H', self._read(2))[0]
            elif n == 127:
                n = struct.unpack('>Q', self._read(8))[0]
            data = self._read(n)
            op = b0 & 0x0f
            if op == 8:
                raise RuntimeError('DevTools closed the connection')
            if op in (9, 10):
                continue
            msg += data
            if b0 & 0x80:
                return json.loads(msg)

    def call(self, method, params=None, timeout=20):
        self.id += 1
        mid = self.id
        self._send(json.dumps({'id': mid, 'method': method, 'params': params or {}}))
        end = time.time() + timeout
        while time.time() < end:
            m = self._recv(max(0.1, end - time.time()))
            if m is None:
                continue
            if m.get('id') == mid:
                if 'error' in m:
                    raise RuntimeError(f'{method}: {m["error"]}')
                return m.get('result', {})
            self.events.append(m)
        raise RuntimeError(f'{method}: no answer in {timeout}s')

    def eval(self, expr, timeout=20, **kw):
        r = self.call('Runtime.evaluate', {'expression': expr, 'returnByValue': True, **kw}, timeout=timeout)
        if 'exceptionDetails' in r:
            raise RuntimeError('page exception: ' + json.dumps(r['exceptionDetails'])[:400])
        return r.get('result', {}).get('value')


# ---------------------------------------------------------------- system sampling
def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


def session_env(steam_app_id):
    env = dict(os.environ)
    env.pop('LD_PRELOAD', None)
    env.setdefault('DISPLAY', ':0')
    env.setdefault('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}')
    if steam_app_id:
        # Steam starts a shortcut or game with this; SteamVR then applies that app's
        # per-app video settings (steam.app.<id> in steamvr.vrsettings).
        env['SteamAppId'] = env['SteamGameId'] = str(steam_app_id)
    else:
        # The product's case: no SteamAppId, even if this shell inherited one from Steam.
        for k in ('SteamAppId', 'SteamGameId', 'SteamOverlayGameId'):
            env.pop(k, None)
    return env


def read(path, default=''):
    try:
        with open(path, errors='replace') as f:
            return f.read()
    except OSError:
        return default


def descendants(root):
    kids = {}
    for d in os.listdir('/proc'):
        if not d.isdigit():
            continue
        st = read(f'/proc/{d}/stat')
        if not st:
            continue
        try:
            ppid = int(st.rsplit(')', 1)[1].split()[1])
        except (IndexError, ValueError):
            continue
        kids.setdefault(ppid, []).append(int(d))
    out, todo = [], [root]
    while todo:
        p = todo.pop()
        out.append(p)
        todo.extend(kids.get(p, []))
    return out


def proc_role(pid):
    # Chromium rewrites its process title, so arguments may be space-separated.
    cmd = re.split(r'[\0 ]', read(f'/proc/{pid}/cmdline'))
    t = next((a.split('=', 1)[1] for a in cmd if a.startswith('--type=')), None)
    sub = next((a.split('=', 1)[1] for a in cmd if a.startswith('--utility-sub-type=')), None)
    exe = os.path.basename(cmd[0]) if cmd and cmd[0] else '?'
    if exe == 'flock':
        return 'flock'
    return (t or 'browser') + (f':{sub}' if sub else '')


def cpu_ticks(pid):
    """(utime+stime) per thread name for a process."""
    out = {}
    for tid in os.listdir(f'/proc/{pid}/task') if os.path.isdir(f'/proc/{pid}/task') else []:
        st = read(f'/proc/{pid}/task/{tid}/stat')
        if not st:
            continue
        name = st[st.find('(') + 1:st.rfind(')')]
        f = st.rsplit(')', 1)[1].split()
        out[f'{tid}:{name}'] = int(f[11]) + int(f[12])
    return out


def gpu_ns(pid):
    """GPU busy ns per DRM client of a process, from fdinfo (msm reports drm-engine-gpu)."""
    clients = {}
    try:
        fds = os.listdir(f'/proc/{pid}/fdinfo')
    except OSError:
        return clients
    for fd in fds:
        txt = read(f'/proc/{pid}/fdinfo/{fd}')
        if 'drm-client-id' not in txt:
            continue
        cid = re.search(r'drm-client-id:\s*(\d+)', txt)
        eng = re.search(r'drm-engine-gpu:\s*(\d+)', txt)
        if cid and eng:
            clients[cid.group(1)] = int(eng.group(1))
    return clients


def gpu_mem(root_pid):
    """Memory of the browser's GPU process: Pss (smaps_rollup) and the DRM clients' resident and
    total memory (fdinfo drm-resident-*/drm-total-*, one count per drm-client-id), all KiB."""
    gp = next((p for p in descendants(root_pid) if proc_role(p) == 'gpu-process'), None)
    if not gp:
        return None
    pss = re.search(r'^Pss:\s+(\d+) kB', read(f'/proc/{gp}/smaps_rollup'), re.M)
    unit = {'': 1 / 1024, 'KiB': 1, 'MiB': 1024, 'GiB': 1024 * 1024}
    seen, res, tot = set(), 0, 0
    try:
        fds = os.listdir(f'/proc/{gp}/fdinfo')
    except OSError:
        fds = []
    for fd in fds:
        txt = read(f'/proc/{gp}/fdinfo/{fd}')
        cid = re.search(r'drm-client-id:\s*(\d+)', txt)
        if not cid or cid.group(1) in seen:
            continue
        seen.add(cid.group(1))
        for kind, val, u in re.findall(r'^drm-(resident|total)-[\w-]+:\s*(\d+)\s*(KiB|MiB|GiB)?', txt, re.M):
            kib = int(val) * unit[u]
            if kind == 'resident':
                res += kib
            else:
                tot += kib
    return [round(time.time(), 2), int(pss.group(1)) if pss else None, round(res), round(tot)]


def pid_of(name):
    for d in os.listdir('/proc'):
        if d.isdigit() and read(f'/proc/{d}/comm').strip() == name:
            return int(d)
    return None


def snapshot(root_pid):
    snap = {'t': time.time(), 'procs': {}, 'gpu': {}}
    for p in descendants(root_pid) if root_pid else []:
        role = proc_role(p)
        snap['procs'][p] = {'role': role, 'cpu': cpu_ticks(p)}
        g = gpu_ns(p)
        if g:
            snap['gpu'][f'{role}:{p}'] = g
    vc = pid_of('vrcompositor')
    if vc:
        snap['gpu'][f'vrcompositor:{vc}'] = gpu_ns(vc)
        snap['procs'][vc] = {'role': 'vrcompositor', 'cpu': cpu_ticks(vc)}
    snap['devfreq_trans'] = read(f'{GPU_DEVFREQ}/trans_stat')
    return snap


def diff_snap(a, b):
    dt = b['t'] - a['t']
    hz = os.sysconf('SC_CLK_TCK')
    procs = {}
    for pid, pb in b['procs'].items():
        pa = a['procs'].get(pid)
        if not pa:
            continue
        threads = []
        tot = 0
        for k, v in pb['cpu'].items():
            d = v - pa['cpu'].get(k, v)
            tot += d
            if d:
                threads.append((k.split(':', 1)[1], round(100 * d / hz / dt, 1)))
        threads.sort(key=lambda x: -x[1])
        merged = {}
        for n, pct in threads:
            merged[n] = round(merged.get(n, 0) + pct, 1)
        procs[f"{pb['role']}:{pid}"] = {'cpuPct': round(100 * tot / hz / dt, 1),
                                        'topThreads': sorted(merged.items(), key=lambda x: -x[1])[:8]}
    gpu = {}
    for k, cb in b['gpu'].items():
        ca = a['gpu'].get(k, {})
        busy = sum(v - ca.get(c, v) for c, v in cb.items())
        if busy:
            gpu[k] = {'gpuBusyPct': round(100 * busy / 1e9 / dt, 1), 'gpuMsPerSec': round(busy / 1e6 / dt, 1)}
    return {'seconds': round(dt, 2), 'cpu': procs, 'gpu': gpu,
            'gpuFreqResidency': devfreq_residency(a['devfreq_trans'], b['devfreq_trans'])}


def devfreq_residency(a, b):
    def parse(t):
        out = {}
        for line in t.splitlines():
            m = re.match(r'\s*\*?\s*(\d+):.*?(\d+)\s*$', line)
            if m:
                out[int(m.group(1))] = int(m.group(2))
        return out
    pa, pb = parse(a), parse(b)
    d = {f: pb[f] - pa.get(f, 0) for f in pb}
    tot = sum(d.values())
    if not tot:
        return None
    return {f'{f // 1000000}MHz': round(100 * v / tot, 1) for f, v in sorted(d.items()) if v}


def vrcmd(*args, timeout=5):
    env = dict(os.environ, LD_LIBRARY_PATH=os.path.dirname(VRCMD))
    try:
        return subprocess.run([VRCMD, *args], capture_output=True, text=True, timeout=timeout, env=env).stdout
    except Exception as e:  # noqa: BLE001
        return f'error: {e}'


def activity_level():
    try:
        return json.loads(vrcmd('--stats', timeout=10))[0].get('activity_level')
    except Exception:  # noqa: BLE001
        return None


def log_offsets():
    out = {}
    for p in glob.glob(f'{STEAM_LOGS}/vr*.txt'):
        try:
            out[p] = os.path.getsize(p)
        except OSError:
            pass
    return out


def log_tail(offsets):
    out = {}
    for p in glob.glob(f'{STEAM_LOGS}/vr*.txt'):
        start = offsets.get(p, 0)
        try:
            size = os.path.getsize(p)
            if size < start:
                start = 0
            if size == start:
                continue
            with open(p, errors='replace') as f:
                f.seek(start)
                out[os.path.basename(p)] = f.read()
        except OSError:
            pass
    return out


def parse_vr_logs(tails, pids):
    comp = tails.get('vrcompositor.txt', '')
    res = {'cumulative': [], 'refresh': [], 'preferred': [], 'notable': {}}
    lines = comp.splitlines()
    for i, line in enumerate(lines):
        m = re.search(r'Cumulative stats for pid: (\d+)', line)
        if m:
            block = {'pid': int(m.group(1))}
            for l2 in lines[i + 1:i + 8]:
                mm = re.search(r'- (\w[\w. ]*?)\.{2,}\s*(\d+) presents\.\s*(\d+) dropped\.\s*(\d+) reprojected', l2)
                if mm:
                    block[mm.group(1).strip()] = {'presents': int(mm.group(2)), 'dropped': int(mm.group(3)), 'reprojected': int(mm.group(4))}
                mm = re.search(r'Compositor Time\.+CPU: ([\d.]+)ms / GPU: ([\d.]+)ms', l2)
                if mm:
                    block['compositorCpuMs'], block['compositorGpuMs'] = float(mm.group(1)), float(mm.group(2))
                mm = re.search(r'FPS Average Target (\d+)\s+ApplicationTime CPU: ([\d.]+)ms / GPU: ([\d.]+)ms', l2)
                if mm:
                    block['targetFps'], block['appCpuMs'], block['appGpuMs'] = int(mm.group(1)), float(mm.group(2)), float(mm.group(3))
            block['isBrowser'] = int(m.group(1)) in pids
            res['cumulative'].append(block)
        m = re.search(r'Selected display mode \[\d+\]: (\S+)', line)
        if m:
            res['refresh'].append(m.group(1))
        m = re.search(r"Preferred refresh rate for '([^']+)' is ([\d.]+)Hz", line)
        if m and (m.group(1), float(m.group(2))) not in res['preferred']:
            res['preferred'].append((m.group(1), float(m.group(2))))
    keys = ['Presenting stale swapchain image', 'Failed to signal gpu fence', 'Timed out waiting', 'WaitForPendingPresent',
            'entering standby', 'leaving standby', 'Error']
    for name, txt in tails.items():
        for line in txt.splitlines():
            for k in keys:
                if k in line:
                    short = re.sub(r'^.*?\] - ', '', line)[:160]
                    res['notable'].setdefault(name, {})
                    res['notable'][name][short] = res['notable'][name].get(short, 0) + 1
    srv = tails.get('vrserver.txt', '')
    # vrserver names every connecting app's key with its pid (also when the key has no per-app rate,
    # where vrcompositor logs no "Preferred refresh rate" line).
    res['appPids'] = []
    for k, pid in re.findall(r'SetApplicationPid appkey=(.+?) pid=(\d+)', srv):
        if [k, int(pid)] not in res['appPids']:
            res['appPids'].append([k, int(pid)])
    m = re.findall(r'(?:app key|AppKey|application key)[^\n]{0,120}', srv)
    res['appKeys'] = sorted(set(m))[:5]
    return res


# ---------------------------------------------------------------- one run
def media_props(events):
    props, errors = {}, []
    for e in events:
        m, p = e.get('method'), e.get('params', {})
        if m == 'Media.playerPropertiesChanged':
            for kv in p.get('properties', []):
                props[kv['name']] = kv['value']
        elif m == 'Media.playerErrorsRaised':
            for err in p.get('errors', []):
                errors.append(f"{err.get('errorType', '')} code={err.get('code', '')}")
    return props, errors


def decoder_holders():
    dec = os.path.realpath('/dev/video-dec0')
    out = {}
    for p in glob.glob('/proc/[0-9]*'):
        try:
            n = sum(1 for fd in os.listdir(f'{p}/fd') if os.path.realpath(f'{p}/fd/{fd}') == dec)
        except OSError:
            continue
        if n:
            out[p[6:]] = {'fds': n, 'cmd': read(f'{p}/cmdline').replace('\0', ' ')[:100]}
    return out



# ---------------------------------------------------------------------------
# SteamVR settings for one browser run, changed and put back under the device lock.
#
# SteamVR picks the display rate and the render height per application key
# (steam.app.<SteamAppId>, or system.generated.openxr.<app name> <major>. for an
# OpenXR app started outside Steam): sections in steamvr.vrsettings, read when the
# app connects. --steamvr-refresh/--steamvr-height change them, and --unattended
# changes power.pauseCompositorOnStandby, through vrcmd (live IVRSettings) for
# exactly one browser run while this process holds the device lock, so other
# users of the lock never see a temporary value:
#   1. take the lock (blocking flock(2) on the file flock(1) uses);
#   2. put back anything a dead earlier run left in SVR_STATE;
#   3. read the originals, write SVR_STATE, start a guard process that shares the
#      lock and puts the originals back if this process dies (SIGKILL included);
#   4. set; run the browser (without flock: the lock is already held); stop it;
#   5. put back, check the live values (and steamvr.vrsettings for the per-app
#      keys), remove SVR_STATE, stop the guard, release the lock.
# An absent per-app key is not created: vrcmd cannot remove a key again.
STANDBY = 'power.pauseCompositorOnStandby'


def has_fixed_app_name(chrome):
    """True if the binary carries fork patch 0029's application name (a NUL-terminated literal)."""
    try:
        with open(chrome, 'rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
            return m.find(PRODUCT_APP_NAME.encode() + b'\0') >= 0
    except (OSError, ValueError):
        return False


def svr_app_key(steam_app_id, version, chrome=None):
    """The SteamVR app key a session of this browser should get: steam.app.<SteamAppId> when one is
    presented, else system.generated.openxr.<application name lower-cased>. (patch 0029: "chromium
    frame."; without it "<product> <major>.", e.g. "chromium 159.")."""
    if steam_app_id:
        return f'steam.app.{steam_app_id}'
    if chrome and has_fixed_app_name(chrome):
        return f'system.generated.openxr.{PRODUCT_APP_NAME.lower()}.'
    m = re.match(r'(.+?) (\d+)\.', version or '')  # "Chromium 159.0.8154.58" -> "chromium 159."
    return f'system.generated.openxr.{m.group(1).lower()} {m.group(2)}.' if m else None


def binding_files():
    try:
        return set(os.listdir(OPENXR_BINDINGS))
    except OSError:
        return None


def svr_get(key, name):
    out = vrcmd('--settings-int', f'{key}.{name}').strip()
    m = re.search(r'=(-?\d+)$', out)
    return int(m.group(1)) if m else None


def svr_set(key, name, value):
    vrcmd('--set-settings-int', f'{key}.{name}', str(int(value)))


def standby_get():
    out = vrcmd('--settings-bool', STANDBY).strip()
    return True if out.endswith('=true') else False if out.endswith('=false') else None


def svr_file(key):
    try:
        with open(VRSETTINGS) as f:
            return json.load(f).get(key)
    except Exception as e:  # noqa: BLE001
        return f'unreadable: {e}'


def svr_put_back(state, wait_file=10.0):
    """Put back what `state` records; returns (ok, details)."""
    key, orig, standby = state.get('key'), state.get('originals') or {}, state.get('standby')
    for name, v in orig.items():
        svr_set(key, name, v)
    if standby is not None:
        vrcmd('--set-settings-bool', STANDBY, '1' if standby else '0')
    live = {name: svr_get(key, name) for name in orig}
    file_vals = {}
    if orig:
        end = time.time() + wait_file
        while True:
            sec = svr_file(key)
            file_vals = {n: (sec.get(n) if isinstance(sec, dict) else None) for n in orig}
            if all(file_vals[n] is not None and int(file_vals[n]) == v for n, v in orig.items()) or time.time() > end:
                break
            time.sleep(0.5)
    standby_now = standby_get() if standby is not None else None
    ok = (live == orig and all(file_vals[n] is not None and int(file_vals[n]) == v for n, v in orig.items())
          and (standby is None or standby_now == standby))
    return ok, {'live': live, 'file': file_vals, 'standby': standby_now}


def write_state(state):
    tmp = SVR_STATE + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(state, f)
    os.replace(tmp, SVR_STATE)


def svr_recover():
    """With the lock held: put back what a dead run left behind."""
    if not os.path.exists(SVR_STATE):
        return None
    try:
        with open(SVR_STATE) as f:
            state = json.load(f)
    except Exception as e:  # noqa: BLE001
        return {'ok': False, 'error': f'unreadable {SVR_STATE}: {e}'}
    ok, det = svr_put_back(state)
    print(f"steamvr settings: put back leftover from pid {state.get('pid')} ({state.get('started')}): "
          f"{state} -> {det} {'ok' if ok else 'NOT CONFIRMED'}", flush=True)
    if ok:
        os.remove(SVR_STATE)
    return {'state': state, 'ok': ok, **det}


def take_lock(wait):
    """Blocking flock(2) on the shared lock file (what flock(1) does), queued like
    any other waiter; gives up after `wait` seconds (main thread only: SIGALRM)."""
    fd = os.open(LOCK, os.O_RDWR | os.O_CREAT, 0o644)

    def timeout(*_):
        raise TimeoutError
    old = signal.signal(signal.SIGALRM, timeout)
    signal.alarm(max(1, int(wait)))
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return fd
    except TimeoutError:
        os.close(fd)
        raise RuntimeError(f'device lock not free after {wait} s')
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def guard_main(parent_pid):
    """--steamvr-guard: holds the lock fd it inherited; when the parent's pipe closes,
    puts the originals back if the parent did not (state file still names it)."""
    try:
        sys.stdin.read()
    except Exception:  # noqa: BLE001
        pass
    try:
        with open(SVR_STATE) as f:
            state = json.load(f)
    except Exception:  # noqa: BLE001
        return
    if state.get('pid') == parent_pid:
        pg = state.get('browserPgid')
        if pg:
            # The browser outlived run.py: stop it before the lock is released, as
            # flock(1) around the browser used to guarantee.
            for sig, secs in ((signal.SIGTERM, 10), (signal.SIGKILL, 5)):
                try:
                    os.killpg(pg, sig)
                except ProcessLookupError:
                    break
                end = time.time() + secs
                while time.time() < end:
                    try:
                        os.killpg(pg, 0)
                    except ProcessLookupError:
                        break
                    time.sleep(0.2)
        ok, det = svr_put_back(state)
        if ok:
            os.remove(SVR_STATE)
        with open(SVR_STATE + '.guard.log', 'a') as f:
            f.write(f"{time.strftime('%F %T')} parent {parent_pid} died; put back {state}: {det} ok={ok}\n")


class DeviceRun:
    """The device lock and the temporary SteamVR settings for one browser run."""

    def __init__(self, a):
        self.a = a
        self.fd = self.guard = self.state = None
        self.bindings_before = self.sections_before = None
        self.rec = {}

    def __enter__(self):
        try:
            return self._enter()
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def _enter(self):
        a = self.a
        t = time.time()
        self.fd = take_lock(a.lock_wait)
        self.rec['lockWaitS'] = round(time.time() - t, 1)
        rec = svr_recover()
        if rec:
            self.rec['recovered'] = rec
            if not rec.get('ok'):
                raise RuntimeError(f'leftover SteamVR settings could not be confirmed back: {rec}')
        state = {'pid': os.getpid(), 'started': time.strftime('%F %T'), 'key': None, 'originals': {}, 'standby': None}
        if not a.steam_app_id and a.svr_key:
            # A session under the browser's own key makes SteamVR write that key's input-binding
            # files on first use; the ones this run creates are removed again in __exit__.
            self.bindings_before = binding_files()
            try:
                with open(VRSETTINGS) as f:
                    self.sections_before = set(json.load(f))
            except Exception:  # noqa: BLE001
                self.sections_before = None
        if a.svr_wanted:
            orig = {name: svr_get(a.svr_key, name) for name in a.svr_wanted}
            self.rec.update(key=a.svr_key, requested=dict(a.svr_wanted), originals=orig, fileBefore=svr_file(a.svr_key))
            absent = [n for n, v in orig.items() if v is None]
            if absent:
                raise RuntimeError(f'{a.svr_key}: {absent} not set; not creating it (vrcmd cannot remove a key again)')
            state.update(key=a.svr_key, originals=orig)
        standby_before = None
        if a.unattended:
            # With nobody wearing the headset SteamVR goes to standby and pauses its
            # compositor; the OpenXR session then stays SYNCHRONIZED (WebXR visibility
            # 'hidden') and no XR frame is delivered. power.pauseCompositorOnStandby
            # (SteamVR default true) keeps it running; off for this run only.
            standby_before = standby_get()
            self.rec['standbyBefore'] = standby_before
            if standby_before:
                state['standby'] = True
        # Always: the state names this process, so a later run (or the guard) can tell
        # what to put back and which browser to stop if this process dies.
        write_state(state)
        self.state = state
        self.guard = subprocess.Popen([sys.executable, '-B', os.path.abspath(__file__), '--steamvr-guard', str(os.getpid())],
                                      stdin=subprocess.PIPE, pass_fds=(self.fd,), start_new_session=True,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for name, v in a.svr_wanted.items():
            svr_set(a.svr_key, name, v)
        if a.unattended and standby_before:
            vrcmd('--set-settings-bool', STANDBY, '0')
        if a.svr_wanted:
            self.rec['during'] = {name: svr_get(a.svr_key, name) for name in a.svr_wanted}
        if a.unattended:
            self.rec['standbyDuring'] = standby_get()
        if state['originals'] or state['standby'] is not None:
            print(f"device run: {self.rec.get('key') or ''} {self.rec.get('originals') or ''} -> "
                  f"{self.rec.get('during') or ''} standby {standby_before} -> {self.rec.get('standbyDuring')} "
                  f"(lock held, waited {self.rec['lockWaitS']} s)", flush=True)
        return self

    def browser_started(self, pgid):
        if self.state is not None:
            self.state['browserPgid'] = pgid
            write_state(self.state)

    def __exit__(self, *exc):
        try:
            if self.state:
                changed = bool(self.state['originals']) or self.state['standby'] is not None
                ok, det = svr_put_back(self.state)
                if changed:
                    self.rec.update(after=det['live'], fileAfter=det['file'], standbyAfter=det['standby'], restored=ok)
                if ok:
                    os.remove(SVR_STATE)
                if changed or not ok:
                    print(f"device run: put back {det} {'ok' if ok else 'NOT CONFIRMED, state kept in ' + SVR_STATE}",
                          flush=True)
            self._remove_new_bindings()
        finally:
            if self.guard:
                try:
                    self.guard.stdin.close()
                    self.guard.wait(timeout=15)
                except Exception:  # noqa: BLE001
                    pass
            if self.fd is not None:
                os.close(self.fd)
                self.fd = None
        return False

    def _remove_new_bindings(self):
        """Remove the binding files SteamVR wrote for this run's own app key (only files that were
        not there before the run and start with '<key>_'); report a new settings section."""
        key = self.a.svr_key
        if self.bindings_before is None or not key or not key.startswith('system.generated.openxr.'):
            return
        time.sleep(1.0)
        new = sorted((binding_files() or set()) - self.bindings_before)
        removed, kept = [], []
        for n in new:
            if n.startswith(key + '_') and n.endswith('.json'):
                try:
                    os.remove(os.path.join(OPENXR_BINDINGS, n))
                    removed.append(n)
                except OSError as e:
                    kept.append(f'{n}: {e}')
            else:
                kept.append(n)
        self.rec['bindingFilesRemoved'] = removed
        if kept:
            self.rec['bindingFilesNotOurs'] = kept
        if self.sections_before is not None:
            try:
                with open(VRSETTINGS) as f:
                    added = sorted(set(json.load(f)) - self.sections_before)
            except Exception:  # noqa: BLE001
                added = []
            if added:
                # Not removed: SteamVR owns the file; reported so the user can decide.
                self.rec['newSettingsSections'] = added
                print(f'device run: SteamVR added settings sections {added} (left in place)', flush=True)


_ZONES = None


def thermal_sample():
    """Max GPU and CPU zone temperature (C) and battery current (mA, + = charging)."""
    global _ZONES
    if _ZONES is None:
        _ZONES = [(read(f'{z}/type').strip(), f'{z}/temp') for z in glob.glob('/sys/class/thermal/thermal_zone*')]
    gpu, cpu = [], []
    for t, path in _ZONES:
        try:
            v = int(read(path).strip()) / 1000
        except ValueError:
            continue
        if t.startswith('gpuss'):
            gpu.append(v)
        elif t.startswith('cpu'):
            cpu.append(v)
    bat = None
    for b in glob.glob('/sys/class/power_supply/*bat*'):
        try:
            bat = int(read(f'{b}/current_now').strip()) / 1000
        except ValueError:
            pass
    return {'gpuC': max(gpu) if gpu else None, 'cpuC': max(cpu) if cpu else None, 'batteryMa': bat}


def thermal_summary(samples):
    if not samples:
        return None
    out = {'n': len(samples)}
    for k in ('gpuC', 'cpuC', 'batteryMa'):
        v = [s[k] for s in samples if s.get(k) is not None]
        if v:
            out[k] = {'start': v[0], 'end': v[-1], 'max': max(v), 'mean': round(sum(v) / len(v), 1)}
    return out


class Tracer:
    """Chromium trace of all processes for a few seconds of the recording window, through the
    browser target's DevTools Tracing domain; written gzipped to <out>/NN-trace.json.gz."""

    def __init__(self, dbg_port, cats, path):
        self.ws = WS(json.load(urllib.request.urlopen(f'http://127.0.0.1:{dbg_port}/json/version', timeout=2))['webSocketDebuggerUrl'])
        self.path, self.cats = path, [c for c in cats.split(',') if c]
        self.ws.call('Tracing.start', {'transferMode': 'ReturnAsStream', 'streamCompression': 'gzip',
                                       'traceConfig': {'recordMode': 'recordContinuously', 'includedCategories': self.cats}})
        self.t0 = time.time()

    def finish(self):
        self.ws.call('Tracing.end')
        end = time.time() + 60
        handle = None
        while time.time() < end and not handle:
            for e in self.ws.events:
                if e.get('method') == 'Tracing.tracingComplete':
                    handle = e['params'].get('stream')
            if not handle:
                m = self.ws._recv(1.0)
                if m:
                    self.ws.events.append(m)
        if not handle:
            return {'error': 'no tracingComplete'}
        size = 0
        with open(self.path, 'wb') as f:
            while True:
                r = self.ws.call('IO.read', {'handle': handle, 'size': 1 << 20}, timeout=60)
                data = base64.b64decode(r['data']) if r.get('base64Encoded') else r.get('data', '').encode()
                f.write(data)
                size += len(data)
                if r.get('eof'):
                    break
        self.ws.call('IO.close', {'handle': handle})
        return {'file': os.path.basename(self.path), 'bytes': size, 'categories': self.cats,
                'secs': round(time.time() - self.t0, 1)}


def svr_timing_summary(path):
    """Per-frame SteamVR compositor timing (tools/svr_frametiming.py) reduced to counts and distributions.
    reprojectionFlags (openvr.h EVRCompositorTimingMode/Reprojection): 0x1 reason CPU, 0x2 reason GPU,
    0x4 async reprojection on, 0x8 motion smoothing, 0xF0 frames predicted ahead, 0xF00 throttle (extra
    vsyncs SteamVR gives the app per frame: >0 = the app is run at a fraction of the display rate)."""
    try:
        with open(path) as f:
            d = json.load(f)
    except Exception as e:  # noqa: BLE001
        return {'error': str(e)}
    fr = d.get('frames') or []
    if not fr:
        return {'frames': 0, 'initError': d.get('initError')}
    def pct(vals, q):
        v = sorted(vals)
        return round(v[min(len(v) - 1, int(q * len(v)))], 2) if v else None
    def dist(k, rows):
        v = [f[k] for f in rows]
        return {'p50': pct(v, .5), 'p95': pct(v, .95), 'max': round(max(v), 2) if v else None}
    hist = lambda vals: dict(sorted(collections.Counter(str(v) for v in vals).items()))  # noqa: E731
    fl = [f['reprojectionFlags'] for f in fr]
    # A compositor frame that shows a new app frame for the first time carries the app's timing.
    fresh = [f for f in fr if f['numFramePresents'] == 1 and f['preSubmitGpuMs'] > 0]
    out = {'frames': len(fr), 'span': round(fr[-1]['systemTimeS'] - fr[0]['systemTimeS'], 2),
           'presentsHist': hist(f['numFramePresents'] for f in fr),
           'misPresented': sum(f['numMisPresented'] for f in fr), 'dropped': sum(f['numDroppedFrames'] for f in fr),
           'throttleHist': hist((x & 0xF00) >> 8 for x in fl), 'predictionHist': hist((x & 0xF0) >> 4 for x in fl),
           'reasonCpu': sum(1 for x in fl if x & 1), 'reasonGpu': sum(1 for x in fl if x & 2),
           'motionSmoothing': sum(1 for x in fl if x & 8), 'freshFrames': len(fresh)}
    for k in ('preSubmitGpuMs', 'totalRenderGpuMs', 'newFrameReadyMs', 'waitGetPosesCalledMs', 'clientFrameIntervalMs'):
        out[k] = dist(k, fresh)
    for k in ('compositorRenderGpuMs', 'compositorRenderCpuMs'):
        out[k] = dist(k, fr)
    return out


MSRTT_EXTS = ('GL_EXT_multisampled_render_to_texture', 'GL_EXT_multisampled_render_to_texture2',
              'GL_OVR_multiview_multisampled_render_to_texture')


def preset_flags(a):
    """The preset's switches, with --msrtt applied to its --disable-gl-extensions list:
    off = as the preset (all three multisampled-render-to-texture extensions disabled),
    on = none of them disabled, ext1 = only GL_EXT_multisampled_render_to_texture exposed
    (colour attachments; the 2 variant and the multiview one stay disabled)."""
    flags = list(PRESETS[a.preset])
    if a.msrtt == 'off':
        return flags
    keep = {'on': (), 'ext1': MSRTT_EXTS[1:]}[a.msrtt]
    out = []
    for f in flags:
        if f.startswith('--disable-gl-extensions='):
            exts = [e for e in f.split('=', 1)[1].split() if e not in MSRTT_EXTS or e in keep]
            if exts:
                out.append('--disable-gl-extensions=' + ' '.join(exts))
        else:
            out.append(f)
    return out


def gpu_info(dbg_port, out_path):
    """chrome://gpu as text (feature status, driver bug workarounds, ANGLE features, GL
    extensions) plus SystemInfo.getInfo, from a second tab opened at the end of the run."""
    bws = WS(json.load(urllib.request.urlopen(f'http://127.0.0.1:{dbg_port}/json/version', timeout=2))['webSocketDebuggerUrl'])
    info = {}
    try:
        info['systemInfo'] = bws.call('SystemInfo.getInfo', timeout=20)
    except RuntimeError as e:
        info['systemInfo'] = {'error': str(e)}
    tid = bws.call('Target.createTarget', {'url': 'chrome://gpu'})['targetId']
    try:
        time.sleep(3)
        pages = json.load(urllib.request.urlopen(f'http://127.0.0.1:{dbg_port}/json/list', timeout=2))
        t = next(p for p in pages if p.get('id') == tid)
        tws = WS(t['webSocketDebuggerUrl'])
        js = r"""(() => { const out = [];
          const walk = n => { if (!n) return; if (n.shadowRoot) walk(n.shadowRoot);
            for (const c of n.children || []) walk(c);
            if (n.tagName === 'TR' || n.tagName === 'LI' || /^H[1-4]$/.test(n.tagName)) out.push(n.innerText.replace(/\s+/g, ' ').trim()); };
          walk(document.body); return out.join('\n'); })()"""
        text = ''
        for _ in range(10):
            text = tws.eval(js) or ''
            if 'ANGLE' in text or len(text) > 2000:
                break
            time.sleep(1)
        info['chromeGpuText'] = text
    finally:
        try:
            bws.call('Target.closeTarget', {'targetId': tid})
        except RuntimeError:
            pass
    with open(out_path, 'w') as f:
        json.dump(info, f, indent=1)
    t = info.get('chromeGpuText') or ''
    return {'file': os.path.basename(out_path), 'chars': len(t),
            'msrttExtensions': sorted({e for e in MSRTT_EXTS if e in t}),
            'msrttLines': [l[:300] for l in t.splitlines() if 'ultisampled' in l or 'MultisampledRender' in l][:12]}


def run_one(a, chrome, profile, base, clip, variant, out_dir, run_idx, attempt=1):
    ctx = DeviceRun(a)
    try:
        with ctx:
            rec = _run_one(a, chrome, profile, base, clip, variant, out_dir, run_idx, ctx.browser_started)
    except RuntimeError as e:
        rec = {'run': run_idx, 'clip': clip, 'variant': variant, 'error': f'device run: {e}'}
    rec['deviceRun'] = ctx.rec
    hs = rec.get('hiddenSession') or {}
    if hs.get('confirmed') and attempt == 1 and a.retry_hidden:
        # SteamVR hid the session right after showing it (seen 2 in ~45 runs on build 1/2): keep this
        # attempt's browser and SteamVR logs under -hidden names, record it, and run once more.
        kept = []
        for src, dst in ((f'chrome-{run_idx:02d}.log', f'chrome-{run_idx:02d}-hidden.log'),):
            try:
                os.replace(os.path.join(out_dir, src), os.path.join(out_dir, dst))
                kept.append(dst)
            except OSError:
                pass
        first = {k: rec.get(k) for k in ('started', 'hiddenSession', 'steamvr', 'browserLog', 'appKey')}
        with open(os.path.join(out_dir, f'{run_idx:02d}-hidden-attempt.json'), 'w') as f:
            json.dump(rec, f, indent=1)
        print(f"  run {run_idx}: SteamVR hid the session {hs.get('hiddenAfterVisibleMs')} ms after it became visible; "
              f"logs kept ({', '.join(kept + hs.get('logs', []))}); retrying once", flush=True)
        rec = run_one(a, chrome, profile, base, clip, variant, out_dir, run_idx, attempt=2)
        rec['hiddenSessionRetried'] = {'first': first, 'files': kept + hs.get('logs', []) + [f'{run_idx:02d}-hidden-attempt.json']}
    return rec


def _run_one(a, chrome, profile, base, clip, variant, out_dir, run_idx, on_launch):
    dbg_port = free_port()
    logpath = os.path.join(out_dir, f'chrome-{run_idx:02d}.log')
    flags = [f'--user-data-dir={profile}', f'--remote-debugging-port={dbg_port}',
             '--no-first-run', '--no-default-browser-check', '--password-store=basic',
             '--ozone-platform=x11', '--window-position=0,0', f'--window-size={a.window}',
             '--autoplay-policy=no-user-gesture-required', '--enable-logging=stderr',
             *preset_flags(a), *a.flag]
    if a.extensions and a.extension:
        exts = [os.path.abspath(os.path.expanduser(d)) for d in a.extension]
        missing = [d for d in exts if not os.path.isfile(f'{d}/manifest.json')]
        if missing:
            raise SystemExit(f'--extension without manifest.json: {missing}')
        if exts:
            flags += [f'--load-extension={",".join(exts)}', '--disable-features=DisableLoadExtensionCommandLineSwitch']
    # The caller (DeviceRun) already holds the device lock.
    cmd = [chrome, *flags, 'about:blank']
    page_url = f'{base}/page/index.html?clip=../media/{clip}&variant={variant}&secs={a.secs}&warm={a.warm}' + (f'&{a.page_args}' if a.page_args else '')
    rec = {'run': run_idx, 'clip': clip, 'variant': variant, 'pageArgs': a.page_args, 'chrome': chrome,
           'preset': a.preset, 'flags': flags[2:], 'steamAppId': a.steam_app_id, 'url': page_url,
           'msrtt': a.msrtt, 'env': a.env,
           'activityLevelBefore': activity_level(), 'started': time.strftime('%Y-%m-%dT%H:%M:%S%z')}
    offsets = log_offsets()
    t_launch = time.time()
    env = session_env(a.steam_app_id)
    for kv in a.env:
        k, _, v = kv.partition('=')
        env[k] = v
    proc = subprocess.Popen(cmd, env=env, stdout=open(logpath, 'w'),
                            stderr=subprocess.STDOUT, start_new_session=True)
    on_launch(proc.pid)
    snaps = {}
    thermal = []
    xr_seen = set()  # XR device service PIDs seen during session 1 (--sessions > 1)
    tracer = svr_ft = None
    try:
        target = None
        for _ in range(int(a.lock_wait) * 2 + 60):
            if proc.poll() is not None:
                raise RuntimeError(f'browser (or flock) exited with {proc.returncode} before DevTools came up')
            try:
                pages = json.load(urllib.request.urlopen(f'http://127.0.0.1:{dbg_port}/json/list', timeout=2))
                target = next((p for p in pages if p.get('type') == 'page'), None)
                if target:
                    break
            except OSError:
                pass
            time.sleep(0.5)
        if not target:
            raise RuntimeError('DevTools never listed a page')
        rec['launchToDevtoolsS'] = round(time.time() - t_launch, 1)
        ws = WS(target['webSocketDebuggerUrl'])
        for d in ('Page.enable', 'Runtime.enable', 'Media.enable'):
            ws.call(d)
        try:
            bws = json.load(urllib.request.urlopen(f'http://127.0.0.1:{dbg_port}/json/version', timeout=2))
            rec['browserVersion'] = bws.get('Browser')
        except OSError:
            pass
        # Chromium asks before an immersive session ("use your VR devices"); nobody can
        # click that in the headset during a test, so grant it for the test origin
        # (CDP grants only what is listed and denies the rest: list only 'vr', plus
        # 'handTracking' when the page asks for hand input, which needs its own permission).
        perms = ['vr'] + (['handTracking'] if 'handtracking=1' in (a.page_args or '') else [])
        try:
            bws = WS(json.load(urllib.request.urlopen(f'http://127.0.0.1:{dbg_port}/json/version', timeout=2))['webSocketDebuggerUrl'])
            bws.call('Browser.grantPermissions', {'permissions': perms, 'origin': base})
            rec['grantedVr'] = True
            rec['grantedPermissions'] = perms
        except (RuntimeError, OSError, KeyError) as e:
            rec['grantedVr'] = f'failed: {e}'
        ws.call('Page.navigate', {'url': page_url})
        for _ in range(60):
            st = ws.eval("window.__xr && window.__xr.state")
            if st == 'ready':
                break
            time.sleep(0.25)
        if variant == 'three':
            for _ in range(40):
                if ws.eval("!!(window.__xr.events.find(e=>e.what==='three-loaded'))"):
                    break
                time.sleep(0.25)
        rec['supported'] = ws.eval("navigator.xr ? navigator.xr.isSessionSupported('immersive-vr') : 'no navigator.xr'", awaitPromise=True)
        if a.pre_idle > 0:
            # The XR service process runs its 5 s device poll with no session; ask isSessionSupported()
            # every 5 s meanwhile, as a page that only shows a VR button would. Then the session as usual.
            idle = {'answers': [], 'xrPids': set()}
            end = time.time() + a.pre_idle
            while time.time() < end and proc.poll() is None:
                idle['answers'].append(ws.eval("navigator.xr.isSessionSupported('immersive-vr')", awaitPromise=True))
                idle['xrPids'].update(xr_pids(proc.pid))
                time.sleep(5)
            idle['xrPids'] = sorted(idle['xrPids'])
            rec['preIdle'] = idle
        r = ws.call('Runtime.evaluate', {'expression': 'window.__start()', 'userGesture': True, 'awaitPromise': True,
                                         'returnByValue': True}, timeout=40)
        rec['startResult'] = r.get('result', {}).get('value')
        result = None
        deadline = time.time() + a.warm + a.secs + 40
        hidden_at = None
        while time.time() < deadline:
            evs = ws.eval("JSON.stringify(window.__xr.events.map(e=>e.what))") or '[]'
            if 'record-start' not in evs and 'input-start' not in evs and 'xr-visibility' in evs:
                # Hidden-session transient: SteamVR shows the session, hides it ~0.1 s later and it
                # stays hidden (no XR frames, so no recording ever starts).
                vis = json.loads(ws.eval("JSON.stringify(window.__xr.events.filter(e=>e.what==='xr-visibility')"
                                         ".map(e=>[e.t,e.s]))") or '[]')
                states = [v[1] for v in vis]
                if 'visible' in states and states[-1] == 'hidden':
                    hidden_at = hidden_at or time.time()
                    t_vis = max(v[0] for v in vis if v[1] == 'visible')
                    rec['hiddenSession'] = {'visibility': vis, 'hiddenAfterVisibleMs': round(vis[-1][0] - t_vis, 1)}
                    if time.time() - hidden_at > 8:
                        rec['hiddenSession']['confirmed'] = True
                        break
                else:
                    hidden_at = None
                    rec.pop('hiddenSession', None)
            if 'record-start' in evs and 'start' not in snaps:
                snaps['start'] = snapshot(proc.pid)
            if 'record-stop' in evs and 'stop' not in snaps:
                snaps['stop'] = snapshot(proc.pid)
            if 'start' in snaps and 'stop' not in snaps:
                thermal.append(thermal_sample())
            since = time.time() - snaps['start']['t'] if 'start' in snaps else -1
            if a.svr_timing and since >= 0 and svr_ft is None:
                svr_ft = subprocess.Popen([sys.executable, '-B', os.path.join(HERE, 'tools', 'svr_frametiming.py'),
                                           str(min(a.secs, a.svr_timing)), os.path.join(out_dir, f'{run_idx:02d}-svrtiming.json')],
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if a.trace and tracer is None and since >= a.trace_delay and 'traceInfo' not in rec:
                try:
                    tracer = Tracer(dbg_port, a.trace, os.path.join(out_dir, f'{run_idx:02d}-trace.json.gz'))
                except Exception as e:  # noqa: BLE001
                    rec['traceInfo'] = {'error': f'start: {e}'}
            if tracer is not None and time.time() - tracer.t0 >= a.trace_secs:
                try:
                    rec['traceInfo'] = tracer.finish()
                except Exception as e:  # noqa: BLE001
                    rec['traceInfo'] = {'error': f'finish: {e}'}
                tracer = None
            if a.screenshot and 'start' in snaps and 'shot' not in rec and time.time() - snaps['start']['t'] > a.secs / 2:
                rec['shot'] = vrcmd('--screenshot', timeout=10)[-400:]
            if a.cc and 'start' in snaps and 'ccPage' not in rec and time.time() - snaps['start']['t'] > min(5, a.secs / 2):
                try:
                    rec['ccPage'] = cc_page_shot(ws, os.path.join(out_dir, f'{run_idx:02d}-cc-page.png'))
                except Exception as e:  # noqa: BLE001
                    rec['ccPage'] = {'error': f'{type(e).__name__}: {e}'}
            if a.page_shot and 'start' in snaps and 'pageShot' not in rec and time.time() - snaps['start']['t'] > a.secs / 2:
                # The 2D page as viz composited it (the <video> element's own picture), to compare with the
                # WebGL texture.  (x11grab of the headset's X screen only returns black.)
                try:
                    shot = os.path.join(out_dir, f'{run_idx:02d}-page.png')
                    png = ws.call('Page.captureScreenshot', {'format': 'png'}, timeout=20)['data']
                    with open(shot, 'wb') as f:
                        f.write(base64.b64decode(png))
                    rec['pageShot'] = os.path.basename(shot)
                except Exception as e:  # noqa: BLE001
                    rec['pageShot'] = f'error: {e}'
            if 'churn=' in a.page_args:
                # Layer create/destroy check (page churn=N): the GPU process's memory over the run.
                m = gpu_mem(proc.pid)
                if m:
                    rec.setdefault('gpuMem', []).append(m)
            if a.sessions > 1:
                xr_seen.update(xr_pids(proc.pid))
            st = ws.eval("window.__xr.state")
            if st in ('done', 'error'):
                result = json.loads(ws.eval("JSON.stringify(window.__xr.result)") or 'null')
                break
            time.sleep(0.5)
        if 'stop' not in snaps and 'start' in snaps:
            snaps['stop'] = snapshot(proc.pid)
        rec['result'] = result if result else {'error': 'no result from page', 'state': ws.eval('window.__xr.state'),
                                               'events': ws.eval('window.__xr.events')}
        try:
            rec['input'] = json.loads(ws.eval("JSON.stringify(window.__xr.input || null)") or 'null')
        except (RuntimeError, ValueError) as e:
            rec['input'] = {'error': str(e)}
        props, errors = media_props(ws.events)
        rec['media'] = {'decoder': props.get('kVideoDecoderName'), 'platformDecoder': props.get('kIsPlatformVideoDecoder'),
                        'videoCodec': props.get('kVideoTracks') or props.get('kVideoCodecName'), 'errors': errors[:5]}
        rec['pids'] = {str(p): proc_role(p) for p in descendants(proc.pid)}
        time.sleep(1.0)  # let the page end the session cleanly
        if a.sessions > 1:
            rec['sessions'] = [session_record(1, rec.get('startResult'), result, xr_seen,
                                              ws.eval("!!window.__xr.sessionEnded"), proc, page_times(ws))]
            for k in range(2, a.sessions + 1):
                s_rec = extra_session(a, ws, proc, page_url, k)
                rec['sessions'].append(s_rec)
                if not s_rec['browserAlive']:
                    break
            rec['restart'] = restart_costs(rec['sessions'])
        if a.gpu_info:
            try:
                rec['gpuInfo'] = gpu_info(dbg_port, os.path.join(out_dir, f'{run_idx:02d}-gpuinfo.json'))
            except Exception as e:  # noqa: BLE001
                rec['gpuInfo'] = {'error': f'{type(e).__name__}: {e}'}
    except RuntimeError as e:
        rec['error'] = str(e)
    finally:
        if tracer is not None:
            try:
                rec['traceInfo'] = tracer.finish()
            except Exception as e:  # noqa: BLE001
                rec['traceInfo'] = {'error': f'finish: {e}'}
        if svr_ft is not None:
            try:
                svr_ft.wait(timeout=a.secs + 20)
            except subprocess.TimeoutExpired:
                svr_ft.terminate()
                svr_ft.wait(timeout=5)
            rec['svrTiming'] = svr_timing_summary(os.path.join(out_dir, f'{run_idx:02d}-svrtiming.json'))
        rec['thermal'] = thermal_summary(thermal)
        pids = set(descendants(proc.pid))
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:  # noqa: BLE001
                pass
        time.sleep(a.settle)  # vrcompositor logs the app's cumulative stats when it disconnects
        tails = log_tail(offsets)
        if a.sessions > 1:
            for s_rec in rec.get('sessions') or []:
                pids.update(s_rec.get('xrPids') or [])
        rec['steamvr'] = parse_vr_logs(tails, pids)
        if a.sessions > 1:
            rec['vrclient'] = vrclient_outcomes(tails)
            rec['coredumps'] = coredumps_since(rec['started'])
        # Which SteamVR app key the session ran under (vrcompositor names it when the app connects).
        seen = [k for k, pid in rec['steamvr'].get('appPids') or [] if pid in pids]
        seen += [k for k, _ in rec['steamvr'].get('preferred') or []
                 if k.startswith(('steam.app.', 'system.generated.openxr.')) and k not in seen]
        rec['appKeyExpected'] = a.svr_key
        rec['appKey'] = a.svr_key if a.svr_key in seen else (seen[0] if seen else None)
        if seen and a.svr_key not in seen:
            rec['appKeyMismatch'] = seen
        if (rec.get('hiddenSession') or {}).get('confirmed'):
            name = f'vrlogs-{run_idx:02d}-hidden.txt'
            with open(os.path.join(out_dir, name), 'w') as f:
                for k, v in tails.items():
                    f.write(f'===== {k}\n{v}\n')
            rec['hiddenSession']['logs'] = [name]
        if a.keep_vr_logs:
            with open(os.path.join(out_dir, f'vrlogs-{run_idx:02d}.txt'), 'w') as f:
                for k, v in tails.items():
                    f.write(f'===== {k}\n{v}\n')
        if 'start' in snaps and 'stop' in snaps:
            rec['system'] = diff_snap(snaps['start'], snaps['stop'])
        log = read(logpath)
        keys = ('V4L2', 'v4l2', 'GL_INVALID', 'glBlitFramebuffer', 'OpenXR', 'openxr', 'XR', 'FATAL', 'ERROR', 'Can\'t create buffer', 'gpu fault')
        seen = {}
        for line in log.splitlines():
            if any(k in line for k in keys):
                short = re.sub(r'^\[[^\]]*\]\s*', '', line)[:200]
                seen[short] = seen.get(short, 0) + 1
        rec['browserLog'] = [f'{n}x {s}' for s, n in sorted(seen.items(), key=lambda kv: -kv[1])[:25]]
        rec['refresh'] = refresh_info(log, rec)
        rec['activityLevelAfter'] = activity_level()
        # Video decoder (iris) firmware errors during the run, e.g. a session it refuses to admit.
        try:
            k = subprocess.run(['journalctl', '-k', '--no-pager', '-o', 'short-iso', '--since', rec['started'].replace('T', ' ')[:19]],
                               capture_output=True, text=True, timeout=10).stdout
            iris = [l.split(': ', 2)[-1] for l in k.splitlines() if 'qcom-iris' in l]
            rec['irisKernelErrors'] = {m: iris.count(m) for m in sorted(set(iris))}
        except Exception as e:
            rec['irisKernelErrors'] = {'unavailable': str(e)}
        # Other holders of the decoder node (e.g. Steam's own webhelper) limit what iris admits.
        rec['decoderHolders'] = decoder_holders()
    return rec


XR_ROLE = 'utility:device.mojom.XRDeviceService'


def xr_pids(root):
    return {p for p in descendants(root) if proc_role(p) == XR_ROLE}


SESSION_EVENTS = ('supported-check', 'supported', 'session-request', 'session-start', 'first-xr-frame', 'session-end')


def page_times(ws):
    """Wall-clock times (epoch ms) of the page's session events, from performance.timeOrigin + event t:
    first occurrence of each, last for session-end. The page is reloaded between sessions, so this is
    read before the next navigation."""
    try:
        d = json.loads(ws.eval("JSON.stringify({o: window.__xr.timeOrigin, ev: window.__xr.events})") or 'null') or {}
    except (RuntimeError, ValueError):
        return {}
    o, out = d.get('o'), {}
    if not o:
        return {}
    for e in d.get('ev') or []:
        w = e.get('what')
        if w in SESSION_EVENTS and (w == 'session-end' or w not in out):
            out[w] = round(o + e['t'], 1)
    return out


def restart_costs(sessions):
    """Per session k >= 2: endToFirstFrameMs = first XR frame of k - 'end' of k-1 (includes the harness's
    reload and the page load), endToSupportedMs = the harness's first isSessionSupported() == true after the
    reload (--sessions-wait; with 0038 this covers the XR process restart, to 100 ms), requestToFirstFrameMs
    and requestToStartMs within k, supportedCheckMs (the page's own isSessionSupported call)."""
    out = []
    for prev, cur in zip(sessions, sessions[1:]):
        p, c = prev.get('times') or {}, cur.get('times') or {}
        d = lambda x, y: round(x - y) if x is not None and y is not None else None
        out.append({'session': cur['session'],
                    'endToFirstFrameMs': d(c.get('first-xr-frame'), p.get('session-end')),
                    'endToRequestMs': d(c.get('session-request'), p.get('session-end')),
                    'endToSupportedMs': d(c.get('supported-ready'), p.get('session-end')),
                    'supportedCheckMs': d(c.get('supported'), c.get('supported-check')),
                    'requestToStartMs': d(c.get('session-start'), c.get('session-request')),
                    'requestToFirstFrameMs': d(c.get('first-xr-frame'), c.get('session-request'))})
    return out


def session_record(k, start_result, result, xr_seen, session_end_event, proc, times=None):
    """One immersive session of a --sessions run."""
    s = (result or {}).get('summary') or {}
    xr = s.get('xr') or {}
    err = (result or {}).get('error') if result else 'no result from page'
    return {'session': k, 'xrPids': sorted(xr_seen), 'startResult': start_result,
            'frames': xr.get('frames'), 'fps': xr.get('fps'), 'refreshHz': xr.get('refreshHz'),
            'sessionEndEvent': bool(session_end_event),
            # The page finished its recording, ended the session itself and saw the 'end' event.
            'endedNormally': bool(result) and not err and bool(session_end_event),
            'error': err, 'browserAlive': proc.poll() is None, 'times': times or {}}


def extra_session(a, ws, proc, page_url, k):
    """Session k (>= 2) of a --sessions run: the same tab reloads the page and starts again."""
    seen = set()
    for _ in range(20):  # the previous session's 'end' (finishRun() ended it)
        try:
            if ws.eval("!window.__xr || !!window.__xr.sessionEnded"):
                break
        except RuntimeError:
            break
        time.sleep(0.25)
    t0 = time.time()
    ws.call('Page.navigate', {'url': page_url})
    for _ in range(60):
        try:
            if ws.eval("window.__xr && window.__xr.state") == 'ready':
                break
        except RuntimeError:
            pass
        time.sleep(0.25)
    # As a page that waits for its 'devicechange': with 0038 the XR process is replaced after each session,
    # and until the new one has reported its runtime isSessionSupported() is false and requestSession() is
    # rejected. --sessions-wait 0 requests at once instead (that rejection is then the result).
    supported_at, unsupported = None, 0
    wait_end = time.time() + a.sessions_wait
    while a.sessions_wait > 0 and time.time() < wait_end:
        try:
            r = ws.call('Runtime.evaluate', {'expression': "navigator.xr.isSessionSupported('immersive-vr')",
                                             'awaitPromise': True, 'returnByValue': True}, timeout=10)
            ok = r.get('result', {}).get('value') is True
        except RuntimeError:
            ok = False
        if ok:
            supported_at = round(time.time() * 1000, 1)
            break
        unsupported += 1
        time.sleep(0.1)
    try:
        r = ws.call('Runtime.evaluate', {'expression': 'window.__start()', 'userGesture': True, 'awaitPromise': True,
                                         'returnByValue': True}, timeout=60)
        start_result = r.get('result', {}).get('value')
    except RuntimeError as e:
        start_result = f'error: {e}'
    result, ended = None, False
    deadline = time.time() + a.warm + a.secs + 60
    while time.time() < deadline and proc.poll() is None:
        seen.update(xr_pids(proc.pid))
        try:
            st = ws.eval("window.__xr.state")
        except RuntimeError:
            st = None
        if st in ('done', 'error'):
            result = json.loads(ws.eval("JSON.stringify(window.__xr.result)") or 'null')
            break
        time.sleep(0.5)
    for _ in range(20):
        try:
            ended = bool(ws.eval("!!window.__xr.sessionEnded"))
        except RuntimeError:
            break
        if ended:
            break
        time.sleep(0.25)
    times = page_times(ws)
    if supported_at is not None:
        times['supported-ready'] = supported_at
    rec = session_record(k, start_result, result, seen, ended, proc, times)
    rec['startToDoneS'] = round(time.time() - t0, 1)
    rec['unsupportedAnswers'] = unsupported
    print(f"  session {k}: xr pid {rec['xrPids']} frames={rec['frames']} fps={rec['fps']} "
          f"endedNormally={rec['endedNormally']}" + (f" error={rec['error']}" if rec['error'] else ''), flush=True)
    return rec


VRCLIENT_PATTERNS = (
    ('startup', re.compile(r'startup with PID=(\d+)')),
    ('session', re.compile(r'Changing app type from VRApplication_OpenXRInstance to VRApplication_OpenXRScene')),
    ('sessionEnd', re.compile(r'Changing app type from VRApplication_OpenXRScene to VRApplication_OpenXRInstance')),
    ('shutdown', re.compile(r'VR_Shutdown called')),
    ('exportDeviceAssert', re.compile(r'ASSERT: "pVulkanDevice->m_pDevice == m_pExportDevice"')),
    ('waitSemaphoresFailed', re.compile(r'vkQueueSubmit to wait on semaphores failed')),
)


def vrclient_outcomes(tails):
    """Per process in this run's part of vrclient_.txt: its sessions, whether each one reached
    VR_Shutdown, and the stale-state signs of fork 0038's bug. Lines after a process's last
    "startup" belong to it (only the browser's processes log there during a run)."""
    text = next((v for k, v in tails.items() if os.path.basename(k) == 'vrclient_.txt'), '')
    procs, cur = {}, None
    for line in text.splitlines():
        for what, rx in VRCLIENT_PATTERNS:
            m = rx.search(line)
            if not m:
                continue
            if what == 'startup':
                cur = procs.setdefault(m.group(1), {'startups': 0, 'sessions': 0, 'sessionEnds': 0, 'shutdowns': 0,
                                                    'exportDeviceAssert': 0, 'waitSemaphoresFailed': 0, 'seq': ''})
                cur['startups'] += 1
                cur['seq'] += 'I'
            elif cur is not None:
                cur[what + 's' if what in ('session', 'sessionEnd', 'shutdown') else what] += 1
                cur['seq'] += {'session': 'S', 'sessionEnd': 'e', 'shutdown': 'x'}.get(what, '!')
            break
    for p in procs.values():
        if p['exportDeviceAssert']:
            p['outcome'] = 'ASSERT m_pExportDevice'
        elif p['waitSemaphoresFailed']:
            p['outcome'] = 'wait on semaphores failed'
        elif p['startups'] and p['shutdowns'] >= p['startups']:
            p['outcome'] = 'reached VR_Shutdown'
        else:
            p['outcome'] = 'cut off (no VR_Shutdown after its last startup)'
    return procs


def coredumps_since(started):
    """systemd-coredump entries since the run started (PID, signal, executable)."""
    since = started.replace('T', ' ')[:19]
    try:
        out = subprocess.run(['coredumpctl', 'list', '--no-pager', '--no-legend', '--since', since],
                             capture_output=True, text=True, timeout=20)
    except Exception as e:  # noqa: BLE001
        return {'unavailable': str(e)}
    rows = []
    for line in out.stdout.splitlines():
        f = line.split()
        # TIME (weekday date time tz) PID UID GID SIG COREFILE EXE [SIZE]
        if len(f) >= 9 and f[4].isdigit():
            rows.append({'time': ' '.join(f[0:4]), 'pid': int(f[4]), 'sig': f[7], 'exe': f[9] if len(f) > 9 else f[8]})
    return rows if rows or out.returncode in (0, 1) else {'error': out.stderr.strip()[:300]}


def refresh_info(log, rec):
    """The display rate: what fork patch 0028 logged (rate list, current), what SteamVR selected and
    preferred for the app, and the rate the session ran at (from predicted display times)."""
    lines = [re.sub(r'^\[[^\]]*\]\s*', '', l)[:200] for l in log.splitlines() if 'WebXR display refresh rate' in l]
    svr = rec.get('steamvr') or {}
    info = {'rates': None, 'currentAtStart': None, 'log': lines[:20],
            'selectedMode': svr.get('refresh'), 'preferred': svr.get('preferred')}
    for l in lines:
        m = re.search(r'refresh rates: \[([^\]]*)\] Hz.*current ([\d.]+) Hz', l)
        if m and info['rates'] is None:
            info['rates'] = [float(x) for x in m.group(1).split(',') if x.strip()]
            info['currentAtStart'] = float(m.group(2))
    s = ((rec.get('result') or {}).get('summary') or {})
    info['measuredHz'] = (s.get('xr') or {}).get('refreshHz')
    cad = ((s.get('videoCadence') or {}).get('cadence') or {})
    info['judder'], info['offPattern'] = cad.get('judder'), cad.get('offPattern')
    return info


def brief(rec):
    r = rec.get('result') or {}
    s = r.get('summary') or {}
    xr, up, cad, rv, pq = s.get('xr') or {}, s.get('upload') or {}, s.get('videoCadence') or {}, s.get('rvfc') or {}, s.get('playbackQuality') or {}
    iv = xr.get('intervalMs') or {}
    cum = [c for c in rec.get('steamvr', {}).get('cumulative', []) if c.get('isBrowser')]
    c = cum[-1] if cum else {}
    tot = c.get('Total', {})
    return (f"{rec['clip']:<34} {rec['variant']:<5} xr={xr.get('fps')}fps p95={iv.get('p95')} max={iv.get('max')} "
            f"up/s={up.get('perSec')} upMs50={((up.get('cpuMs') or {}).get('p50'))} vid/s={cad.get('uniquePerSec')} "
            f"skip={cad.get('skippedVideoFrames')} rep={cad.get('repeatRunHistogram')} rvfc/s={rv.get('callbacksPerSec')} "
            f"Hz={xr.get('refreshHz')} cad={(cad.get('cadence') or {}).get('refreshesPerVideoFrame')} judder={(cad.get('cadence') or {}).get('judder')} "
            f"drop={pq.get('dropped')}/{pq.get('total')} dec={rec.get('media', {}).get('decoder')} "
            f"svr={tot.get('presents')}/{tot.get('dropped')}/{tot.get('reprojected')} app={c.get('appCpuMs')}/{c.get('appGpuMs')}ms"
            f" key={rec.get('appKey')!r} mode={(rec.get('steamvr') or {}).get('refresh')} fb={(r.get('layer') or {}).get('fbW')}x{(r.get('layer') or {}).get('fbH')}"
            + (f" raf={s['raf']}" if s.get('raf') else '')
            + (f" check={s['check']}" if s.get('check') else '')
            + (' input=' + '; '.join(f"{x.get('hand')}:{x.get('buttons')}b {','.join(x.get('profiles') or [])}"
                                     for x in ((rec.get('input') or {}).get('sources') or {}).values())
               + f" presses={len((rec.get('input') or {}).get('presses') or [])}"
               if (rec.get('input') or {}).get('sources') else '')
            + (f" gpuMem(t,pssKiB,drmResKiB,drmTotKiB) first={rec['gpuMem'][0]} max={max(rec['gpuMem'], key=lambda m: m[2] or 0)} last={rec['gpuMem'][-1]}"
               if rec.get('gpuMem') else '')
            + (f" ERROR={rec.get('error') or r.get('error')}" if rec.get('error') or r.get('error') else '')
            + (' HIDDEN-SESSION' if (rec.get('hiddenSession') or {}).get('confirmed') else '')
            + (' (retry after a hidden session)' if rec.get('hiddenSessionRetried') else '')
            + (' sessions=' + ' '.join(f"{x['session']}:pid{x['xrPids']}/{x['frames']}f/{'ok' if x['endedNormally'] else 'BAD'}"
                                       for x in rec['sessions'])
               + ' vrclient=' + ' '.join(f"{p}:{v['seq']}:{v['outcome']}" for p, v in (rec.get('vrclient') or {}).items())
               + f" coredumps={len(rec['coredumps']) if isinstance(rec.get('coredumps'), list) else rec.get('coredumps')}"
               + ' restartMs=' + ','.join(f"{x['endToSupportedMs']}/{x['endToFirstFrameMs']}"
                                          for x in rec.get('restart') or [])
               if rec.get('sessions') else ''))


def main():
    global LOCK, SVR_STATE, PRODUCT_APP_NAME
    if len(sys.argv) == 3 and sys.argv[1] == '--steamvr-guard':
        guard_main(int(sys.argv[2]))
        return
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--chrome', required=True, help='the chrome binary (or a wrapper script) to test')
    ap.add_argument('--preset', default='frame', choices=sorted(PRESETS),
                    help="frame: the project's launcher switches (default); xr: the same with the sandbox off and "
                         "--test-type; plain: only --enable-features=OpenXR")
    ap.add_argument('--lock', default=None, help=f'device lock file (default $TEST_XR_LOCK or {LOCK})')
    ap.add_argument('--app-name', default=PRODUCT_APP_NAME,
                    help="the OpenXR application name the build presents (patch 0029), for its SteamVR key "
                         "system.generated.openxr.<name lower-cased>.")
    ap.add_argument('--app-key', default=None,
                    help='the SteamVR app key to use for --steamvr-* and to expect in the logs, if not derived')
    ap.add_argument('--flag', action='append', default=[], help='extra chrome switch, repeatable')
    ap.add_argument('--steamvr-refresh', type=int, default=None, metavar='HZ',
                    help="SteamVR per-app preferredRefreshRate for the session's app key, for each browser run "
                         "only (set and put back while holding the device lock; see DeviceRun)")
    ap.add_argument('--steamvr-height', type=int, default=None, metavar='PX',
                    help='SteamVR per-app resolutionOverride (render height per eye), same handling')
    ap.add_argument('--clips', nargs='*', default=None, help='clips in media/ (default: the ctr_ matrix; with --cc all cc_ clips)')
    ap.add_argument('--variants', nargs='*', default=None, help="default: tex rvfc three; with --cc: tex")
    ap.add_argument('--cc', action='store_true', help='colour check on cc_ clips: PASS/FAIL per clip x variant x {webgl, canvas, page}')
    ap.add_argument('--cc-tol', type=int, default=10, help='largest allowed per-channel error of a patch, 8-bit levels')
    ap.add_argument('--page-args', default='', help="extra page URL parameters, e.g. 'aa=0&fbs=0.8'")
    ap.add_argument('--secs', type=int, default=25)
    ap.add_argument('--warm', type=int, default=4)
    ap.add_argument('--settle', type=float, default=3.0)
    ap.add_argument('--window', default='1280,720')
    ap.add_argument('--steam-app-id', default='',
                    help="SteamAppId to present to SteamVR, so it applies that app's settings (steam.app.<id>); "
                         "default none, as the product")
    ap.add_argument('--product-key', action='store_true',
                    help="run as the product does: no SteamAppId, so SteamVR uses the browser's own key "
                         "(system.generated.openxr.chromium frame. with patch 0029, else chromium <major>.); "
                         "binding files SteamVR writes for it during the run are removed afterwards")
    ap.add_argument('--extension', action='append', default=[], metavar='DIR',
                    help='unpacked extension to load (--load-extension), repeatable')
    ap.add_argument('--no-extensions', dest='extensions', action='store_false', help="ignore --extension")
    ap.add_argument('--unattended', action='store_true', help='keep SteamVR compositing while nobody wears the headset '
                    '(power.pauseCompositorOnStandby=0 for each browser run, put back afterwards, under the device lock)')
    ap.add_argument('--wait-worn', action='store_true', help='wait (up to 10 min) until SteamVR reports the headset in use')
    ap.add_argument('--screenshot', action='store_true', help='take a SteamVR screenshot mid-run (vrcmd --screenshot)')
    ap.add_argument('--msrtt', choices=('off', 'on', 'ext1'), default='off',
                    help="multisampled render-to-texture GL extensions: off = the preset's --disable-gl-extensions "
                         "(all disabled, the launcher's setting), on = all exposed, ext1 = only "
                         "GL_EXT_multisampled_render_to_texture exposed")
    ap.add_argument('--env', action='append', default=[], metavar='K=V',
                    help='environment variable for the browser (and so its GPU/XR processes), repeatable, '
                         'e.g. TU_DEBUG=perf')
    ap.add_argument('--gpu-info', action='store_true',
                    help='at the end of each run save chrome://gpu (text) and SystemInfo.getInfo as NN-gpuinfo.json')
    ap.add_argument('--page-shot', action='store_true', help='DevTools screenshot of the 2D page (and its <video>) mid-run')
    ap.add_argument('--keep-vr-logs', action='store_true')
    ap.add_argument('--no-retry-hidden', dest='retry_hidden', action='store_false',
                    help="don't retry a run whose session SteamVR hid right after showing it (default: retry once, "
                         "keeping that attempt's logs and recording it as hiddenSessionRetried)")
    ap.add_argument('--trace', default='', metavar='CATS',
                    help="Chromium trace (all processes, DevTools Tracing) of --trace-secs of the recording window, "
                         "e.g. 'toplevel,gpu,gpu.service,viz,xr,media'; NN-trace.json.gz, see tools/trace_stages.py")
    ap.add_argument('--trace-delay', type=float, default=3.0, help='seconds into the recording window to start the trace')
    ap.add_argument('--trace-secs', type=float, default=4.0)
    ap.add_argument('--svr-timing', type=float, default=0, metavar='SECS',
                    help='SteamVR per-frame compositor timing for SECS of the recording window (tools/svr_frametiming.py, '
                         'OpenVR background app, read-only); NN-svrtiming.json and svrTiming in the run JSON')
    ap.add_argument('--sessions', type=int, default=1, metavar='N',
                    help='N consecutive immersive sessions in one browser and tab (the page is reloaded between them); '
                         'records the XR process PID, frames and end of each, then coredumps and the vrclient outcome '
                         'per XR process (fork 0038 check)')
    ap.add_argument('--sessions-wait', type=float, default=20, metavar='SECS',
                    help='--sessions: after each reload, poll isSessionSupported() every 100 ms for up to SECS before '
                         'starting, as a page waiting for devicechange would (default 20; 0: start at once)')
    ap.add_argument('--pre-idle', type=float, default=0, metavar='SECS',
                    help='before the (first) session, ask isSessionSupported() every 5 s for SECS with no session '
                         '(the XR process polls the device meanwhile); records preIdle {answers, xrPids}')
    ap.add_argument('--lock-wait', type=int, default=900)
    ap.add_argument('--out', default=os.path.join(HERE, 'results', time.strftime('%Y%m%d-%H%M%S')))
    ap.add_argument('--label', default='')
    a = ap.parse_args()
    if a.lock:
        LOCK = os.path.abspath(os.path.expanduser(a.lock))
        SVR_STATE = os.path.join(os.path.dirname(LOCK), 'steamvr-settings.state')
        os.environ['TEST_XR_LOCK'] = LOCK  # for the --steamvr-guard child
    PRODUCT_APP_NAME = a.app_name

    chrome = os.path.expanduser(a.chrome)
    if not os.access(chrome, os.X_OK):
        print(f'no browser at {chrome} (pass --chrome)', file=sys.stderr)
        sys.exit(2)
    if a.clips is None:
        a.clips = sorted(f for f in os.listdir(os.path.join(HERE, 'media')) if f.startswith('cc_') and f.endswith('.mp4')) \
            if a.cc else DEFAULT_CLIPS
    if a.variants is None:
        a.variants = ['tex'] if a.cc else DEFAULT_VARIANTS
    if a.cc and not a.clips:
        print('no cc_ clips in media/ (tools/make-cc-clips.sh)', file=sys.stderr)
        sys.exit(2)
    os.makedirs(a.out, exist_ok=True)
    # SIGTERM/SIGINT/SIGHUP end the run through the finally blocks, so DeviceRun puts the
    # SteamVR settings back and releases the lock (SIGKILL: the guard process does it).
    def stop(*_):
        sys.exit(1)
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        if signal.getsignal(sig) != signal.SIG_IGN:  # keep nohup's ignored SIGHUP
            signal.signal(sig, stop)
    if a.wait_worn:
        print('waiting for the headset to be worn (SteamVR activity level 1)...', flush=True)
        end = time.time() + 600
        while time.time() < end and activity_level() != 1:
            time.sleep(2)
        print('activity level now', activity_level(), flush=True)

    web_port = free_port()
    handler = lambda *x: RangeHandler(*x, directory=HERE)
    class Quiet(http.server.ThreadingHTTPServer):
        daemon_threads = True
        def handle_error(self, request, client_address):
            # The media element drops range requests all the time; not an error.
            if not isinstance(sys.exc_info()[1], (ConnectionError, BrokenPipeError)):
                super().handle_error(request, client_address)
    srv = Quiet(('127.0.0.1', web_port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{web_port}'
    profile = tempfile.mkdtemp(prefix='test-xr.')
    version = subprocess.run([chrome, '--version'], capture_output=True, text=True).stdout.strip()
    a.svr_wanted = {SVR_NAMES[k]: v for k, v in (('refresh', a.steamvr_refresh), ('height', a.steamvr_height)) if v}
    if a.product_key:
        a.steam_app_id = ''
    a.svr_key = a.app_key or svr_app_key(a.steam_app_id, version, chrome)
    if a.svr_wanted and not a.svr_key:
        print(f'cannot tell the SteamVR app key (no --steam-app-id, version {version!r})', file=sys.stderr)
        sys.exit(2)
    meta = {'chrome': chrome, 'version': version, 'preset': a.preset, 'label': a.label, 'pageArgs': a.page_args,
            'steamAppId': a.steam_app_id, 'appKeyExpected': a.svr_key,
            'unattended': a.unattended,
            'gpuMaxFreq': read(f'{GPU_DEVFREQ}/max_freq').strip(), 'governor': read(f'{GPU_DEVFREQ}/governor').strip(),
            'steamvr': vrcmd('--stats').strip()}
    print(f'{version}  preset={a.preset}  SteamVR key {a.svr_key!r}  out={a.out}', flush=True)
    ok = True
    started_any = False
    idx = 0
    cc_rows = []
    input_rows = []
    try:
        for clip in a.clips:
            for variant in a.variants:
                idx += 1
                rec = run_one(a, chrome, profile, base, clip, variant, a.out, idx)
                rec['meta'] = meta
                stem = f'{idx:02d}-{clip.rsplit(".", 1)[0]}-{variant}'
                snap = (rec.get('result') or {}).get('snap')
                if snap and str(snap.get('png', '')).startswith('data:image/png;base64,'):
                    with open(os.path.join(a.out, stem + '-texture.png'), 'wb') as f:
                        f.write(base64.b64decode(snap.pop('png').split(',', 1)[1]))
                    snap['file'] = stem + '-texture.png'
                with open(os.path.join(a.out, stem + '.json'), 'w') as f:
                    json.dump(rec, f, indent=1)
                print(brief(rec), flush=True)
                if a.cc:
                    dec = (rec.get('media') or {}).get('decoder')
                    for check, v in cc_verdicts(rec, a.cc_tol):
                        cc_rows.append({'clip': clip, 'variant': variant, 'check': check, 'decoder': dec, **v})
                        detail = f"maxErr={v['maxErr']}" if 'maxErr' in v else ''
                        print(f"{'PASS' if v['pass'] else 'FAIL'} cc {check:<6} {clip:<38} {variant:<5} {detail:<10} "
                              f"tol={a.cc_tol} dec={dec}" + (f" -- {v['why']}" if v.get('why') else ''), flush=True)
                        if not v['pass']:
                            ok = False
                if variant == 'input':
                    for check, v in input_verdicts(rec):
                        input_rows.append({'variant': variant, 'check': check, **v})
                        detail = ' '.join(f'{k}={v[k]}' for k in ('got', 'want', 'why') if k in v)
                        print(f"{'PASS' if v['pass'] else 'FAIL'} input {check:<15} {detail}", flush=True)
                        if not v['pass']:
                            ok = False
                if rec.get('launchToDevtoolsS') is not None:
                    started_any = True
                if rec.get('error') or not (rec.get('result') or {}).get('summary'):
                    ok = False
    finally:
        if a.cc:
            with open(os.path.join(a.out, 'cc-summary.json'), 'w') as f:
                json.dump({'meta': meta, 'tol': a.cc_tol, 'checks': cc_rows}, f, indent=1)
            npass = sum(1 for x in cc_rows if x['pass'])
            print(f"cc: {npass} PASS, {len(cc_rows) - npass} FAIL  ({a.out}/cc-summary.json)", flush=True)
        if input_rows:
            with open(os.path.join(a.out, 'input-summary.json'), 'w') as f:
                json.dump({'meta': meta, 'checks': input_rows}, f, indent=1)
            npass = sum(1 for x in input_rows if x['pass'])
            print(f"input: {npass} PASS, {len(input_rows) - npass} FAIL  ({a.out}/input-summary.json)", flush=True)
        shutil.rmtree(profile, ignore_errors=True)
        srv.shutdown()
    sys.exit(0 if ok else (1 if started_any else 2))


if __name__ == '__main__':
    main()
