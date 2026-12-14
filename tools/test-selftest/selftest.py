#!/usr/bin/env python3
"""Video-decode self-test for a Chromium build on the Steam Frame.

Runs on the headset (python3, standard library only). Starts the given chrome
binary on gamescope's X display with a throwaway profile, plays each clip of
the media directory, and reports per clip which decoder Chromium picked
(hardware or software), how many frames reached the page, whether a seek
recovers, and whether the pixels a page reads back (2D canvas and WebGL
texture) are a real picture.

  selftest.py --chrome <chrome binary or shim> [--preset frame|frame-tsync|xr|mm|plain]
              [--flag=--foo ...] [--clips a.mp4 b.mp4] [--media DIR] [--seconds 6]
              [--json out.json] [--lock FILE [--lock-wait SECS]]

The clips are made by make-media.sh (FFmpeg test patterns; nothing is in the
repository). --lock FILE (or $SELFTEST_LOCK) holds flock(2) on FILE for the
browser's whole run, as flock(1) does, so tools sharing a device take turns.

Exit code 0: every clip played on the decoder it is expected to use (hardware,
except clips listed in SOFTWARE_EXPECTED) with a readable picture. 1: something
failed. 2: the browser did not start. 3: the lock was not free in time.
Nothing outside the temporary profile is touched.

The report also records the GPU process sandbox state (seccomp mode from
/proc/<pid>/status of the --type=gpu-process child, and GPUInfo.sandboxed from
DevTools SystemInfo.getInfo, the data behind chrome://gpu) and the Skia / ANGLE
backends in use.
"""
import argparse, base64, fcntl, glob, http.server, json, os, shutil, signal, socket, struct
import subprocess, sys, tempfile, threading, time, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))

PRESETS = {
    # What tools/chromium-frame.sh passes on a normal start (sandbox on);
    # keep in sync with it. The harness itself adds --user-data-dir,
    # --ozone-platform=x11, --window-position/--window-size (the launcher sizes
    # the window to the screen), --no-first-run, --no-default-browser-check,
    # --password-store=basic and --enable-logging=stderr, as the launcher does.
    'frame': [
        '--use-angle=vulkan',
        '--disable-gl-extensions=GL_EXT_multisampled_render_to_texture GL_EXT_multisampled_render_to_texture2 GL_OVR_multiview_multisampled_render_to_texture',
        '--disable-blink-features=WebXRLayers',
        '--enable-features=OpenXR,Vulkan,DefaultANGLEVulkan,VulkanFromANGLE,AcceleratedVideoDecoder,PreferV4L2VideoAcceleration',
    ],
    # 'frame' plus patch 0027's opt-in feature (GPU seccomp-BPF with
    # TSYNC while driver threads run). Builds without 0027 ignore the name.
    'frame-tsync': [
        '--use-angle=vulkan',
        '--disable-gl-extensions=GL_EXT_multisampled_render_to_texture GL_EXT_multisampled_render_to_texture2 GL_OVR_multiview_multisampled_render_to_texture',
        '--disable-blink-features=WebXRLayers',
        '--enable-features=OpenXR,Vulkan,DefaultANGLEVulkan,VulkanFromANGLE,AcceleratedVideoDecoder,PreferV4L2VideoAcceleration,GpuSandboxWithDriverThreads',
    ],
    # What Chromium XR 157 ships with (its launch.sh), minus XR-only switches.
    'xr': [
        '--enable-features=OpenXR,Vulkan,DefaultANGLEVulkan,VulkanFromANGLE,AcceleratedVideoDecoder,PreferV4L2VideoAcceleration',
        '--use-angle=vulkan',
        '--disable-seccomp-filter-sandbox', '--test-type',
    ],
    # mmis1000's launcher flags.
    'mm': [
        '--enable-features=OpenXR,AcceleratedVideoDecoder,Vulkan,AudioVideoTracks',
        '--use-gl=angle', '--use-angle=vulkan',
        '--disable-features=VulkanFromANGLE,DefaultANGLEVulkan',
    ],
    'plain': [],
}

# Clips (by file-name prefix) that are meant to play on a software decoder:
# VP9 is not offered from the Steam Frame's iris decoder (patch 0006, firmware
# crashes when a VP9 session is closed), libvpx plays it. Every other clip
# (h264_, hevc_, av1_: AV1 through V4L2 needs patch 0007 and its args.gn lines)
# must report a hardware decoder.
SOFTWARE_EXPECTED = ('vp9_',)


def expects_hardware(clip):
    return not os.path.basename(clip).startswith(SOFTWARE_EXPECTED)


class RangeHandler(http.server.SimpleHTTPRequestHandler):
    """Static files with single-range support (video seeking needs it)."""
    def log_message(self, *a):
        pass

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


class Handler(RangeHandler):
    """t.html from this directory, /media/<clip> from the media directory."""
    def __init__(self, *args, directory=None, media=None, **kw):
        self.media = media
        super().__init__(*args, directory=directory, **kw)

    def translate_path(self, path):
        clean = path.split('?', 1)[0].split('#', 1)[0]
        if clean.startswith('/media/') and self.media:
            name = os.path.basename(urllib.parse.unquote(clean))
            return os.path.join(self.media, name)
        return super().translate_path(path)


def take_lock(path, wait):
    """Blocking flock(2) on path, queued like flock(1); held until exit."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o666)

    def expired(*_):
        raise TimeoutError
    old = signal.signal(signal.SIGALRM, expired)
    signal.alarm(max(1, wait))
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
    except TimeoutError:
        os.close(fd)
        raise RuntimeError(f'lock {path} not free after {wait} s')
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)
    return fd


class Server(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # The browser drops range requests it no longer needs (seeks, src swaps).
        if not isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
            super().handle_error(request, client_address)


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
            self.s.settimeout(10)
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

    def pump(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            m = self._recv(max(0.05, end - time.time()))
            if m is not None:
                self.events.append(m)


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


def session_env():
    env = dict(os.environ)
    env.pop('LD_PRELOAD', None)
    env.setdefault('DISPLAY', ':0')
    env.setdefault('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}')
    return env


def player_media_urls(events):
    """playerId -> media URL, from the players' kLoad events."""
    urls = {}
    for e in events:
        if e.get('method') != 'Media.playerEventsAdded':
            continue
        pid = e.get('params', {}).get('playerId')
        for ev in e.get('params', {}).get('events', []):
            try:
                value = json.loads(ev.get('value', '{}'))
            except (TypeError, ValueError):
                continue
            if value.get('event') == 'kLoad' and value.get('url'):
                urls[pid] = value['url']
    return urls


def run_clip(ws, base, clip, seconds):
    # Media events are per player and can arrive late: an 8K clip that fails
    # right before a VP9 clip delivered its errors during the VP9 page. A
    # player belongs to this clip only if its kLoad URL is this clip's file;
    # events of other players are reported (otherPlayerErrors), not counted.
    ws.events.clear()
    ws.call('Page.navigate', {'url': f'{base}/t.html?src=media/{clip}&t={seconds}'})
    result = None
    end = time.time() + seconds + 12
    while time.time() < end:
        ws.pump(1.0)
        r = ws.call('Runtime.evaluate', {'expression': 'JSON.stringify(window.__result||null)', 'returnByValue': True})
        val = r.get('result', {}).get('value')
        if val and val != 'null':
            result = json.loads(val)
            break
    ws.pump(0.5)  # late events of this page's player
    urls = player_media_urls(ws.events)
    mine = {pid for pid, url in urls.items() if url.split('?')[0].endswith('/media/' + clip)}
    props, errors, messages, other_errors = {}, [], [], []
    for e in ws.events:
        m, p = e.get('method'), e.get('params', {})
        if not (m or '').startswith('Media.') or m == 'Media.playersCreated':
            continue
        pid = p.get('playerId')
        if pid not in mine:
            if m == 'Media.playerErrorsRaised':
                who = urls.get(pid, 'unknown player').rsplit('/', 1)[-1]
                for err in p.get('errors', []):
                    other_errors.append(f"{who}: {err.get('errorType', '')} code={err.get('code', '')}")
            continue
        if m == 'Media.playerPropertiesChanged':
            for kv in p.get('properties', []):
                props[kv['name']] = kv['value']
        elif m == 'Media.playerErrorsRaised':
            for err in p.get('errors', []):
                errors.append(f"{err.get('errorType', '')} code={err.get('code', '')} {json.dumps(err.get('data', ''))[:160]}")
        elif m == 'Media.playerMessagesLogged':
            for msg in p.get('messages', []):
                if msg.get('level') in ('error', 'warning'):
                    messages.append(f"{msg.get('level')}: {msg.get('message', '')[:200]}")
    res = result or {'why': 'no result from page'}
    decoder = props.get('kVideoDecoderName') or None
    hardware = str(props.get('kIsPlatformVideoDecoder', '')).lower() == 'true'
    def real(px):
        return bool(px) and 'error' not in px and px.get('range', 0) > 20
    played = (res.get('presented', 0) >= seconds * 10 and res.get('afterSeekPresented', 0) >= 10
              and not res.get('error') and not errors)
    want_hw = expects_hardware(clip)
    return {
        'clip': clip, 'decoder': decoder, 'hardware': hardware, 'expectHardware': want_hw,
        'size': f"{res.get('width', 0)}x{res.get('height', 0)}",
        'presented': res.get('presented', 0), 'afterSeek': res.get('afterSeekPresented', 0),
        'decoded': res.get('decoded'), 'dropped': res.get('dropped'),
        'canvas2d': res.get('pixels2d'), 'webgl': res.get('pixelsGl'),
        'canPlay': res.get('canPlay'), 'pageError': res.get('error'),
        'mediaErrors': errors[:5], 'mediaMessages': messages[:8],
        'players': len(mine), 'otherPlayerErrors': other_errors[:5],
        'played': played, 'picture2d': real(res.get('pixels2d')), 'pictureGl': real(res.get('pixelsGl')),
        'pass': played and hardware == want_hw and real(res.get('pixels2d')) and real(res.get('pixelsGl')),
    }


def proc_session(pid):
    """Session id of a process (field 6 of /proc/<pid>/stat), or None."""
    try:
        stat = open(f'/proc/{pid}/stat').read()
        return int(stat.rsplit(')', 1)[1].split()[3])
    except (OSError, ValueError, IndexError):
        return None


def proc_status(pid, keys=('Seccomp', 'Seccomp_filters', 'NoNewPrivs')):
    out = {}
    try:
        for line in open(f'/proc/{pid}/status'):
            k, _, v = line.partition(':')
            if k in keys:
                out[k] = v.strip()
    except OSError:
        pass
    return out


def proc_ppid(pid):
    try:
        return int(open(f'/proc/{pid}/stat').read().rsplit(')', 1)[1].split()[1])
    except (OSError, ValueError, IndexError):
        return None


def gpu_processes(session):
    """PIDs of --type=gpu-process processes of the browser started as pid
    `session` (its own session): in that session or descended from it (a
    build may move its children to a new session)."""
    pids = []
    if not os.path.isdir('/proc'):
        return pids
    for d in os.listdir('/proc'):
        if not d.isdigit():
            continue
        try:
            # Zygote children rewrite argv into one space-separated string.
            cmd = open(f'/proc/{d}/cmdline', 'rb').read().replace(b'\0', b' ').split()
        except OSError:
            continue
        if b'--type=gpu-process' not in cmd:
            continue
        hit = proc_session(d) == session
        p, hops = int(d), 0
        while not hit and p and p > 1 and hops < 64:
            p, hops = proc_ppid(p), hops + 1
            hit = p == session
        if hit:
            pids.append(int(d))
    return sorted(pids)


def gpu_state(dbg_port, session):
    """GPU process sandbox state and graphics backends (chrome://gpu data)."""
    st = {}
    try:
        ver = json.load(urllib.request.urlopen(f'http://127.0.0.1:{dbg_port}/json/version', timeout=5))
        bws = WS(ver['webSocketDebuggerUrl'])
        try:
            info = bws.call('SystemInfo.getInfo', timeout=30).get('gpu', {})
            aux = info.get('auxAttributes', {})
            for k in ('sandboxed', 'skiaBackendType', 'glImplementationParts', 'displayType',
                      'glRenderer', 'glVersion', 'passthroughCmdDecoder', 'vulkanVersion', 'supportsVulkan'):
                if k in aux:
                    st[k] = aux[k]
            st['featureStatus'] = info.get('featureStatus', {})
            st['videoDecoding'] = sorted(
                f"{d.get('profile')} {d.get('maxResolution', {}).get('width')}x{d.get('maxResolution', {}).get('height')}"
                for d in info.get('videoDecoding', []))
            procs = bws.call('SystemInfo.getProcessInfo', timeout=10).get('processInfo', [])
            st['devtoolsGpuPids'] = [p.get('id') for p in procs if 'gpu' in str(p.get('type', '')).lower()]
        finally:
            bws.s.close()
    except (OSError, RuntimeError, ValueError, KeyError) as e:
        st['devtoolsError'] = str(e)
    pids = gpu_processes(session) or [p for p in st.get('devtoolsGpuPids', []) if isinstance(p, int)]
    st['gpuPids'] = pids
    if pids:
        status = proc_status(pids[-1])
        st['seccomp'] = int(status['Seccomp']) if status.get('Seccomp', '').isdigit() else status.get('Seccomp')
        st['seccompFilters'] = status.get('Seccomp_filters')
        st['noNewPrivs'] = status.get('NoNewPrivs')
    # Seccomp 2 = filter mode: the GPU process runs under its seccomp-BPF policy.
    st['seccompOn'] = st.get('seccomp') == 2
    return st


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--chrome', required=True, help='chrome binary, or a shim that starts it')
    ap.add_argument('--preset', default='frame', choices=sorted(PRESETS))
    ap.add_argument('--flag', action='append', default=[], help='extra chrome switch, repeatable')
    ap.add_argument('--clips', nargs='*')
    ap.add_argument('--seconds', type=int, default=6)
    ap.add_argument('--json')
    ap.add_argument('--keep-log', help='copy the browser stderr log here')
    ap.add_argument('--media', help='directory of the clips (default: media/ next to this script)')
    ap.add_argument('--lock', default=os.environ.get('SELFTEST_LOCK'),
                    help='flock(2) this file for the whole browser run (default: $SELFTEST_LOCK; none if unset)')
    ap.add_argument('--lock-wait', type=int, default=3600, help='seconds to wait for --lock (default 3600)')
    a = ap.parse_args()

    chrome = os.path.expanduser(a.chrome)
    media = os.path.abspath(os.path.expanduser(a.media)) if a.media else os.path.join(HERE, 'media')
    clips = a.clips or sorted(os.path.basename(p) for p in
                              glob.glob(os.path.join(media, '*.mp4')) + glob.glob(os.path.join(media, '*.webm')))
    missing = [c for c in clips if not os.path.isfile(os.path.join(media, c))]
    if not clips or missing:
        sys.exit(f'no clips in {media}' if not clips else f'missing in {media}: {", ".join(missing)}'
                 ' (make them with make-media.sh)')
    if a.lock:
        try:
            take_lock(os.path.expanduser(a.lock), a.lock_wait)
        except RuntimeError as e:
            print('ERROR:', e)
            sys.exit(3)
    web_port, dbg_port = free_port(), free_port()
    handler = lambda *x: Handler(*x, directory=HERE, media=media)
    srv = Server(('127.0.0.1', web_port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{web_port}'

    profile = tempfile.mkdtemp(prefix='frame-selftest.')
    logpath = os.path.join(profile, 'chrome.log')
    args = [chrome, f'--user-data-dir={profile}', f'--remote-debugging-port={dbg_port}',
            '--no-first-run', '--no-default-browser-check', '--password-store=basic',
            '--ozone-platform=x11', '--window-position=0,0', '--window-size=1280,720',
            '--autoplay-policy=no-user-gesture-required', '--enable-logging=stderr',
            *PRESETS[a.preset], *a.flag, 'about:blank']
    version = subprocess.run([chrome, '--version'], capture_output=True, text=True).stdout.strip()
    proc = subprocess.Popen(args, env=session_env(), stdout=open(logpath, 'w'), stderr=subprocess.STDOUT,
                            start_new_session=True)
    report = {'chrome': chrome, 'version': version, 'preset': a.preset, 'flags': PRESETS[a.preset] + a.flag,
              'display': session_env()['DISPLAY'], 'clips': []}
    code = 2
    try:
        target = None
        for _ in range(60):
            if proc.poll() is not None:
                raise RuntimeError(f'browser exited with {proc.returncode} before DevTools came up')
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
        ws = WS(target['webSocketDebuggerUrl'])
        ws.call('Page.enable')
        ws.call('Runtime.enable')
        ws.call('Media.enable')
        gpu = ws.call('Runtime.evaluate', {'returnByValue': True, 'expression': '''(()=>{const g=document.createElement('canvas').getContext('webgl');
            const e=g&&g.getExtension('WEBGL_debug_renderer_info');return g?(e?g.getParameter(e.UNMASKED_RENDERER_WEBGL):'webgl, renderer hidden'):'no webgl'})()'''})
        report['gpu'] = gpu.get('result', {}).get('value')
        report['gpuStart'] = gpu_state(dbg_port, proc.pid)
        for clip in clips:
            try:
                report['clips'].append(run_clip(ws, base, clip, a.seconds))
            except RuntimeError as e:
                report['clips'].append({'clip': clip, 'pass': False, 'played': False, 'harnessError': str(e)})
                if proc.poll() is not None:
                    break
        if proc.poll() is None:
            # After the clips: the GPU process that decoded them (it can be
            # restarted after a crash, so this is the one that matters).
            report['gpuProcess'] = gpu_state(dbg_port, proc.pid)
        code = 0 if report['clips'] and all(c.get('pass') for c in report['clips']) else 1
    except RuntimeError as e:
        report['error'] = str(e)
    finally:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=8)
        except Exception:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                pass
        try:
            log = open(logpath, errors='replace').read()
        except OSError:
            log = ''
        keys = ('v4l2', 'V4L2', 'hevc', 'HEVC', 'Can\'t create buffer', 'FATAL', 'video_decoder', 'VideoDecoder',
                'InitializeSandbox', 'seccomp', 'Ozone platform can\'t allocate', '-> backing factory',
                'Could not find SharedImageBackingFactory', 'broker')
        seen = {}
        for line in log.splitlines():
            if any(k in line for k in keys):
                short = line.split('] ', 1)[-1][:220]
                seen[short] = seen.get(short, 0) + 1
        report['logLines'] = [f'{n}x {s}' for s, n in sorted(seen.items(), key=lambda kv: -kv[1])[:15]]
        if a.keep_log:
            shutil.copyfile(logpath, os.path.expanduser(a.keep_log))
        shutil.rmtree(profile, ignore_errors=True)
        srv.shutdown()

    print(f"{report['version']}  preset={a.preset}  gpu={report.get('gpu')}")
    g = report.get('gpuProcess') or report.get('gpuStart') or {}
    print(f"gpu process: pids={g.get('gpuPids')} seccomp={g.get('seccomp')} sandboxed={g.get('sandboxed')} "
          f"skia={g.get('skiaBackendType')} gl={g.get('glImplementationParts')} renderer={g.get('glRenderer')}")
    if a.preset in ('frame', 'frame-tsync') and not g.get('seccompOn'):
        print('WARNING: the GPU process ran without its seccomp filter; this run did not test decode with the sandbox on')
    if report.get('error'):
        print('ERROR:', report['error'])
    for c in report['clips']:
        if 'harnessError' in c:
            print(f"FAIL {c['clip']}: harness: {c['harnessError']}")
            continue
        print(f"{'PASS' if c['pass'] else 'FAIL'} {c['clip']}: decoder={c['decoder']} hardware={c['hardware']} "
              f"(expected {'hardware' if c['expectHardware'] else 'software'}) "
              f"size={c['size']} presented={c['presented']} afterSeek={c['afterSeek']} dropped={c['dropped']} "
              f"picture2d={c['picture2d']} pictureGl={c['pictureGl']}"
              + (f" pageError={c['pageError']}" if c['pageError'] else '')
              + (f" mediaErrors={c['mediaErrors']}" if c['mediaErrors'] else '')
              + (f" (not counted, other players: {c['otherPlayerErrors']})" if c.get('otherPlayerErrors') else ''))
    for line in report['logLines']:
        print('  log:', line)
    if a.json:
        with open(os.path.expanduser(a.json), 'w') as f:
            json.dump(report, f, indent=1)
    sys.exit(code)


if __name__ == '__main__':
    main()
