"""Read an assembled PocketPedia database exactly the way the firmware does, to check it on the Mac.

Usage: verify_db.py DB_DIR query [query ...]
For each query: lower-bound search (using wiki.top like the device), then open the first hit and
print its header and the first lines. Also checks that wiki.ptr is sorted and samples random records.
"""
import os
import random
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sumfile  # noqa: E402

db = sys.argv[1]
ptr = open(os.path.join(db, 'wiki.ptr'), 'rb').read()
idx = open(os.path.join(db, 'wiki.idx'), 'rb').read()
n = len(ptr) // 4
P = struct.unpack('<%dI' % n, ptr)
top_raw = open(os.path.join(db, 'wiki.top'), 'rb').read()
tn = struct.unpack('<I', top_raw[:4])[0]
top = [(struct.unpack('<I', top_raw[4 + 20 * i:8 + 20 * i])[0], top_raw[8 + 20 * i:24 + 20 * i]) for i in range(tn)]
sums = sumfile.read_sum(os.path.join(db, 'wiki.sum')) if os.path.exists(os.path.join(db, 'wiki.sum')) else {}


def entry(i):
    o = P[i]
    tl = idx[o]
    t = idx[o + 1:o + 1 + tl]
    flags, fno, off = struct.unpack('<BBI', idx[o + 1 + tl:o + 7 + tl])
    return t, flags, fno, off


def strncmp16(a, b):
    a16 = a.ljust(16, b'\0')[:16]
    b16 = b[:16].ljust(16, b'\0')
    a16 = a16.split(b'\0')[0]
    b16 = b16.split(b'\0')[0]
    return (a16 > b16) - (a16 < b16)


def lower_bound(q):
    lo, hi = 0, n
    a, b = 0, len(top)
    while a < b:
        m = (a + b) // 2
        if strncmp16(top[m][1], q) < 0:
            a = m + 1
        else:
            b = m
    if a > 0:
        lo = top[a - 1][0]
    c = a
    while c < len(top) and strncmp16(top[c][1], q) <= 0:
        c += 1
    if c < len(top):
        hi = top[c][0] + 1
    while lo < hi:
        mid = (lo + hi) // 2
        if entry(mid)[0].lower() < q:
            lo = mid + 1
        else:
            hi = mid
    return lo


def open_article(fno, off):
    with open(os.path.join(db, 'W%03d.dat' % fno), 'rb') as f:
        f.seek(off)
        magic, flags, tl = struct.unpack('<BBB', f.read(3))
        assert magic == 0xA7, 'bad magic'
        title = f.read(tl)
        raw_len, nch = struct.unpack('<IH', f.read(6))
        table = [struct.unpack('<II', f.read(8)) for _ in range(nch)]
        first = zlib.decompress(f.read(table[0][0]))
        assert len(first) == table[0][1]
        return title, flags, raw_len, nch, first


# sortedness check on a sample
bad = 0
prev = None
for i in range(0, n, max(1, n // 200000)):
    t = entry(i)[0].lower()
    if prev is not None and t < prev:
        bad += 1
    prev = t
print('entries %d, top samples %d, summaries %d, order violations in sample: %d' % (n, tn, len(sums), bad))
for q in sys.argv[2:]:
    ql = q.lower().encode()
    i = lower_bound(ql)
    t, flags, fno, off = entry(i)
    title, aflags, raw_len, nch, first = open_article(fno, off)
    print('\n== %r -> entry %d %r flags=%d -> article %r raw=%d chunks=%d' % (q, i, t, flags, title, raw_len, nch))
    if (fno, off) in sums:
        first = b'\x04' + sums[(fno, off)].encode() + b'\n' + first
    show = first.decode().replace('\x01', '## ').replace('\x02', '### ').replace('\x03', '  * ').replace('\x05', '      - ').replace('\x04', '[SUMMARY] ')
    print(show[:700])
for _ in range(200):
    t, flags, fno, off = entry(random.randrange(n))
    open_article(fno, off)
print('\n200 random records decoded OK')
