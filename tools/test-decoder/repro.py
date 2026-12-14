#!/usr/bin/env python3
"""Reproducer driver for the V4L2 stateful decoder's refused drain
(V4L2_DEC_CMD_STOP -> EBUSY -> "Failed to start a drain" -> decode error).

Runs ON THE HEADSET (python3 stdlib only):

  python3 repro.py --chrome <path to chrome> \\
      [--rows mse_switch_seek,...] [--codecs h264,hevc] [--iters 20] [--seed 1] \\
      [--rate 1] [--vmodule] [--json out.json] [--keep-log chrome.log] \\
      [--lock FILE [--lock-wait SECS]]

--lock FILE (or $REPRO_LOCK) holds flock(2) on FILE for the whole run, as
flock(1) does, so tools sharing a device take turns (exit 3 if it is not free
within --lock-wait, default 3600 s); without it, wrap the call in flock(1).
Serves this directory (repro.html, media/ from make-media.sh) on 127.0.0.1,
starts the browser with a throwaway profile and the launcher's switches, runs
each row in repro.html for each codec, and reports per row and codec the
outcome of every iteration, the player's DevTools media errors, and the
browser's decoder error lines (GPU process stderr) and iris kernel lines in
the run's time window. Only the processes it started are ended (its own
process group). Exit code 0 if every iteration of every row passed, 1 if any
failed, 2 if the browser did not start, 3 if the lock was not free in time.
"""
import argparse, base64, fcntl, http.server, json, os, re, signal, socket, struct
import subprocess, sys, tempfile, threading, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROWS = ['mse_switch_seek', 'mse_seek_no_switch', 'mse_switch_play',
        'mse_switch_pause_seek', 'mse_seek_at_switch', 'mse_seek_across_switch',
        'mse_alternate_rapid_seeks',
        'mse_eos_seek_end', 'prog_seek_end', 'drc_seek', 'drc_at_end', 'src_swap', 'two_players']
# Long plays, only when named (--rows): one iteration each, --long-seconds.
LONG_ROWS = ['long_mse_switch', 'long_prog_4k']
# The launcher's switches (fork tools/chromium-frame.sh; selftest.py preset 'frame').
FLAGS = [
    '--use-angle=vulkan',
    '--disable-gl-extensions=GL_EXT_multisampled_render_to_texture GL_EXT_multisampled_render_to_texture2 GL_OVR_multiview_multisampled_render_to_texture',
    '--disable-blink-features=WebXRLayers',
    '--enable-features=OpenXR,Vulkan,DefaultANGLEVulkan,VulkanFromANGLE,AcceleratedVideoDecoder,PreferV4L2VideoAcceleration',
]
VMODULE = '--vmodule=v4l2_stateful_video_decoder=3,v4l2_queue=1,video_decoder_pipeline=2,decoder_stream=2'
LOG_KEYS = ('v4l2_queue.cc', 'v4l2_stateful_video_decoder.cc', 'video_decoder_pipeline.cc',
            'video_renderer_impl.cc', 'DecoderStatus::', 'PIPELINE_ERROR', '[repro]')


class RangeHandler(http.server.SimpleHTTPRequestHandler):
    """Static files with single-range support (progressive seeking)."""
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


class Server(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
            super().handle_error(request, client_address)


class WS:
    """Just enough WebSocket for DevTools (as in tools/test-selftest/selftest.py)."""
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


def descendants(root):
    """PIDs of |root| and every process below it."""
    children = {}
    for d in os.listdir('/proc'):
        if not d.isdigit():
            continue
        try:
            stat = open(f'/proc/{d}/stat').read()
        except OSError:
            continue
        ppid = int(stat.rsplit(')', 1)[1].split()[1])
        children.setdefault(ppid, []).append(int(d))
    out, todo = [], [root]
    while todo:
        pid = todo.pop()
        out.append(pid)
        todo.extend(children.get(pid, []))
    return out


def gpu_sample(root):
    """File descriptors (video device, eventfd, dma-buf, total) and threads
    (total, by name) of the GPU process(es) below |root|."""
    out = []
    for pid in descendants(root):
        try:
            # Chrome rewrites its children's argv into one string (process
            # title), so this is a substring test.
            cmd = open(f'/proc/{pid}/cmdline', 'rb').read()
        except OSError:
            continue
        if b'--type=gpu-process' not in cmd:
            continue
        s = {'t': round(time.time(), 1), 'pid': pid}
        try:
            kinds = {'video': 0, 'eventfd': 0, 'dmabuf': 0, 'total': 0}
            for fd in os.listdir(f'/proc/{pid}/fd'):
                try:
                    target = os.readlink(f'/proc/{pid}/fd/{fd}')
                except OSError:
                    continue
                kinds['total'] += 1
                if target.startswith('/dev/video'):
                    kinds['video'] += 1
                elif target == 'anon_inode:[eventfd]':
                    kinds['eventfd'] += 1
                elif 'dmabuf' in target:
                    kinds['dmabuf'] += 1
            s['fds'] = kinds
        except OSError as e:
            s['fdError'] = e.strerror
        try:
            names = {}
            tids = os.listdir(f'/proc/{pid}/task')
            for tid in tids:
                try:
                    n = open(f'/proc/{pid}/task/{tid}/comm').read().strip()
                except OSError:
                    continue
                names[n] = names.get(n, 0) + 1
            s['threads'] = len(tids)
            s['threadNames'] = names
        except OSError as e:
            s['taskError'] = e.strerror
        out.append(s)
    return out


def media_summary(events):
    """Errors and error/warning messages of every player, from DevTools Media events."""
    errors, messages = [], []
    for e in events:
        m, p = e.get('method'), e.get('params', {})
        if m == 'Media.playerErrorsRaised':
            for err in p.get('errors', []):
                errors.append(f"{err.get('errorType', '')} code={err.get('code', '')} "
                              f"{json.dumps(err.get('data', ''))[:200]}")
        elif m == 'Media.playerMessagesLogged':
            for msg in p.get('messages', []):
                if msg.get('level') in ('error', 'warning'):
                    messages.append(f"{msg.get('level')}: {msg.get('message', '')[:240]}")
        elif m == 'Media.playerPropertiesChanged':
            for kv in p.get('properties', []):
                if kv.get('name') == 'kVideoDecoderName':
                    messages.append(f"decoder: {kv.get('value')}")
    return errors, messages


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--chrome', required=True)
    ap.add_argument('--rows', default=','.join(ROWS))
    ap.add_argument('--codecs', default='h264,hevc')
    ap.add_argument('--iters', type=int, default=20)
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--rate', type=float, default=1.0, help='playbackRate')
    ap.add_argument('--vmodule', action='store_true', help='decoder VLOGs (' + VMODULE + ')')
    ap.add_argument('--flag', action='append', default=[], help='extra chrome switch')
    ap.add_argument('--long-seconds', type=int, default=600, help='length of the long_* rows')
    ap.add_argument('--sample-gpu', type=float, default=0,
                    help='every N s, record the GPU process\'s fds and threads (0: off)')
    ap.add_argument('--json')
    ap.add_argument('--keep-log')
    ap.add_argument('--lock', default=os.environ.get('REPRO_LOCK'),
                    help='flock(2) this file for the whole run (default: $REPRO_LOCK; none if unset)')
    ap.add_argument('--lock-wait', type=int, default=3600, help='seconds to wait for --lock (default 3600)')
    a = ap.parse_args()
    rows = [r for r in a.rows.split(',') if r]
    bad = [r for r in rows if r not in ROWS + LONG_ROWS]
    if bad:
        sys.exit(f'unknown rows {bad}; known: {",".join(ROWS + LONG_ROWS)}')
    if not os.path.isdir(os.path.join(HERE, 'media')):
        sys.exit(f'no media/ in {HERE} (make-media.sh)')
    if a.lock:
        try:
            take_lock(os.path.expanduser(a.lock), a.lock_wait)
        except RuntimeError as e:
            print('ERROR:', e)
            sys.exit(3)

    chrome = os.path.expanduser(a.chrome)
    web_port, dbg_port = free_port(), free_port()
    srv = Server(('127.0.0.1', web_port), lambda *x: RangeHandler(*x, directory=HERE))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{web_port}'
    profile = tempfile.mkdtemp(prefix='dec-repro.')
    logpath = os.path.join(profile, 'chrome.log')
    args = [chrome, f'--user-data-dir={profile}', f'--remote-debugging-port={dbg_port}',
            '--no-first-run', '--no-default-browser-check', '--password-store=basic',
            '--ozone-platform=x11', '--window-position=0,0', '--window-size=1280,720',
            '--autoplay-policy=no-user-gesture-required', '--enable-logging=stderr',
            *FLAGS, *([VMODULE] if a.vmodule else []), *a.flag, 'about:blank']
    version = subprocess.run([chrome, '--version'], capture_output=True, text=True).stdout.strip()
    started = time.strftime('%Y-%m-%d %H:%M:%S')
    proc = subprocess.Popen(args, env=session_env(), stdout=open(logpath, 'w'),
                            stderr=subprocess.STDOUT, start_new_session=True)
    report = {'chrome': chrome, 'version': version, 'flags': args[1:], 'started': started,
              'seed': a.seed, 'rate': a.rate, 'results': []}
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
        ws.call('Page.navigate', {'url': f'{base}/repro.html'})
        for _ in range(100):
            r = ws.call('Runtime.evaluate', {'expression': 'typeof R!=="undefined"&&!!R.ready', 'returnByValue': True})
            if r.get('result', {}).get('value'):
                break
            time.sleep(0.1)
        else:
            raise RuntimeError('repro.html did not load')
        ws.call('Runtime.evaluate', {'expression': f'R.setLongSeconds({a.long_seconds})'})
        if a.sample_gpu > 0:
            samples, stop = report.setdefault('gpuSamples', []), threading.Event()
            report['_stop'] = stop

            def sampler():
                while not stop.is_set():
                    samples.extend(gpu_sample(proc.pid))
                    stop.wait(a.sample_gpu)
            threading.Thread(target=sampler, daemon=True).start()
        code = 0
        for row in rows:
            for codec in a.codecs.split(','):
                ws.events.clear()
                t0 = time.time()
                expr = f'R.run({json.dumps(row)},{json.dumps(codec)},{a.iters},{a.seed},{a.rate})'
                try:
                    per_iter = a.long_seconds + 120 if row in LONG_ROWS else 40
                    r = ws.call('Runtime.evaluate', {'expression': expr, 'awaitPromise': True,
                                                     'returnByValue': True},
                                timeout=60 + a.iters * per_iter)
                    res = r.get('result', {}).get('value') or {'error': str(r)[:400]}
                except RuntimeError as e:
                    res = {'row': row, 'codec': codec, 'error': str(e)}
                ws.pump(0.5)
                errors, messages = media_summary(ws.events)
                res['mediaErrors'], res['mediaMessages'] = errors[:20], sorted(set(messages))[:20]
                res['seconds'] = round(time.time() - t0, 1)
                res['window'] = [round(t0, 1), round(time.time(), 1)]
                fails = res.get('fails', 1 if 'error' in res else 0)
                outcomes = {}
                for it in res.get('iters', []):
                    outcomes[it.get('outcome')] = outcomes.get(it.get('outcome'), 0) + 1
                res['outcomes'] = outcomes
                print(f"{'PASS' if not fails and not res.get('error') else 'FAIL'} {row} {codec}: "
                      f"{outcomes} mediaErrors={len(errors)} {res.get('error', '')}", flush=True)
                for err in errors[:3]:
                    print(f'    {err}', flush=True)
                if fails or res.get('error'):
                    code = 1
                report['results'].append(res)
                if proc.poll() is not None:
                    raise RuntimeError('browser exited during the run')
    except RuntimeError as e:
        report['error'] = str(e)
        print('ERROR', e, flush=True)
    finally:
        if '_stop' in report:
            report.pop('_stop').set()
            gs = report['gpuSamples']
            if gs:
                for label, smp in (('first', gs[0]), ('last', gs[-1])):
                    print(f"gpu {label}: pid={smp['pid']} fds={smp.get('fds', smp.get('fdError'))} "
                          f"threads={smp.get('threads', smp.get('taskError'))}", flush=True)
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=8)
        except Exception:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                pass
        srv.shutdown()
        try:
            log = open(logpath, errors='replace').read().splitlines()
        except OSError:
            log = []
        report['logLines'] = [l[:400] for l in log if any(k in l for k in LOG_KEYS)][-4000:]
        report['drainRefused'] = sum('Failed to start a drain' in l for l in log)
        report['stopEbusy'] = sum('V4L2_DEC_CMD_STOP: 1): Device or resource busy' in l for l in log)
        try:
            k = subprocess.run(['journalctl', '-k', '--no-pager', '--since', started],
                               capture_output=True, text=True, timeout=20).stdout.splitlines()
            report['kernel'] = [l for l in k if 'iris' in l][:200]
        except (OSError, subprocess.SubprocessError):
            report['kernel'] = None
        print(f"drain refused (\"Failed to start a drain\"): {report['drainRefused']}, "
              f"STOP EBUSY: {report['stopEbusy']}, iris kernel lines: "
              f"{len(report['kernel']) if report['kernel'] is not None else 'n/a'}", flush=True)
        if a.keep_log:
            try:
                with open(a.keep_log, 'w') as f:
                    f.write('\n'.join(log) + '\n')
            except OSError as e:
                print('keep-log:', e)
        if a.json:
            with open(a.json, 'w') as f:
                json.dump(report, f, indent=1)
        import shutil
        shutil.rmtree(profile, ignore_errors=True)
    sys.exit(code)


if __name__ == '__main__':
    main()
