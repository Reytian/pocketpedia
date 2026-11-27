"""Draw articles from dump parts with their wikitext and the cleaner's output, for an audit.

Usage: audit_sample.py OUT.jsonl RANKED.json PART.bz2 [PART.bz2 ...]
From each part: up to 40 random articles with at least 2000 characters of wikitext, plus up to 20
that are listed in RANKED.json (e.g. vital articles). Disambiguation pages and lists are skipped.
Writes {"title", "part", "wikitext", "cleaned"} per line. Parts are read in parallel.
"""
import bz2
import json
import multiprocessing as mp
import os
import random
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wikiclean  # noqa: E402

RANDOM_PER_PART, LISTED_PER_PART = 40, 20


def sample_part(args):
    path, listed = args
    rng = random.Random(os.path.basename(path))
    pool, chosen_listed, seen = [], [], 0
    title = ns = redirect = None
    for _, el in ET.iterparse(bz2.open(path, 'rb'), events=('end',)):
        tag = el.tag.rsplit('}', 1)[-1]
        if tag == 'title':
            title = el.text or ''
        elif tag == 'ns':
            ns = el.text
        elif tag == 'redirect':
            redirect = el.get('title')
        elif tag == 'page':
            if ns == '0' and title and not redirect and not title.startswith('List of'):
                node = el.find('.//{*}text')
                wt = node.text if node is not None and node.text else ''
                if len(wt) >= 2000 and not wt.lstrip().lower().startswith('#redirect'):
                    if title in listed and len(chosen_listed) < LISTED_PER_PART:
                        chosen_listed.append((title, wt))
                    else:
                        seen += 1  # reservoir sampling
                        if len(pool) < RANDOM_PER_PART:
                            pool.append((title, wt))
                        else:
                            j = rng.randrange(seen)
                            if j < RANDOM_PER_PART:
                                pool[j] = (title, wt)
            title = ns = redirect = None
            el.clear()
    out = []
    for title, wt in chosen_listed + pool:
        text, flags = wikiclean.clean(wt)
        if 'dab' in flags:
            continue
        out.append({'title': title, 'part': os.path.basename(path), 'wikitext': wt, 'cleaned': text})
    return out


def main():
    out_path, ranked_path, parts = sys.argv[1], sys.argv[2], sys.argv[3:]
    listed = {t.replace('_', ' ') for t, _ in json.load(open(ranked_path))}
    with mp.Pool(min(len(parts), 6)) as pool, open(out_path, 'w') as out:
        for rows in pool.imap_unordered(sample_part, [(p, listed) for p in parts]):
            for r in rows:
                out.write(json.dumps(r) + '\n')
            print('part done: %d articles from %s' % (len(rows), rows[0]['part'] if rows else '?'), flush=True)


if __name__ == '__main__':
    main()
