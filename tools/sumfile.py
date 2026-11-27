"""Read and write wiki.sum, the reader's separate summary file (format: see ../firmware/src/main.cpp)."""
import json
import struct

MAX_TEXT = 640  # the firmware reads at most this many bytes of one summary


def clean_text(s):
    s = ''.join(ch if 32 <= ord(ch) < 127 else ' ' for ch in s)
    s = ' '.join(s.split())
    if len(s) > MAX_TEXT:
        cut = s.rfind('. ', 0, MAX_TEXT)
        s = s[:cut + 1] if cut > MAX_TEXT // 2 else s[:MAX_TEXT]
    return s


def load_summaries(path):
    """title -> summary text; later lines win."""
    out = {}
    for line in open(path):
        try:
            o = json.loads(line)
        except ValueError:
            continue
        s = clean_text(o.get('summary', ''))
        if s:
            out[o['title']] = s
    return out


def write_sum(path, items):
    """items: iterable of (file_no, offset, text). Duplicate locations keep the first text."""
    rows, seen = [], set()
    for fno, off, text in items:
        if (fno, off) in seen:
            continue
        seen.add((fno, off))
        rows.append((fno, off, text.encode('ascii')))
    rows.sort(key=lambda r: (r[0], r[1]))
    n = len(rows)
    pos = 16 + 12 * n
    table, blob = [], []
    for fno, off, b in rows:
        table.append(struct.pack('<IBBHI', off, fno, 0, len(b), pos))
        blob.append(b)
        pos += len(b)
    with open(path, 'wb') as f:
        f.write(b'WSUM' + struct.pack('<III', 1, n, 0))
        f.write(b''.join(table))
        f.write(b''.join(blob))
    return n


def read_sum(path):
    """(file_no, offset) -> text, for checking."""
    data = open(path, 'rb').read()
    assert data[:4] == b'WSUM'
    n = struct.unpack('<I', data[8:12])[0]
    out = {}
    for i in range(n):
        off, fno, _, ln, pos = struct.unpack('<IBBHI', data[16 + 12 * i:28 + 12 * i])
        out[(fno, off)] = data[pos:pos + ln].decode('ascii')
    return out
