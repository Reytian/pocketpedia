"""Write short summaries of article leads with gpt-6-sol through the Codex CLI.

Usage: summarize.py LEADS.jsonl SUMMARIES.jsonl [--workers 10] [--batch 40] [--lead-chars 1200]
                    [--model gpt-6-sol] [--effort low] [--max-wait-hours 30]
Resumable: titles already in SUMMARIES.jsonl are skipped. Each batch is one `codex exec` call.
When a call fails because a usage limit or rate limit was hit, the worker waits (2 minutes, growing
to 30) and tries the same batch again, so a long run carries on by itself after the quota resets.
Other failures are retried twice and then left for a later run.
"""
import argparse
import concurrent.futures as cf
import json
import os
import subprocess
import tempfile
import threading
import time

from unidecode import unidecode
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import codexcmd  # noqa: E402

PROMPT = """You are writing article summaries for an offline pocket encyclopedia shown on a tiny 240x135 screen.
For each article below, write a summary of 2 or 3 sentences (at most 55 words) in plain English that says what the
subject is and why it is notable. Use only facts stated in the given text. Plain ASCII only: no curly quotes, no
accented letters, no markdown, no lists. Do not run commands or use any tools; just answer.
Output exactly one JSON object per line, in the same order as the input, and nothing else:
{"id": <id>, "summary": "<text>"}

"""
LIMIT_WORDS = ('usage limit', 'rate limit', 'quota', '429', 'too many requests', 'try again', 'limit reached',
               'exceeded')

ap = argparse.ArgumentParser()
ap.add_argument('leads')
ap.add_argument('out')
ap.add_argument('--workers', type=int, default=10)
ap.add_argument('--batch', type=int, default=40)
ap.add_argument('--lead-chars', type=int, default=1200)
ap.add_argument('--model', default='gpt-6-sol')
ap.add_argument('--effort', default='low')
ap.add_argument('--limit', type=int, default=10 ** 9)
ap.add_argument('--max-wait-hours', type=float, default=30)
args = ap.parse_args()

done = set()
if os.path.exists(args.out):
    for line in open(args.out):
        try:
            done.add(json.loads(line)['title'])
        except Exception:
            pass
items, seen = [], set()
for line in open(args.leads):
    it = json.loads(line)
    if it['title'] not in done and it['title'] not in seen and it.get('lead', '').strip():
        seen.add(it['title'])
        items.append(it)
items = items[:args.limit]
batches = [items[i:i + args.batch] for i in range(0, len(items), args.batch)]
lock = threading.Lock()
out = open(args.out, 'a')
stats = {'ok': 0, 'missing': 0, 'waits': 0}
t_start = time.time()
deadline = t_start + args.max_wait_hours * 3600
print('%s: %d articles to summarize in %d batches' % (time.strftime('%H:%M:%S'), len(items), len(batches)),
      flush=True)


def call_codex(body):
    with tempfile.NamedTemporaryFile('r', suffix='.txt', delete=False) as tf:
        out_file = tf.name
    try:
        p = subprocess.run(codexcmd.codex_cmd(args.model, args.effort, out_file),
                           input=body, text=True, capture_output=True, timeout=900)
        text = open(out_file).read() if os.path.exists(out_file) else ''
        return text, p.returncode, (p.stderr or '')[-2000:] + (p.stdout or '')[-1000:]
    except subprocess.TimeoutExpired:
        return '', -1, 'timeout'
    finally:
        try:
            os.unlink(out_file)
        except OSError:
            pass


def run(batch):
    body = PROMPT
    for k, it in enumerate(batch):
        lead = unidecode(it['lead']).strip()[:args.lead_chars]
        body += '### id=%d title=%s\n%s\n\n' % (k, unidecode(it['title']), lead)
    got, failures, wait = {}, 0, 120
    while True:
        text, code, err = call_codex(body)
        for line in text.splitlines():
            line = line.strip()
            if not line.startswith('{'):
                continue
            try:
                o = json.loads(line)
                got[int(o['id'])] = o['summary'].strip()
            except Exception:
                continue
        if got:
            break
        low = err.lower()
        if any(w in low for w in LIMIT_WORDS) and time.time() + wait < deadline:
            with lock:
                stats['waits'] += 1
                print('%s: limit hit (exit %s), waiting %d min: %s' % (time.strftime('%H:%M:%S'), code, wait // 60,
                      ' '.join(err.split())[-300:]), flush=True)
            time.sleep(wait)
            wait = min(wait * 2, 1800)
            continue
        failures += 1
        if failures >= 3:
            with lock:
                print('%s: batch failed (exit %s): %s' % (time.strftime('%H:%M:%S'), code,
                      ' '.join(err.split())[-300:]), flush=True)
            break
        time.sleep(10)
    with lock:
        for k, it in enumerate(batch):
            s = got.get(k)
            if s:
                s = ''.join(ch for ch in unidecode(s) if 32 <= ord(ch) < 127)
                out.write(json.dumps({'title': it['title'], 'rank': it.get('rank', 0), 'summary': s}) + '\n')
                stats['ok'] += 1
            else:
                stats['missing'] += 1
        out.flush()
        rate = stats['ok'] / max(1.0, (time.time() - t_start) / 60)
        print('%s: ok=%d missing=%d (%.0f/min)' % (time.strftime('%H:%M:%S'), stats['ok'], stats['missing'], rate),
              flush=True)


with cf.ThreadPoolExecutor(args.workers) as ex:
    list(ex.map(run, batches))
print('finished: ok=%d missing=%d limit-waits=%d' % (stats['ok'], stats['missing'], stats['waits']), flush=True)
