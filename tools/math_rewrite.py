"""Rewrite the formulas the cleaner cannot render as plain ASCII, with gpt-6-sol (Codex CLI).

Usage: math_rewrite.py FORMULAS.jsonl OUT.jsonl [--titles TITLES.txt] [--limit N] [--workers 8]
                       [--per-call 60] [--max-chars 6000] [--effort low] [--max-latex 1500]
FORMULAS.jsonl comes from scan_dump.py ({"latex", "count", "title"}). --titles keeps only formulas
from the articles listed (one title per line), e.g. the ones that have summaries.
Writes {"latex", "text"} lines. wikiclean.py reads OUT.jsonl (see MATH_TABLE there) and uses "text"
wherever latex_text() would give "[formula]". Common Unicode math symbols in the answer are turned into
the ASCII forms the prompt asks for (Greek letters by name, "<=", "->" ...). An answer that is then
longer than --max-text characters (400; the prompt asks for 300), not plain ASCII, or still holding a
LaTeX command is dropped, so that formula stays "[formula]"; it is logged with the reason in
OUT.dropped.jsonl, and each run first takes back the logged answers that pass the current rules.
Resumable: formulas already in OUT.jsonl or OUT.dropped.jsonl are skipped (--retry-dropped asks again
for the dropped ones). Usage-limit errors wait and retry.
"""
import argparse
import concurrent.futures as cf
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import codexcmd  # noqa: E402

PROMPT = """Rewrite each LaTeX formula from Wikipedia as plain ASCII text for a tiny text-only e-reader screen.
Rules:
- Linear notation: a/b, (a+b)/(c+d), x^2, x^(n+1), x_i, x_(ij), sqrt(x), cbrt(x), |x|, n!, f'(x).
- Greek letters by name (alpha, Omega); <= >= != ~= -> <-> => in, not in, subset, union, intersection,
  infinity, +/-, x (times), . (dot product), partial (for the partial derivative sign), nabla, hbar.
- Symbols with a usual ASCII picture (write exactly what is in the quotes): \\oplus "(+)", \\otimes "(x)",
  \\odot "(.)", \\vdash "|-", \\models "|=", \\rightleftharpoons "<=>", \\mapsto "|->", \\equiv "==", \\sim "~",
  \\cong "~=", \\approx "~", \\prec "<", \\preceq "<=", \\succ ">", \\succeq ">=", \\ll "<<", \\gg ">>",
  \\langle "<", \\rangle ">", \\circ "o", \\cdots "...", \\Rightarrow "=>", \\iff "<=>".
  Blackboard letters as the letter (\\mathbb{R} R, \\Complex C); other symbols by their usual name (aleph, top).
- sum_(i=1)^n a_i, prod_(k=1)^n, integral from a to b of f(x) dx, lim_(x->0), d/dx, vectors as v or (x, y, z),
  matrices as [[a, b], [c, d]], cases as "f(x) = 1 if x > 0; 0 otherwise", aligned or multi-line
  equations separated by "; ".
- Drop pure formatting (\\displaystyle, \\mathrm, \\text, spacing, colours) but keep words from \\text{...}.
- Be faithful: do not simplify, solve, explain or add words. Keep it under 300 characters; if the
  formula is longer, shorten repeated parts with "...".
Output one JSON object per formula, one per line, and nothing else: {"id": <id>, "text": "..."}
Do not run commands or use any tools; just answer.

"""
LIMIT_WORDS = ('usage limit', 'rate limit', 'quota', '429', 'too many requests', 'limit reached', 'exceeded')
GREEK = dict(zip('αβγδεϵζηθϑικλμνξοπϖρϱσςτυφϕχψωΓΔΘΛΞΠΣΥΦΨΩ',
                 'alpha beta gamma delta epsilon epsilon zeta eta theta theta iota kappa lambda mu nu xi o pi pi '
                 'rho rho sigma sigma tau upsilon phi phi chi psi omega Gamma Delta Theta Lambda Xi Pi Sigma '
                 'Upsilon Phi Psi Omega'.split()))
GREEK.update(zip('ΑΒΕΖΗΙΚΜΝΟΡΤΧ', 'ABEZHIKMNOPTX'))
SYMBOLS = {'≤': '<=', '⩽': '<=', '≥': '>=', '⩾': '>=', '≠': '!=', '≈': '~', '≃': '~=', '≅': '~=', '≡': '==',
           '∼': '~', '→': '->', '⟶': '->', '←': '<-', '↔': '<->', '⇒': '=>', '⟹': '=>', '⇐': '<=', '⇔': '<=>',
           '⟺': '<=>', '↦': '|->', '×': 'x', '·': '.', '⋅': '.', '∙': '.', '∘': 'o', '−': '-', '–': '-', '—': '-',
           '±': '+/-', '∓': '-/+', '∞': 'infinity', '∂': 'partial', '∇': 'nabla', '∈': 'in', '∉': 'not in',
           '⊂': 'subset', '⊆': 'subset', '⊃': 'superset', '⊇': 'superset', '∪': 'union', '∩': 'intersection',
           '∅': '{}', '∀': 'for all', '∃': 'exists', '¬': 'not', '∧': 'and', '∨': 'or', '⊕': '(+)', '⊗': '(x)',
           '⊙': '(.)', '⊢': '|-', '⊨': '|=', '⟨': '<', '⟩': '>', '〈': '<', '〉': '>', '…': '...', '⋯': '...',
           '′': "'", '″': "''", '‴': "'''", 'ℏ': 'hbar', '√': 'sqrt', '∑': 'sum', '∏': 'prod', '∫': 'integral',
           'ℝ': 'R', 'ℕ': 'N', 'ℤ': 'Z', 'ℚ': 'Q', 'ℂ': 'C', '²': '^2', '³': '^3', '¹': '^1', '⁰': '^0',
           'ⁿ': '^n', '½': '1/2', '¼': '1/4', '¾': '3/4', '‖': '||', '∥': '||', '∣': '|', '≪': '<<', '≫': '>>',
           '≺': '<', '≻': '>', '⪯': '<=', '⪰': '>=', '∗': '*', '⁄': '/', 'ℓ': 'l', '°': ' degrees',
           ' ': ' ', ' ': ' ', ' ': ' ', ' ': ' ', ' ': ' '}
SYMBOLS.update(GREEK)


def ascii_fix(t):
    """Unicode math symbols to the prompt's ASCII forms; a word (alpha, in) is kept apart from letters."""
    out = []
    for i, ch in enumerate(t):
        rep = SYMBOLS.get(ch)
        if rep is None:
            out.append(ch)
            continue
        if len(rep) > 1 and rep[:1].isalpha() and out and out[-1][-1:].isalnum():
            rep = ' ' + rep
        if len(rep) > 1 and rep[-1:].isalpha() and i + 1 < len(t) and t[i + 1].isalnum():
            rep += ' '
        out.append(rep)
    return ' '.join(''.join(out).split())


SET_MINUS = re.compile(r'\\(?:small)?setminus|\\backslash')


def verdict(t, max_text, latex=''):
    """(text, why): why is '' when the answer can be used. A backslash is the set-minus sign ("X \\ C",
    and "C\\B" or "R\\{0}" when the formula has \\setminus), not when it starts a LaTeX command."""
    t = ascii_fix(t)
    why = ('empty' if not t else 'long' if len(t) > max_text else
           'non-ascii' if any(ord(ch) < 32 or ord(ch) > 126 for ch in t) else
           'latex' if re.search(r'\\[A-Za-z{}]', t) and not SET_MINUS.search(latex) else '')
    return t, why


ap = argparse.ArgumentParser()
ap.add_argument('formulas')
ap.add_argument('out')
ap.add_argument('--titles')
ap.add_argument('--limit', type=int)
ap.add_argument('--workers', type=int, default=8)
ap.add_argument('--per-call', type=int, default=60)
ap.add_argument('--model', default='gpt-6-sol')
ap.add_argument('--effort', default='low')
ap.add_argument('--max-latex', type=int, default=1500)
ap.add_argument('--max-chars', type=int, default=6000)
ap.add_argument('--max-text', type=int, default=400)
ap.add_argument('--retry-dropped', action='store_true')
args = ap.parse_args()

keep = None
if args.titles:
    keep = {l.rstrip('\n') for l in open(args.titles)}
done = set()
if os.path.exists(args.out):
    done = {json.loads(l)['latex'] for l in open(args.out)}
dropped_path = args.out[:-6] + '.dropped.jsonl' if args.out.endswith('.jsonl') else args.out + '.dropped'
if os.path.exists(dropped_path):
    # judge the answers dropped before by the current rules; keep the ones that now pass
    still, rescued = [], 0
    with open(args.out, 'a') as o:
        for line in open(dropped_path):
            r = json.loads(line)
            if r['latex'] in done:
                continue
            t, why = verdict(r['text'], args.max_text, r['latex'])
            if why:
                still.append(dict(r, text=t, why=why))
            else:
                o.write(json.dumps({'latex': r['latex'], 'text': t}) + '\n')
                done.add(r['latex'])
                rescued += 1
    with open(dropped_path + '.tmp', 'w') as o:
        o.writelines(json.dumps(r) + '\n' for r in still)
    os.replace(dropped_path + '.tmp', dropped_path)
    print('%s: %d dropped answers pass the current rules, %d still dropped' % (
        time.strftime('%H:%M:%S'), rescued, len(still)), flush=True)
    if not args.retry_dropped:
        done |= {r['latex'] for r in still}
items = []
for line in open(args.formulas):
    o = json.loads(line)
    if o['latex'] in done or len(o['latex']) > args.max_latex:
        continue
    if keep is not None and o['title'] not in keep:
        continue
    items.append(o['latex'])
    if args.limit and len(items) >= args.limit:
        break
batches, cur, size = [], [], 0  # at most --per-call formulas or --max-chars characters per call
for latex in items:
    if cur and (len(cur) >= args.per_call or size + len(latex) > args.max_chars):
        batches.append(cur)
        cur, size = [], 0
    cur.append(latex)
    size += len(latex)
if cur:
    batches.append(cur)
lock = threading.Lock()
out = open(args.out, 'a')
dropped_out = open(dropped_path, 'a')
stats = {'ok': 0, 'dropped': 0, 'failed': 0}
t0 = time.time()
print('%s: %d formulas in %d calls' % (time.strftime('%H:%M:%S'), len(items), len(batches)), flush=True)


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
    body = PROMPT + ''.join('=== id=%d\n%s\n' % (k, latex) for k, latex in enumerate(batch))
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
                    if 0 <= k < len(batch) and isinstance(o.get('text'), str):
                        rows[k] = o['text']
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
        for k, t in sorted(rows.items()):
            t, why = verdict(t, args.max_text, batch[k])
            if why:
                stats['dropped'] += 1
                dropped_out.write(json.dumps({'latex': batch[k], 'text': t, 'why': why}) + '\n')
                continue
            out.write(json.dumps({'latex': batch[k], 'text': t}) + '\n')
            stats['ok'] += 1
        out.flush()
        dropped_out.flush()
        rate = (stats['ok'] + stats['dropped']) / max(1e-9, (time.time() - t0) / 60)
        print('%s: ok=%d dropped=%d failed=%d (%.0f/min)' % (time.strftime('%H:%M:%S'), stats['ok'],
              stats['dropped'], stats['failed'], rate), flush=True)


with cf.ThreadPoolExecutor(args.workers) as ex:
    list(ex.map(run, batches))
print('finished:', stats, flush=True)
