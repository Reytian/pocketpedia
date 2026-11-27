"""Ask gpt-6-sol (Codex CLI) to find defects in the cleaner's output, comparing it with the wikitext.

Usage: audit_llm.py SAMPLE.jsonl FINDINGS.jsonl [--workers 8] [--per-call 3]
SAMPLE.jsonl comes from audit_sample.py. Each finding is written as
{"title", "kind", "markup", "source", "cleaned", "severity"}; kind "none" means no defect found.
Resumable: titles already in FINDINGS.jsonl are skipped. Usage-limit errors wait and retry.
"""
import argparse
import concurrent.futures as cf
import json
import os
import subprocess
import tempfile
import threading
import time
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import codexcmd  # noqa: E402

PROMPT = """You are auditing a converter that turns MediaWiki wikitext into plain text for a tiny offline e-reader.
The converter is SUPPOSED to drop: infoboxes, tables, images and galleries, references and footnotes, navigation
boxes, categories, hatnotes, maintenance tags, coordinates, and the sections References, External links, Notes,
Further reading, Bibliography and Sources. In CLEANED, "## " starts a section heading, "### " a sub-heading and
"* " a list item. Non-ASCII letters are transliterated to ASCII on purpose (e.g. "Koln" for "Köln").

For each article you get SOURCE (the wikitext, maybe cut short) and CLEANED (the converter's output, maybe cut
short). Find real defects in CLEANED, only in the parts that both texts cover:
- missing: words, numbers, names, dates or quotes that belong to the running prose in SOURCE but are missing
  from CLEANED (often produced by templates). Name the template or markup that caused it.
- junk: leftover markup, template names or parameters, HTML, table or file syntax, stray symbols in CLEANED.
- broken: sentences left ungrammatical or confusing by a removal, e.g. "was born in ." or "( )".
- other: anything else that makes CLEANED wrong or hard to read.
Do not report the intended removals listed above, and do not report differences caused only by cutting short.
Output one JSON object per line and nothing else:
{"id": <article id>, "kind": "missing|junk|broken|other", "markup": "<e.g. {{convert}} or <math> or empty>", "source": "<SOURCE excerpt, max 120 chars>", "cleaned": "<CLEANED excerpt, max 120 chars>", "severity": <1 minor, 2 noticeable, 3 serious>}
If an article has no defects, output {"id": <id>, "kind": "none"}.
Do not run commands or use any tools; just answer.

"""
LIMIT_WORDS = ('usage limit', 'rate limit', 'quota', '429', 'too many requests', 'limit reached', 'exceeded')

ap = argparse.ArgumentParser()
ap.add_argument('sample')
ap.add_argument('out')
ap.add_argument('--workers', type=int, default=8)
ap.add_argument('--per-call', type=int, default=3)
ap.add_argument('--source-chars', type=int, default=12000)
ap.add_argument('--cleaned-chars', type=int, default=5000)
ap.add_argument('--model', default='gpt-6-sol')
ap.add_argument('--effort', default='medium')
args = ap.parse_args()

done = set()
if os.path.exists(args.out):
    done = {json.loads(l)['title'] for l in open(args.out)}
items = [json.loads(l) for l in open(args.sample)]
items = [it for it in items if it['title'] not in done]
batches = [items[i:i + args.per_call] for i in range(0, len(items), args.per_call)]
lock = threading.Lock()
out = open(args.out, 'a')
stats = {'articles': 0, 'findings': 0, 'failed': 0}
print('%s: %d articles in %d calls' % (time.strftime('%H:%M:%S'), len(items), len(batches)), flush=True)


def show(cleaned):
    return cleaned.replace('\x01', '## ').replace('\x02', '### ').replace('\x03', '* ').replace('\x05', '  - ')


def call(body):
    with tempfile.NamedTemporaryFile('r', suffix='.txt', delete=False) as tf:
        out_file = tf.name
    try:
        p = subprocess.run(codexcmd.codex_cmd(args.model, args.effort, out_file),
                           input=body, text=True, capture_output=True, timeout=1200)
        return (open(out_file).read() if os.path.exists(out_file) else ''), (p.stderr or '')[-2000:]
    except subprocess.TimeoutExpired:
        return '', 'timeout'
    finally:
        try:
            os.unlink(out_file)
        except OSError:
            pass


def run(batch):
    body = PROMPT
    for k, it in enumerate(batch):
        body += '=== id=%d title=%s\n--- SOURCE\n%s\n--- CLEANED\n%s\n\n' % (
            k, it['title'], it['wikitext'][:args.source_chars], show(it['cleaned'])[:args.cleaned_chars])
    wait, tries = 120, 0
    while True:
        text, err = call(body)
        rows = []
        for line in text.splitlines():
            line = line.strip()
            if line.startswith('{'):
                try:
                    o = json.loads(line)
                    k = int(o['id'])
                    if 0 <= k < len(batch):
                        rows.append((k, o))
                except (ValueError, KeyError, TypeError):
                    pass
        if rows:
            break
        if any(w in err.lower() for w in LIMIT_WORDS):
            print('%s: limit hit, waiting %d min' % (time.strftime('%H:%M:%S'), wait // 60), flush=True)
            time.sleep(wait)
            wait = min(wait * 2, 1800)
            continue
        tries += 1
        if tries >= 3:
            with lock:
                stats['failed'] += len(batch)
                print('batch failed: %s' % ' '.join(err.split())[-200:], flush=True)
            return
        time.sleep(10)
    with lock:
        for k, o in rows:
            o.pop('id', None)
            out.write(json.dumps(dict(title=batch[k]['title'], **o)) + '\n')
            if o.get('kind') != 'none':
                stats['findings'] += 1
        stats['articles'] += len(batch)
        out.flush()
        print('%s: articles=%d findings=%d failed=%d' % (time.strftime('%H:%M:%S'), stats['articles'],
              stats['findings'], stats['failed']), flush=True)


with cf.ThreadPoolExecutor(args.workers) as ex:
    list(ex.map(run, batches))
print('finished:', stats, flush=True)
