"""Compare two assembled databases for leftover junk lines, article by article.

Usage: junk_scan.py OLD_DB_DIR NEW_DB_DIR [CLASS]
Example: junk_scan.py final2/wiki final3/wiki

Reads every article of both databases (one process per data file; under a minute per database on an idle
10-core Mac, a few minutes while a build is running) and counts lines in a few junk classes: template braces, "|param=" residue, lines starting with "|",
lines of nothing but punctuation, ",,," runs, wiki markup. Prints the counts for both databases, then
for each class (or only CLASS) the articles whose count grew the most, with an example line.

Run it after every rebuild. Checking samples catches most regressions, but not those in a rare family
of articles that the sample happens to miss: on 2026-11-27 a line-break fix leaked "(Repealed by ...) }}"
rows into 437 legislation lists and no sampled article was one of them. Some matches are not junk (code
samples, formulas with "|x|"), so look at what grew, not at the totals.
"""
import collections
import multiprocessing as mp
import os
import re
import struct
import sys
import zlib

CLASSES = {
    'braces': re.compile(rb'\{\{|\}\}'),
    'param_residue': re.compile(rb'\|\s*[a-z_]+[0-9]*\s*='),
    'pipe_start': re.compile(rb'^[\x03\x05]?\s*\|'),
    'no_alnum': re.compile(rb'^[\x03\x05]?[^A-Za-z0-9\n]+$'),
    'commas3': re.compile(rb',\s*,\s*,'),
    'wiki_markup': re.compile(rb"\[\[|\]\]|'''|<ref|</|/>|&[a-z]+;"),
}


def scan(path):
    """Returns {class: {title: (count, example line)}} for one data file."""
    found = {k: {} for k in CLASSES}
    size = os.path.getsize(path)
    with open(path, 'rb') as f:
        off = 0
        while off < size:
            f.seek(off)
            magic, flags, tl = struct.unpack('<BBB', f.read(3))
            title = f.read(tl).decode('ascii', 'replace')
            raw_len, nch = struct.unpack('<IH', f.read(6))
            table = [struct.unpack('<II', f.read(8)) for _ in range(nch)]
            body = b''.join(zlib.decompress(f.read(c)) for c, r in table)
            off = f.tell()
            for line in body.split(b'\n'):
                if not line or line[:1] in (b'\x01', b'\x02', b'\x04'):
                    continue
                for k, p in CLASSES.items():
                    if p.search(line):
                        n, ex = found[k].get(title, (0, line))
                        found[k][title] = (n + 1, ex)
    return found


def scan_db(db):
    files = sorted(os.path.join(db, n) for n in os.listdir(db) if n.startswith('W') and n.endswith('.dat'))
    merged = {k: {} for k in CLASSES}
    with mp.Pool(len(files)) as pool:
        for found in pool.imap(scan, files):
            for k in CLASSES:
                merged[k].update(found[k])
    return merged


def show(line):
    return (line.decode('ascii', 'replace').replace('\x03', '* ').replace('\x05', '  - ')[:150])


def main():
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    old, new = scan_db(sys.argv[1]), scan_db(sys.argv[2])
    only = sys.argv[3] if len(sys.argv) == 4 else None
    print('%-14s %10s %9s %10s %9s' % ('class', 'old lines', 'articles', 'new lines', 'articles'))
    for k in CLASSES:
        print('%-14s %10d %9d %10d %9d' % (k, sum(n for n, _ in old[k].values()), len(old[k]),
                                           sum(n for n, _ in new[k].values()), len(new[k])))
    for k in CLASSES:
        if only and k != only:
            continue
        grew = [(n - old[k].get(t, (0, b''))[0], t, ex) for t, (n, ex) in new[k].items()]
        grew = sorted((g for g in grew if g[0] > 0), reverse=True)
        if not grew:
            continue
        print('\n== %s: %d articles have more, %d lines in all' % (k, len(grew), sum(g[0] for g in grew)))
        for d, t, ex in grew[:12]:
            print('  +%-5d %-40s %s' % (d, t[:40], show(ex)))


if __name__ == '__main__':
    main()
