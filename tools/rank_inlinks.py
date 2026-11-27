"""Rank articles by how many other articles link to them, to choose the next ones to summarize.

Usage: rank_inlinks.py INLINKS.tsv SHARD_DIR OUT.json [--top 300000] [--exclude S.jsonl ...]
INLINKS.tsv comes from scan_dump.py (link target, number of linking articles). Links to a redirect
count for the article it leads to (SHARD_DIR/*.redir); links to missing pages are ignored. Titles that
already have a summary (the --exclude files) are left out. Writes [[title, links], ...], most linked
first, which leads_from_shards.py --ranked reads.
"""
import argparse
import collections
import glob
import json
import os

ap = argparse.ArgumentParser()
ap.add_argument('inlinks')
ap.add_argument('shards')
ap.add_argument('out')
ap.add_argument('--top', type=int, default=300000)
ap.add_argument('--exclude', nargs='*', default=[])
args = ap.parse_args()

articles = set()
for path in glob.glob(os.path.join(args.shards, '*.meta')):
    for line in open(path):
        articles.add(line.split('\t', 1)[0])
redirects = {}
for path in glob.glob(os.path.join(args.shards, '*.redir')):
    for line in open(path):
        parts = line.rstrip('\n').split('\t')
        if len(parts) == 2:
            redirects[parts[0]] = parts[1].split('#')[0].strip()
print('articles %d, redirects %d' % (len(articles), len(redirects)), flush=True)


def resolve(t):
    for _ in range(4):
        if t in articles:
            return t
        t = redirects.get(t)
        if t is None:
            return None
    return t if t in articles else None


counts = collections.Counter()
for line in open(args.inlinks):
    target, n = line.rstrip('\n').rsplit('\t', 1)
    a = resolve(target)
    if a:
        counts[a] += int(n)
done = set()
for path in args.exclude:
    for line in open(path):
        try:
            done.add(json.loads(line)['title'])
        except (ValueError, KeyError):
            pass
ranked = [[t, c] for t, c in counts.most_common() if t not in done and not t.startswith('List of')]
json.dump(ranked[:args.top], open(args.out, 'w'))
print('linked articles %d, not yet summarized %d, written %d (last has %d links)' % (
    len(counts), len(ranked), min(len(ranked), args.top), ranked[min(len(ranked), args.top) - 1][1] if ranked else 0))
