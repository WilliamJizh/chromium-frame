#!/usr/bin/env python3
"""Where the time goes in a Chromium trace from run.py --trace (NN-trace.json.gz).

    trace_stages.py <trace.json.gz> [--threads N] [--events N] [--grep REGEX] [--json out.json]

Per thread (process name / thread name): busy share of the traced span (union of top-level
slices), then per event name on the busiest threads: count, count per second, total ms, p50/p95/max
ms (inclusive). --grep lists every matching slice name across threads with the same stats.
"""
import argparse, collections, gzip, json, re, sys


def load(path):
    op = gzip.open if path.endswith('.gz') else open
    with op(path, 'rt') as f:
        d = json.load(f)
    return d['traceEvents'] if isinstance(d, dict) else d


def pct(v, q):
    v = sorted(v)
    return v[min(len(v) - 1, int(q * len(v)))] if v else 0


def slices(events):
    """(pid, tid) -> list of (ts, dur, name, cat) for complete slices (X, and matched B/E)."""
    out = collections.defaultdict(list)
    stacks = collections.defaultdict(list)
    for e in events:
        ph = e.get('ph')
        key = (e.get('pid'), e.get('tid'))
        if ph == 'X' and 'dur' in e:
            out[key].append((e['ts'], e['dur'], e.get('name', '?'), e.get('cat', '')))
        elif ph == 'B':
            stacks[key].append(e)
        elif ph == 'E' and stacks[key]:
            b = stacks[key].pop()
            out[key].append((b['ts'], e['ts'] - b['ts'], b.get('name', '?'), b.get('cat', '')))
    return out


def busy(sl):
    """Union length of the slices (µs)."""
    tot, end = 0, -1
    for ts, dur, *_ in sorted(sl):
        if ts >= end:
            tot += dur
            end = ts + dur
        elif ts + dur > end:
            tot += ts + dur - end
            end = ts + dur
    return tot


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('trace')
    ap.add_argument('--threads', type=int, default=14)
    ap.add_argument('--events', type=int, default=12)
    ap.add_argument('--grep', default=None)
    ap.add_argument('--json', default=None)
    a = ap.parse_args()
    ev = load(a.trace)
    pname, tname = {}, {}
    for e in ev:
        if e.get('ph') == 'M':
            if e.get('name') == 'process_name':
                pname[e['pid']] = e['args'].get('name')
            elif e.get('name') == 'thread_name':
                tname[(e['pid'], e['tid'])] = e['args'].get('name')
    ts = [e['ts'] for e in ev if 'ts' in e and e.get('ph') not in ('M',)]
    span = (max(ts) - min(ts)) if ts else 1
    sl = slices(ev)
    rows = []
    for key, s in sl.items():
        rows.append((busy(s), key, s))
    rows.sort(reverse=True)
    out = {'spanMs': round(span / 1000, 1), 'threads': []}
    print(f'span {span / 1e6:.2f} s, {len(ev)} events')
    for b, key, s in rows[:a.threads]:
        label = f"{pname.get(key[0], key[0])} / {tname.get(key, key[1])}"
        by = collections.defaultdict(list)
        for _, dur, name, cat in s:
            by[name].append(dur / 1000)
        top = sorted(by.items(), key=lambda kv: -sum(kv[1]))[:a.events]
        th = {'thread': label, 'busyPct': round(100 * b / span, 1), 'events': []}
        print(f'\n{label}: busy {100 * b / span:.1f}%')
        for name, d in top:
            row = {'name': name, 'n': len(d), 'perS': round(len(d) / (span / 1e6), 1), 'totMs': round(sum(d), 1),
                   'p50': round(pct(d, .5), 3), 'p95': round(pct(d, .95), 3), 'max': round(max(d), 3)}
            th['events'].append(row)
            print(f"  {name[:70]:<70} n={row['n']:<6} /s={row['perS']:<7} tot={row['totMs']:<8} p50={row['p50']:<7} p95={row['p95']:<7} max={row['max']}")
        out['threads'].append(th)
    if a.grep:
        rx = re.compile(a.grep)
        by = collections.defaultdict(list)
        for key, s in sl.items():
            for _, dur, name, cat in s:
                if rx.search(name):
                    by[(name, f"{pname.get(key[0], key[0])} / {tname.get(key, key[1])}")].append(dur / 1000)
        print(f'\n--grep {a.grep}')
        for (name, th), d in sorted(by.items(), key=lambda kv: -sum(kv[1])):
            print(f"  {name[:60]:<60} [{th[:40]}] n={len(d)} /s={len(d) / (span / 1e6):.1f} p50={pct(d, .5):.3f} p95={pct(d, .95):.3f} max={max(d):.3f}")
    if a.json:
        with open(a.json, 'w') as f:
            json.dump(out, f, indent=1)


if __name__ == '__main__':
    main()
