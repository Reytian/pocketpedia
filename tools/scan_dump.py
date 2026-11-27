"""One pass over the dump parts: count the links to every article, and collect the <math> formulas the
cleaner cannot render (it shows "[formula]" for them).

Usage: scan_dump.py OUT_DIR PART.bz2 [PART.bz2 ...] [--procs 9]
Writes OUT_DIR/country-codes.json (code -> country name, from the redirects
Template:Country data AUT -> Template:Country data Austria; the cleaner turns {{flag|AUT}} into Austria),
OUT_DIR/inlinks.tsv: link target, number of articles linking to it (sorted, most linked first;
targets are as written in the links, so redirects are not followed yet), and OUT_DIR/formulas.jsonl:
{"latex", "count", "title"} for every formula latex_text() gives up on (title = first article seen).
The in-link counts rank articles by importance for summaries; the formulas are rewritten by
math_rewrite.py into a table the cleaner can use.
"""
import argparse
import bz2
import collections
import html
import json
import multiprocessing as mp
import os
import re
import sys
import time
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wikiclean  # noqa: E402

LINK = re.compile(r'\[\[([^\[\]|#<>{}\n]+)(?:#[^\[\]|\n]*)?(?:\|[^\[\]]*)?\]\]')
MATH = re.compile(r'<(math|chem|ce)(\s[^>]*)?>(.*?)</\1\s*>', re.S | re.I)
NAMESPACES = {'file', 'image', 'category', 'media', 'template', 'wikipedia', 'wp', 'project', 'help', 'portal',
              'user', 'user talk', 'talk', 'special', 'draft', 'module', 'mediawiki', 'timedtext', 'book', 'w',
              'meta', 'm', 'mw', 'd', 'c', 'wikidata', 'species', 'wikispecies', 'foundation', 'wmf', 'phab',
              'iarchive', 'doi', 'oldid', 'diff', 'voy', 'wikivoyage', 'wikinews', 'wikiversity', 'outreach',
              'incubator', 'mediazilla', 'bugzilla', 'gerrit', 'rev', 'commons', 'wikimedia', 'education program',
              'gadget', 'topic', 'arxiv', 'pmid', 'rfc', 'google', 'imdbtitle', 'imdbname'} | wikiclean.SISTER_NS


def norm_target(t):
    t = ' '.join(html.unescape(t).replace('_', ' ').split())
    if t.startswith(':'):
        t = t[1:].strip()
    if not t:
        return None
    m = re.match(r'([^:]{1,30}?)\s*:(\s?)', t)
    if m:
        prefix = m.group(1).strip().lower()
        if prefix in NAMESPACES or prefix.endswith(' talk'):
            return None
        if not m.group(2) and re.match(r'^[a-z]{2,3}(-[a-z]{2,8})?$', m.group(1).strip()):
            return None  # interlanguage link (written in lower case, e.g. [[fr:Paris]])
    return t[0].upper() + t[1:]


COUNTRY_DATA = 'Template:Country data '


def scan_part(path):
    links = collections.Counter()
    formulas = collections.Counter()
    first = {}
    countries = {}  # code -> country name, from the redirects Template:Country data AUT -> ...Austria
    title = ns = redirect = None
    n = 0
    for _, el in ET.iterparse(bz2.open(path, 'rb'), events=('end',)):
        tag = el.tag.rsplit('}', 1)[-1]
        if tag == 'title':
            title = el.text or ''
        elif tag == 'ns':
            ns = el.text
        elif tag == 'redirect':
            redirect = el.get('title')
        elif tag == 'page':
            if ns == '10' and redirect and title.startswith(COUNTRY_DATA) and redirect.startswith(COUNTRY_DATA):
                countries[title[len(COUNTRY_DATA):].strip()] = redirect[len(COUNTRY_DATA):].strip()
            if ns == '0' and title and not redirect:
                node = el.find('.//{*}text')
                wt = node.text if node is not None and node.text else ''
                if wt and not wt.lstrip().lower().startswith('#redirect'):
                    n += 1
                    targets = set()
                    for m in LINK.finditer(wt):
                        t = norm_target(m.group(1))
                        if t and t != title:
                            targets.add(t)
                    links.update(targets)
                    for m in MATH.finditer(wt):
                        body = m.group(3)
                        if wikiclean.latex_text(body) == '[formula]':
                            key = body.strip()
                            if key:
                                formulas[key] += 1
                                first.setdefault(key, title)
            title = ns = redirect = None
            el.clear()
    return os.path.basename(path), n, links, formulas, first, countries


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('parts', nargs='+')
    ap.add_argument('--procs', type=int, default=9)
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    t0 = time.time()
    links = collections.Counter()
    formulas = collections.Counter()
    first = {}
    countries = {}
    articles = 0
    with mp.Pool(args.procs) as pool:
        for k, (name, n, l, f, fi, co) in enumerate(pool.imap_unordered(scan_part, args.parts), 1):
            articles += n
            countries.update(co)
            links.update(l)
            formulas.update(f)
            for key, t in fi.items():
                first.setdefault(key, t)
            print('%d/%d %s articles=%d targets=%d formulas=%d %.0fs' % (
                k, len(args.parts), name, articles, len(links), len(formulas), time.time() - t0), flush=True)
    with open(os.path.join(args.out, 'inlinks.tsv'), 'w') as f:
        for t, c in links.most_common():
            f.write('%s\t%d\n' % (t, c))
    with open(os.path.join(args.out, 'formulas.jsonl'), 'w') as f:
        for key, c in formulas.most_common():
            f.write(json.dumps({'latex': key, 'count': c, 'title': first[key]}) + '\n')
    with open(os.path.join(args.out, 'country-codes.json'), 'w') as f:
        json.dump(dict(sorted(countries.items())), f, indent=0, ensure_ascii=False)
    print('country codes:', len(countries))
    print('done: articles=%d targets=%d formulas=%d (%d uses) %.0fs' % (
        articles, len(links), len(formulas), sum(formulas.values()), time.time() - t0), flush=True)


if __name__ == '__main__':
    main()
