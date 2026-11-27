"""Phase C: assemble the shards into the SD-card database read by the PocketPedia firmware.

Usage: assemble.py SHARD_DIR SUMMARIES.jsonl OUT_DIR
Writes OUT_DIR/{W000.dat.., wiki.idx, wiki.ptr, wiki.top, wiki.good, wiki.sum, info.txt} (see
../firmware/src/main.cpp) and, next to OUT_DIR, OUT_DIR-articles.tsv (title, data file, offset), which
make_sum.py uses to rebuild wiki.sum alone when more summaries are ready.
Summaries are not put inside the article records; the firmware reads them from wiki.sum.
"""
import glob
import os
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sumfile  # noqa: E402
import wikiclean  # noqa: E402

MAX_FILE = 1_900_000_000  # FAT32 allows 4 GB per file; stay well below 2 GiB
F_SUMMARY, F_REDIRECT = 8, 16
TOP_EVERY = 32768


def size_class(n):
    c, lim = 0, 1024
    while n >= lim and c < 7:
        c += 1
        lim *= 2
    return c


def main():
    shard_dir, summaries_path, out_dir = sys.argv[1:4]
    out_dir = out_dir.rstrip('/')
    os.makedirs(out_dir, exist_ok=True)
    t0 = time.time()
    summaries = sumfile.load_summaries(summaries_path) if os.path.exists(summaries_path) else {}
    print('summaries loaded:', len(summaries), flush=True)

    metas = sorted(glob.glob(os.path.join(shard_dir, '*.meta')))
    for meta in metas:
        if not os.path.exists(meta[:-5] + '.done'):
            raise SystemExit('shard not finished: ' + meta)
    # ---- data files: copy the records as they are
    art = {}  # title -> (flags, file, offset, raw_len)
    out_no, out = 0, open(os.path.join(out_dir, 'W000.dat'), 'wb')
    for meta in metas:
        base = meta[:-5]
        rows = [l.rstrip('\n').split('\t') for l in open(meta)]
        with open(base + '.dat', 'rb') as fin:
            for title, flags, off, raw_len, rec_len in rows:
                fin.seek(int(off))
                rec = fin.read(int(rec_len))
                if out.tell() + len(rec) > MAX_FILE:
                    out.close()
                    out_no += 1
                    out = open(os.path.join(out_dir, 'W%03d.dat' % out_no), 'wb')
                pos = out.tell()
                out.write(rec)
                flags = int(flags)
                if title in summaries:
                    flags |= F_SUMMARY
                art[title] = (flags, out_no, pos, int(raw_len))
        print('  data from %s, articles so far %d, %.0fs' % (os.path.basename(base), len(art), time.time() - t0),
              flush=True)
    out.close()
    print('articles:', len(art), 'data files:', out_no + 1, flush=True)

    with open(out_dir + '-articles.tsv', 'w') as f:
        for title, (flags, fno, pos, raw_len) in art.items():
            f.write('%s\t%d\t%d\n' % (title, fno, pos))
    n_sum = sumfile.write_sum(os.path.join(out_dir, 'wiki.sum'),
                              ((art[t][1], art[t][2], s) for t, s in summaries.items() if t in art))
    print('wiki.sum: %d summaries (%d had no article)' % (n_sum, sum(1 for t in summaries if t not in art)),
          flush=True)

    # ---- index entries
    entries = []  # (key, redirect, display, flags, file, offset)
    keys_with_article = set()
    for title, (flags, fno, pos, raw_len) in art.items():
        disp = wikiclean.ascii_title(title)
        if not disp:
            continue
        key = disp.lower()
        keys_with_article.add(key)
        entries.append((key, 0, disp, (flags & 0x0F) | (size_class(raw_len) << 5), fno, pos))
    redirects = {}
    for path in sorted(glob.glob(os.path.join(shard_dir, '*.redir'))):
        for line in open(path):
            parts = line.rstrip('\n').split('\t')
            if len(parts) == 2:
                redirects[parts[0]] = parts[1].split('#')[0].strip()

    def resolve(t):
        for _ in range(3):
            if t in art:
                return t
            if t and t[0].islower() and (t[0].upper() + t[1:]) in art:
                return t[0].upper() + t[1:]
            t = redirects.get(t)
            if t is None:
                return None
        return t if t in art else None

    seen_redirect = set()
    n_red = 0
    for src, dst in redirects.items():
        target = resolve(dst)
        if target is None:
            continue
        disp = wikiclean.ascii_title(src)
        if not disp:
            continue
        key = disp.lower()
        if key in keys_with_article:
            continue
        tf, fno, pos, raw_len = art[target]
        sig = (key, fno, pos)
        if sig in seen_redirect:
            continue
        seen_redirect.add(sig)
        entries.append((key, 1, disp, (tf & 0x0F) | F_REDIRECT | (size_class(raw_len) << 5), fno, pos))
        n_red += 1
    print('redirect entries:', n_red, 'total entries:', len(entries), '%.0fs' % (time.time() - t0), flush=True)
    entries.sort(key=lambda e: (e[0].encode('ascii', 'replace'), e[1], e[2]))

    # ---- index files
    with open(os.path.join(out_dir, 'wiki.idx'), 'wb') as fidx, open(os.path.join(out_dir, 'wiki.ptr'), 'wb') as fptr, \
            open(os.path.join(out_dir, 'wiki.good'), 'wb') as fgood:
        top = []
        buf_idx, buf_ptr = [], []
        pos = 0
        for i, (key, red, disp, flags, fno, off) in enumerate(entries):
            t = disp.encode('ascii', 'replace')[:255]
            rec = struct.pack('<B', len(t)) + t + struct.pack('<BBI', flags, fno, off)
            buf_ptr.append(struct.pack('<I', pos))
            buf_idx.append(rec)
            pos += len(rec)
            if i % TOP_EVERY == 0:
                top.append(struct.pack('<I', i) + key.encode('ascii', 'replace')[:16].ljust(16, b'\0'))
            if not red and flags & 3:
                fgood.write(struct.pack('<I', i))
            if len(buf_idx) >= 100000:
                fidx.write(b''.join(buf_idx))
                fptr.write(b''.join(buf_ptr))
                buf_idx, buf_ptr = [], []
        fidx.write(b''.join(buf_idx))
        fptr.write(b''.join(buf_ptr))
    with open(os.path.join(out_dir, 'wiki.top'), 'wb') as f:
        f.write(struct.pack('<I', len(top)) + b''.join(top))
    good = os.path.getsize(os.path.join(out_dir, 'wiki.good')) // 4
    with open(os.path.join(out_dir, 'info.txt'), 'w') as f:
        f.write('English Wikipedia 2026-11-01 (enwiki-20261101-pages-articles), cleaned for PocketPedia\n')
        f.write('Text: Wikipedia contributors, CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/); summaries and formula rewrites by gpt-6-sol (AI-generated)\n')
        f.write('articles %d\nredirect entries %d\nindex entries %d\nfeatured+good %d\nsummaries %d\n'
                'data files %d\n' % (len(art), n_red, len(entries), good, n_sum, out_no + 1))
    print('done in %.0fs: entries=%d good=%d top=%d' % (time.time() - t0, len(entries), good, len(top)), flush=True)


if __name__ == '__main__':
    main()
