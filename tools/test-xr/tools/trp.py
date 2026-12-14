#!/usr/bin/env python3
# Turnip u_trace (MESA_GPU_TRACES=print) in a chrome log: render passes by size -> mode, reason, draws,
# and the bytes per pixel the pass clears/loads/stores (clearCPP/loadCPP/storeCPP: a depth
# attachment the browser invalidated before the pass ended no longer counts in storeCPP).
import collections, gzip, re, sys
for path in sys.argv[1:]:
    op = gzip.open if path.endswith('.gz') else open
    cur = None
    cnt = collections.Counter()
    for line in op(path, 'rt', errors='replace'):
        if 'start_render_pass ' in line:
            m = dict(re.findall(r'(\w+)=([^,\s]*)', line.split('start_render_pass', 1)[1]))
            cur = (m.get('width'), m.get('height'), m.get('maxSamples'), m.get('hasDepth'), m.get('msrtss'),
                   m.get('clearCPP'), m.get('loadCPP'), m.get('storeCPP'))
        elif 'end_render_pass ' in line and cur:
            m = dict(re.findall(r'(\w+)=([^,]*)', line.split('end_render_pass', 1)[1]))
            if int(cur[0] or 0) >= 3000:
                cnt[(cur, m.get('tiledRender'), m.get('forceRenderModeReason', '').strip(), m.get('drawCount'))] += 1
            cur = None
    print('==', path)
    for (k, t, r, d), n in sorted(cnt.items(), key=lambda x: -x[1]):
        print(f'  {n:5d}  {k[0]}x{k[1]} s={k[2]} depth={k[3]} msrtss={k[4]} cpp c/l/s={k[5]}/{k[6]}/{k[7]}  tiled={t} draws={d} reason="{r}"')
