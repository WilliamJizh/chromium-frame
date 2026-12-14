#!/usr/bin/env python3
"""Stand-in for xdpyinfo inside the Flatpak (the runtime has none).

chromium-frame.sh reads only the line '  dimensions:    WxH pixels' to open the
window at the size of gamescope's screen. This prints that line for the first
screen of $DISPLAY, from the X11 connection setup reply (MIT-MAGIC-COOKIE-1
from $XAUTHORITY, or no authentication). Exit 1 and no output on any failure,
which the launcher treats as "unknown" (1280x720)."""
import os
import socket
import struct
import sys


def xauth(path, display):
    try:
        data = open(path, 'rb').read()
    except OSError:
        return b'', b''
    i, found = 0, (b'', b'')

    def field():
        nonlocal i
        n = struct.unpack('>H', data[i:i + 2])[0]
        v = data[i + 2:i + 2 + n]
        if len(v) != n:
            raise ValueError
        i += 2 + n
        return v
    while i + 2 <= len(data):
        try:
            i += 2  # family
            field()  # address
            num, name, cookie = field(), field(), field()
        except (ValueError, struct.error):
            break
        if name == b'MIT-MAGIC-COOKIE-1' and num.decode(errors='replace') in (display, ''):
            return name, cookie
    return found


def recv(s, n):
    b = b''
    while len(b) < n:
        c = s.recv(n - len(b))
        if not c:
            raise OSError('short read')
        b += c
    return b


def main():
    disp = os.environ.get('DISPLAY', '')
    host, _, rest = disp.rpartition(':')
    if host not in ('', 'unix') or not rest:
        return 1
    num = rest.split('.')[0]
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(3)
    for addr in (f'/tmp/.X11-unix/X{num}', f'\0/tmp/.X11-unix/X{num}'):
        try:
            s.connect(addr)
            break
        except OSError:
            continue
    else:
        return 1
    name, cookie = xauth(os.environ.get('XAUTHORITY') or os.path.expanduser('~/.Xauthority'), num)
    pad = lambda b: b + b'\0' * (-len(b) % 4)
    s.sendall(struct.pack('<BxHHHHxx', ord('l'), 11, 0, len(name), len(cookie)) + pad(name) + pad(cookie))
    head = recv(s, 8)
    body = recv(s, struct.unpack('<H', head[6:8])[0] * 4)
    if head[0] != 1:
        return 1
    vendor_len, = struct.unpack('<H', body[16:18])
    nformats = body[21]
    off = 32 + vendor_len + (-vendor_len % 4) + 8 * nformats
    width, height = struct.unpack('<HH', body[off + 20:off + 24])
    print(f'  dimensions:    {width}x{height} pixels')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, struct.error, IndexError):
        sys.exit(1)
