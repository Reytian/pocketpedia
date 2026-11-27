"""List Wikipedia's "Vital articles" for one level, in the ranked.json format fetch_leads.py reads.

Usage: vital_titles.py LEVEL OUT.json [extra title ...]
Level 1-3 are single pages ("Wikipedia:Vital articles/Level 3"); level 4 and 5 are split into topic
pages ("Wikipedia:Vital articles/Level 4/People" ...), which are found with the API and read one by
one (redirects and pages such as "Removed", "Draft" or "Article alerts" are skipped). The older
"Level/4/..." pages became redirects to these in November 2026.
Extra titles go first. Requests are made one at a time with a pause, and HTTP 429 is retried after
the server's Retry-After.
"""
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

UA = {'User-Agent': 'offline-reader-build/1.0 (personal offline encyclopedia)'}
SKIP = ('Article alerts', 'Removed', 'Draft', 'draft', 'Candidates', 'Archive')


def api(params):
    params = dict(params, format='json', formatversion='2')
    url = 'https://en.wikipedia.org/w/api.php?' + urllib.parse.urlencode(params)
    for attempt in range(8):
        try:
            data = json.load(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60))
            time.sleep(1.0)
            return data
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500:
                raise
            wait = int(e.headers.get('Retry-After') or 0) or 10 * (attempt + 1)
            print('HTTP %d, waiting %ds' % (e.code, wait), flush=True)
            time.sleep(wait)
    raise RuntimeError('giving up on ' + url)


def links_of(page):
    out, cont = [], {}
    while True:
        d = api(dict({'action': 'query', 'prop': 'links', 'titles': page, 'plnamespace': '0', 'pllimit': 'max',
                      'redirects': '1'}, **cont))
        for pg in d['query']['pages']:
            out += [l['title'] for l in pg.get('links', [])]
        if 'continue' not in d:
            return out
        cont = d['continue']


def main():
    level, out_path, extra = sys.argv[1], sys.argv[2], sys.argv[3:]
    pages = ['Wikipedia:Vital articles/Level ' + level]
    if level in ('4', '5'):
        d = api({'action': 'query', 'generator': 'allpages', 'gapprefix': 'Vital articles/Level %s/' % level,
                 'gapnamespace': '4', 'gaplimit': 'max', 'prop': 'info'})
        pages = sorted(p['title'] for p in d['query']['pages']
                       if not p.get('redirect') and not any(s in p['title'] for s in SKIP))
    titles, seen = [], set()
    for t in extra:
        if t not in seen:
            seen.add(t)
            titles.append(t)
    for page in pages:
        got = links_of(page)
        new = [t for t in got if t not in seen]
        seen.update(new)
        titles += new
        print('%-90s %5d links, %5d new' % (page, len(got), len(new)), flush=True)
    json.dump([[t.replace(' ', '_'), 0] for t in titles], open(out_path, 'w'))
    print('titles:', len(titles))


if __name__ == '__main__':
    main()
