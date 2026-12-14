#!/usr/bin/env python3
"""Counts 0040 decoder events in repro.py --keep-log logs (--vmodule), per row
and codec:  python3 count_events.py run.log [...]

Each "waits for the old stream's drain" is classified by the time since the
last Decode(EOS config=...) on the same decoder thread: the internal drain
(after a skipped flush) follows an end of stream that completed at once (nothing queued
since a Reset()), so the re-Initialize() comes within GAP; a wait for a
running drain follows DecoderStream's flush, which a seek interrupted later
(build 12, which only has those: 33 ms or more; values between about 15 and
30 ms are uncertain). A wait with no end of stream since the last buffer is
a re-Initialize() after DecoderStream skipped its flush (skip_flush).

Between a wait and the new session that ends it (same thread), pictures
are either delivered (output_in_deferral; old-stream pictures, which 0040
v4 drops instead) or dropped (drop_in_deferral: these plus pictures from
before a seek's Reset(), dropped by every build). Other "Dropping a
picture" lines are drop_outside_deferral (after a Reset(), or the second of
two inputs with the same timestamp). Needs v4l2_stateful_video_decoder=3.
"""
import re, sys, json, collections
GAP = 0.020
LINE = re.compile(r'^\[(\d+):(\d+):\d{4}/(\d\d)(\d\d)(\d\d\.\d+):([A-Z0-9]+):([^\]]+)\] (.*)')
KEYS = {
    'new_session': "Re-Initialize(): new iris session",
    'waits': "Re-Initialize() waits for the old stream's drain",
    'fallback_1s': "drain did not end in",
    'stop_refused_first': "V4L2_DEC_CMD_STOP refused (EBUSY)",
    'stop_ebusy_each': "VIDIOC_DECODER_CMD 1: EBUSY",
    'drain_failed_any': "Failed to start a drain",
    'deadline_fired': "Failed to start a drain (V4L2_DEC_CMD_STOP): EBUSY",
    'pipeline_error': "PIPELINE_ERROR",
    'last_outside': "LAST buffer outside of a drain",
    'no_last_resolution': "No LAST buffer for a resolution change",
    'decoder_error_log': "VideoDecoderPipeline |decoder_| Initialize() failed",
}

def parse(path):
    rows, cur = [], None
    events = []
    for raw in open(path, errors='replace'):
        m = LINE.match(raw)
        if not m:
            continue
        pid, tid, hh, mm, ss, lvl, src, msg = m.groups()
        t = int(hh) * 3600 + int(mm) * 60 + float(ss)
        if '"[repro] begin ' in msg:
            cur = msg.split('"[repro] begin ', 1)[1].split('"')[0]
            continue
        if '"[repro] end ' in msg:
            cur = None
            continue
        events.append((t, tid, msg, cur))
    return events

def main():
    total = collections.Counter()
    per_row = collections.defaultdict(collections.Counter)
    gaps = []
    eos_wait = []
    lat = []
    for path in sys.argv[1:]:
        ev = parse(path)
        last_buf, last_eos = {}, {}
        deferred = {}
        for t, tid, msg, cur in ev:
            row = ' '.join(cur.split()[:2]) if cur else '(between rows)'
            if msg.startswith('Decode(): '):
                if msg.startswith('Decode(): EOS config='):
                    last_eos[tid] = (t, t - last_buf.get(tid, -1e9))
                elif not msg.startswith('Decode(): EOS'):
                    last_buf[tid] = t
                    last_eos.pop(tid, None)
                continue
            if msg.startswith('OutputPicture()') and tid in deferred:
                total['output_in_deferral'] += 1
                per_row[row]['output_in_deferral'] += 1
                continue
            if 'Dropping a picture from before a Reset()' in msg:
                k = 'drop_in_deferral' if tid in deferred else 'drop_outside_deferral'
                total[k] += 1
                per_row[row][k] += 1
                continue
            if KEYS['new_session'] in msg and tid in deferred:
                lat.append(round((t - deferred.pop(tid)) * 1000, 1))
            elif KEYS['new_session'] in msg:
                total['new_session_direct'] += 1
            for k, s in KEYS.items():
                if s in msg:
                    total[k] += 1
                    per_row[row][k] += 1
            if KEYS['waits'] in msg or 'waits for the running drain' in msg:
                deferred[tid] = t
                if KEYS['waits'] not in msg:
                    total['waits_v2'] += 1
                    per_row[row]['waits_v2'] += 1
                e = last_eos.get(tid)
                if e and t - e[0] < GAP:
                    kind = 'internal_drain'
                elif e:
                    kind = 'running_drain'
                else:
                    # Initialize() with no end of stream since the last
                    # buffer: DecoderStream skipped its flush (the case the
                    # internal drain exists for).
                    kind = 'skip_flush'
                total[kind] += 1
                per_row[row][kind] += 1
                if e:
                    gaps.append((round(e[1] * 1000, 1), kind, row))
                    eos_wait.append((round((t - e[0]) * 1000, 1), row))
    print(json.dumps({'total': total, 'per_row': per_row}, indent=1, sort_keys=True))
    print('gap last buffer -> EOS (ms) for each wait:', sorted(g[0] for g in gaps))
    print('gap EOS -> wait (ms) for each wait:', sorted(g[0] for g in eos_wait))
    print('wait -> new session (ms):', sorted(lat))

main()
