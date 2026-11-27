"""Fetch plain-text leads of the most-read articles from the Wikipedia API (TextExtracts).

Usage: fetch_leads.py ranked.json N out.jsonl
Writes one JSON object per article: {"rank", "title" (final title after redirects), "views", "lead"}.
Resumable: titles already in out.jsonl are skipped.
"""
import json
import sys
import time
import urllib.parse
import urllib.request

ranked = json.load(open(sys.argv[1]))
want = int(sys.argv[2])
out_path = sys.argv[3]
UA = {'User-Agent': 'offline-reader-build/1.0 (personal offline encyclopedia)'}

done = set()
try:
    for line in open(out_path):
        done.add(json.loads(line)['source'])
except FileNotFoundError:
    pass

todo = [(i, t.replace('_', ' '), v) for i, (t, v) in enumerate(ranked) if t.replace('_', ' ') not in done]
out = open(out_path, 'a')
got = len(done)
seen_final = set()
for start in range(0, len(todo), 20):
    if got >= want:
        break
    batch = todo[start:start + 20]
    params = {'action': 'query', 'prop': 'extracts', 'exintro': '1', 'explaintext': '1', 'exlimit': '20',
              'redirects': '1', 'format': 'json', 'formatversion': '2', 'titles': '|'.join(t for _, t, _ in batch)}
    url = 'https://en.wikipedia.org/w/api.php?' + urllib.parse.urlencode(params)
    for attempt in range(5):
        try:
            data = json.load(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60))
            break
        except Exception as e:  # network hiccup: back off and retry
            time.sleep(5 * (attempt + 1))
    else:
        continue
    q = data.get('query', {})
    mapping = {}
    for key in ('normalized', 'redirects'):
        for m in q.get(key, []):
            mapping[m['from']] = m['to']
    pages = {p['title']: p for p in q.get('pages', [])}
    for rank, src, views in batch:
        t = src
        for _ in range(3):
            t = mapping.get(t, t)
        p = pages.get(t)
        if not p or p.get('missing') or not p.get('extract') or t in seen_final:
            continue
        seen_final.add(t)
        out.write(json.dumps({'rank': rank, 'source': src, 'title': t, 'views': views,
                              'lead': p['extract'][:2500]}) + '\n')
        got += 1
    out.flush()
    time.sleep(0.3)
print('articles with leads:', got)
