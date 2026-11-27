"""firstline.py DB_DIR OUT.tsv -- first body line of every article that starts with a lowercase letter and is short
(hatnote remnants like "the novel" at the top of year articles)."""
import multiprocessing as mp, os, re, struct, sys, zlib
def scan(path):
    out = []
    size = os.path.getsize(path)
    with open(path, 'rb') as f:
        off = 0
        while off < size:
            f.seek(off)
            magic, flags, tl = struct.unpack('<BBB', f.read(3))
            title = f.read(tl).decode('ascii', 'replace')
            raw_len, nch = struct.unpack('<IH', f.read(6))
            table = [struct.unpack('<II', f.read(8)) for _ in range(nch)]
            first = zlib.decompress(f.read(table[0][0])) if nch else b''
            off = f.tell() + sum(c for c, r in table[1:])
            line = first.split(b'\n', 1)[0]
            if line[:1].islower() and len(line) < 60 and not line.endswith(b'.'):
                out.append('%s\t%s' % (title, line.decode('ascii', 'replace')))
    return out
if __name__ == '__main__':
    db, outp = sys.argv[1], sys.argv[2]
    files = sorted(os.path.join(db, n) for n in os.listdir(db) if n.startswith('W') and n.endswith('.dat'))
    with mp.Pool(len(files)) as pool, open(outp, 'w') as o:
        for res in pool.imap(scan, files):
            o.write('\n'.join(res) + '\n')
