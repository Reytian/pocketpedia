"""Phase A: turn each pages-articles dump part into a shard of cleaned, compressed articles.

Usage: build_shards.py DUMP_DIR SHARD_DIR [workers]
Processes every part that download.log marks OK and that has no .done marker yet, until all parts
listed in files.txt are done.

Shard outputs per part P:
  P.dat    article records:
             u8 0xA7 | u8 flags | u8 title_len | title | u32 raw_len | u16 nchunks |
             nchunks x (u32 comp_len, u32 raw_len) | zlib chunks
  P.meta   TSV: title  flags  offset  raw_len  record_len
  P.redir  TSV: redirect title  target title
"""
import bz2
import multiprocessing as mp
import os
import struct
import sys
import time
import xml.etree.ElementTree as ET
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wikiclean  # noqa: E402

CHUNK = 24000
FLAG = {'fa': 1, 'ga': 2, 'dab': 4}


def chunks_of(text):
    out, cur, size = [], [], 0
    for line in text.split('\n'):
        b = line.encode('ascii', 'ignore') + b'\n'
        while len(b) > CHUNK:  # a single huge line: cut at a space
            cut = b.rfind(b' ', 0, CHUNK) or CHUNK
            if cur:
                out.append(b''.join(cur))
                cur, size = [], 0
            out.append(b[:cut + 1])
            b = b[cut + 1:]
        if size + len(b) > CHUNK and cur:
            out.append(b''.join(cur))
            cur, size = [], 0
        cur.append(b)
        size += len(b)
    if cur:
        out.append(b''.join(cur))
    return out


def record(title, flags, text):
    t = wikiclean.ascii_title(title).encode('ascii')[:255]
    parts = chunks_of(text)
    comp = [zlib.compress(p, 6) for p in parts]
    raw_len = sum(len(p) for p in parts)
    head = struct.pack('<BBB', 0xA7, flags, len(t)) + t + struct.pack('<IH', raw_len, len(parts))
    table = b''.join(struct.pack('<II', len(c), len(p)) for c, p in zip(comp, parts))
    return head + table + b''.join(comp), raw_len


def process(args):
    src, dst = args
    base = os.path.join(dst, os.path.basename(src)[:-len('.bz2')])
    t0 = time.time()
    n_art = n_red = 0
    with open(base + '.dat', 'wb') as fdat, open(base + '.meta', 'w') as fmeta, open(base + '.redir', 'w') as fred:
        ctx = ET.iterparse(bz2.open(src, 'rb'), events=('end',))
        title = ns = redirect = None
        for _, el in ctx:
            tag = el.tag.rsplit('}', 1)[-1]
            if tag == 'title':
                title = el.text or ''
            elif tag == 'ns':
                ns = el.text
            elif tag == 'redirect':
                redirect = el.get('title')
            elif tag == 'page':
                if ns == '0' and title:
                    if redirect:
                        fred.write('%s\t%s\n' % (title.replace('\t', ' '), redirect.replace('\t', ' ')))
                        n_red += 1
                    else:
                        node = el.find('.//{*}text')
                        wt = node.text if node is not None and node.text else ''
                        if wt and not wt.lstrip().lower().startswith('#redirect'):
                            try:
                                text, flags = wikiclean.clean(wt)
                            except Exception:
                                text, flags = '', set()
                            if len(text) >= 20:
                                f = 0
                                for k in flags:
                                    f |= FLAG.get(k, 0)
                                rec, raw_len = record(title, f, text)
                                off = fdat.tell()
                                fdat.write(rec)
                                fmeta.write('%s\t%d\t%d\t%d\t%d\n' % (title.replace('\t', ' '), f, off, raw_len,
                                                                     len(rec)))
                                n_art += 1
                title = ns = redirect = None
                el.clear()
    open(base + '.done', 'w').write('%d %d %.0f\n' % (n_art, n_red, time.time() - t0))
    return os.path.basename(src), n_art, n_red, time.time() - t0


def main():
    dump_dir, shard_dir = sys.argv[1], sys.argv[2]
    workers = int(sys.argv[3]) if len(sys.argv) > 3 else 9
    os.makedirs(shard_dir, exist_ok=True)
    allparts = [l.split()[0] for l in open(os.path.join(dump_dir, 'files.txt'))]
    started = set()
    pool = mp.Pool(workers)
    pending = []
    while True:
        ok = set()
        try:
            for l in open(os.path.join(dump_dir, 'download.log')):
                if l.startswith('OK '):
                    ok.add(l.split()[1])
        except FileNotFoundError:
            pass
        for p in allparts:
            base = os.path.join(shard_dir, p[:-len('.bz2')])
            if p in ok and p not in started and not os.path.exists(base + '.done'):
                started.add(p)
                pending.append(pool.apply_async(process, ((os.path.join(dump_dir, p), shard_dir),)))
        for r in [r for r in pending if r.ready()]:
            pending.remove(r)
            print('done %s articles=%d redirects=%d %.0fs' % r.get(), flush=True)
        if all(os.path.exists(os.path.join(shard_dir, p[:-len('.bz2')] + '.done')) for p in allparts):
            break
        time.sleep(10)
    pool.close()
    pool.join()
    print('ALL SHARDS DONE', flush=True)


if __name__ == '__main__':
    main()
