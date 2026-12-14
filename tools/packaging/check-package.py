#!/usr/bin/env python3
"""The gate for a Chromium Frame package: start it once as a user start does
and PASS only if it is sandboxed as it must be and, with --webxr, a WebXR
session runs. Records window, GPU facts (what chrome://gpu shows),
chrome://sandbox, the browser's switches, the sandbox state of every process,
where the profile went, and the WebXR result. Runs on the headset, about 30 s.

  check-package.py --out r.json [--webxr 10] --profile DIR -- <command>
  check-package.py --self-test

Examples:
  ... --webxr 10 --profile ~/.var/app/<id>/data/probe-1 -- flatpak run --user <id>
        (the installed app: zypak, Chromium's sandbox on; the form every package
        test uses, NOTES.md "Packaging")
  ... --webxr 10 --profile /tmp/x --match ~/chromium-frame/builds/8/chrome
        -- ~/chromium-frame/builds/8/chromium-frame.sh
        (a build directory started the plain way, for comparison)

The command gets --user-data-dir=<a new directory> (--profile; created here,
removed afterwards unless --keep-profile; --default-profile instead keeps the
command's own), --remote-debugging-port and about:blank appended.

Verdict (`pass` in the JSON, exit status 0 only if true; `failures` lists
why not):
- no error recorded anywhere in the result;
- sandbox: chrome://sandbox says "You are adequately sandboxed", there is at
  least one renderer, and every renderer has its own PID and network
  namespaces and more seccomp filters than the browser process (Chromium's
  own on top of any Flatpak filter);
- a `flatpak run` command: Flatpak reported the instance id, and
  chrome://sandbox shows the SUID layer that zypak provides;
- --webxr: isSessionSupported is true, the session started, at least
  --min-frames frames arrived, and the XR process has more seccomp filters
  than the browser (its own sandbox engaged).
--no-sandbox-expected drops the sandbox and zypak conditions (only for a
deliberate --no-sandbox comparison).

Device and SteamVR: everything runs inside tools/test-xr/run.py's DeviceRun: the
device lock (queued like every other user of it) and, with --webxr, SteamVR's
power.pauseCompositorOnStandby off for this run only (so frames arrive while
nobody wears the headset), put back on exit by DeviceRun and, if this process
dies, by its guard. No other SteamVR setting is touched. The guard is not told
the browser's process group (it would signal it by number).

Ownership: nothing starts while another Chromium Frame runs (a process whose
argv[0] is --match, or a Chromium Frame instance in `flatpak ps`; a failing
`flatpak ps` aborts). Only this probe's own processes are ever signalled: the
Flatpak instance whose id `flatpak run --instance-id-fd` reported (`flatpak
kill <id>`); the command it started, through a pidfd opened at spawn (and its
process group while that child is unreaped, so its id cannot be reused);
and processes found in that child's tree, through pidfds opened while they
were in it (checked again after opening). Never a remembered numeric PID,
never anything matched by name.

--webxr SECS: as tools/test-xr/run.py does it: the 'vr' permission granted to a
localhost page's origin over DevTools (nobody can answer Chromium's prompt),
then that page loaded in the browser's first tab, isSessionSupported, and
requestSession inside a user gesture. The request is not awaited: the page
records each stage (requesting with visibility, focus and user activation;
session; layer; reference space; first frame; or the rejection) and the
checker polls it for up to 45 s, then counts frames for SECS seconds. Recorded
too: the session's visibility states, the XR process's seccomp state, its
threads' wait channels, the Vulkan driver libraries resident in it (with a
single Turnip resident, that is the driver it can use; the hook pre-warms by
name, so residency alone cannot tell between two), the new lines of SteamVR's
vrclient_, xrclient_ and vrserver logs (instance, session, standby), and
`stage`: where the start stopped (not-supported, rejected,
pending-before-xrCreateSession, pending-after-xrCreateSession,
session-no-frames, frames). Unless frames arrived, chrome://webxr-internals
is read last (if the build serves it).

Known limitation (Steam Frame, SteamVR 2.19.5, builds 8 and 10): this WebXR start
never gets past pending-before-xrCreateSession, on the installed app (builds
8 and 10i) and on build 10 uninstalled, sandbox on or off, check first or last,
with or without an xrCompatible context and optionalFeatures, while
tools/test-xr/run.py starts sessions on the same install. Not explained. Until it
is, the gate takes its WebXR result from tools/test-xr/run.py (--sessions 2)
and uses this tool for the sandbox and process checks (NOTES.md, "Packaging").
"""
import argparse, copy, http.server, json, os, shutil, signal, subprocess, sys, threading, time, types
import urllib.request

APP_PREFIX = 'io.github.chromium_frame.ChromiumFrame'
VR_LOGS = [os.path.expanduser('~/.local/share/Steam/logs/' + n)
           for n in ('vrclient_.txt', 'xrclient_.txt', 'vrserver.txt')]
VR_PATTERNS = ('ulkan', 'xrCreateSession', 'xrCreateInstance: Application', 'VR_Shutdown', 'Changing app type',
               'openxr.chromium', 'steam.app.', 'standby', 'Focused/Visible', 'failed', 'Failed', 'ASSERT')
run = None  # tools/test-xr/run.py, imported in main()

XR_PAGE = b"""<!doctype html><title>xr check</title><canvas id=c></canvas><script>
// window.__xr.sessions: one record per __begin(), each step with its time (ms
// since load). __begin() calls requestSession inside the user gesture and
// returns at once, so the checker polls instead of waiting on a promise that
// may never settle; __end() ends the current session (the page's exit button).
const X = window.__xr = {sessions: []};
window.__begin = () => {
  const S = {stage: 'requesting', steps: [], frames: 0, vis: [], err: null};
  X.sessions.push(S);
  const mark = (stage, more) => { S.stage = stage; S.steps.push(Object.assign({stage, t: Math.round(performance.now())}, more || {})); };
  mark('requesting', {visibility: document.visibilityState, focus: document.hasFocus(),
                      activation: navigator.userActivation ? navigator.userActivation.isActive : null});
  navigator.xr.requestSession('immersive-vr').then(async s => {
    mark('session');
    window.__session = s;
    s.addEventListener('visibilitychange', () => S.vis.push([Math.round(performance.now()), s.visibilityState]));
    s.addEventListener('end', () => { mark('ended'); if (window.__session === s) window.__session = null; });
    S.vis.push([Math.round(performance.now()), s.visibilityState]);
    const gl = window.__gl || (window.__gl = document.getElementById('c').getContext('webgl2', {xrCompatible: true}));
    await gl.makeXRCompatible();
    s.updateRenderState({baseLayer: new XRWebGLLayer(s, gl)});
    mark('layer');
    await s.requestReferenceSpace('local');
    mark('refspace');
    const f = (t, fr) => {
      if (!S.frames++) mark('first-frame');
      gl.bindFramebuffer(gl.FRAMEBUFFER, s.renderState.baseLayer.framebuffer);
      gl.clearColor(0.1, 0.2, 0.3, 1); gl.clear(gl.COLOR_BUFFER_BIT);
      s.requestAnimationFrame(f);
    };
    s.requestAnimationFrame(f);
  }).catch(e => { S.err = String(e); mark('rejected', {err: String(e)}); });
  return S.stage;
};
window.__end = () => { if (!window.__session) return 'none'; window.__session.end(); return 'ending'; };
window.__ready = true;
</script>"""


# --- processes ---------------------------------------------------------------

def stat_ppid(pid):
    try:
        return int(open(f'/proc/{pid}/stat').read().rsplit(')', 1)[1].split()[1])
    except (OSError, ValueError, IndexError):
        return None


def cmdline(pid):
    try:
        return open(f'/proc/{pid}/cmdline', 'rb').read().replace(b'\0', b' ').decode(errors='replace')
    except OSError:
        return None


def procs(match):
    """Processes of a Chromium Frame binary: argv[0] is it (Chromium may rewrite
    its title into one space-separated string), or a portal-spawned zypak
    wrapper of it. Never this script or its parent."""
    out = {}
    mine = {os.getpid(), os.getppid()}
    for d in os.listdir('/proc'):
        if not d.isdigit() or int(d) in mine:
            continue
        cmd = cmdline(d)
        if not cmd:
            continue
        argv0 = cmd.split(' ', 1)[0]
        if argv0 == match or (os.path.basename(argv0) in ('bwrap', 'zypak-helper')
                              and f'zypak-helper child - {match}' in cmd):
            out[int(d)] = cmd[:300]
    return out


def tree(root):
    """root and every process below it now (parent links)."""
    kids = {}
    for d in os.listdir('/proc'):
        if d.isdigit():
            pp = stat_ppid(d)
            if pp is not None:
                kids.setdefault(pp, []).append(int(d))
    seen, todo = set(), [root]
    while todo:
        pid = todo.pop()
        if pid not in seen:
            seen.add(pid)
            todo += kids.get(pid, [])
    return seen


def flatpak_instances():
    """[(instance, pid, child_pid, app)]; raises if flatpak ps fails."""
    r = subprocess.run(['flatpak', 'ps', '--columns=instance,pid,child-pid,application'],
                       capture_output=True, text=True, timeout=15)
    if r.returncode != 0:
        raise RuntimeError(f'flatpak ps failed ({r.returncode}): {r.stderr.strip()[:200]}')
    rows = []
    for line in r.stdout.splitlines():
        f = line.split()
        if len(f) == 4 and f[1].isdigit() and f[2].isdigit():
            rows.append((f[0], int(f[1]), int(f[2]), f[3]))
    return rows


def others_running(match):
    found = [f'pid {pid}: {cmd[:120]}' for pid, cmd in procs(match).items()]
    found += [f'flatpak instance {i} ({app})' for i, _, _, app in flatpak_instances() if app.startswith(APP_PREFIX)]
    return found


class Owned:
    """pidfds of this probe's processes. A pid joins only while it is in the
    tree of our unreaped child, and is checked again after its pidfd is open
    (so the pidfd cannot belong to a process that reused the number)."""

    def __init__(self, child):
        self.child = child
        self.fds = {child.pid: os.pidfd_open(child.pid)}

    def pin_tree(self):
        if self.child.poll() is not None:
            return  # reaped: its tree can no longer be told apart
        for pid in tree(self.child.pid) - set(self.fds):
            try:
                fd = os.pidfd_open(pid)
            except OSError:
                continue
            if pid in tree(self.child.pid):
                self.fds[pid] = fd
            else:
                os.close(fd)

    def alive(self):
        out = []
        for pid, fd in self.fds.items():
            try:
                signal.pidfd_send_signal(fd, 0)
                out.append(pid)
            except ProcessLookupError:
                pass
        return sorted(out)

    def signal(self, sig):
        if self.child.poll() is None:  # unreaped: its process group id is still ours
            try:
                os.killpg(self.child.pid, sig)
            except ProcessLookupError:
                pass
        for fd in self.fds.values():
            try:
                signal.pidfd_send_signal(fd, sig)
            except ProcessLookupError:
                pass

    def close(self):
        for fd in self.fds.values():
            os.close(fd)
        self.fds = {}


def kind(cmd):
    if '--type=' not in cmd:
        return 'browser'
    t = cmd.split('--type=')[1].split()[0]
    if '--utility-sub-type=' in cmd:
        t += ':' + cmd.split('--utility-sub-type=')[1].split()[0]
    if '--no-zygote-sandbox' in cmd:
        t += '(unsandboxed zygote)'
    return t


def ns(pid, name):
    try:
        return os.readlink(f'/proc/{pid}/ns/{name}')
    except OSError as e:
        return f'unreadable ({e.strerror})'


def ancestors(pid, n=8):
    chain = []
    for _ in range(n):
        pid = stat_ppid(pid)
        if not pid or pid <= 1:
            break
        try:
            chain.append(open(f'/proc/{pid}/comm').read().strip())
        except OSError:
            break
    return chain


def proc_status(pid):
    out = {}
    try:
        for line in open(f'/proc/{pid}/status'):
            k, _, v = line.partition(':')
            if k in ('Seccomp', 'Seccomp_filters', 'NoNewPrivs'):
                out[k] = v.strip()
    except OSError as e:
        out['statusError'] = e.strerror
    return out


def environ_vars(pid, names=('TU_AUTOTUNE_FLAGS', 'VK_DRIVER_FILES', 'CHROMIUM_FRAME_VULKAN_DRIVER')):
    """The named variables from /proc/<pid>/environ (Chromium may have
    overwritten that area with its process title)."""
    try:
        raw = open(f'/proc/{pid}/environ', 'rb').read()
    except OSError as e:
        return f'unreadable ({e.strerror})'
    found = {}
    for kv in raw.split(b'\0'):
        k, _, v = kv.partition(b'=')
        if k.decode(errors='replace') in names:
            found[k.decode()] = v.decode(errors='replace')
    return found or f'none of them ({len(raw)} bytes)'


def resident_vulkan_libs(pid):
    libs = set()
    try:
        for line in open(f'/proc/{pid}/maps'):
            f = line.split()
            if len(f) >= 6 and ('vulkan' in f[-1] or 'freedreno' in f[-1] or 'VkLayer' in f[-1]):
                libs.add(f[-1])
    except OSError as e:
        return f'unreadable ({e.strerror})'
    return sorted(libs)


# --- WebXR ---------------------------------------------------------------------

def log_sizes():
    return {f: (os.path.getsize(f) if os.path.exists(f) else 0) for f in VR_LOGS}


def log_news(sizes):
    out = {}
    for f, n in sizes.items():
        try:
            with open(f, 'rb') as fh:
                fh.seek(n)
                new = fh.read().decode(errors='replace').splitlines()
        except OSError:
            continue
        out[os.path.basename(f)] = [l[:240] for l in new if any(k in l for k in VR_PATTERNS)][:40]
    return out


def webxr_check(port, owned, secs, sessions=1):
    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.send_header('Content-Length', str(len(XR_PAGE)))
            self.end_headers()
            self.wfile.write(XR_PAGE)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Page)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    origin = f'http://127.0.0.1:{srv.server_address[1]}'
    rec, sizes, ws = {}, log_sizes(), None

    def ev(expr, **k):
        return ws.call('Runtime.evaluate', {'expression': expr, 'returnByValue': True, **k},
                       timeout=60).get('result', {}).get('value')

    def step(name, fn):
        """One step; an exception goes to errors and the check goes on, so a
        session that never starts still leaves its logs and process state."""
        try:
            rec[name] = fn()
        except Exception as e:  # noqa: BLE001 (record)
            rec.setdefault('errors', {})[name] = str(e)

    def grant():
        bws = run.WS(json.load(urllib.request.urlopen(
            f'http://127.0.0.1:{port}/json/version', timeout=5))['webSocketDebuggerUrl'])
        try:
            bws.call('Browser.grantPermissions', {'permissions': ['vr'], 'origin': origin})
        finally:
            bws.s.close()
        return True

    try:
        # As run.py does: grant first, then load the page in the browser's own
        # first tab (not a second tab next to it), with Page/Runtime enabled.
        step('grantedVr', grant)
        tabs = json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/json/list', timeout=10))
        t = next((x for x in tabs if x.get('type') == 'page' and x.get('url') == 'about:blank'), None)
        if t is None:
            t = json.load(urllib.request.urlopen(urllib.request.Request(
                f'http://127.0.0.1:{port}/json/new?about:blank', method='PUT'), timeout=10))
        rec['tab'] = 'first' if t in tabs else 'new'
        ws = run.WS(t['webSocketDebuggerUrl'])
        for d in ('Page.enable', 'Runtime.enable'):
            ws.call(d)
        ws.call('Page.bringToFront')
        ws.call('Page.navigate', {'url': f'{origin}/xr.html'})
        for _ in range(40):
            if ev('window.__ready === true'):
                break
            time.sleep(0.25)
        step('supported', lambda: ev("navigator.xr ? navigator.xr.isSessionSupported('immersive-vr')"
                                     " : 'no navigator.xr'", awaitPromise=True))
        rec['sessions'] = []

        def cur():
            return json.loads(ev('JSON.stringify(window.__xr.sessions[window.__xr.sessions.length - 1] || {})')
                              or '{}')
        for i in range(sessions):
            time.sleep(2)  # a user presses the button a moment after the page is up (or after exiting)
            t0 = time.time()
            step(f'begin{i + 1}', lambda: ev('window.__begin()', userGesture=True))
            # The session (or a rejection), then frames for `secs` seconds.
            deadline, frames_at = t0 + 45, None
            while time.time() < deadline:
                x = cur()
                if x.get('stage') in ('rejected', 'ended'):
                    break
                if x.get('frames') and frames_at is None:
                    frames_at = time.time()
                    deadline = frames_at + secs
                time.sleep(0.5)
            x = cur()
            started = any(st['stage'] == 'session' for st in x.get('steps', []))
            ses = {'start': ('started' if started
                             else f"failed: {x.get('err')}" if x.get('stage') == 'rejected'
                             else f"pending ({x.get('stage')}) after {round(time.time() - t0)} s"),
                   'frames': x.get('frames', 0), 'visibility': x.get('vis', []),
                   'endedBySelf': x.get('stage') == 'ended', 'steps': x.get('steps', [])}
            owned.pin_tree()  # the XR process of this session is ours from now on, even if it dies later
            ses['xrPids'] = [pid for pid in owned.alive() if 'XRDeviceService' in (cmdline(pid) or '')]
            if started and not ses['endedBySelf']:
                step(f'end{i + 1}', lambda: ev('window.__end()'))
                for _ in range(20):
                    if cur().get('stage') == 'ended':
                        break
                    time.sleep(0.5)
                ses['ended'] = cur().get('stage') == 'ended'
            rec['sessions'].append(ses)
            if not started:
                break
        first = rec['sessions'][0] if rec['sessions'] else {}
        rec['start'] = first.get('start')
        rec['frames'] = min((x['frames'] for x in rec['sessions']), default=0)
        rec['visibility'] = first.get('visibility', [])
    except Exception as e:  # noqa: BLE001 (record)
        rec['error'] = str(e)
    owned.pin_tree()
    rec['xr'] = []
    for pid in owned.alive():
        cmd = cmdline(pid)
        if cmd and 'XRDeviceService' in cmd:
            rec['xr'].append({'pid': pid, **proc_status(pid), 'env': environ_vars(pid),
                              'residentVulkanLibs': resident_vulkan_libs(pid), 'threads': threads(pid)})
    if ws is not None:
        if any(x.get('start') == 'started' and not x.get('ended') and not x.get('endedBySelf')
               for x in rec.get('sessions', [])):
            step('ended', lambda: ev('window.__session ? window.__session.end().then(() => "ended") : "none"',
                                     awaitPromise=True))
        ws.s.close()
    time.sleep(2)
    rec['logs'] = log_news(sizes)
    rec['stage'] = xr_stage(rec)
    if rec['stage'] not in ('frames',):
        # After everything above (a new tab would hide the XR page): what the
        # browser's own WebXR log says about the request.
        step('webxrInternals', lambda: page_text(port, 'chrome://webxr-internals', 2)[:3000])
    srv.shutdown()
    return rec


def threads(pid):
    """Each thread's name, state and wait channel (what a stuck one waits in)."""
    out = []
    try:
        tids = sorted(os.listdir(f'/proc/{pid}/task'), key=int)
    except OSError as e:
        return f'unreadable ({e.strerror})'
    for tid in tids[:64]:
        d = f'/proc/{pid}/task/{tid}'
        try:
            comm = open(f'{d}/comm').read().strip()
            state = open(f'{d}/stat').read().rsplit(')', 1)[1].split()[0]
        except (OSError, IndexError):
            continue
        try:
            wchan = open(f'{d}/wchan').read().strip()
        except OSError as e:
            wchan = f'? ({e.strerror})'
        out.append(f'{comm}:{state}:{wchan}')
    return out


def xr_stage(rec):
    """Where the WebXR start stopped, from the page and SteamVR's logs:
    not-supported, rejected, pending-before-xrCreateSession (the request is
    held in the browser, or in the XR process before it asks SteamVR for a
    session), pending-after-xrCreateSession, session-no-frames (started; see
    visibility: 'hidden' is SteamVR not showing it), frames."""
    if rec.get('supported') is not True:
        return 'not-supported'
    for i, x in enumerate(rec.get('sessions') or [{}]):
        n = f' (session {i + 1})' if i else ''
        if str(x.get('start', '')).startswith('failed'):
            return 'rejected' + n
        if x.get('start') == 'started' and not x.get('frames'):
            return 'session-no-frames' + n
        if x.get('start') != 'started':
            break
    else:
        return 'frames'
    n = len(rec.get('sessions') or [])
    created = sum('xrCreateSession' in l for l in (rec.get('logs') or {}).get('xrclient_.txt', []))
    stage = 'pending-after-xrCreateSession' if created >= max(n, 1) else 'pending-before-xrCreateSession'
    return stage + (f' (session {n})' if n > 1 else '')


def coredumps_since(t, ours):
    """systemd-coredump's records since t (epoch s): each with whether its PID
    was one of this run's processes. A crash of the XR process (SIGSEGV in the
    driver after a second session, builds without patch 0038) leaves the process gone and a
    record here, which nothing else in the result would show."""
    try:
        r = subprocess.run(['coredumpctl', '--no-pager', '--no-legend', f'--since=@{t}', 'list'],
                           capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as e:
        return [{'unavailable': str(e)}]
    out = []
    for line in r.stdout.splitlines():
        f = line.split()
        pid = next((int(x) for x in f[3:6] if x.isdigit()), None)  # after weekday, date, time, zone
        out.append({'line': ' '.join(f)[:200], 'pid': pid, 'ours': pid in ours})
    return out


# --- verdict -------------------------------------------------------------------

def errors_in(x, path=''):
    """Every non-empty 'error' / 'errors' value anywhere in the result."""
    out = []
    if isinstance(x, dict):
        for k, v in x.items():
            if k in ('error', 'errors') and v:
                out.append(f'{path}{k}: {str(v)[:200]}')
            else:
                out += errors_in(v, f'{path}{k}.')
    elif isinstance(x, list):
        for i, v in enumerate(x):
            out += errors_in(v, f'{path}{i}.')
    return out


def filters(p):
    try:
        return int(p.get('Seccomp_filters', ''))
    except ValueError:
        return -1


def verdict(rep, sandbox=True, webxr=False, min_frames=30, sessions=1):
    fails = errors_in(rep)
    flatpak_run = rep.get('cmd', [])[:2] == ['flatpak', 'run']
    procs_ = rep.get('processes', [])
    browser = next((p for p in procs_ if p.get('kind') == 'browser'), None)
    base = filters(browser) if browser else -1
    if not browser:
        fails.append('no browser process found')
    if sandbox:
        if 'You are adequately sandboxed.' not in rep.get('chromeSandbox', []):
            fails.append('chrome://sandbox does not say "You are adequately sandboxed."')
        renderers = [p for p in procs_ if p.get('kind') == 'renderer']
        if not renderers:
            fails.append('no renderer process found')
        for p in renderers:
            if not (p.get('ownPidNs') and p.get('ownNetNs') and filters(p) > base):
                fails.append(f"renderer {p.get('pid')} not sandboxed (own pid/net ns {p.get('ownPidNs')}/"
                             f"{p.get('ownNetNs')}, seccomp filters {p.get('Seccomp_filters')} vs browser {base})")
        if flatpak_run and 'Layer 1 Sandbox\tSUID' not in rep.get('chromeSandbox', []):
            fails.append('no SUID sandbox layer (zypak) in chrome://sandbox')
    if flatpak_run and not rep.get('instanceId'):
        fails.append('flatpak run reported no instance id')
    for c in rep.get('coredumps') or []:
        if c.get('ours'):
            fails.append(f"a process of this run dumped core: {c.get('line', c)}")
    if webxr:
        w = rep.get('webxr') or {}
        if w.get('supported') is not True:
            fails.append(f"isSessionSupported: {w.get('supported')!r}")
        ses = w.get('sessions')
        if ses is None:
            ses = [{'start': w.get('start'), 'frames': w.get('frames')}]
        if len(ses) < sessions:
            fails.append(f'{len(ses)} of {sessions} sessions run (stage {w.get("stage")})')
        for i, x in enumerate(ses, 1):
            n = f'session {i}: ' if sessions > 1 else ''
            if x.get('start') != 'started':
                fails.append(f"{n}session did not start: {x.get('start')!r} (stage {w.get('stage')})")
            frames = x.get('frames')
            if not isinstance(frames, int) or frames < min_frames:
                fails.append(f'{n}frames {frames!r} < {min_frames}')
        if not w.get('xr'):
            fails.append('no XR process found')
        elif sandbox:
            for x in w['xr']:
                if filters(x) <= base:
                    fails.append(f"XR process {x.get('pid')} not sandboxed (seccomp filters "
                                 f"{x.get('Seccomp_filters')} vs browser {base})")
    return fails


def self_test():
    """The verdict on mocked results: a good one passes, each defect fails."""
    good = {
        'cmd': ['flatpak', 'run', '--user', APP_PREFIX + '.Devel'], 'instanceId': '123',
        'chromeSandbox': ['Layer 1 Sandbox\tSUID', 'You are adequately sandboxed.'],
        'processes': [{'pid': 1, 'kind': 'browser', 'Seccomp_filters': '1'},
                      {'pid': 2, 'kind': 'renderer', 'Seccomp_filters': '2', 'ownPidNs': True, 'ownNetNs': True}],
        'webxr': {'supported': True, 'start': 'started', 'frames': 900,
                  'xr': [{'pid': 3, 'Seccomp_filters': '2'}], 'logs': {}},
    }
    cases = {
        'session rejected': lambda r: r['webxr'].update(start='failed: NotSupportedError'),
        'session never answered': lambda r: (r['webxr'].pop('start'),
                                             r['webxr'].update(errors={'start': 'no answer in 60s'})),
        'zero frames': lambda r: r['webxr'].update(frames=0),
        'session pending (no exception)': lambda r: r['webxr'].update(start='pending (requesting) after 45 s',
                                                                      frames=0, stage='pending-before-xrCreateSession'),
        'not supported': lambda r: r['webxr'].update(supported=False),
        'exception at top level': lambda r: r.update(error='DevTools never answered'),
        'exception nested': lambda r: r['webxr'].update(error='boom'),
        'sandbox off (page)': lambda r: r.update(chromeSandbox=['Layer 1 Sandbox\tNone']),
        'sandbox off (renderer)': lambda r: r['processes'][1].update(Seccomp_filters='1', ownPidNs=False),
        'no renderer': lambda r: r['processes'].pop(1),
        'no zypak layer': lambda r: r.update(chromeSandbox=['Layer 1 Sandbox\tNamespace',
                                                            'You are adequately sandboxed.']),
        'no instance id': lambda r: r.pop('instanceId'),
        'XR process unsandboxed': lambda r: r['webxr']['xr'][0].update(Seccomp_filters='1'),
        'no XR process': lambda r: r['webxr'].update(xr=[]),
        'core dump of our XR process': lambda r: r.update(coredumps=[{'ours': True, 'line': '476263 SIGSEGV chrome'}]),
    }
    two = copy.deepcopy(good)
    two['webxr']['sessions'] = [{'start': 'started', 'frames': 900}, {'start': 'started', 'frames': 900}]
    cases2 = {
        'second session no frames': lambda r: r['webxr']['sessions'][1].update(frames=12),
        'second session never started': lambda r: r['webxr']['sessions'][1].update(start='pending (requesting) after 45 s'),
        'only one of two sessions run': lambda r: r['webxr']['sessions'].pop(1),
    }
    ok = True
    f = verdict(good, webxr=True)
    print(f"{'PASS' if not f else 'FAIL'} good result passes {f}")
    ok &= not f
    for name, mutate in cases.items():
        r = copy.deepcopy(good)
        mutate(r)
        f = verdict(r, webxr=True)
        print(f"{'PASS' if f else 'FAIL'} {name} fails: {f}")
        ok &= bool(f)
    f = verdict(two, webxr=True, sessions=2)
    print(f"{'PASS' if not f else 'FAIL'} two good sessions pass {f}")
    ok &= not f
    for name, mutate in cases2.items():
        r = copy.deepcopy(two)
        mutate(r)
        f = verdict(r, webxr=True, sessions=2)
        print(f"{'PASS' if f else 'FAIL'} {name} fails: {f}")
        ok &= bool(f)
    return 0 if ok else 1


# --- main ----------------------------------------------------------------------

def page_text(port, url, wait=3.0):
    t = json.load(urllib.request.urlopen(urllib.request.Request(
        f'http://127.0.0.1:{port}/json/new?{url}', method='PUT'), timeout=10))
    ws = run.WS(t['webSocketDebuggerUrl'])
    try:
        time.sleep(wait)
        r = ws.call('Runtime.evaluate', {'expression': 'document.body ? document.body.innerText : ""',
                                         'returnByValue': True})
        return r.get('result', {}).get('value', '')
    finally:
        ws.s.close()
        try:  # leave the browser with its first tab only
            urllib.request.urlopen(f"http://127.0.0.1:{port}/json/close/{t['id']}", timeout=5).read()
        except OSError:
            pass


def main():
    global run
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--self-test', action='store_true', help='check the verdict on mocked results and exit')
    ap.add_argument('--out')
    ap.add_argument('--match', default='/app/chromium-frame/chrome')
    ap.add_argument('--profile-root', help='directory whose tree (depth 3) is recorded after the run')
    ap.add_argument('--secs', type=float, default=8)
    ap.add_argument('--lock-wait', type=int, default=900)
    g = ap.add_mutually_exclusive_group()
    g.add_argument('--profile', help='new profile directory for this run (must not exist)')
    g.add_argument('--default-profile', action='store_true', help="the command's own default profile")
    ap.add_argument('--keep-profile', action='store_true')
    ap.add_argument('--webxr', type=float, metavar='SECS', help='also run an immersive-vr session for SECS s')
    ap.add_argument('--min-frames', type=int, default=None,
                    help='frames required in each session (default: 30 per second of --webxr)')
    ap.add_argument('--webxr-sessions', type=int, default=1, metavar='N',
                    help='enter VR N times in the same browser (exit between them); each must deliver the frames')
    ap.add_argument('--no-sandbox-expected', action='store_true')
    ap.add_argument('--harness', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'test-xr'),
                    help='directory of the WebXR harness run.py (default: tools/test-xr next to this one)')
    ap.add_argument('cmd', nargs=argparse.REMAINDER)
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if not a.out or not (a.profile or a.default_profile):
        ap.error('--out and one of --profile / --default-profile are required')
    cmd = a.cmd[1:] if a.cmd[:1] == ['--'] else a.cmd
    if not cmd or any(x.startswith('--user-data-dir') for x in cmd):
        ap.error('give a command, and the profile with --profile, not in the command')
    sys.dont_write_bytecode = True  # never write into the harness directory
    sys.path.insert(0, os.path.abspath(a.harness))
    import run as _run  # WS, free_port, session_env; DeviceRun: device lock, SteamVR standby, guard
    run = _run
    min_frames = a.min_frames if a.min_frames is not None else int(30 * (a.webxr or 0))
    flatpak_run = cmd[:2] == ['flatpak', 'run']
    rep = {'cmd': cmd, 'started': time.strftime('%Y-%m-%dT%H:%M:%S%z')}
    t_start = int(time.time()) - 1
    prof = os.path.abspath(a.profile) if a.profile else None
    if prof and os.path.lexists(prof):
        sys.exit(f'{prof} exists; give a new directory')
    rep['profile'] = prof or 'default'
    port = run.free_port()
    dev_args = types.SimpleNamespace(lock_wait=a.lock_wait, steam_app_id=None, svr_key=None, svr_wanted={},
                                     unattended=bool(a.webxr))
    log = a.out.rsplit('.', 1)[0] + '.log'
    with run.DeviceRun(dev_args) as dev:
        rep['device'] = dev.rec
        busy = others_running(a.match)  # raises if flatpak ps fails
        if busy:
            sys.exit('not starting: Chromium Frame is already running (someone may be using it): '
                     + '; '.join(busy))
        if prof:
            os.makedirs(prof)
        full = list(cmd)
        id_r = id_w = None
        if flatpak_run:
            id_r, id_w = os.pipe()
            full = cmd[:2] + [f'--instance-id-fd={id_w}'] + cmd[2:]
        full += ([f'--user-data-dir={prof}'] if prof else []) + [f'--remote-debugging-port={port}', 'about:blank']
        p = subprocess.Popen(full, env=run.session_env(None), stdout=open(log, 'w'), stderr=subprocess.STDOUT,
                             start_new_session=True, pass_fds=(id_w,) if id_w is not None else ())
        owned = Owned(p)
        # Not dev.browser_started(): DeviceRun's guard would signal that group by
        # its remembered number after this process died. If this process dies,
        # the instance stays visible in `flatpak ps` and the next run refuses.
        try:
            if id_w is not None:
                os.close(id_w)
                rep['instanceId'] = os.read(id_r, 64).decode().strip() or None  # EOF if flatpak failed
                os.close(id_r)
            ver = None
            t0 = time.time()
            for _ in range(120):
                if p.poll() is not None:
                    raise RuntimeError(f'exited with {p.returncode} before DevTools came up')
                try:
                    ver = json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/json/version', timeout=2))
                    break
                except OSError:
                    time.sleep(0.5)
            if not ver:
                raise RuntimeError('DevTools never answered')
            rep['startS'] = round(time.time() - t0, 1)
            rep['version'] = ver.get('Browser')
            time.sleep(a.secs)
            bws = run.WS(ver['webSocketDebuggerUrl'])
            try:
                info = bws.call('SystemInfo.getInfo', timeout=30).get('gpu', {})
                aux = info.get('auxAttributes', {})
                rep['gpu'] = {k: aux.get(k) for k in ('sandboxed', 'glRenderer', 'glVersion', 'glImplementationParts',
                                                       'skiaBackendType', 'displayType')}
                fs = info.get('featureStatus', {})
                rep['gpu']['featureStatus'] = {k: fs.get(k) for k in ('vulkan', 'video_decode', 'webgl',
                                                                      'gpu_compositing')}
                rep['gpu']['videoDecoding'] = sorted({d.get('profile') for d in info.get('videoDecoding', [])})
                tgt = json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/json/list', timeout=5))
                page = next((t for t in tgt if t.get('type') == 'page'), None)
                if page:
                    rep['window'] = bws.call('Browser.getWindowForTarget', {'targetId': page['id']}).get('bounds')
            finally:
                bws.s.close()
            rep['chromeSandbox'] = [l.strip('\n') for l in page_text(port, 'chrome://sandbox', 2).splitlines()
                                    if l.strip()][:30]
            try:
                xw = subprocess.run(['xwininfo', '-root', '-children'], capture_output=True, text=True,
                                    env=run.session_env(None), timeout=10).stdout
                rep['xWindows'] = [l.strip() for l in xw.splitlines() if 'hromium' in l][:10]
            except (OSError, subprocess.TimeoutExpired) as e:
                rep['xWindowsUnavailable'] = str(e)
            owned.pin_tree()
            records = []
            for pid in owned.alive():
                c = cmdline(pid)
                if not c:
                    continue
                argv0 = c.split(' ', 1)[0]
                if argv0 != a.match and f'zypak-helper child - {a.match}' not in c:
                    continue
                st = proc_status(pid)
                if 'statusError' in st:  # exited between the reads: not part of the picture
                    continue
                rec = {'pid': pid, 'kind': kind(c), 'exe': argv0, **st, 'ancestors': ancestors(pid)}
                if rec['kind'] in ('browser', 'gpu-process') or 'XRDeviceService' in rec['kind']:
                    rec['env'] = environ_vars(pid)
                records.append(rec)
            browser = next((r['pid'] for r in records if r['kind'] == 'browser'), None)
            for r in records:
                if browser and r['pid'] != browser:
                    r['ownPidNs'] = ns(r['pid'], 'pid') != ns(browser, 'pid')
                    r['ownNetNs'] = ns(r['pid'], 'net') != ns(browser, 'net')
            rep['processes'] = records
            if browser:
                rep['browserSwitches'] = [x[:200] for x in (cmdline(browser) or '').split(' --')[1:]]
            if a.webxr:
                rep['webxr'] = webxr_check(port, owned, a.webxr, a.webxr_sessions)
        except Exception as e:  # noqa: BLE001 (record, then clean up)
            rep['error'] = str(e)
        finally:
            owned.pin_tree()
            if rep.get('instanceId'):
                r = subprocess.run(['flatpak', 'kill', rep['instanceId']], capture_output=True, text=True,
                                   timeout=15)
                rep['flatpakKill'] = r.returncode
            owned.signal(signal.SIGTERM)
            try:
                p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                owned.signal(signal.SIGKILL)
                p.wait(timeout=5)
            time.sleep(2)
            rep['leftAfterStop'] = owned.alive()
            if rep['leftAfterStop']:
                owned.signal(signal.SIGKILL)
                time.sleep(1)
            rep['leftAfterKill'] = owned.alive()
            ours = set(owned.fds)  # every process of this run that was ever pinned
            owned.close()
            rep['othersAfter'] = sorted(procs(a.match))  # recorded, never signalled
            rep['coredumps'] = coredumps_since(t_start, ours)
            if prof and not a.keep_profile:
                shutil.rmtree(prof, ignore_errors=True)
                rep['profileRemoved'] = not os.path.exists(prof)
    if a.profile_root:
        t = []
        for root, dirs, files in os.walk(a.profile_root):
            if root[len(a.profile_root):].count('/') > 2:
                dirs[:] = []
                continue
            t.append(root[len(a.profile_root):] or '/')
        rep['profileTree'] = sorted(t)[:60]
    text = open(log, errors='replace').read()
    rep['logLines'] = [l[:220] for l in text.splitlines()
                       if any(k in l for k in ('chromium-frame:', 'andbox', 'zypak', 'Zypak', 'Vulkan', 'vulkan',
                                               'FATAL'))][:40]
    rep['failures'] = verdict(rep, sandbox=not a.no_sandbox_expected, webxr=bool(a.webxr), min_frames=min_frames,
                              sessions=a.webxr_sessions)
    rep['pass'] = not rep['failures']
    json.dump(rep, open(a.out, 'w'), indent=1)
    print(json.dumps({'pass': rep['pass'], 'failures': rep['failures']}, indent=1))
    return 0 if rep['pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
