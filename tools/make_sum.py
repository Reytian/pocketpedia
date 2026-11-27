"""Rebuild wiki.sum from the summaries collected so far, without touching the big data files.

Usage: make_sum.py ARTICLES.tsv SUMMARIES.jsonl OUT/wiki.sum
ARTICLES.tsv is written by assemble.py next to its output folder (title, data file number, offset).
Copy the new wiki.sum into /wiki/ on the SD card; Launcher's USB mode is fast enough for it.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sumfile  # noqa: E402

articles_tsv, summaries_path, out_path = sys.argv[1:4]
summaries = sumfile.load_summaries(summaries_path)
items, unmatched = [], 0
found = set()
for line in open(articles_tsv):
    title, fno, off = line.rstrip('\n').split('\t')
    s = summaries.get(title)
    if s:
        items.append((int(fno), int(off), s))
        found.add(title)
n = sumfile.write_sum(out_path, items)
missing = [t for t in summaries if t not in found]
print('summaries: %d written, %d without a matching article%s' % (n, len(missing),
      (' (e.g. %s)' % ', '.join(missing[:5])) if missing else ''))
print('%s: %.1f MB' % (out_path, os.path.getsize(out_path) / 1e6))
