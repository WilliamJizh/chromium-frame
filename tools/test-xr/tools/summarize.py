#!/usr/bin/env python3
"""Summarize test-xr run JSONs into a table (Markdown) and a compact JSON.

  python3 tools/summarize.py results/<dir> [more dirs] [--md out.md] [--json out.json]
"""
import argparse, glob, json, os


def _mode(hist):
    return max(hist, key=lambda k: (hist[k], -k)) if hist else None


def cadence(raw_xr, raw_ctr, fps):
    """On-screen duration of each video frame, from the counter read back per XR frame.

    A run is the consecutive XR frames whose texture showed the same counter value.
    Counted only when bounded on both sides by read values (an unread probe at a run's
    edge leaves its length unknown; unread probes inside a run count as the run's value);
    the first and the last run of the recording are partial and left out. Durations in
    display refreshes use the rAF timestamps (Chromium derives them from the runtime's
    predicted display times), so an XR frame the page missed still counts its refreshes.
    judder: share of video frames whose duration differs from the most common duration
    (60 fps at 90 Hz is 1,2,1,2: about 0.5 by construction; at 120 Hz all 2: 0).
    offPattern: share whose duration in refreshes is neither floor nor ceil of Hz/fps.
    Same algorithm as cadenceOf() in page/player.js.
    """
    n = min(len(raw_xr), len(raw_ctr))
    if n < 3:
        return None
    t = [f[2] if f[2] is not None else f[1] for f in raw_xr[:n]]
    deltas = sorted(t[i] - t[i - 1] for i in range(1, n) if t[i] is not None and t[i - 1] is not None and t[i] > t[i - 1])
    if not deltas:
        return None
    period = deltas[len(deltas) // 2]
    # rAF timestamps are rounded to 0.1 ms: refine with the whole span / refreshes in it
    known = [x for x in t if x is not None]
    steps = sum(max(1, round(d / period)) for d in deltas)
    if len(known) > 1 and steps:
        period = (known[-1] - known[0]) / steps
    hz = 1000.0 / period
    runs = []  # (xr frames, refreshes or None)
    cur, length, start, clean, pending = None, 0, -1, False, 0
    for i in range(n):
        c = raw_ctr[i]
        if c is None:
            if cur is not None:
                pending += 1
            continue
        if cur is None:
            cur, length, start, clean = c, 1, i, False  # first run: partial
            continue
        if c == cur:
            length += 1 + pending
            pending = 0
            continue
        edge_unknown = pending > 0
        if clean and not edge_unknown:
            refr = round((t[i] - t[start]) / period) if t[i] is not None and t[start] is not None else None
            runs.append((length, refr))
        cur, length, start, clean, pending = c, 1, i, not edge_unknown, 0
    # the last run is partial: dropped
    if not runs:
        return None
    hx, hr = {}, {}
    for length, refr in runs:
        hx[length] = hx.get(length, 0) + 1
        if refr is not None:
            hr[refr] = hr.get(refr, 0) + 1
    mx, mr = _mode(hx), _mode(hr)
    ratio = hz / fps if fps else None
    ideal = set()
    if ratio:
        ideal = {round(ratio)} if abs(ratio - round(ratio)) < 0.02 else {int(ratio), int(ratio) + 1}
    nr = sum(hr.values())
    return {
        'refreshHz': round(hz, 1), 'videoFps': fps, 'videoFrames': len(runs),
        'xrFramesPerVideoFrame': {str(k): hx[k] for k in sorted(hx)},
        'refreshesPerVideoFrame': {str(k): hr[k] for k in sorted(hr)},
        'judder': round(sum(v for k, v in hx.items() if k != mx) / len(runs), 4),
        'judderRefreshes': round(sum(v for k, v in hr.items() if k != mr) / nr, 4) if nr else None,
        'idealRefreshes': sorted(ideal),
        'offPattern': round(sum(v for k, v in hr.items() if k not in ideal) / nr, 4) if nr and ideal else None,
        'sequence': ''.join(str(min(r[0], 9)) for r in runs[:60]),
    }


def row(path):
    r = json.load(open(path))
    res = r.get('result') or {}
    s = res.get('summary') or {}
    xr, up, cad, rv, pq = (s.get(k) or {} for k in ('xr', 'upload', 'videoCadence', 'rvfc', 'playbackQuality'))
    iv = xr.get('intervalMs') or {}
    cum = [c for c in (r.get('steamvr') or {}).get('cumulative', []) if c.get('isBrowser')]
    c = cum[-1] if cum else {}
    tot = c.get('Total') or {}
    sysm = r.get('system') or {}
    gpu = sysm.get('gpu') or {}
    roles = dict(r.get('pids') or {})
    # Older runs recorded every Chromium process as 'browser' (the process title is space-separated);
    # recover the roles from thread names and SteamVR's view of which pid is the OpenXR client.
    xr_pid = str(c.get('pid', ''))
    for k, v in (sysm.get('cpu') or {}).items():
        role, pid = k.rsplit(':', 1)
        names = {t[0] for t in v.get('topThreads', [])}
        if roles.get(pid, role) != 'browser':
            continue
        if pid == xr_pid:
            roles[pid] = 'utility:xr'
        elif 'VizCompositorTh' in names:
            roles[pid] = 'gpu-process'
        elif names & {'VideoFrameCompo', 'Compositor', 'Media'}:
            roles[pid] = 'renderer'

    def cpu_of(role_prefix):
        tot = 0.0
        for k, v in (sysm.get('cpu') or {}).items():
            role, pid = k.rsplit(':', 1)
            if roles.get(pid, role).startswith(role_prefix):
                tot += v.get('cpuPct', 0)
        return round(tot, 1)

    def gpu_of(role_prefix):
        tot_ms = 0.0
        for k, v in gpu.items():
            role, pid = k.rsplit(':', 1)
            rr = roles.get(pid, role)
            if rr.startswith(role_prefix):
                tot_ms += v.get('gpuMsPerSec', 0)
        return round(tot_ms, 1)

    hz = c.get('targetFps')
    period = 1000.0 / hz if hz else None
    over = None
    raw = (res.get('raw') or {}).get('xr') or []
    if period and raw:
        ivs = [raw[i][0] - raw[i - 1][0] for i in range(1, len(raw)) if not raw[i][6] and not raw[i - 1][6]]
        over = sum(1 for d in ivs if d > 1.5 * period)
    layer = res.get('layer') or {}
    rawd = res.get('raw') or {}
    cdc = (cad.get('cadence') if isinstance(cad.get('cadence'), dict) else None) or (
        cadence(rawd.get('xr') or [], rawd.get('ctr') or [], ((res.get('video') or {}).get('fps')) or 60)
        if rawd.get('ctr') else None) or {}
    rf = r.get('refresh') or {}
    return {
        'file': os.path.relpath(path),
        'clip': r.get('clip'), 'variant': r.get('variant'), 'pageArgs': r.get('pageArgs') or '',
        'decoder': (r.get('media') or {}).get('decoder'),
        'targetHz': hz, 'xrFps': xr.get('fps'), 'xrP50': iv.get('p50'), 'xrP95': iv.get('p95'), 'xrP99': iv.get('p99'),
        'xrMax': iv.get('max'), 'over1_5x': over,
        'uploadsPerSec': up.get('perSec'), 'uploadCpuP50': (up.get('cpuMs') or {}).get('p50'),
        'uploadCpuP95': (up.get('cpuMs') or {}).get('p95'),
        'uploadFinishP50': (up.get('finishBracketMs') or {}).get('p50'),
        'uploadGpuTqP50': (up.get('timerQueryMs') or {}).get('p50'), 'drawGpuTqP50': (up.get('drawTimerQueryMs') or {}).get('p50'),
        'videoFpsAtTexture': cad.get('uniquePerSec'), 'videoExpected': cad.get('expectedVideoFrames'),
        'videoUnique': cad.get('uniqueVideoFrames'), 'skipped': cad.get('skippedVideoFrames'),
        'backwards': cad.get('backwardsSteps'), 'repeatHist': cad.get('repeatRunHistogram'),
        'black': cad.get('blackProbes'), 'unreadable': cad.get('unreadableProbes'), 'badCorners': cad.get('badCornerProbes'),
        'rvfcPerSec': rv.get('callbacksPerSec'), 'rvfcPresentedPerSec': rv.get('presentedPerSec'),
        'rvfcSkippedByMediaTime': rv.get('skippedByMediaTime'),
        'pqDropped': pq.get('dropped'), 'pqTotal': pq.get('total'),
        'mediaTimeAdvance': s.get('mediaTimeAdvance'), 'durationS': s.get('durationS'),
        'glErrors': s.get('glErrors'), 'fbW': layer.get('fbW'), 'fbH': layer.get('fbH'), 'aa': layer.get('antialias'),
        'svrPresents': tot.get('presents'), 'svrDropped': tot.get('dropped'), 'svrReprojected': tot.get('reprojected'),
        'appCpuMs': c.get('appCpuMs'), 'appGpuMs': c.get('appGpuMs'),
        'gpuMsPerSecGpuProc': gpu_of('gpu-process'), 'gpuMsPerSecXrProc': gpu_of('utility:xr') or gpu_of('utility'),
        'gpuMsPerSecCompositor': gpu_of('vrcompositor'),
        'cpuPctRenderer': cpu_of('renderer'), 'cpuPctGpuProc': cpu_of('gpu-process'), 'cpuPctXrProc': cpu_of('utility'),
        'snap': (res.get('snap') or {}).get('file'), 'probeDiag': res.get('probeDiag'),
        'irisErrors': sum((r.get('irisKernelErrors') or {}).values()) if isinstance(r.get('irisKernelErrors'), dict) and 'unavailable' not in r.get('irisKernelErrors') else None,
        'gpuFreq': sysm.get('gpuFreqResidency'),
        'refreshHz': cdc.get('refreshHz'), 'refreshRates': rf.get('rates'),
        'svrMode': (rf.get('selectedMode') or [None])[-1],
        'svrSet': ' '.join(f'{k}={v}' for k, v in ((r.get('deviceRun') or {}).get('during') or {}).items()) or None,
        'svrRestored': (r.get('deviceRun') or {}).get('restored'),
        'gpuTempMaxC': ((r.get('thermal') or {}).get('gpuC') or {}).get('max'),
        'cpuTempMaxC': ((r.get('thermal') or {}).get('cpuC') or {}).get('max'), 'cadenceXr': cdc.get('xrFramesPerVideoFrame'),
        'cadenceRefreshes': cdc.get('refreshesPerVideoFrame'), 'judder': cdc.get('judder'),
        'judderRefreshes': cdc.get('judderRefreshes'), 'offPattern': cdc.get('offPattern'),
        'cadenceSeq': cdc.get('sequence'),
        'error': r.get('error') or res.get('error'),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('dirs', nargs='+')
    ap.add_argument('--md')
    ap.add_argument('--json')
    a = ap.parse_args()
    rows = []
    for d in a.dirs:
        for p in sorted(glob.glob(os.path.join(d, '[0-9][0-9]-*.json'))):
            try:
                rows.append(row(p))
            except Exception as e:  # noqa: BLE001
                rows.append({'file': p, 'error': f'unreadable: {e}'})
    cols = [('clip', 'clip'), ('variant', 'var'), ('pageArgs', 'args'), ('svrSet', 'steamvr set'), ('targetHz', 'Hz'),
            ('fbH', 'fb height'), ('xrFps', 'xr fps'), ('xrP50', 'p50 ms'), ('xrP95', 'p95 ms'), ('xrP99', 'p99 ms'), ('xrMax', 'max ms'), ('over1_5x', '>1.5x'), ('videoFpsAtTexture', 'video fps'),
            ('skipped', 'skipped'), ('refreshHz', 'meas Hz'), ('cadenceXr', 'xr frames/video frame'),
            ('cadenceRefreshes', 'refreshes/video frame'), ('judder', 'judder'), ('offPattern', 'off-pattern'), ('uploadsPerSec', 'up/s'), ('uploadCpuP50', 'up cpu ms'),
            ('uploadGpuTqP50', 'up gpu ms'), ('drawGpuTqP50', 'draw gpu ms'), ('pqDropped', 'dropped'),
            ('svrDropped', 'svr drop'), ('svrReprojected', 'svr reproj'), ('appGpuMs', 'svr app gpu'),
            ('gpuMsPerSecGpuProc', 'gpu-proc ms/s'), ('cpuPctRenderer', 'renderer cpu%'), ('cpuPctGpuProc', 'gpu-proc cpu%'), ('gpuTempMaxC', 'gpu C max'), ('decoder', 'decoder'), ('error', 'error')]
    lines = ['| ' + ' | '.join(h for _, h in cols) + ' |', '|' + '---|' * len(cols)]
    for r in rows:
        def fmt(k):
            v = r.get(k)
            if isinstance(v, dict):
                return ' '.join(f'{a}:{b}' for a, b in v.items())
            if v is None:
                return ''
            s = str(v)
            if k == 'clip':
                s = s.replace('ctr_', '').replace('.mp4', '')
            return s[:60]
        lines.append('| ' + ' | '.join(fmt(k) for k, _ in cols) + ' |')
    md = '\n'.join(lines)
    print(md)
    if a.md:
        open(a.md, 'w').write(md + '\n')
    if a.json:
        json.dump(rows, open(a.json, 'w'), indent=1)


if __name__ == '__main__':
    main()
