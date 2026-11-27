"""Take article leads (the text before the first heading) from the cleaned shards, for summarize.py.

Usage: leads_from_shards.py SHARD_DIR OUT.jsonl (--ranked RANKED.json | --good) [--exclude SUMMARIES.jsonl]
  --ranked  titles from a ranked.json list ([[title_with_underscores, views], ...]); redirects are followed
  --good    every featured and good article (flags 1 and 2 in the .meta files)
  --exclude leave out titles that already have a summary
Writes the same records as fetch_leads.py: {"rank", "source", "title", "views", "lead"}. Needs no
network, so it has no rate limits; the lead is the article's own cleaned text, at most 1500 characters.
"""
import argparse
import glob
import json
import os
import struct
import zlib

ap = argparse.ArgumentParser()
ap.add_argument('shards')
ap.add_argument('out')
ap.add_argument('--ranked')
ap.add_argument('--good', action='store_true')
ap.add_argument('--exclude')
args = ap.parse_args()

meta = {}  # title -> (dat path, offset, flags)
for path in sorted(glob.glob(os.path.join(args.shards, '*.meta'))):
    base = path[:-5]
    if not os.path.exists(base + '.done'):
        raise SystemExit('shard not finished: ' + base)
    for line in open(path):
        title, flags, off, raw_len, rec_len = line.rstrip('\n').split('\t')
        meta[title] = (base + '.dat', int(off), int(flags))
print('articles:', len(meta), flush=True)

done = set()
if args.exclude and os.path.exists(args.exclude):
    done = {json.loads(l)['title'] for l in open(args.exclude)}

wanted = []  # (rank, source, views)
if args.ranked:
    wanted = [(i, t.replace('_', ' '), v) for i, (t, v) in enumerate(json.load(open(args.ranked)))]
elif args.good:
    wanted = [(i, t, 0) for i, (t, m) in enumerate(sorted(meta.items())) if m[2] & 3]
else:
    raise SystemExit('give --ranked or --good')

redirects = None


def resolve(t):
    global redirects
    for _ in range(4):
        if t in meta:
            return t
        if t and t[0].islower() and t[0].upper() + t[1:] in meta:
            return t[0].upper() + t[1:]
        if redirects is None:
            redirects = {}
            for p in glob.glob(os.path.join(args.shards, '*.redir')):
                for line in open(p):
                    parts = line.rstrip('\n').split('\t')
                    if len(parts) == 2:
                        redirects[parts[0]] = parts[1].split('#')[0].strip()
            print('redirects:', len(redirects), flush=True)
        t = redirects.get(t)
        if t is None:
            return None
    return t if t in meta else None


def first_chunk(dat, off):
    with open(dat, 'rb') as f:
        f.seek(off)
        magic, flags, tl = struct.unpack('<BBB', f.read(3))
        f.read(tl)
        raw_len, n = struct.unpack('<IH', f.read(6))
        clen, _ = struct.unpack('<II', f.read(8))
        f.seek(8 * (n - 1), 1)
        return zlib.decompress(f.read(clen)).decode('ascii', 'replace')


def lead_of(text, cap=1500):
    paras, total, after_heading = [], 0, False
    for line in text.split('\n'):
        if not line or line[0] == '\x04':
            continue
        if line[0] in '\x01\x02':
            if total >= 400:
                break
            after_heading = True
            continue
        if line[0] in '\x03\x05':
            continue  # lists say little on their own
        paras.append(line)
        total += len(line) + 1
        if total >= cap or (after_heading and total >= 600):
            break
    s = '\n'.join(paras)
    if len(s) > cap:
        cut = s.rfind('. ', 0, cap)
        s = s[:cut + 1] if cut > cap // 2 else s[:cap]
    return s


n_out = n_missing = n_done = 0
seen = set()
with open(args.out, 'w') as out:
    for rank, src, views in wanted:
        t = resolve(src)
        if t is None:
            n_missing += 1
            continue
        if t in done:
            n_done += 1
            continue
        if t in seen:
            continue
        seen.add(t)
        dat, off, flags = meta[t]
        if flags & 4:  # disambiguation page
            continue
        lead = lead_of(first_chunk(dat, off))
        if len(lead) < 80:
            n_missing += 1
            continue
        out.write(json.dumps({'rank': rank, 'source': src, 'title': t, 'views': views, 'lead': lead}) + '\n')
        n_out += 1
print('leads written: %d, already summarized: %d, not found or too short: %d' % (n_out, n_done, n_missing))
