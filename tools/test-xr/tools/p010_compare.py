#!/usr/bin/env python3
"""Compare a raw iris CAPTURE dump (tools/v4l2_p010_probe.py) with a software
decode (ffmpeg -pix_fmt yuv420p10le, several frames concatenated).

  p010_compare.py dump.raw sw.yuv W H --fmt P010|NV12 --stride S --height HP

For P010 the dump is read as Y (S bytes/row, HP rows) then interleaved CbCr
at S*HP, 10-bit MSB-aligned in 16-bit LE words. For NV12, 8-bit, CbCr at
S*HP. Prints JSON: per frame of the software decode the max/mean abs error of
Y, Cb, Cr (in 10-bit units; NV12 is scaled by 4) and the share of samples off
by more than 8; plus the same with the chroma read at S*H (unpadded height),
to show the offset matters. Needs numpy.
"""
import argparse, json, numpy as np

ap = argparse.ArgumentParser()
ap.add_argument('dump'); ap.add_argument('sw'); ap.add_argument('w', type=int); ap.add_argument('h', type=int)
ap.add_argument('--fmt', default='P010'); ap.add_argument('--stride', type=int, required=True)
ap.add_argument('--height', type=int, required=True)
a = ap.parse_args()
w, h, S, HP = a.w, a.h, a.stride, a.height
raw = np.fromfile(a.dump, dtype=np.uint8)
fs = w * h * 3 // 2
sw = np.fromfile(a.sw, dtype='<u2')
nframes = sw.size // fs

def planes(uv_rows_at):
    if a.fmt == 'P010':
        words = raw.view('<u2')
        s = S // 2
        y = words[:h * s].reshape(h, s)[:, :w]
        uv = words[uv_rows_at * s: uv_rows_at * s + (h // 2) * s].reshape(h // 2, s)[:, :w]
        low = int(np.count_nonzero(words[:h * s].reshape(h, s)[:, :w] & 0x3f))
        return (y >> 6).astype(np.int32), (uv[:, 0::2] >> 6).astype(np.int32), (uv[:, 1::2] >> 6).astype(np.int32), low
    y = raw[:h * S].reshape(h, S)[:, :w]
    uv = raw[uv_rows_at * S: uv_rows_at * S + (h // 2) * S].reshape(h // 2, S)[:, :w]
    return y.astype(np.int32) * 4, uv[:, 0::2].astype(np.int32) * 4, uv[:, 1::2].astype(np.int32) * 4, 0

def stats(d):
    d = np.abs(d)
    return {'max': int(d.max()), 'mean': round(float(d.mean()), 3), 'gt8': round(float((d > 8).mean()), 4)}

out = {'dump': a.dump, 'fmt': a.fmt, 'size': [w, h], 'stride': S, 'height': HP, 'frames': []}
for label, rows in (('uv_at_stride_x_reported_height', HP), ('uv_at_stride_x_visible_height', h)):
    y, u, v, low = planes(rows)
    for f in range(nframes):
        o = f * fs
        ry = sw[o:o + w * h].reshape(h, w).astype(np.int32)
        ru = sw[o + w * h:o + w * h + w * h // 4].reshape(h // 2, w // 2).astype(np.int32)
        rv = sw[o + w * h * 5 // 4:o + fs].reshape(h // 2, w // 2).astype(np.int32)
        out['frames'].append({'layout': label, 'sw_frame': f, 'Y': stats(y - ry), 'Cb': stats(u - ru), 'Cr': stats(v - rv)})
    out['nonzero_low6_bits_in_Y'] = low
print(json.dumps(out, indent=1))
