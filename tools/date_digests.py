"""Write an "On this day" digest for the 366 date pages (e.g. "November 26") with gpt-6-sol (Codex CLI).

Usage: date_digests.py SHARD_DIR OUT.jsonl [--workers 6] [--per-call 6] [--effort medium]
Reads each date page's Events section from the cleaned shards and asks the model to pick the six
events most worth knowing, spread over the centuries. Writes summary lines
{"title": "November 26", "summary": "1789: ... | 1922: ... | ..."}; the reader shows each part
between "|" on its own line under "ON THIS DAY" (older firmware shows the "|" inline).
Put these lines after the ordinary summaries, so they replace the date pages' own summaries.
Every year the model gives must start one of the page's event lines, otherwise the item is dropped.
Resumable: titles already in OUT.jsonl are skipped. Usage-limit errors wait and retry.
"""
import argparse
import concurrent.futures as cf
import glob
import json
import os
import re
import struct
import subprocess
import tempfile
import threading
import time
import zlib
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import codexcmd  # noqa: E402

MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
          'November', 'December']
DAYS = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
MAX_TEXT = 640
LIMIT_WORDS = ('usage limit', 'rate limit', 'quota', '429', 'too many requests', 'limit reached', 'exceeded')

PROMPT = """Below are the "Events" sections of Wikipedia's date pages. For each date, pick the SIX events most worth
knowing for a general reader: major turning points in politics, war, science, exploration, technology and culture.
Spread them over different centuries and parts of the world, and order them by year. Use only events in the list.
Write each as "YEAR: what happened" in plain English, at most 14 words after the colon, ASCII only, no "|"
character. Write years as in the list (e.g. "44 BC", "1066"). Keep names and facts exactly as the list states them.
Output one JSON object per date, one per line, and nothing else:
{"id": <id>, "items": ["1789: ...", "1922: ...", ...]}
Do not run commands or use any tools; just answer.

"""

ap = argparse.ArgumentParser()
ap.add_argument('shards')
ap.add_argument('out')
ap.add_argument('--workers', type=int, default=6)
ap.add_argument('--per-call', type=int, default=6)
ap.add_argument('--model', default='gpt-6-sol')
ap.add_argument('--effort', default='medium')
ap.add_argument('--max-chars', type=int, default=24000, help='longest Events text sent per date')
ap.add_argument('--dry', metavar='DATE', help='only show the Events text of DATE and the sizes, call nothing')
args = ap.parse_args()

dates = ['%s %d' % (MONTHS[m], d) for m in range(12) for d in range(1, DAYS[m] + 1)]
wanted = set(dates)
loc = {}
for path in sorted(glob.glob(os.path.join(args.shards, '*.meta'))):
    base = path[:-5]
    if not os.path.exists(base + '.done'):
        raise SystemExit('shard not finished: ' + base)
    for line in open(path):
        title, flags, off, raw_len, rec_len = line.rstrip('\n').split('\t')
        if title in wanted:
            loc[title] = (base + '.dat', int(off))
missing = [d for d in dates if d not in loc]
if missing:
    print('date pages not found:', missing, flush=True)


def article_text(dat, off):
    with open(dat, 'rb') as f:
        f.seek(off)
        magic, flags, tl = struct.unpack('<BBB', f.read(3))
        f.read(tl)
        raw_len, n = struct.unpack('<IH', f.read(6))
        sizes = [struct.unpack('<II', f.read(8))[0] for _ in range(n)]
        return ''.join(zlib.decompress(f.read(c)).decode('ascii', 'replace') for c in sizes)


def events_section(text):
    out, inside = [], False
    for line in text.split('\n'):
        if line.startswith('\x01'):
            if inside:
                break
            inside = line[1:].strip().lower().startswith('events')
            continue
        if inside and line.strip():
            out.append(line.replace('\x02', '## ').replace('\x03', '* ').replace('\x05', '  - '))
    return '\n'.join(out)


def event_years(section):
    years = set()
    for line in section.split('\n'):
        m = re.match(r'\*\s*(?:c\.\s*)?(\d{1,4}(?:\s*(?:BC|BCE|AD|CE))?)\b', line)
        if m:
            years.add(' '.join(m.group(1).split()))
    return years


done = set()
if os.path.exists(args.out):
    done = {json.loads(l)['title'] for l in open(args.out)}
items = []
for d in dates:
    if d in loc and d not in done:
        sec = events_section(article_text(*loc[d]))
        if sec:
            items.append((d, sec))
        else:
            print('no Events section:', d, flush=True)
if args.dry:
    sizes = sorted(len(s) for _, s in items)
    print('dates %d, Events chars min %d median %d max %d' % (len(items), sizes[0], sizes[len(sizes) // 2],
                                                              sizes[-1]))
    for title, sec in items:
        if title == args.dry:
            print(sec[:2000], '\n...\nyears:', len(event_years(sec)), sorted(event_years(sec))[:12])
    raise SystemExit
batches = [items[i:i + args.per_call] for i in range(0, len(items), args.per_call)]
lock = threading.Lock()
out = open(args.out, 'a')
stats = {'dates': 0, 'dropped_items': 0, 'failed': 0}
print('%s: %d dates in %d calls' % (time.strftime('%H:%M:%S'), len(items), len(batches)), flush=True)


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


def digest(raw_items, years):
    kept, dropped = [], 0
    for it in raw_items:
        it = ' '.join(str(it).replace('|', '/').split())
        it = ''.join(ch for ch in it if 32 <= ord(ch) < 127)
        m = re.match(r'(\d{1,4}(?:\s*(?:BC|BCE|AD|CE))?)\s*:\s*(.+)', it)
        if not m or ' '.join(m.group(1).split()) not in years:
            dropped += 1
            continue
        kept.append('%s: %s' % (' '.join(m.group(1).split()), m.group(2)))
    while kept and len(' | '.join(kept)) > MAX_TEXT:
        kept.pop()
    return ' | '.join(kept), dropped


def run(batch):
    body = PROMPT
    for k, (title, sec) in enumerate(batch):
        body += '=== id=%d date=%s\n%s\n\n' % (k, title, sec[:args.max_chars])
    wait, tries = 120, 0
    while True:
        text, err = call(body)
        rows = {}
        for line in text.splitlines():
            line = line.strip()
            if line.startswith('{'):
                try:
                    o = json.loads(line)
                    k = int(o['id'])
                    if 0 <= k < len(batch) and isinstance(o.get('items'), list):
                        rows[k] = o['items']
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
        for k, raw in sorted(rows.items()):
            title, sec = batch[k]
            text, dropped = digest(raw, event_years(sec))
            stats['dropped_items'] += dropped
            if text.count('|') >= 2:
                out.write(json.dumps({'title': title, 'summary': text}) + '\n')
                stats['dates'] += 1
        out.flush()
        print('%s: dates=%d dropped_items=%d failed=%d' % (time.strftime('%H:%M:%S'), stats['dates'],
              stats['dropped_items'], stats['failed']), flush=True)


with cf.ThreadPoolExecutor(args.workers) as ex:
    list(ex.map(run, batches))
print('finished:', stats, flush=True)
