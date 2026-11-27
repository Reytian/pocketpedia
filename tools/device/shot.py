# Grab a PocketPedia screenshot over serial ("shot" -> RGB565 hex) and write a PNG (pure Python).
import sys, time, serial, zlib, struct
port, out = sys.argv[1], sys.argv[2]
cmds = sys.argv[3:]
s = serial.Serial(); s.port = port; s.baudrate = 115200; s.timeout = 0.2
s.open(); time.sleep(0.2); s.reset_input_buffer()
for c in cmds:  # optional commands before the shot (e.g. key presses)
    s.write((c + '\n').encode()); s.flush(); time.sleep(1.5); s.read(1 << 20)
s.write(b'shot\n'); s.flush()
buf = b''; end = time.time() + 30
while time.time() < end and b'\nEND' not in buf:
    buf += s.read(1 << 20)
s.rts = False; time.sleep(0.05); s.close()
txt = buf.decode('ascii', 'replace')
i = txt.index('SHOT ')
hdr, rest = txt[i:].split('\n', 1)
_, w, h, n = hdr.split(); w, h, n = int(w), int(h), int(n)
hexdata = ''.join(l.strip() for l in rest.split('\nEND')[0].split('\n'))
raw = bytes.fromhex(hexdata)[:n]
rows = []
for y in range(h):
    row = bytearray([0])
    for x in range(w):
        v = (raw[2 * (y * w + x)] << 8) | raw[2 * (y * w + x) + 1]
        r = (v >> 11) & 31; g = (v >> 5) & 63; b = v & 31
        row += bytes(((r * 255) // 31, (g * 255) // 63, (b * 255) // 31))
    rows.append(bytes(row))
# scale x3 for readability
scale = 3
big = []
for row in rows:
    px = row[1:]
    wide = bytearray([0])
    for x in range(w):
        wide += px[3 * x:3 * x + 3] * scale
    big += [bytes(wide)] * scale
def chunk(t, d): return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
png = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w * scale, h * scale, 8, 2, 0, 0, 0)) + \
      chunk(b'IDAT', zlib.compress(b''.join(big), 9)) + chunk(b'IEND', b'')
open(out, 'wb').write(png)
print('wrote', out, w, h)
