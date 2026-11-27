"""Rank the most-read English Wikipedia articles over the last 36 months (Wikimedia pageviews API).

Usage: rank_popular.py OUT_DIR [YYYY-MM of the last month, default 2026-10]
Downloads one top-1000 list per month into OUT_DIR/top-YYYY-MM.json (skips months already there),
sums the views and writes OUT_DIR/ranked.json: [[title_with_underscores, views], ...], most read first.
Special pages, "Deaths in ..." and "List of ..." pages are left out.
"""
import collections
import glob
import json
import os
import sys
import time
import urllib.request

out_dir = sys.argv[1]
last = sys.argv[2] if len(sys.argv) > 2 else '2026-10'
UA = {'User-Agent': 'offline-reader-build/1.0 (personal offline encyclopedia)'}
os.makedirs(out_dir, exist_ok=True)

y, m = map(int, last.split('-'))
for _ in range(36):
    path = os.path.join(out_dir, 'top-%04d-%02d.json' % (y, m))
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        url = ('https://wikimedia.org/api/rest_v1/metrics/pageviews/top/en.wikipedia.org/all-access/'
               '%04d/%02d/all-days' % (y, m))
        try:
            data = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read()
            open(path, 'wb').write(data)
        except Exception as e:
            print('skipped %04d-%02d: %s' % (y, m, e))
        time.sleep(0.2)
    m -= 1
    if m == 0:
        y, m = y - 1, 12

views = collections.Counter()
for f in glob.glob(os.path.join(out_dir, 'top-*.json')):
    try:
        d = json.load(open(f))
    except Exception:
        continue
    for a in d['items'][0]['articles']:
        views[a['article']] += a['views']
skip = ('Main_Page', 'Special:', 'Wikipedia:', 'Portal:', 'File:', 'Help:', 'Category:', 'Template:', 'Talk:',
        'User:', 'Draft:', '-', 'Deaths_in_', 'List_of_')
items = [(t, v) for t, v in views.most_common() if not t.startswith(skip)]
json.dump(items, open(os.path.join(out_dir, 'ranked.json'), 'w'))
print('ranked titles:', len(items), 'top 10:', [t for t, _ in items[:10]])
