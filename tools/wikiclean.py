"""Turn MediaWiki wikitext into compact ASCII text for the Cardputer reader.

Output lines:
  \\x01Heading        level-2 section heading
  \\x02Heading        level-3+ section heading
  \\x03item           list item
  \\x05item           list item one level deeper (** or #*)
  plain text         paragraph
Blank lines are dropped; the reader adds its own spacing.
"""
import datetime
import html
import json
import math
import os
import re

import mwparserfromhell as mwp
from mwparserfromhell.nodes import (Argument, Comment, ExternalLink, Heading, HTMLEntity, Tag, Template, Text,
                                    Wikilink)
from unidecode import unidecode

H2, H3, LI = '\x01', '\x02', '\x03'
LI2 = '\x05'  # a list item one level deeper

DROP_SECTIONS = {
    'references', 'external links', 'notes', 'footnotes', 'citations', 'sources', 'bibliography',
    'further reading', 'works cited', 'notes and references', 'references and notes', 'gallery',
    'explanatory notes', 'primary sources', 'secondary sources', 'literature', 'general references',
    'cited sources', 'specific references', 'notes and citations', 'reference', 'external link',
    'general and cited references', 'informational notes', 'citations and notes', 'endnotes',
    'sources and further reading', 'references and further reading', 'external links and further reading',
    'online sources', 'print sources', 'reference notes', 'bibliography and further reading',
    'literature cited', 'references cited', 'cited literature', 'cited works',
}
# Names that can also head real prose ("===Literature===" under "In popular culture", "==Sources==" about the
# historical sources): such a section goes only when it has hardly any paragraph text (a list of books).
AMBIGUOUS_SECTIONS = {'literature', 'sources', 'primary sources', 'secondary sources', 'notes', 'gallery'}
BIBLIO = re.compile(r'ISBN|\bpp?\.\s*\d|\(\d{4}\)|\b(?:Press|Publishing|Publishers|Verlag|University|Books|Edition|'
                    r'Retrieved|Archived|doi|Journal)\b|\b(?:ed|eds|Vol|vol|trans)\.|^[A-Z]\.\s?(?:[A-Z]\.\s?)?[A-Z][a-z]+,|'
                    r'^[A-Z][a-z]+, [A-Z]\.')  # book entries: "F. Romanenko, ...", "Smith, J. (1990)..." 
DROP_LINK_NS = ('file:', 'image:', 'category:', 'media:')  # pictures and categorization: drop
# links to sister projects keep their words: [[wikt:auriferous|auriferous]] -> auriferous
SISTER_NS = {'wikt', 'wiktionary', 's', 'q', 'b', 'n', 'v', 'commons', 'wikisource', 'wikiquote', 'wikibooks',
             'species', 'voy', 'wikivoyage', 'd', 'w', 'meta', 'mw', 'wikinews', 'wikiversity'}
SKIP_TAGS = {'ref', 'references', 'gallery', 'timeline', 'imagemap', 'score', 'graph', 'mapframe', 'maplink',
             'templatestyles', 'table', 'categorytree', 'section', 'inputbox', 'hiero', 'chart', 'indicator',
             'charinsert', 'includeonly'}
CODE_TAGS = {'syntaxhighlight', 'source', 'pre'}
# Formulas latex_text() cannot render, rewritten as plain text by math_rewrite.py ({"latex", "text"} lines).
# Used when the file exists; WIKICLEAN_MATH can name another file, or "" for none.
MATH_TABLE_PATH = os.environ.get('WIKICLEAN_MATH', os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                                '..', 'data', 'math-table.jsonl'))
MATH_TABLE = {}
if MATH_TABLE_PATH and os.path.exists(MATH_TABLE_PATH):
    with open(MATH_TABLE_PATH) as _f:
        for _line in _f:
            _o = json.loads(_line)
            MATH_TABLE[_o['latex']] = _o['text']
# Country codes used by flag templates ({{flagcountry|AUT}}, {{FRA}}), from scan_dump.py: code -> name.
COUNTRY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data', 'country-codes.json')
COUNTRIES = {}
if os.path.exists(COUNTRY_PATH):
    with open(COUNTRY_PATH) as _f:
        COUNTRIES = json.load(_f)
CODE = '\x11'  # marks a line of program code, which tidy() must leave alone
MAX_CODE_LINES = 40
INLINE_TAGS = {'b', 'i', 'u', 's', 'small', 'big', 'span', 'sup', 'sub', 'abbr', 'cite', 'q', 'code', 'tt',
               'em', 'strong', 'font', 'center', 'div', 'nowiki', 'poem', 'blockquote', 'del', 'ins', 'kbd',
               'var', 'samp', 'mark', 'bdi', 'bdo', 'p', 'dfn', 'time', 'data', 'ruby', 'rb', 'rt', 'rp'}
MONTHS = ['', 'January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September',
          'October', 'November', 'December']
DISAMBIG = {'disambiguation', 'disambig', 'dab', 'disamb', 'hndis', 'geodis', 'surname', 'given name',
            'set index article', 'sia', 'disambiguation cleanup', 'mountainindex', 'shipindex', 'roadindex',
            'hospital disambiguation', 'school disambiguation', 'species latin name disambiguation',
            'letter-number combination disambiguation', 'place name disambiguation', 'human name disambiguation',
            'mathematical disambiguation', 'molecular formula disambiguation', 'call sign disambiguation',
            'genus disambiguation', 'taxonomy disambiguation', 'chinese title disambiguation', 'numberdis'}


def tname(t):
    return str(t.name).strip().replace('_', ' ').lower()


class Ctx:
    def __init__(self):
        self.flags = set()


def pos(t, n, default=''):
    """n-th positional parameter (1-based) of a template, rendered."""
    k = str(n)
    if t.has(k):
        return t.get(k).value
    return default


def _strip(s):
    """str.strip() that also removes line breaks (BR, defined below) at the ends."""
    s = s.strip()
    if s[:1] == '\x18' or s[-1:] == '\x18':
        s = re.sub(r'^[\s\x18]+|[\s\x18]+$', '', s)
    return s


def ptxt(t, n, ctx):
    v = pos(t, n, None)
    return _strip(render(v, ctx)) if v is not None else ''


def named(t, name, ctx):
    if t.has(name):
        return _strip(render(t.get(name).value, ctx))
    return ''


ZH_TEMPLATES = {'zh', 'chinese', 'zh-full', 'lang-zh', 'zhp', 'zhs', 'zht', 'zhi', 'zhc', 'zhtp', 'zhsp', 'zhpt',
                'zhps', 'zhst', 'zhts', 'zhcp', 'zhpc', 'zhtsp', 'zhstp', 'zhpts', 'zhpst', 'zhj', 'zhw', 'zh-tsp',
                'zh-stp', 'zh-pts', 'zh-tp', 'zh-sp', 'zh-c', 'zh-p', 'zh-s', 'zh-t', 'zh-cp', 'zh-st', 'zh-ts'}


def _paren(x):
    """Bracket a numerator or denominator that has several terms: n^3 + n -> (n^3 + n)."""
    bare = x.replace("''", '').strip()
    return '(%s)' % x.strip() if re.search(r'\S\s*[-+−*/ ]\s*\S', bare) else x


def fmt_date(y, m, d):
    try:
        y = int(y)
    except ValueError:
        return ''
    try:
        m = int(m)
    except ValueError:
        m = 0
    try:
        d = int(d)
    except ValueError:
        d = 0
    if 1 <= m <= 12 and d:
        return '%d %s %d' % (d, MONTHS[m], y)
    if 1 <= m <= 12:
        return '%s %d' % (MONTHS[m], y)
    return str(y)


def tpl(t, ctx):
    n = tname(t)
    if n in DISAMBIG or n.endswith(' disambiguation'):
        ctx.flags.add('dab')
        return ''
    if n in ('featured article', 'featured list'):
        ctx.flags.add('fa')
        return ''
    if n == 'good article':
        ctx.flags.add('ga')
        return ''
    if n in ('convert', 'cvt'):
        return convert_text(t, ctx)
    if n == 'bh' and str(t.name).strip().isupper():  # {{BH|7|614–615}} -> 7 BH (614-615), before the Hijra
        v, ce = ptxt(t, 1, ctx), ptxt(t, 2, ctx)
        return (v + ' BH' if v else 'BH') + (' (%s)' % ce if ce else '')
    if n in ('bce', 'bc', 'ce', 'ad', 'bp', 'ah') and str(t.name).strip().isupper():  # {{BCE|6th-century}}, not {{ce|H2O}}
        v = ptxt(t, 1, ctx)
        return n.upper() if not v else ('AD ' + v if n == 'ad' else v + ' ' + n.upper())
    if n == 'cjkv':  # the same word in several East Asian languages
        parts = [(label, named(t, key, ctx)) for label, key in (('Chinese', 'p'), ('Japanese', 'r'),
                                                                 ('Korean', 'rr'), ('Vietnamese', 'v'))]
        return '; '.join('%s: %s' % (label, v) for label, v in parts if v)
    if n in ZH_TEMPLATES:  # the first romanization given: pinyin, Hokkien (poj, tl), Cantonese (j, cy)...
        p = next((v for v in (named(t, k, ctx) for k in ('p', 'hp', 'j', 'w', 'y', 'l', 'poj', 'tl', 'cy', 'gr',
                                                            'buc', 'h')) if v), '')
        return p or named(t, 't', ctx) or named(t, 's', ctx) or named(t, 'c', ctx) or ptxt(t, 1, ctx)
    if n in ('korean', 'korean/auto', 'korean/hanja'):  # the romanization given, else Hangul spelled out
        rr = next((v for v in (named(t, k, ctx) for k in ('rr', 'mr', 'rrcaps')) if v and v not in ('yes', 'no')), '')
        if rr:
            return rr
        hangul = named(t, 'hangul', ctx) or named(t, 'hangeul', ctx) or named(t, 'chosongul', ctx)
        if hangul and named(t, 'rr', ctx) == 'yes':  # the page computes the romanization; else it shows Hangul only
            word = unidecode(hangul.replace('^', '')).strip()
            return word[:1].upper() + word[1:] if hangul.startswith('^') else word
        return ''
    if n in ('lang', 'langx', 'lang-x', 'langr', 'transliteration', 'transl') or n.startswith('lang-'):
        return lang_text(t, n, ctx)
    if n in ('nihongo', 'nihongo2', 'nihongo3', 'nihongo krt', 'nihongo foot'):
        # {{Nihongo|English|Japanese|romaji|extra}} -> "English (romaji, extra)"
        en, ja, rom = ptxt(t, 1, ctx), ptxt(t, 2, ctx), ptxt(t, 3, ctx)
        main = next((x for x in (en, rom, ja) if re.search('[A-Za-z]', drop_han(x))), '')
        rest = [x for x in (rom if rom != main else '', named(t, 'extra', ctx) or ptxt(t, 4, ctx)) if x]
        return main + (' (%s)' % ', '.join(rest) if rest and main else '')
    if n in ('ipa', 'ipa link', 'ipalink'):  # {{IPA|de|...}} is a pronunciation guide; {{IPA|*s}} in prose is content
        a = ptxt(t, 1, ctx)
        return '' if re.match(r'^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$', a) else a
    if n in ('angbr', 'angle bracket', 'angle brackets', 'angbr ipa', 'gph', 'grapheme', 'ipablink', 'ipaslink'):
        # a letter as a written symbol, <a> (shown as ⟨a⟩), and sounds: [a], /a/; "In English, <a> is the article"
        a = ptxt(t, 1, ctx)
        if not re.search(r'[A-Za-z0-9]', unidecode(drop_han(a))):
            return ''
        return ('[%s]' if n == 'ipablink' else '/%s/' if n == 'ipaslink' else '<%s>') % a
    if n == 'respell':  # {{respell|MAT|toon}} -> MAT-toon; {{respell|EYE|_|way|WAY}} -> EYE way-WAY
        out, syllable = '', False
        for i in range(1, 20):
            x = ptxt(t, i, ctx) if t.has(str(i)) else ''
            if not x:
                continue
            if '_' in x and not x.strip('_,;: '):  # "_", ",_": a separator
                out, syllable = out + x.replace('_', ' '), False
            elif x == '-':  # {{respell|...|,_|-|ahj}}: the ending only, "-ahj"
                out, syllable = out + '-', False
            else:
                out, syllable = out + ('-' if syllable else '') + x, True
        return ' '.join(out.split())
    if n in ('nowrap', 'nobr', 'small', 'smaller', 'larger', 'big', 'em', 'strong', 'nobold', 'noitalic', 'abbr',
             'not a typo', 'proper name', 'mvar', 'math', 'var', 'tooltip', 'vr', 'ill',
             'interlanguage link', 'illm', 'keypress', 'flag', 'flagcountry', 'flagu', 'lit', 'sic', 'resize',
             'serif', 'sans-serif', 'monospace', 'code', 'samp', 'pre', 'center', 'midsize', 'mono', 'linktext',
             'script', 'transl', 'notatypo', 'bold', 'italic title',
             'tl', 'lang-n', 'ruby', 'audio', 'chem', 'chem2', 'ce', 'bigger',
             'nowrap begin', 'uc', 'lc', 'smaller2', 'large', 'huge', 'gaps', 'abbrlink',
             'sub', 'sup', 'su', 'hover title', 'abbr link', 'colored text', 'color', 'font color', 'text',
             'longitem', 'long item', 'rn'):
        if n == 'audio':  # {{audio|file.ogg|pronunciation}}: a link to a sound file
            s = ptxt(t, 2, ctx)
            return '' if s.lower().strip('() ') in ('', 'pronunciation', 'listen', 'help', 'info', 'audio',
                                                    'sound', 'play', 'about this sound') else s
        if n == 'script':
            return ptxt(t, 2, ctx)
        if n in ('ill', 'illm', 'interlanguage link'):
            return named(t, 'lt', ctx) or ptxt(t, 1, ctx)
        if n == 'chem':  # {{chem|Al(CH|3|CO|2|)|3}} -> Al(CH3CO2)3: every other part is a subscript
            return ''.join(ptxt(t, i, ctx) for i in range(1, 40) if t.has(str(i)))
        if n in ('chem2', 'ce'):  # {{chem2|\sC_{n}F_{2n+1}}}: \s \d \t are single, double and triple bonds
            s = ptxt(t, 1, ctx).replace('\\s', '-').replace('\\d', '=').replace('\\t', '#')
            s = re.sub(r'_\{([^{}]*)\}', r'\1', s)
            s = re.sub(r'\^\{([^{}]*)\}', r'^\1', s)
            return s.replace('_', '')
        if n in ('color', 'font color', 'colored text'):
            return ptxt(t, 2, ctx)
        if n in ('flag', 'flagcountry', 'flagu'):  # {{flagcountry|AUT}} -> Austria
            v = ptxt(t, 1, ctx)
            return named(t, 'name', ctx) or COUNTRIES.get(v, v)
        return ptxt(t, 1, ctx)
    if n in ('sm', 'smallcaps', 'small caps', 'sc', 'smallcap', 'smcp', 'smallcaps all', 'sc1', 'sc2'):
        return ptxt(t, 1, ctx).upper()  # small capitals: {{sm|d}}-ribose -> D-ribose, {{sc|Lord}} -> LORD
    if n == 'native name':
        return ptxt(t, 2, ctx)
    if n in ('gloss', 'literal translation', 'translation', 'trans', 'literally', 'lit.'):
        v = ptxt(t, 1, ctx)
        return v if v[:1] in '\'"' else "'%s'" % v  # {{translation|'a', 'b', or 'c'}} has its own quotes
    if n in ('birth date', 'death date', 'birth date and age', 'death date and age', 'start date', 'end date',
             'dts', 'date', 'start date and age', 'birth-date', 'death-date', 'film date', 'release date',
             'end date and age', 'birth year and age', 'death year and age', 'start and end dates'):
        p = [ptxt(t, i, ctx) for i in range(1, 7)]
        if n in ('birth date', 'birth date and age', 'start date', 'end date', 'dts', 'date', 'start date and age',
                 'end date and age', 'birth year and age', 'death year and age', 'release date', 'film date'):
            iso = re.fullmatch(r'(\d{3,4})-(\d\d?)-(\d\d?)', p[0])
            if iso:  # {{Date|2019-03-30|MDY}}
                y, m, d = (int(x) for x in iso.groups())
                if 1 <= m <= 12:
                    return ('%s %d, %d' % (MONTHS[m], d, y)) if p[1].lower() == 'mdy' else '%d %s %d' % (d, MONTHS[m], y)
            out = fmt_date(p[0], p[1], p[2])
            return out if out or not re.search(r'\d', p[0]) else p[0]  # {{Date|October 7, 2017|MDY}}
        if n in ('death date and age', 'death date'):
            return fmt_date(p[0], p[1], p[2])
        return p[0]
    if n in ('birth based on age as of date', 'birth based on age as of', 'bbad', 'birth year from age at date',
             'birth year from age'):
        try:  # {{Birth based on age as of date|26|2017|5|20}} -> "1990 or 1991"; on 31 December only one year
            age, year = int(ptxt(t, 1, ctx)), int(ptxt(t, 2, ctx))
            if ptxt(t, 3, ctx).lower()[:3] in ('12', 'dec') and ptxt(t, 4, ctx) == '31':
                return str(year - age)
            return '%d or %d' % (year - age - 1, year - age)
        except ValueError:
            return ''
    if n in ('circa', 'c.', 'ca.', 'ca'):
        a, b = ptxt(t, 1, ctx), ptxt(t, 2, ctx)
        return 'c. %s-%s' % (a, b) if b else 'c. ' + a
    if n in ('floruit', 'fl.', 'fl'):
        a, b = ptxt(t, 1, ctx), ptxt(t, 2, ctx)
        return 'fl. ' + ('%s-%s' % (a, b) if b else a)
    if n in ('died in', 'd. in'):
        return 'd. ' + ptxt(t, 1, ctx)
    if n in ('reign', 'r.'):
        a, b = ptxt(t, 1, ctx), ptxt(t, 2, ctx)
        return 'r. %s-%s' % (a, b) if a or b else 'r.'
    if n in ('b.', 'born'):
        return 'b. ' + ptxt(t, 1, ctx)
    if n in ('d.', 'died'):
        return 'd. ' + ptxt(t, 1, ctx)
    if n in ('frac', 'sfrac', 'tfrac', 'dfrac', 'fraction', 'fract'):
        a, b, c = ptxt(t, 1, ctx), ptxt(t, 2, ctx), ptxt(t, 3, ctx)
        if c:
            return '%s %s/%s' % (a, _paren(b), _paren(c))
        if b:
            return '%s/%s' % (_paren(a), _paren(b))
        return '1/' + _paren(a)
    if n in ('val',):
        u = named(t, 'u', ctx) or named(t, 'ul', ctx)
        per = named(t, 'up', ctx) or named(t, 'upl', ctx)
        v = named(t, 'p', ctx) + ptxt(t, 1, ctx)
        p2 = ptxt(t, 2, ctx)
        if p2 in ('-', '–', '—', 'to', 'and', 'or', 'by', 'x', '×', 'xx', '+/-', '±'):  # a range: {{val|1.4|to|16}}
            v += ('-' if p2 in ('-', '–', '—') else ' %s ' % {'xx': 'x', '×': 'x', '±': '+/-'}.get(p2, p2))
            v += ptxt(t, 3, ctx)
        elif p2.startswith('+') and ptxt(t, 3, ctx).startswith(('-', '−')):  # {{val|1.0|+0.2|-0.1}}
            v += ' %s/%s' % (p2, ptxt(t, 3, ctx).replace('−', '-'))
        elif p2:  # uncertainty
            v += ' +/- ' + p2
        e = named(t, 'e', ctx)
        if e:
            v += (' x 10^' if v else '10^') + e
        if per:
            u = (u or '1') + '/' + per
        return (v + (' ' + u if u else '') + named(t, 's', ctx)).strip()
    if n in ('x10^', 'e', '10^'):  # 3.3{{x10^|-10}} -> 3.3 x 10^-10
        return (' x 10^' if n == 'x10^' else ' x 10^' if n == 'e' else '10^') + ptxt(t, 1, ctx)
    if n in ('as of', 'asof'):
        if named(t, 'alt', ctx):  # the alt text replaces the whole phrase
            return named(t, 'alt', ctx)
        y, m, d = ptxt(t, 1, ctx), ptxt(t, 2, ctx), ptxt(t, 3, ctx)
        if m and not m.isdigit():
            m = str(MONTHS.index(m.capitalize())) if m.capitalize() in MONTHS else ''
        word = 'since' if named(t, 'since', ctx) else 'as of'
        prefix = '' if named(t, 'bare', ctx) else word + ' ' if named(t, 'lc', ctx) else word.capitalize() + ' '
        return prefix + (fmt_date(y, m or '0', d or '0') if y.isdigit() else y)
    if n in ('us$', 'usd', 'us dollar'):
        return 'US$' + ptxt(t, 1, ctx)
    if n in ('gbp', '\u00a3'):
        return '\u00a3' + ptxt(t, 1, ctx)
    if n in ('euro', '\u20ac', 'eur'):
        return '\u20ac' + ptxt(t, 1, ctx)
    if n in ('inr', 'indian rupee', 'jpy', 'yen', 'cny', 'rmb'):
        return {'inr': 'Rs ', 'indian rupee': 'Rs ', 'jpy': '\u00a5', 'yen': '\u00a5', 'cny': 'CN\u00a5',
                'rmb': 'CN\u00a5'}[n] + ptxt(t, 1, ctx)
    if n in ('snd', 'spaced ndash', 'spnd', 'sndash', 'spaced en dash', 'spaced endash', 'spaced en-dash', 'snds',
             'spaced en dash space', 'spaced ndash space', 'snd space'):
        return ' - '
    if n in ('ndash', 'en dash', '\u2013', 'endash', 'nd', 'nbhyph', 'nbh', 'nb-', 'non-breaking hyphen'):
        return '-'
    if n in ('mdash', 'em dash', '\u2014', 'spaced mdash', 'emdash', 'md', 'nsmdns', 'spaced em dash', 'smdash'):
        return ' -- ' if ('spaced' in n or n in ('nsmdns', 'smdash')) else '--'
    if n in ('nbsp', '-', 'thinsp', 'nnbsp', 'zwsp', 'spaces', 'pad', 'space', 'nbs', 'nbsp;'):
        return ' '
    if n in ('br', 'break', 'crlf', 'breakline', 'line break', 'linebreak', 'br/', 'crlf2'):
        return BR
    if n in ('ordinal',):
        return ptxt(t, 1, ctx)
    if n in ('quote', 'blockquote', 'cquote', 'quote box', 'quotation', 'rquote', 'bquote', 'centered pull quote',
             'quote2', 'quote frame', 'quotation2', 'cquote2', 'pull quote'):
        first = 2 if ptxt(t, 1, ctx).lower() in ('left', 'right', 'center', 'centre') else 1  # {{rquote|right|...}}
        q = named(t, 'text', ctx) or named(t, 'quote', ctx) or ptxt(t, first, ctx)
        who = named(t, 'author', ctx) or named(t, 'sign', ctx) or named(t, 'source', ctx) or ptxt(t, first + 1, ctx)
        if who and len(who) < 200:
            q += '\n-- ' + who.lstrip('-—– ')
        return '\n' + q + '\n' if q else ''
    if n in ('cast listing', 'columns-list', 'col-list', 'div col', 'multicol', 'hidden', 'collapsible list',
             'refbegin', 'columns list', 'colbegin', 'div flexcolumns', 'hidden begin', 'cast list'):
        if n in ('refbegin',):
            return ''
        if n == 'hidden':
            return '\n' + (ptxt(t, 2, ctx) or named(t, 'content', ctx)) + '\n'
        body = named(t, 'content', ctx)
        if not body:
            parts = [render(p.value, ctx) for p in t.params if not p.showkey]
            if n == 'collapsible list':
                parts = parts[1:] if named(t, 'title', ctx) == '' and len(parts) > 1 else parts
            body = '\n'.join(parts)
        return '\n' + body + '\n'
    if n in ('plainlist', 'flatlist', 'ubl', 'unbulleted list', 'hlist', 'bulleted list', 'ordered list', 'blist',
             'bulleted', 'flat list', 'plain list', 'unordered list', 'ol', 'ul'):
        items = []
        for p in t.params:
            if p.showkey:
                continue
            s = _strip(render(p.value, ctx))
            if s:
                items.extend(x.strip(' *#' + LI + OL + NEST) for x in re.split('[\n' + BR + ']', s)
                             if x.strip(' *#' + LI + OL + NEST))
        if not items:
            return ''
        if n in ('hlist', 'flatlist', 'flat list'):
            return ', '.join(items)
        return '\n' + '\n'.join(LI + i for i in items) + '\n'
    if n in ('main article', 'see', 'see also'):
        return ''
    if n in TABLE_TEMPLATES:  # a results or track table drawn by templates: like a removed {| table |}
        return '\n' + TABLE + '\n'
    return tpl_more(t, n, ctx)


SHIP_PREFIXES = {
    'hms': 'HMS', 'uss': 'USS', 'sms': 'SMS', 'hmas': 'HMAS', 'hmcs': 'HMCS', 'hmnzs': 'HMNZS', 'ins': 'INS',
    'uscgc': 'USCGC', 'usns': 'USNS', 'css': 'CSS', 'rms': 'RMS', 'ss': 'SS', 'ms': 'MS', 'kri': 'KRI',
    'hnlms': 'HNLMS', 'hdms': 'HDMS', 'hswms': 'HSwMS', 'fs': 'French ship', 'ijn': 'Japanese', 'brp': 'BRP',
    'usat': 'USAT', 'hmt': 'HMT', 'hmy': 'HMY', 'rmmv': 'RMMV', 'sma': 'SMS', 'tcg': 'TCG', 'ors': 'ORS',
    'hs': 'HS', 'ns': 'NS', 'nrp': 'NRP', 'ara': 'ARA', 'bap': 'BAP', 'roks': 'ROKS', 'rss': 'RSS', 'kd': 'KD',
    'hmsas': 'HMSAS', 'sas': 'SAS', 'hmhs': 'HMHS', 'ps': 'PS', 'mv': 'MV', 'usrc': 'USRC', 'usc&gs': 'USC&GS',
}
CHEM_SHORT = {'co2': 'CO2', 'h2o': 'H2O', 'o2': 'O2', 'ch4': 'CH4', 'n2o': 'N2O', 'so2': 'SO2', 'no2': 'NO2',
              'o3': 'O3', 'h2': 'H2', 'n2': 'N2', 'nh3': 'NH3', 'h2so4': 'H2SO4', 'co': 'CO', 'hcl': 'HCl'}
RL_POSITIONS = {'fb': 'fullback', 'wg': 'wing', 'w': 'wing', 'ce': 'centre', 'c': 'centre', 'fe': 'five-eighth',
                'so': 'stand-off', 'hb': 'halfback', 'sh': 'scrum-half', 'pr': 'prop', 'hk': 'hooker',
                'sr': 'second-row', 'lk': 'lock', 'lf': 'loose forward', 'ut': 'utility', 'bk': 'back',
                'fw': 'forward', 'fo': 'forward', 'ha': 'half-back', 'll': 'lock'}
MUSIC = {'flat': 'b', 'b': 'b', 'sharp': '#', '#': '#', 'natural': '', 'doubleflat': 'bb', 'bb': 'bb',
         'doublesharp': 'x', 'x': 'x', '##': 'x', '♭': 'b', '♯': '#', '♮': ''}
CURRENCY_PREFIX = {'usd': 'US$', 'gbp': '£', 'eur': '€', 'jpy': '¥', 'cny': 'CN¥', 'inr': 'Rs ',
                   'aud': 'A$', 'cad': 'C$', 'nzd': 'NZ$', 'hkd': 'HK$', 'sgd': 'S$', 'chf': 'CHF '}
INFL = '\x0e'  # stands for an inflation-adjusted amount; tidy() removes it with its sentence fragment
OL = '\x12'    # first character of a numbered list item; clean() replaces it with "1. ", "2. "...
NEST = '\x13'  # a list item one level deeper (** or #*); clean() writes it as an LI2 line
MATHL = '\x14'  # put before a formula starting with "|" or "!", so clean() does not take the line for table junk
QSEP = '\x15'   # stands for a template that left no text after '': keeps ''q''{{x}}''q'' from reading as ''''
KILL = '\x16'   # stands for live data we cannot compute ({{Slovak municipality|p}}); tidy() drops its sentence
TABLE = '\x17'  # a line where a table was removed; clean() keeps a note only if the text before introduces it
BR = '\x18'     # a line break (<br>, {{br}}): clean() makes it a new line in prose, "; " or " " in a list item
DT_LEVEL = 9   # heading level given to ";Term" lines: shown as a sub-heading when text follows, else dropped
ASTRO_UNITS = {'solar mass': 'solar masses', 'solar luminosity': 'solar luminosities', 'solar radius': 'solar radii',
               'earth mass': 'Earth masses', 'earth radius': 'Earth radii', 'jupiter mass': 'Jupiter masses',
               'jupiter radius': 'Jupiter radii', 'solar masses': 'solar masses', 'msun': 'solar masses',
               'lsun': 'solar luminosities', 'rsun': 'solar radii', 'mearth': 'Earth masses', 'mjup': 'Jupiter masses'}
# Runs of Chinese characters, Japanese kana and CJK punctuation. A run with Chinese characters goes entirely:
# unidecode's readings of them are unreliable, and the kana left between them read as stray syllables ("(no)").
# A run of kana alone stays, because unidecode spells it out in full (Korean Hangul is not touched either).
CJK_RUN = re.compile('[\u3000-\u30ff\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff66-\uff9f'
                     '\U00020000-\U0003134f]+')
HAN_CHAR = re.compile('[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0003134f\u3005\u3007]')


KANA = dict(zip('あいうえおかきくけこさしすせそたちつてとなにぬねのはひふへほまみむめもやゆよらりるれろわゐゑをん'
               'がぎぐげござじずぜぞだぢづでどばびぶべぼぱぴぷぺぽゔぁぃぅぇぉゃゅょゎ',
               'a i u e o ka ki ku ke ko sa shi su se so ta chi tsu te to na ni nu ne no ha hi fu he ho ma mi mu me mo '
               'ya yu yo ra ri ru re ro wa wi we o n ga gi gu ge go za ji zu ze zo da ji zu de do ba bi bu be bo pa pi '
               'pu pe po vu a i u e o ya yu yo wa'.split()))
SMALL_KANA = set('ぁぃぅぇぉゃゅょゎ')


def kana_romaji(run):
    """Hiragana or katakana in Hepburn: シメジ -> shimeji, フォルモサ -> forumosa, ちゃ -> cha, ティッシュ -> tisshu."""
    out = []  # [syllable, doubled consonant (っ before it)]
    double = False
    for ch in run:
        o = ord(ch)
        if 0x30a1 <= o <= 0x30f6:
            ch = chr(o - 0x60)  # katakana -> hiragana
        if ch == 'っ':
            double = True
            continue
        if ch == 'ー':  # long vowel mark (the macron of Hepburn, which ASCII drops); alone it is a dash: 1896ー1902
            if not out or out[-1][0] not in KANA.values():
                out.append(['-', False])
            continue
        syl = KANA.get(ch)
        if syl is None:
            out.append([ch, False])
            continue
        if ch in SMALL_KANA and out and out[-1][0] in KANA.values():
            prev = out[-1][0]
            if syl.startswith('y'):  # きゃ kya, しゃ sha, ちゃ cha, じゃ ja
                out[-1][0] = (prev[:-1] if prev in ('shi', 'chi', 'ji') else prev[:-1] + 'y') + syl[1:]
            else:  # フォ fo, ティ ti, ウィ wi, ヴァ va
                out[-1][0] = {'fu': 'f', 'vu': 'v', 'shi': 'sh', 'chi': 'ch', 'ji': 'j', 'te': 't', 'de': 'd',
                              'u': 'w', 'to': 't', 'do': 'd', 'tsu': 'ts'}.get(prev, prev[:-1]) + syl
            continue
        out.append([syl, double])
        double = False
    return ''.join(('t' + x if x.startswith('ch') else x[0] + x) if gem and x[0] not in 'aiueon' else x
                   for x, gem in out)


def drop_han(s):
    if UNREADABLE_RUN.search(s) or HAN_CHAR.search(s):
        s = SCRIPT_LABEL.sub('', s)
    if UNREADABLE_RUN.search(s):  # keep single letters (alif (ا) -> alif (')); drop words; Urdu full stop -> '.'
        s = s.translate(ARABIC_PUNCT)
        s = UNREADABLE_RUN.sub(lambda m: m.group(0) if len(m.group(0)) <= 2 else '', s)
    return CJK_RUN.sub(lambda m: '' if HAN_CHAR.search(m.group(0)) else kana_romaji(m.group(0)), s)


ARABIC_PUNCT = {0x06D4: '.', 0x060C: ',', 0x061B: ';', 0x061F: '?', 0x066A: '%', 0x066B: '.', 0x066C: ','}
# Arabic, Hebrew, Syriac, Thaana, Thai, Lao, Tibetan, Myanmar, Khmer words (with the spaces and marks between
# them): unidecode spells them as unreadable consonant strings
_UNREAD = '\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff\u0e00-\u0fff\u1000-\u109f\u1780-\u17ff\u2c80-\u2cff\u03e2-\u03ef'
SCRIPT_LABEL = re.compile(r'\b(?:(?:traditional|simplified|Egyptian|Iraqi|Classical|Modern|Ancient|Old) )?'
                          r'(?:Arabic|Persian|Urdu|Hebrew|Yiddish|Thai|Pashto|Syriac|Lao|Burmese|Khmer|Tibetan|'
                          r'Kurdish|Sindhi|Punjabi|Dhivehi|Coptic|Uyghur|Balochi|Chinese|Kanji|Hanja)'
                          r'(?: language| script| characters)?\s*:\s*(?=[%s\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff])'
                          % '\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff\u0e00-\u0fff\u1000-\u109f\u1780-\u17ff\u2c80-\u2cff')
UNREADABLE_RUN = re.compile('[%s]+(?:[\\s\u200c-\u200f]+[%s]+)*' % (_UNREAD, _UNREAD))  # (+ Coptic)
LANG_NAMES = {'la': 'Latin', 'grc': 'Ancient Greek', 'el': 'Greek', 'fr': 'French', 'de': 'German', 'it': 'Italian',
              'es': 'Spanish', 'pt': 'Portuguese', 'nl': 'Dutch', 'ar': 'Arabic', 'he': 'Hebrew', 'fa': 'Persian',
              'sa': 'Sanskrit', 'hi': 'Hindi', 'zh': 'Chinese', 'ja': 'Japanese', 'ko': 'Korean', 'ru': 'Russian',
              'ang': 'Old English', 'enm': 'Middle English', 'non': 'Old Norse', 'fro': 'Old French', 'en': 'English',
              'gem': 'Germanic', 'ine': 'Proto-Indo-European', 'sux': 'Sumerian', 'akk': 'Akkadian', 'egy': 'Egyptian',
              'tr': 'Turkish', 'pl': 'Polish', 'sv': 'Swedish', 'fi': 'Finnish', 'no': 'Norwegian', 'nb': 'Norwegian',
              'da': 'Danish', 'cs': 'Czech', 'hu': 'Hungarian', 'ro': 'Romanian', 'uk': 'Ukrainian', 'bg': 'Bulgarian',
              'sr': 'Serbian', 'hr': 'Croatian', 'id': 'Indonesian', 'vi': 'Vietnamese', 'th': 'Thai', 'ca': 'Catalan',
              'eu': 'Basque', 'ga': 'Irish', 'cy': 'Welsh', 'is': 'Icelandic', 'et': 'Estonian', 'lv': 'Latvian',
              'lt': 'Lithuanian', 'sk': 'Slovak', 'sl': 'Slovenian', 'bn': 'Bengali', 'ta': 'Tamil', 'ur': 'Urdu',
              'ms': 'Malay', 'tl': 'Tagalog', 'sw': 'Swahili', 'hy': 'Armenian', 'ka': 'Georgian',
              'az': 'Azerbaijani', 'kk': 'Kazakh', 'mn': 'Mongolian', 'yi': 'Yiddish', 'eo': 'Esperanto',
              'gl': 'Galician', 'sq': 'Albanian', 'mk': 'Macedonian', 'be': 'Belarusian', 'zh-hans': 'Chinese',
              'zh-hant': 'Chinese', 'pt-br': 'Portuguese', 'te': 'Telugu', 'mr': 'Marathi', 'ml': 'Malayalam',
              'kn': 'Kannada', 'gu': 'Gujarati', 'pa': 'Punjabi', 'ne': 'Nepali', 'si': 'Sinhala', 'my': 'Burmese',
              'km': 'Khmer', 'lo': 'Lao', 'am': 'Amharic', 'so': 'Somali', 'ha': 'Hausa', 'yo': 'Yoruba'}


# unit: (shown as, quantity, size in a base unit, default unit to convert to)
UNITS = {
    'm': ('m', 'len', 1.0, 'ft'), 'km': ('km', 'len', 1000.0, 'mi'), 'cm': ('cm', 'len', 0.01, 'in'),
    'mm': ('mm', 'len', 0.001, 'in'), 'ft': ('ft', 'len', 0.3048, 'm'), 'feet': ('feet', 'len', 0.3048, 'm'),
    'foot': ('foot', 'len', 0.3048, 'm'), 'in': ('in', 'len', 0.0254, 'cm'), 'mi': ('mi', 'len', 1609.344, 'km'),
    'yd': ('yd', 'len', 0.9144, 'm'), 'nmi': ('nmi', 'len', 1852.0, 'km'), 'mile': ('mile', 'len', 1609.344, 'km'),
    'km2': ('km2', 'area', 1e6, 'sqmi'), 'sqmi': ('sq mi', 'area', 2589988.11, 'km2'), 'm2': ('m2', 'area', 1.0, 'sqft'),
    'sqft': ('sq ft', 'area', 0.09290304, 'm2'), 'ha': ('ha', 'area', 1e4, 'acre'),
    'acre': ('acres', 'area', 4046.8564224, 'ha'), 'acres': ('acres', 'area', 4046.8564224, 'ha'),
    'kg': ('kg', 'mass', 1.0, 'lb'), 'lb': ('lb', 'mass', 0.45359237, 'kg'), 'g': ('g', 'mass', 0.001, 'oz'),
    'oz': ('oz', 'mass', 0.028349523125, 'g'), 't': ('t', 'mass', 1000.0, 'ST'), 'ST': ('short tons', 'mass', 907.18474, 't'),
    'LT': ('long tons', 'mass', 1016.0469, 't'),
    'km/h': ('km/h', 'speed', 1 / 3.6, 'mph'), 'mph': ('mph', 'speed', 0.44704, 'km/h'),
    'kn': ('kn', 'speed', 0.514444, 'km/h'), 'm/s': ('m/s', 'speed', 1.0, 'ft/s'), 'ft/s': ('ft/s', 'speed', 0.3048, 'm/s'),
    'l': ('L', 'vol', 0.001, 'USgal'), 'L': ('L', 'vol', 0.001, 'USgal'), 'USgal': ('US gal', 'vol', 0.003785411784, 'L'),
    'impgal': ('imp gal', 'vol', 0.00454609, 'L'), 'm3': ('m3', 'vol', 1.0, 'cuft'), 'cuft': ('cu ft', 'vol', 0.0283168, 'm3'),
    'hp': ('hp', 'power', 745.7, 'kW'), 'kW': ('kW', 'power', 1000.0, 'hp'),
    'C': ('C', 'temp', None, 'F'), 'F': ('F', 'temp', None, 'C'), 'K': ('K', 'temp', None, 'C'),
    '\u00b0C': ('C', 'temp', None, 'F'), '\u00b0F': ('F', 'temp', None, 'C'), 'degC': ('C', 'temp', None, 'F'),
    'degF': ('F', 'temp', None, 'C'),
    'hectare': ('hectares', 'area', 1e4, 'acre'), 'sqkm': ('km2', 'area', 1e6, 'sqmi'), 'mi2': ('sq mi', 'area', 2589988.11, 'km2'),
    'MT': ('t', 'mass', 1000.0, 'ST'), 'ftin': ('ft', 'len', 0.3048, 'm'), 'stlb': ('lb', 'mass', 0.45359237, 'kg'),
    '/sqmi': ('/sq mi', 'dens', 1 / 2.58998811, '/km2'), 'PD/sqmi': ('/sq mi', 'dens', 1 / 2.58998811, '/km2'),
    '/km2': ('/km2', 'dens', 1.0, '/sqmi'), 'PD/km2': ('/km2', 'dens', 1.0, '/sqmi'),
    '/ha': ('/ha', 'dens', 100.0, '/acre'), '/acre': ('/acre', 'dens', 247.105, '/ha'),
    'ktonTNT': ('kilotons of TNT', 'energy', 4.184e12, 'TJ'), 'MtonTNT': ('megatons of TNT', 'energy', 4.184e15, 'PJ'),
    'TJ': ('TJ', 'energy', 1e12, 'ktonTNT'), 'PJ': ('PJ', 'energy', 1e15, 'MtonTNT'),
    '/mi2': ('/sq mi', 'dens', 1 / 2.58998811, '/km2'), '/sqkm': ('/km2', 'dens', 1.0, '/sqmi'),
    'PD/mi2': ('/sq mi', 'dens', 1 / 2.58998811, '/km2'), 'PD/sqkm': ('/km2', 'dens', 1.0, '/sqmi'),
    'PD/acre': ('/acre', 'dens', 247.105, '/ha'), 'PD/ha': ('/ha', 'dens', 100.0, '/acre'),
    'chain': ('ch', 'len', 20.1168, 'm'), 'ch': ('ch', 'len', 20.1168, 'm'), 'furlong': ('furlongs', 'len', 201.168, 'm'),
    'st': ('st', 'mass', 6.35029318, 'kg'), 'ly': ('ly', 'len', 9.4607304725808e15, 'pc'),
    'pc': ('pc', 'len', 3.0856775814914e16, 'ly'), 'kpc': ('kpc', 'len', 3.0856775814914e19, 'ly'),
    'Mpc': ('Mpc', 'len', 3.0856775814914e22, 'Mly'), 'Mly': ('million ly', 'len', 9.4607304725808e21, 'Mpc'),
    'kly': ('thousand ly', 'len', 9.4607304725808e18, 'kpc'), 'AU': ('AU', 'len', 1.495978707e11, 'km'),
    'au': ('AU', 'len', 1.495978707e11, 'km'),
    'meters': ('meters', 'len', 1.0, 'ft'), 'metres': ('metres', 'len', 1.0, 'ft'), 'meter': ('meter', 'len', 1.0, 'ft'),
    'metre': ('metre', 'len', 1.0, 'ft'), 'kilometers': ('kilometers', 'len', 1000.0, 'mi'),
    'kilometres': ('kilometres', 'len', 1000.0, 'mi'), 'miles': ('miles', 'len', 1609.344, 'km'),
    'inches': ('inches', 'len', 0.0254, 'cm'), 'yards': ('yards', 'len', 0.9144, 'm'),
    'Gy': ('Gy', 'dose', 1.0, 'rad'), 'rad': ('rad', 'dose', 0.01, 'Gy'), 'ML': ('ML', 'vol', 1000.0, 'acre.ft'),
    'GL': ('GL', 'vol', 1e6, 'acre.ft'), 'acre.ft': ('acre-ft', 'vol', 1233.48183754752, 'ML'),
    'acre-ft': ('acre-ft', 'vol', 1233.48183754752, 'ML'),
    # temperature differences (no offset), pressure, more volumes, power, torque, speed, horse heights, areas
    'C-change': ('C', 'dtemp', 1.0, 'F-change'), 'F-change': ('F', 'dtemp', 5 / 9, 'C-change'),
    'K-change': ('K', 'dtemp', 1.0, 'F-change'), 'C-diff': ('C', 'dtemp', 1.0, 'F-diff'),
    'F-diff': ('F', 'dtemp', 5 / 9, 'C-diff'),
    'Pa': ('Pa', 'press', 1.0, 'psi'), 'hPa': ('hPa', 'press', 100.0, 'inHg'), 'kPa': ('kPa', 'press', 1000.0, 'psi'),
    'MPa': ('MPa', 'press', 1e6, 'psi'), 'GPa': ('GPa', 'press', 1e9, 'psi'), 'mbar': ('mbar', 'press', 100.0, 'inHg'),
    'mb': ('mb', 'press', 100.0, 'inHg'), 'bar': ('bar', 'press', 1e5, 'psi'), 'inHg': ('inHg', 'press', 3386.389, 'hPa'),
    'mmHg': ('mmHg', 'press', 133.322387, 'kPa'), 'psi': ('psi', 'press', 6894.757, 'kPa'),
    'atm': ('atm', 'press', 101325.0, 'kPa'), 'Torr': ('Torr', 'press', 133.322368, 'Pa'),
    'torr': ('Torr', 'press', 133.322368, 'Pa'),
    'cuyd': ('cu yd', 'vol', 0.764554858, 'm3'), 'cuin': ('cu in', 'vol', 1.6387064e-5, 'cm3'),
    'cm3': ('cm3', 'vol', 1e-6, 'cuin'), 'cc': ('cc', 'vol', 1e-6, 'cuin'), 'km3': ('km3', 'vol', 1e9, 'cumi'),
    'cumi': ('cu mi', 'vol', 4.168181825e9, 'km3'), 'ml': ('ml', 'vol', 1e-6, 'USoz'), 'mL': ('mL', 'vol', 1e-6, 'USoz'),
    'USoz': ('US fl oz', 'vol', 2.95735295625e-5, 'ml'), 'USfloz': ('US fl oz', 'vol', 2.95735295625e-5, 'ml'),
    'impoz': ('imp fl oz', 'vol', 2.84130625e-5, 'ml'), 'bbl': ('bbl', 'vol', 0.158987294928, 'm3'),
    'USqt': ('US qt', 'vol', 0.000946352946, 'L'), 'USpt': ('US pt', 'vol', 0.000473176473, 'L'),
    'MW': ('MW', 'power', 1e6, 'hp'), 'W': ('W', 'power', 1.0, 'hp'), 'GW': ('GW', 'power', 1e9, 'hp'),
    'PS': ('PS', 'power', 735.49875, 'kW'), 'bhp': ('bhp', 'power', 745.7, 'kW'), 'shp': ('shp', 'power', 745.7, 'kW'),
    'ihp': ('ihp', 'power', 745.7, 'kW'),
    'N.m': ('N m', 'torque', 1.0, 'lbft'), 'Nm': ('N m', 'torque', 1.0, 'lbft'),
    'lbft': ('lb ft', 'torque', 1.3558179483, 'N.m'), 'lb.ft': ('lb ft', 'torque', 1.3558179483, 'N.m'),
    'lbfft': ('lbf ft', 'torque', 1.3558179483, 'N.m'), 'ftlb': ('ft lb', 'torque', 1.3558179483, 'N.m'),
    'km/s': ('km/s', 'speed', 1000.0, 'mi/s'), 'mi/s': ('mi/s', 'speed', 1609.344, 'km/s'),
    'hand': ('hands', 'len', 0.1016, 'cm'), 'sqyd': ('sq yd', 'area', 0.83612736, 'm2'),
    'sqin': ('sq in', 'area', 0.00064516, 'cm2'), 'cm2': ('cm2', 'area', 1e-4, 'sqin'),
    'mm2': ('mm2', 'area', 1e-6, 'sqin'), 'kWh': ('kWh', 'energy', 3.6e6, 'MJ'), 'MJ': ('MJ', 'energy', 1e6, 'kWh'),
    'kJ': ('kJ', 'energy', 1e3, 'kcal'), 'kcal': ('kcal', 'energy', 4184.0, 'kJ'), 'J': ('J', 'energy', 1.0, 'ftlbf'),
    'ftlbf': ('ft lbf', 'energy', 1.3558179483, 'J'), 'mg': ('mg', 'mass', 1e-6, 'gr'), 'gr': ('gr', 'mass', 6.479891e-5, 'mg'),
    'lk': ('lk', 'len', 0.201168, 'm'), 'rd': ('rd', 'len', 5.0292, 'm'), 'um': ('um', 'len', 1e-6, 'in'),
    'mm/s': ('mm/s', 'speed', 0.001, 'in/s'), 'in/s': ('in/s', 'speed', 0.0254, 'mm/s'),
}
# a compound input such as 7 ft 1 in or 11 st 4 lb: (bigger unit, smaller unit)
COMPOUND = {('ft', 'in'), ('mi', 'chain'), ('mi', 'ch'), ('mi', 'yd'), ('st', 'lb'), ('lb', 'oz'), ('yd', 'ft'),
            ('m', 'cm'), ('mi', 'ft'), ('mi', 'furlong'), ('furlong', 'yd')}
RANGE_SHOW = {'to(-)': 'to', 'and(-)': 'and', '+/-': '+/-', '–': '-', '±': '+/-'}
PREFIX_WORD = {'e3': 'thousand', 'e6': 'million', 'e9': 'billion', 'e12': 'trillion'}
RANGE_WORDS = ('-', 'to', 'and', 'or', 'x', 'by', '+/-', 'to(-)', 'and(-)', '+', '–', '&', 'to about', '±')


def _num(s):
    s = s.replace(',', '').strip()
    m = re.match(r'^(-?\d+)\+(\d+)/(\d+)$', s)  # 1+1/2
    if m:
        return int(m.group(1)) + int(m.group(2)) / int(m.group(3))
    return float(s)


def _fmt(x, like):
    """Round x to about as many significant digits as the input number had."""
    digits = len(re.sub(r'[^0-9]', '', like.split('e')[0]).lstrip('0')) or 1
    digits = max(2, min(digits, 4))
    if x == 0:
        return '0'
    mag = int(math.floor(math.log10(abs(x))))
    dec = max(0, digits - 1 - mag)
    if mag + 1 > digits:  # 3,256,847 -> 3,260,000: as many significant digits as the input had
        x = round(x, digits - 1 - mag)
    s = '%.*f' % (dec, round(x, dec))
    if '.' in s:
        s = s.rstrip('0').rstrip('.')
    if abs(x) >= 1000 and '.' not in s:
        s = '{:,}'.format(int(round(x)))
    return s


def _unit(u):
    """'e6km2' -> ('million', 'km2'); unknown units -> (None, u)."""
    m = re.match(r'^(e3|e6|e9|e12)(.+)$', u)
    word = None
    if m:
        word, u = PREFIX_WORD[m.group(1)], m.group(2)
    return word, u


def _isnum(s):
    try:
        _num(s)
        return True
    except ValueError:
        return False


def _fmt_prec(x, prec):
    """x with prec decimals; a negative prec rounds to tens, hundreds..."""
    s = '%.*f' % (prec, x) if prec >= 0 else '%d' % int(round(x, prec))
    if '.' not in s and abs(x) >= 1000:
        s = '{:,}'.format(int(s))
    return s


def convert_text(t, ctx):
    """{{convert|1.17|to|3.4|m|ft}} -> '1.17 to 3.4 m (3.8 to 11.2 ft)', {{convert|7|ft|1|in}} -> '7 ft 1 in (2.16 m)',
    {{convert|203.5|/mi2|/km2|disp=preunit|people|people}} -> '203.5 people/sq mi (78.6 people/km2)'."""
    p = [render(x.value, ctx).strip() for x in t.params if not x.showkey]
    if not p:
        return ''
    m = re.fullmatch(r'(\d[\d,.]*)\s*[-–]\s*(\d[\d,.]*)', p[0])
    if m:  # {{convert|50-100|ft|m}}: a range in one parameter
        p[0:1] = [m.group(1), '-', m.group(2)]
    nums = [p[0]]
    i = 1
    while i + 1 < len(p) and p[i] in RANGE_WORDS:
        nums += [p[i], p[i + 1]]
        i += 2
    iu = i
    unit = p[i] if i < len(p) else ''
    small = None  # the second part of a compound input such as 7 ft 1 in
    if len(nums) == 1 and i + 2 < len(p) and _isnum(p[i + 1]) and (unit, p[i + 2]) in COMPOUND:
        small = (p[i + 1], p[i + 2])
        i += 2
    j = i + 1
    target = ''
    if j < len(p) and not re.match(r'^-?\d+$', p[j]):
        target = p[j]
        j += 1
    prec = None
    if j < len(p) and re.match(r'^-?\d+$', p[j]):
        prec = int(p[j])
        j += 1
    extra = p[j:]  # the adj=mid text, or the disp=preunit labels
    targets = [x for x in re.split(r'[+ ]', target) if x]  # km+mi, "C F": several outputs, "; " between
    word, u = _unit(unit)
    adj_mode = named(t, 'adj', ctx)
    adj = adj_mode in ('on', 'mid')
    disp = named(t, 'disp', ctx)
    pre1 = (extra[0] if extra else '').strip() if disp == 'preunit' else ''
    pre2 = (extra[1] if len(extra) > 1 else pre1).strip() if disp == 'preunit' else ''
    suffix = extra[0] if adj_mode == 'mid' and extra else ''
    shown = UNITS.get(u, (u,))[0]
    if adj and len(nums) == 1:  # 28-short-ton tank, 5-acre site, 10-foot pole
        shown = {'feet': 'foot', 'inches': 'inch', 'miles': 'mile', 'yards': 'yard', 'metres': 'metre',
                 'meters': 'meter', 'kilometres': 'kilometre', 'kilometers': 'kilometer'}.get(
            shown, shown[:-1] if shown.endswith(('tons', 'acres', 'hectares', 'furlongs', 'hands')) else shown)
    nums = [RANGE_SHOW.get(x, x) for x in nums]
    nums = [re.sub(r'^(\d{4,})(?=\.\d+$|$)', lambda m: '{:,}'.format(int(m.group(1))), x) for x in nums]
    first = ' '.join(nums).replace(' - ', '-')
    first = re.sub(r'(\d)\+(\d+/\d+)', r'\1 \2', first)
    if small:
        head = '%s %s %s %s' % (first, shown, re.sub(r'(\d)\+(\d+/\d+)', r'\1 \2', small[0]),
                                UNITS.get(small[1], (small[1],))[0])
    elif shown.startswith('/'):
        head = first + (' ' + pre1 if pre1 else '') + shown  # densities: 115.6/sq mi
    else:
        label = '%s%s%s' % ((pre1 + ' ') if pre1 else '', (word + ' ') if word else '', shown)
        head = '%s %s' % (first, label)
        if adj and len(nums) == 1:  # 3 1/2-inch disk, 28-short-ton tank
            head = '%s-%s' % (first, label.replace(' ', '-'))
    if suffix:
        head += suffix if suffix.startswith('-') else ' ' + suffix.strip()
    head = head.strip()
    if disp in ('out', 'number', 'output only', 'output number only', 'number only'):
        head = ''
    src = UNITS.get(u)
    if not src or (small and small[1] not in UNITS):
        return head
    try:
        vals = [_num(p[k]) for k in range(0, iu, 2)]
    except ValueError:
        return head
    if not targets:  # the usual other unit, with the same "million": e6km2 -> e6sqmi
        targets = [unit[:len(unit) - len(u)] + src[3]]
    convs = [c for c in (_convert_one(tg, src, u, word, vals, nums, small, prec, pre2) for tg in targets) if c]
    if not convs:
        return head
    conv = '; '.join(convs)
    if not head:
        return conv
    if disp == 'flip' or named(t, 'order', ctx) == 'flip':
        return '%s (%s)' % (conv, head)
    if disp == 'or':
        return '%s or %s' % (head, conv)
    if disp in ('sqbr', 'br()'):
        return '%s [%s]' % (head, conv)
    return '%s (%s)' % (head, conv)


MULT = {None: 1, 'thousand': 1e3, 'million': 1e6, 'billion': 1e9, 'trillion': 1e12}


def _convert_one(target, src, u, word, vals, nums, small, prec, pre2):
    """One output of {{convert}}: '1.2 mi', '6 ft 0 in', '19,727 C'; None for a unit we do not know."""
    tword, tu = _unit(target)
    tu = {'\u00b0C': 'C', '\u00b0F': 'F', 'degC': 'C', 'degF': 'F'}.get(tu, tu)
    u = {'\u00b0C': 'C', '\u00b0F': 'F', 'degC': 'C', 'degF': 'F'}.get(u, u)
    compound = tu if tu in ('ftin', 'stlb', 'ydftin', 'lboz') else None
    dst = UNITS.get({'ftin': 'ft', 'ydftin': 'ft', 'stlb': 'st', 'lboz': 'lb'}.get(tu, tu))
    if not dst or src[1] != dst[1]:
        return None
    out = []
    for v, like in zip(vals, nums[0::2]):
        if src[1] == 'temp':
            c = v if u == 'C' else ((v - 32) * 5 / 9 if u == 'F' else v - 273.15)
            w = c if tu == 'C' else (c * 9 / 5 + 32 if tu == 'F' else c + 273.15)
            if prec is not None:
                out.append(_fmt_prec(w, prec))
            else:
                out.append(_fmt_prec(w, 0) if '.' not in like else _fmt(w, like))
            continue
        base = v * MULT[word] * src[2]
        if small:
            base += _num(small[0]) * UNITS[small[1]][2]
            like = like.replace('.', '') + '0'  # one digit more than the bigger unit, at least three
            like += '0' * max(0, 3 - len(like))
        if compound in ('ftin', 'ydftin'):  # 1.83 m -> 6 ft 0 in
            f, i = divmod(int(round(base / 0.0254)), 12)
            out.append('%d ft %d in' % (f, i))
            continue
        if compound in ('stlb', 'lboz'):
            big, step, name = (6.35029318, 14, ('st', 'lb')) if compound == 'stlb' else (0.45359237, 16, ('lb', 'oz'))
            a, b = divmod(int(round(base / (big / step))), step)
            out.append('%d %s %d %s' % (a, name[0], b, name[1]))
            continue
        w = base / dst[2] / MULT[tword]
        out.append(_fmt_prec(w, prec) if prec is not None else _fmt(w, like))
    seps = nums[1::2]
    conv = out[0]
    for sep, o in zip(seps, out[1:]):
        conv += (' %s ' % sep if sep not in ('-', '–') else '-') + o
    if compound:
        return conv
    if dst[0].startswith('/'):
        return conv + (' ' + pre2 if pre2 else '') + dst[0]
    return conv + ' %s%s' % ((tword + ' ') if tword else '', dst[0])


RTL_SCRIPTS = re.compile(r'[֐-ࣿיִ-﷿ﹰ-﻿฀-࿿က-႟ក-៿]')
# (Hebrew, Arabic, Syriac, Thaana; Thai, Lao, Tibetan, Myanmar, Khmer: scripts unidecode cannot make readable)


def _latin_only(s):
    """True if every letter of s is in a Latin alphabet (with accents)."""
    return all(ord(c) < 0x370 or 0x1e00 <= ord(c) < 0x1f00 or 0x2c60 <= ord(c) < 0x2c80 or 0xa720 <= ord(c) < 0xa800
               for c in s if c.isalpha())


def _latin_greek_cyrillic(s):
    """True if every letter of s is Latin, Greek or Cyrillic, which unidecode renders well."""
    return all(ord(c) < 0x530 or 0x1e00 <= ord(c) < 0x2070 or 0x2c60 <= ord(c) < 0x2c80 or 0xa720 <= ord(c) < 0xa800
               for c in s if c.isalpha())


def _letters(s):
    return re.sub(r'[^a-z]', '', unidecode(s).lower())


def lang_text(t, n, ctx):
    """{{lang|fr|text}}, {{langx|akk|text|translit|translation}}, {{lang-de|text}}."""
    k = 1 if n.startswith('lang-') and n != 'lang-for' else 2
    if n in ('transliteration', 'transl'):
        k = 3 if t.has('3') else 2
    text = ptxt(t, k, ctx)
    translit = named(t, 'translit', ctx) or named(t, 'tr', ctx)
    translation = named(t, 'lit', ctx) or named(t, 'translation', ctx)
    if n in ('langx', 'lang-x') or n.startswith('lang-'):
        translit = translit or ptxt(t, k + 1, ctx)
        translation = translation or ptxt(t, k + 2, ctx)
    if n == 'lang-for':  # {{lang-for|de|German name|English name}}
        translit, translation = '', translation or ptxt(t, 3, ctx)
    if translit and not _latin_only(drop_han(text)):
        text = translit  # Greek, Bengali...: the given transliteration is better than unidecode's
    elif RTL_SCRIPTS.search(text) or not re.search(r'[A-Za-zÀ-ɏͰ-ϿЀ-ӿ]', unidecode(text)):
        text = translit  # scripts that unidecode cannot make readable: use the transliteration
    elif translit and _letters(text) == _letters(translit):
        text = translit  # колхоз / kolkhóz: the same word twice
    elif translit and text != translit:
        text = '%s, %s' % (text, translit)
    translation = translation.strip('"\'‘’“” ')
    if translation:
        text = ("%s '%s'" % (text, translation)).strip()
    return text


def cite_text(t, ctx):
    """A citation template outside <ref> (e.g. a "Works" list): 'Title (Year). Publisher.'"""
    title = named(t, 'title', ctx) or named(t, 'chapter', ctx)
    if not title:
        return ''
    who = named(t, 'author', ctx) or ' '.join(x for x in (named(t, 'first', ctx), named(t, 'last', ctx)) if x)
    year = named(t, 'year', ctx) or named(t, 'date', ctx)
    where = (named(t, 'publisher', ctx) or named(t, 'journal', ctx) or named(t, 'website', ctx) or
             named(t, 'work', ctx) or named(t, 'newspaper', ctx) or named(t, 'magazine', ctx))
    s = title + (' (%s)' % year if year else '') + '.'
    if who and n_words(who) <= 12:
        s = who + ', ' + s
    if where:
        s += ' ' + where + '.'
    return s


def n_words(s):
    return len(s.split())


GREEK_NAMES = {'alpha', 'beta', 'gamma', 'delta', 'epsilon', 'varepsilon', 'zeta', 'eta', 'theta', 'vartheta', 'iota',
               'kappa', 'lambda', 'mu', 'nu', 'xi', 'pi', 'varpi', 'rho', 'varrho', 'sigma', 'varsigma', 'tau',
               'upsilon', 'phi', 'varphi', 'chi', 'psi', 'omega', 'Gamma', 'Delta', 'Theta', 'Lambda', 'Xi', 'Pi',
               'Sigma', 'Upsilon', 'Phi', 'Psi', 'Omega'}
LATEX_WORDS = {
    'forall': 'for all ', 'exists': 'exists ', 'in': ' in ', 'notin': ' not in ', 'subset': ' subset of ',
    'subseteq': ' subset of ', 'supset': ' superset of ', 'cup': ' union ', 'cap': ' intersect ',
    'emptyset': 'empty set', 'varnothing': 'empty set', 'wedge': ' and ', 'land': ' and ', 'vee': ' or ',
    'lor': ' or ', 'neg': 'not ', 'lnot': 'not ', 'Rightarrow': ' => ', 'implies': ' => ', 'Leftarrow': ' <= ',
    'Leftrightarrow': ' <=> ', 'iff': ' <=> ', 'rightarrow': ' -> ', 'to': ' -> ', 'leftarrow': ' <- ',
    'mapsto': ' -> ', 'leftrightarrow': ' <-> ', 'longrightarrow': ' -> ', 'le': ' <= ', 'leq': ' <= ',
    'ge': ' >= ', 'geq': ' >= ', 'neq': ' != ', 'ne': ' != ', 'approx': ' ~ ', 'sim': ' ~ ', 'simeq': ' ~ ',
    'equiv': ' == ', 'propto': ' ~ ', 'll': ' << ', 'gg': ' >> ', 'cdot': ' * ', 'times': ' x ', 'div': ' / ',
    'pm': ' +/- ', 'mp': ' -/+ ', 'ast': '*', 'star': '*', 'infty': 'infinity', 'partial': 'd', 'nabla': 'nabla ',
    'sum': 'sum ', 'prod': 'product ', 'int': 'integral ', 'iint': 'integral ', 'oint': 'integral ', 'lim': 'lim ',
    'log': 'log ', 'ln': 'ln ', 'exp': 'exp ', 'sin': 'sin ', 'cos': 'cos ', 'tan': 'tan ', 'max': 'max ',
    'min': 'min ', 'det': 'det ', 'gcd': 'gcd ', 'sup': 'sup ', 'inf': 'inf ', 'ldots': '...', 'cdots': '...',
    'dots': '...', 'vdots': '...', 'ddots': '...', 'langle': '<', 'rangle': '>', 'lvert': '|', 'rvert': '|',
    'vert': '|', 'lVert': '||', 'rVert': '||', 'Vert': '||', 'mid': ' | ', 'circ': ' o ', 'degree': ' degrees',
    'prime': "'", 'hbar': 'hbar','ell': 'l', 'quad': ' ', 'qquad': ' ', 'displaystyle': '', 'textstyle': '',
    'left': '', 'right': '', 'big': '', 'Big': '', 'bigg': '', 'Bigg': '', 'bigl': '', 'bigr': '', 'Bigl': '',
    'Bigr': '', 'limits': '', 'nolimits': '', 'not': 'not ', 'perp': ' perpendicular to ', 'parallel': ' || ',
    'R': 'R', 'N': 'N', 'Z': 'Z', 'Q': 'Q', 'C': 'C', 'cdotp': ' . ', 'colon': ':', 'mathrm': '', 'operatorname': '',
    'angle': 'angle ', 'triangle': 'triangle ', 'therefore': ' therefore ', 'cong': ' congruent to ',
}
LATEX_KEEP = (r'mathrm|text|textrm|textit|textbf|mathbf|mathit|mathsf|mathtt|operatorname|boldsymbol|mathcal|'
              r'mathbb|mathfrak|vec|overrightarrow|hat|bar|overline|tilde|dot|ddot|widehat|widetilde|mbox|rm|it|bf|'
              r'underline|mathrlap|textsf|texttt|emph|ce')


def _greek(name):
    """varphi -> phi, vartheta -> theta: the variant letter shapes have the same name."""
    return name[3:] if name.startswith('var') and name[3:] in GREEK_NAMES else name


def _grp(x):
    x = x.strip()
    return x if re.match(r'^[\w.\x00]+$', x) else '(' + x + ')'


def _latex_word(m):
    """\\pi -> pi, \\sin -> sin, wrapped in \\x00 so latex_text can keep it apart from letters next to it."""
    name = m.group(1)
    w = LATEX_WORDS.get(name, _greek(name) if name in GREEK_NAMES else '\\' + name)
    return '\x00' + w + '\x00' if w and not w.startswith('\\') else w


def latex_text(s):
    """Simple LaTeX (<math>) as readable ASCII; anything harder becomes '[formula]'."""
    s = re.sub(r'\\([,;:! ])', ' ', s).strip()
    if not s:
        return ''
    if '\\begin' in s:
        return '[formula]'
    s = re.sub(r'\^\s*\{?\s*\\circ\s*\}?', ' degrees', s)  # 90^\circ -> 90 degrees
    s = re.sub(r'\\(?:overline|bar)\s*\{([^{}]*)\}', lambda m: _grp(m.group(1)) + '-bar', s)
    s = re.sub(r'\\(?:hat|widehat)\s*\{([^{}]*)\}', lambda m: _grp(m.group(1)) + '-hat', s)
    s = re.sub(r'\\(?:%s)\s+(\w)' % LATEX_KEEP, r'\1', s)  # \mathbf e
    for _ in range(6):  # innermost braces first: R_{in} inside \frac{R_f}{R_{in}}
        s2 = re.sub(r'_\{([^{}]*)\}', lambda m: '_' + _grp(m.group(1)), s)
        s2 = re.sub(r'\^\{([^{}]*)\}', lambda m: '^' + _grp(m.group(1)), s2)
        s2 = re.sub(r'\{([^{}]*)\\over([^{}]*)\}', lambda m: '%s/%s' % (_grp(m.group(1)), _grp(m.group(2))), s2)
        s2 = re.sub(r'\\(?:%s)\s*\{([^{}]*)\}' % LATEX_KEEP, r'\1', s2)
        s2 = re.sub(r'\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}', lambda m: '%s/%s' % (_grp(m.group(1)), _grp(m.group(2))), s2)
        s2 = re.sub(r'\\sqrt\s*\[([^\]]*)\]\s*\{([^{}]*)\}', r'root\1(\2)', s2)
        s2 = re.sub(r'\\sqrt\s*\{([^{}]*)\}', r'sqrt(\1)', s2)
        if s2 == s:
            break
        s = s2
    s = (s.replace('\\{', '(').replace('\\}', ')').replace('\\%', '%').replace('\\$', '$').replace('\\&', '&')
         .replace('\\#', '#').replace('\\_', '_').replace('\\|', '||').replace('\\\\', '; '))
    s = re.sub(r'\\([,;:! ])', ' ', s)
    s = re.sub(r'\\([A-Za-z]+)', _latex_word, s)
    s = re.sub(r'\^\{([^{}]*)\}', lambda m: '^' + _grp(m.group(1)), s)
    s = re.sub(r'_\{([^{}]*)\}', lambda m: '_' + _grp(m.group(1)), s)
    s = s.replace('{', '').replace('}', '').replace('&', ' ')
    s = re.sub(r'(?<=[A-Za-z0-9])\x00+(?=[A-Za-z0-9])', ' ', s).replace('\x00', '')  # e^{i\pi} -> e^(i pi)
    s = re.sub(r'\s+', ' ', s).strip()
    s = re.sub(r'\s+([_^])', r'\1', s)  # log _2 -> log_2
    if '\\' in s or len(s) > 160:
        return '[formula]'
    return s


def coord_text(t, ctx):
    """Inline {{coord}} as "19.25 N, 166.53 E"; the title-line coordinate (display=title) is dropped."""
    if 'inline' not in named(t, 'display', ctx).lower() and named(t, 'display', ctx):
        return ''
    vals = []
    for p in t.params:
        if p.showkey:
            continue
        vals.append(render(p.value, ctx).strip())
    nums, out = [], []
    for v in vals:
        if v.upper() in ('N', 'S', 'E', 'W'):
            if not nums:
                return ''
            x = sum(float(a) / 60 ** i for i, a in enumerate(nums[:3]))
            out.append('%.2f %s' % (x, v.upper()))
            nums = []
        else:
            try:
                float(v)
            except ValueError:
                break  # "dim:", "type:" and the like
            nums.append(v)
    if not out and len(nums) >= 2:  # decimal form: {{coord|43.65|-79.38}}
        lat, lon = float(nums[0]), float(nums[1])
        out = ['%.2f %s' % (abs(lat), 'N' if lat >= 0 else 'S'), '%.2f %s' % (abs(lon), 'E' if lon >= 0 else 'W')]
    return ', '.join(out[:2])


GEO_START = {'ediacaran': '635', 'cambrian': '538.8', 'ordovician': '485.4', 'silurian': '443.8', 'devonian': '419.2',
             'carboniferous': '358.9', 'permian': '298.9', 'triassic': '251.9', 'jurassic': '201.4',
             'cretaceous': '145', 'paleogene': '66', 'neogene': '23.03', 'quaternary': '2.58', 'paleocene': '66',
             'eocene': '56', 'oligocene': '33.9', 'miocene': '23.03', 'pliocene': '5.333', 'pleistocene': '2.58'}
DUMP_DATE = datetime.date(2026, 11, 1)
AFL_CLUBS = {'afl car': 'Carlton', 'afl gee': 'Geelong', 'afl mel': 'Melbourne', 'afl ess': 'Essendon',
             'afl sm': 'South Melbourne', 'afl col': 'Collingwood', 'afl ric': 'Richmond', 'afl haw': 'Hawthorn',
             'afl fit': 'Fitzroy', 'afl foo': 'Footscray', 'afl stk': 'St Kilda', 'afl nm': 'North Melbourne',
             'afl uni': 'University', 'afl wb': 'Western Bulldogs', 'afl syd': 'Sydney', 'afl wc': 'West Coast',
             'afl ade': 'Adelaide', 'afl bl': 'Brisbane Lions', 'afl fre': 'Fremantle', 'afl pa': 'Port Adelaide',
             'afl gc': 'Gold Coast', 'afl gws': 'Greater Western Sydney', 'afl bri': 'Brisbane Bears',
             'afl kan': 'Kangaroos', 'afl bb': 'Brisbane Bears'}
MAINT_TEXT = {'clarify', 'vague', 'dubious', 'citation needed', 'cn', 'fact', 'failed verification', 'who', 'when',
              'which', 'according to whom', 'by whom', 'peacock inline', 'weasel inline', 'buzz', 'pov statement',
              'disputed inline', 'definition needed', 'examples', 'specify', 'elucidate', 'clarification needed',
              'unbalanced opinion', 'or', 'original research inline', 'neologism inline', 'tone inline',
              'inconsistent', 'update inline', 'verify source', 'verification needed', 'better source needed',
              'disputed', 'contradictory inline', 'ambiguous', 'huh', 'technical inline', 'expand inline'}
TABLE_TEMPLATES = {'election box begin', 'election box begin no change', 'election box begin no party',
                   'tracklist', 'track listing', 'football box', 'footballbox', 'football box collapsible',
                   'basketballbox', 'certification table top', 'album ratings', 'music ratings', 'video game reviews',
                   'singles table', 'awards table', 'chart top', 'album chart', 'single chart', 'sports table'}  # "now" for ages without an end date
AGE_TEMPLATES = {'age in years and days', 'age in years, months and days', 'age in years and months',
                 'age in days', 'age in years', 'age', 'ayd', 'age in years and days nts', 'age in years, days'}
KILL_TEMPLATES = {'slovak municipality', 'covid-19 data/text', 'covid-19 data/date', 'american transit ridership',
                  'wikidata', 'wdib', 'current population', 'data population', 'english cerem counties',
                  'welsh principal areas', 'scottish council areas', 'physconst', 'f1stat', 'latest f1gp',
                  'f1 stats', 'cricketstat'}
MEDALS = {'gold1': 'Gold', 'silver2': 'Silver', 'bronze3': 'Bronze', 'gold medal': 'Gold', 'silver medal': 'Silver',
          'bronze medal': 'Bronze', 'gold medal icon': 'Gold', 'silver medal icon': 'Silver',
          'bronze medal icon': 'Bronze'}
CURRENCY_MORE = {'nok': 'NOK ', 'sek': 'SEK ', 'dkk': 'DKK ', 'isk': 'ISK ', 'krw': 'KRW ', 'rub': 'RUB ',
                 'brl': 'R$', 'mxn': 'MX$', 'zar': 'R', 'pln': 'PLN ', 'czk': 'CZK ', 'huf': 'HUF ', 'thb': 'THB ',
                 'myr': 'RM', 'idr': 'Rp ', 'pkr': 'Rs ', 'bdt': 'Tk ', 'lkr': 'Rs ', 'npr': 'Rs ', 'egp': 'EGP ',
                 'ngn': 'NGN ', 'kes': 'KSh ', 'ils': 'ILS ', 'sar': 'SAR ', 'aed': 'AED ', 'twd': 'NT$', 'uah': 'UAH ',
                 'ron': 'RON ', 'bgn': 'BGN ', 'clp': 'CLP ', 'vnd': 'VND ', 'hrk': 'HRK ', 'aud': 'A$', 'cad': 'C$',
                 'nzd': 'NZ$', 'hkd': 'HK$', 'sgd': 'S$', 'chf': 'CHF ', 'a$': 'A$', 'nz$': 'NZ$', 'ca$': 'C$',
                 'hk$': 'HK$', 'r$': 'R$', 'nt$': 'NT$', 'rs': 'Rs ', 'inrconvert': 'Rs ',
                 'php': 'PHP ', 'philippine peso': 'PHP ', '\u20b1': 'PHP ', 'yuan': 'CNY ', 'renminbi': 'CNY ',
                 'try': 'TRY ', 'irr': 'IRR '}
MONEY_WORDS = {'k': 'thousand', 'm': 'million', 'b': 'billion', 't': 'trillion', 'l': 'lakh', 'c': 'crore',
               'cr': 'crore', 'lc': 'lakh crore', 'bn': 'billion', 'mn': 'million'}


def money_text(t, n, ctx):
    """{{NOK|1.6 million}} -> NOK 1.6 million, {{AUD}}720,000 -> A$720,000, {{INRConvert|17000}} -> Rs 17,000,
    {{KRWConvert|11|b}} -> KRW 11 billion. None if n is not a currency template."""
    m = re.match(r'^([a-z]{3})convert$', n)
    if m:
        code = m.group(1)
        prefix = CURRENCY_MORE.get(code) or CURRENCY_PREFIX.get(code) or code.upper() + ' '
        amount = ptxt(t, 1, ctx)
        if re.fullmatch(r'\d{4,}', amount):
            amount = '{:,}'.format(int(amount))
        word = MONEY_WORDS.get(ptxt(t, 2, ctx).lower(), '')
        return (prefix + amount + (' ' + word if word else '')) if amount else ''
    if n not in CURRENCY_MORE:
        return None
    vals = [p for p in t.params if not p.showkey]
    if not vals:
        return CURRENCY_MORE[n] if str(t.name).strip()[:1].isupper() else None
    amount = render(vals[0].value, ctx).strip()
    return CURRENCY_MORE[n] + amount if re.match(r'^[\d.,]', amount) else None


def height_text(t, ctx):
    """{{height|ft=6|in=4}} -> 6 ft 4 in (1.93 m); {{height|m=1.85}} -> 1.85 m (6 ft 1 in)."""
    m, cm, ft, inch = (named(t, k, ctx) for k in ('m', 'cm', 'ft', 'in'))
    try:
        if ft or inch:
            metres = (float(ft or 0) * 12 + float(inch or 0)) * 0.0254
            s = ' '.join(x for x in ('%s ft' % ft if ft else '', '%s in' % inch if inch else '') if x)
            return '%s (%.2f m)' % (s, metres)
        if m or cm:
            metres = float(m) if m else float(cm) / 100
            f, i = divmod(int(round(metres / 0.0254)), 12)
            return '%s (%d ft %d in)' % ('%s m' % m if m else '%s cm' % cm, f, i)
    except ValueError:
        pass
    return ''


def _add_months(d, k):
    y, m = divmod(d.month - 1 + k, 12)
    y, m = d.year + y, m + 1
    leap = y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)
    return datetime.date(y, m, min(d.day, [31, 29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]))


def age_text(t, n, ctx):
    """{{age in years and days|2004|09|13|2024|01|24}} -> 19 years, 133 days; {{age|1950|1|1|2000|1|1}} -> 49."""
    p = [ptxt(t, i, ctx) for i in range(1, 7)]
    try:
        a = datetime.date(int(p[0]), int(p[1] or 1), int(p[2] or 1))
        b = datetime.date(int(p[3]), int(p[4] or 1), int(p[5] or 1)) if p[3] else DUMP_DATE
    except ValueError:
        return ''
    if b < a:
        return ''

    def plural(k, w):
        return '%d %s%s' % (k, w, '' if k == 1 else 's')
    if n == 'age in days':
        return plural((b - a).days, 'day')
    years = 0
    while _add_months(a, 12 * (years + 1)) <= b:
        years += 1
    if n in ('age', 'age in years'):
        return str(years)
    last = _add_months(a, 12 * years)
    if 'months' in n:
        months = 0
        while _add_months(last, months + 1) <= b:
            months += 1
        if n == 'age in years and months':
            return '%s, %s' % (plural(years, 'year'), plural(months, 'month'))
        return '%s, %s, %s' % (plural(years, 'year'), plural(months, 'month'),
                               plural((b - _add_months(last, months)).days, 'day'))
    return '%s, %s' % (plural(years, 'year'), plural((b - last).days, 'day'))


TICKERS = {x.lower(): x for x in (
    'NYSE', 'NASDAQ', 'NYSE American', 'NYSE Arca', 'AMEX', 'OTC Pink', 'OTCQX', 'OTCQB', 'LSE', 'AIM', 'TSX',
    'TSXV', 'TSX-V', 'ASX', 'NZX', 'TYO', 'TSE', 'HKEX', 'SEHK', 'SSE', 'SZSE', 'BSE', 'NSE', 'BMV', 'BOVESPA', 'B3',
    'BCBA', 'BVL', 'KRX', 'KOSDAQ', 'TWSE', 'TPEx', 'SGX', 'IDX', 'PSE', 'MYX', 'Euronext', 'Euronext Paris',
    'Euronext Amsterdam', 'Euronext Brussels', 'FWB', 'Xetra', 'SIX', 'OMX', 'WSE', 'BIST', 'MOEX', 'TASE', 'JSE',
    'EGX', 'Tadawul', 'DFM', 'ADX', 'QE', 'PSX', 'DSE', 'BVB', 'LuxSE', 'ISE', 'BME', 'BIT', 'Nasdaq',
    'Nasdaq Stockholm', 'Nasdaq Helsinki', 'Nasdaq Copenhagen', 'Nasdaq Nordic', 'Oslo Bors', 'OSE', 'NEO', 'CSE')}
TICKERS['nasdaq'] = 'Nasdaq'
SEASON_YEAR = {'by', 'mlby', 'npby', 'nfly', 'kboy', 'cpbly', 'aly', 'nly', 'mlsy', 'wnbay', 'cfly', 'afly',
               'baseball year', 'mlb year', 'nfl year', 'mlb season', 'baseball season'}
SUITS = {'clubs': 'clubs', 'club': 'clubs', 'diams': 'diamonds',  # not {{Diamonds}}: a navbox on gemstone articles
         'hearts': 'hearts', 'heart': 'hearts', 'spades': 'spades', 'spade': 'spades'}
IPAC_WORDS = {'lang', 'local', 'pron', 'pronunciation', 'also', 'uk', 'us', 'ca', 'au', 'nz', 'ie', 'za', 'in', 'ipa',
              'audio', 'english', 'american', 'british', 'australian', 'or', 'and', 'usually', 'sometimes', 'often'}


def harv_text(t, ctx):
    """{{harvtxt|Ariew|Garber|1989|p=12}} -> Ariew & Garber (1989, p. 12): a citation named in the text."""
    vals = [x for x in (_strip(render(p.value, ctx)) for p in t.params if not p.showkey) if x]
    year = vals.pop() if vals and re.fullmatch(r'(?:c\. ?)?\d{3,4}[a-z]?|n\.d\.|nd|forthcoming', vals[-1]) else ''
    if not vals:
        return ''
    who = (vals[0] if len(vals) == 1 else '%s & %s' % tuple(vals[:2]) if len(vals) == 2 else
           '%s, %s & %s' % tuple(vals[:3]) if len(vals) == 3 else vals[0] + ' et al.')
    page = named(t, 'p', ctx) or named(t, 'page', ctx)
    pages = named(t, 'pp', ctx) or named(t, 'pages', ctx)
    where = ('p. ' + page) if page else ('pp. ' + pages) if pages else named(t, 'loc', ctx)
    inner = ', '.join(x for x in (year, where) if x)
    return who + (' (%s)' % inner if inner else '')


def ipac_text(t, ctx):
    """{{IPAc-en|ˈ|r|iː|oʊ}} -> /ˈriːoʊ/ (only used after "pronounced")."""
    parts = []
    for p in t.params:
        if p.showkey:
            continue
        v = _strip(render(p.value, ctx))
        if v.lower().rstrip(':') in IPAC_WORDS:
            continue
        parts.append(v)
    s = ''.join(parts).replace('_', ' ').strip()
    return '/%s/' % s if s else ''


def tpl_more(t, n, ctx):
    """Templates that carry words or numbers inside running prose (found by auditing the output)."""
    if n in SHIP_PREFIXES:  # {{USS|Comfort|AH-6}} -> USS Comfort (AH-6)
        name, hull = ptxt(t, 1, ctx), ptxt(t, 2, ctx)
        s = '%s %s' % (SHIP_PREFIXES[n], name) if name else SHIP_PREFIXES[n]
        return s + (' (%s)' % hull if hull and len(hull) <= 12 else '')
    if n == 'height':
        return height_text(t, ctx)
    if n in AGE_TEMPLATES:
        return age_text(t, n, ctx)
    if n in KILL_TEMPLATES:
        return KILL
    if n in MEDALS:  # "** {{bronze3}} Muaythai at the 2017 World Games" -> "Bronze: Muaythai at..."
        return MEDALS[n] + ':'
    money = money_text(t, n, ctx)
    if money is not None:
        return money
    if n.endswith(' link') and (t.has('team') or t.has('title')):  # {{cfb link|year=1967|team=...|title=...}}
        return named(t, 'title', ctx) or named(t, 'team', ctx)
    if n in ('stl', 'stlink', 'station link', 'stationlink'):  # {{stl|GZM|Sanyuanli}} -> Sanyuanli
        return ptxt(t, 2, ctx) or ptxt(t, 1, ctx)
    if n in ('ma', 'mya'):  # {{Ma|580}}, {{Ma|Paleogene}} (the start of the period)
        v, w = (GEO_START.get(x.lower(), x) for x in (ptxt(t, 1, ctx), ptxt(t, 2, ctx)))
        if not _isnum(v):
            return ''
        return ('%s-%s' % (v, w) if _isnum(w) else v) + ' million years ago'  # {{Ma|Jurassic|Paleogene}}
    if n in ('f1', 'f1 year', 'indycar year', 'motogp year'):
        return ptxt(t, 1, ctx)
    if n in ('closed-closed', 'open-open', 'closed-open', 'open-closed'):  # intervals: [a, b), (a, b]...
        a, b = n.split('-')
        return ('[' if a == 'closed' else '(') + ptxt(t, 1, ctx) + (']' if b == 'closed' else ')')
    if n in ('in lang', 'in language'):  # {{in lang|zh}} -> (in Chinese)
        names = [LANG_NAMES.get(render(p.value, ctx).strip().lower()) for p in t.params if not p.showkey]
        return '(in %s)' % ' and '.join(names) if names and all(names) else ''
    if n in ('bra-ket', 'braket', 'bra', 'ket'):
        vals = [render(p.value, ctx).strip() for p in t.params if not p.showkey]
        if n == 'braket' and vals and vals[0] in ('bra', 'ket', 'bra-ket'):
            n, vals = vals[0], vals[1:]
        vals += ['', '']
        return {'bra': '<%s|' % vals[0], 'ket': '|%s>' % vals[0]}.get(n, '<%s|%s>' % (vals[0], vals[1]))
    if n in ('qref', 'cite quran', 'quran', 'quran-usc', 'quranref'):  # {{qref|3|81}} -> Quran 3:81
        a, b = ptxt(t, 1, ctx), ptxt(t, 2, ctx)
        return 'Quran %s:%s' % (a, b) if b else 'Quran ' + a
    if n in ('airport codes', 'airport code'):  # {{Airport codes|TRU|EGHY}} -> (IATA: TRU, ICAO: EGHY)
        parts = ['%s: %s' % (k, v) for k, v in (('IATA', ptxt(t, 1, ctx)), ('ICAO', ptxt(t, 2, ctx))) if v]
        return '(%s)' % ', '.join(parts) if parts else ''
    if n in ('whyte', 'uic', 'aar', 'rtgs', 'ala-lc', 'alalc', 'iast', 'iso 15919', 'bgn/pcgn', 'mlcts', 'wylie',
             'thai rtgs', 'ipa-th'):  # romanizations: {{RTGS|motoesai rap chang}}
        return ptxt(t, 1, ctx) if n != 'ipa-th' else ''
    if n in ('f/', 'f-number'):
        return 'f/' + ptxt(t, 1, ctx)
    if n in ('issn', 'issn link', 'eissn'):
        return 'ISSN ' + ptxt(t, 1, ctx)
    if n in ('unichar', 'unicode char', 'uchar'):  # {{unichar|33A5|Square M Cubed}}
        code, label = ptxt(t, 1, ctx).upper(), ptxt(t, 2, ctx)
        return ('U+' + code + (' ' + label.upper() if label else '')) if code else ''
    if n in ('voiced by', 'voiced by2', 'voiced by3', 'voiceby'):
        s = ptxt(t, 1, ctx)
        return 'Voiced by: ' + s if s else ''
    if n in ('irish place name', 'irish place-name', 'irish derived place name'):
        a, b = ptxt(t, 1, ctx), ptxt(t, 2, ctx)  # Irish: Cnoc Aine, meaning 'hill of Aine'
        label = 'from Irish' if 'derived' in n else 'Irish:'
        return ('%s %s' % (label, a) + (", meaning '%s'" % b if b else '')) if a else ''
    if n in ('annotated link', 'annotated link2', 'iii', 'ill2', 'rut', 'rugby union team'):
        return ptxt(t, 1, ctx)  # {{III|Tampolli|IT}}, {{Rut|Chiefs}}
    if n in ('f1gp', 'f1 gp', 'gp'):  # {{F1GP|2015|Australian}} -> 2015 Australian Grand Prix
        a, b = ptxt(t, 1, ctx), ptxt(t, 2, ctx)
        return ('%s %s Grand Prix' % (a, b)).strip() if b else ''
    if n in ('grt', 'nrt', 'dwt', 'brt', 'grt2', 'tons burthen', 'bm'):  # {{GRT|11,155}} -> 11,155 GRT
        v = ptxt(t, 1, ctx)
        return ('%s %s' % (v, {'grt2': 'GRT', 'tons burthen': 'tons burthen', 'bm': 'tons burthen'}.get(n, n.upper()))
                if v else '')
    if n in ('tag', 'tag2', 'xtag'):  # {{tag|section|o}} -> <section>
        name, kind = ptxt(t, 1, ctx), ptxt(t, 2, ctx) or 'p'
        return {'o': '<%s>', 'c': '</%s>', 's': '<%s />', 'e': '<%s />'}.get(kind, '<%s>...</%s>') % (
            (name,) if kind in ('o', 'c', 's', 'e') else (name, name)) if name else ''
    if n in AFL_CLUBS:  # {{AFL Car}} -> Carlton
        return AFL_CLUBS[n]
    if n in ('aflw', 'afl', 'vfl', 'vflw'):  # {{AFLW|Ade}} -> Adelaide
        code = ptxt(t, 1, ctx).lower()
        return 'Brisbane' if n == 'aflw' and code == 'bri' else AFL_CLUBS.get('afl ' + code, '')
    if n in ('airreg', 'air reg', 'aircraft registration'):  # {{Airreg|N|739PA}} -> N739PA, {{Airreg|G|ABCD}} -> G-ABCD
        a, b = ptxt(t, 1, ctx), ptxt(t, 2, ctx)
        return (a + b if a in ('N', 'HL', 'JA', 'UR', 'JU') else '%s-%s' % (a, b)) if b else a
    if n == 'rotten tomatoes prose':  # {{Rotten Tomatoes prose|13|3.6|8}}
        pct, avg, num = ptxt(t, 1, ctx), ptxt(t, 2, ctx), ptxt(t, 3, ctx)
        if not pct:
            return ''
        s = "On Rotten Tomatoes, %s%% of %s critics' reviews are positive" % (pct, num or 'the')
        return s + (', with an average rating of %s/10.' % avg if avg else '.')
    if n == 'metacritic film prose':  # {{Metacritic film prose|57|20|mixed or average}}
        score, num, word = ptxt(t, 1, ctx), ptxt(t, 2, ctx), ptxt(t, 3, ctx)
        return ('On Metacritic, the film has a weighted average score of %s out of 100 based on %s critics%s.' % (
            score, num, ', indicating "%s" reviews' % word if word else '')) if score else ''
    if n in MAINT_TEXT and t.has('text'):  # {{clarify|text=altruism|reason=...}}: keep the words it marks
        return named(t, 'text', ctx)
    if n == 'flagg':  # {{flagg|unc|Dutch East India Company|link=...}}
        return named(t, 'name', ctx) or ptxt(t, 2, ctx)
    if n.startswith('formatnum:'):  # parser function around a value or template
        return render(t.name, ctx).split(':', 1)[1].strip()
    if n.startswith('#expr:'):
        e = render(t.name, ctx).split(':', 1)[1].replace('−', '-').replace(',', '').strip()
        if re.match(r'^[\d\s.+\-*/()]{1,60}$', e) and re.search(r'\d', e):
            try:
                v = eval(e, {'__builtins__': {}}, {})  # digits and operators only, checked above
                return str(int(v)) if float(v).is_integer() else '%.3g' % v
            except Exception:
                return ''
        return ''
    if n == 'percentage':  # {{percentage|part|whole|decimals}}
        try:
            d = int(ptxt(t, 3, ctx) or 0)
            return '%.*f%%' % (d, _num(ptxt(t, 1, ctx)) / _num(ptxt(t, 2, ctx)) * 100)
        except (ValueError, ZeroDivisionError):
            return ''
    if n in ('nts', 'number table sorting', 'ntsdisp'):  # {{nts|2124}} -> 2,124
        v = ptxt(t, 1, ctx)
        try:
            x = _num(v)
            return '{:,}'.format(int(x)) if x == int(x) and abs(x) >= 1000 else v
        except ValueError:
            return v
    if n.endswith(' span') and n != 'lang span':  # {{clarify span|text=...}}, {{cn span|...}}: keep the text
        return named(t, 'text', ctx) or ptxt(t, 1, ctx)
    if n.endswith('gloss') or n in ('gli', 'glossary link', 'glossary link internal', 'glossary-link'):
        return ptxt(t, 2, ctx) or ptxt(t, 1, ctx)  # {{botanygloss|terminal}}
    if re.match(r'^[a-z]{2,3}city$', n) or n in ('nycs', 'nycs br', 'nycs bar', 'au', 'botanical author'):
        return ptxt(t, 2, ctx) if n.endswith('city') and ptxt(t, 2, ctx) else ptxt(t, 1, ctx)
    if n.endswith(' year') and not n.startswith('about') and re.match(r'^\d{4}$', ptxt(t, 1, ctx)):
        # {{baseball year|2012}}; {{About year|1984|the novel|...}} is the hatnote at the top of year articles
        return ptxt(t, 2, ctx) or ptxt(t, 1, ctx)
    if n == 'censusau':
        return ptxt(t, 1, ctx) + ' census'
    if n == 'ra':  # right ascension
        parts = [ptxt(t, i, ctx) for i in (1, 2, 3)]
        return ' '.join(v + u for v, u in zip(parts, ('h', 'm', 's')) if v)
    if n == 'dec':  # declination
        d, m, s = ptxt(t, 1, ctx), ptxt(t, 2, ctx), ptxt(t, 3, ctx)
        return ' '.join(x for x in (d + ' degrees' if d else '', m + "'" if m else '', s + '"' if s else '') if x)
    if n == 'circle of latitude':
        return {'polar': '66 degrees 33\' 50"', 'tropic': '23 degrees 26\' 10"',
                'tropical': '23 degrees 26\' 10"'}.get(ptxt(t, 1, ctx).lower(), '')
    if n in ('excerpt', 'transclude lead excerpt', 'transcluded section', 'excerpt slideshow', 'transclude excerpt'):
        title = ptxt(t, 1, ctx).split('#')[0].strip()
        return '\nSee the article %s.\n' % title if title else ''
    if n in ('numblk', 'numbered block'):  # {{NumBlk|:|<math>...</math>|{{EquationRef|1}}}}
        return '\n%s %s\n' % (ptxt(t, 2, ctx).strip(), ptxt(t, 3, ctx))
    if n in ('equationref', 'equation ref', 'equationnote', 'equation note', 'eqnref', 'eqref'):
        return '(%s)' % ptxt(t, 1, ctx)
    if n == 'cards':  # {{cards|kc|jc|9c}} -> Kc Jc 9c
        cards = [render(p.value, ctx).strip() for p in t.params if not p.showkey]
        return ' '.join(c[:-1].upper() + c[-1:].lower() for c in cards if len(c) >= 2)
    if n in ('jct', 'jcon', 'roadlink'):  # {{jct|state=IN|NH|333B}} -> NH 333B
        vals = [render(p.value, ctx).strip() for p in t.params if not p.showkey]
        pairs = [' '.join(vals[i:i + 2]) for i in range(0, len(vals) - 1, 2)]
        return ' / '.join(pairs) if pairs else ' '.join(vals)
    if n in ('interlanguage link multi', 'ill-wd', 'interlanguage link wikidata'):
        return named(t, 'lt', ctx) or ptxt(t, 1, ctx)
    if n in ('term', 'glossary term'):  # glossary pages: {{term|term=...|content=...}} then {{defn|...}}
        s = named(t, 'content', ctx) or named(t, 'term', ctx) or ptxt(t, 2, ctx) or ptxt(t, 1, ctx)
        return '\n%s%s\n' % (LI, s) if s else ''
    if n in ('defn', 'glossary definition'):
        s = named(t, 'defn', ctx) or ptxt(t, 1, ctx)
        return '\n%s\n' % s if s else ''
    if n == 'ship':
        return ' '.join(x for x in (ptxt(t, 1, ctx), ptxt(t, 2, ctx)) if x)
    if n in ('sclass', 'sclass2', 'sclass-'):
        a, b, f = ptxt(t, 1, ctx), ptxt(t, 2, ctx), ptxt(t, 3, ctx)
        if f == '0' or not b:
            return '%s-class' % a if a else ''
        return '%s-class %s' % (a, b)
    if n == 'ussc':
        return '%s U.S. %s (%s)' % (ptxt(t, 1, ctx), ptxt(t, 2, ctx), ptxt(t, 3, ctx)) if ptxt(t, 3, ctx) else \
            '%s U.S. %s' % (ptxt(t, 1, ctx), ptxt(t, 2, ctx))
    if n in ('post-nominals', 'postnominals', 'post-nominal', 'post nominals', 'post nominal'):
        s = ', '.join(render(p.value, ctx).strip() for p in t.params if not p.showkey and render(p.value, ctx).strip())
        return s or named(t, 'list', ctx) or named(t, 'post-noms', ctx)
    if n in ('etymology', 'ety'):
        lang = ptxt(t, 1, ctx)
        word, mean = ptxt(t, 2, ctx), ptxt(t, 3, ctx)
        s = 'from %s %s' % (LANG_NAMES.get(lang, lang), word)
        return s + (" '%s'" % mean if mean else '')
    if n in ('gbmappingsmall', 'gbmapping', 'gbmappingx', 'irishgrid'):
        return ptxt(t, 1, ctx)
    if n in ASTRO_UNITS:
        return '%s %s' % (ptxt(t, 1, ctx), ASTRO_UNITS[n])
    if n in ('dfn', 'dfni', 'gt', 'visible term') or n.startswith('spell-'):
        return ptxt(t, 1, ctx)
    if n in ('esccnty', 'escyr', 'esc', 'jescyr', 'esccnty2'):
        if n in ('escyr', 'jescyr'):
            return ptxt(t, 2, ctx) or 'Eurovision Song Contest ' + ptxt(t, 1, ctx)
        return named(t, 't', ctx) or ptxt(t, 1, ctx)  # {{esccnty|Slovenia|y=1993|t=in 1993}}
    if n in ('langnf', 'lang-nf'):
        word, mean = ptxt(t, 2, ctx), ptxt(t, 3, ctx)
        return (word + (" '%s'" % mean if mean else '')).strip()
    if n in ('translit',):
        return ptxt(t, 2, ctx)
    if n in ('verse translation', 'poemquote', 'poem quote', 'quote poem'):
        return '\n' + '\n'.join(x for x in (ptxt(t, 1, ctx), ptxt(t, 2, ctx)) if x) + '\n'
    if n in ('-"',):
        return '”'
    if n.startswith(('ua-pop', 'pop est', 'population est')):
        return ptxt(t, 1, ctx)
    if n in ('nfl year', 'nfly', 'nba year', 'mlb year', 'nhl year', 'cfb year', 'cbb year', 'afl year', 'nfl season'):
        return ptxt(t, 1, ctx)
    if n.startswith('inflation') or n in ('formatprice', 'format price', 'to usd', 'tousd'):
        return INFL
    if n == 'char':  # {{char|–}}: a character shown on its own
        return ptxt(t, 1, ctx)
    if n == 'iomtt':  # {{IoMTT|2005}}: a link to that year's Isle of Man TT
        return ptxt(t, 2, ctx) or ptxt(t, 1, ctx)
    if n in ('section link', 'slink', 'section sign link'):  # {{section link|Page|Section}} -> Page: Section
        page = ptxt(t, 1, ctx)
        secs = [x for x in (ptxt(t, i, ctx) for i in range(2, 6) if t.has(str(i))) if x]
        if '#' in page:  # {{section link|Fact#In law}}, {{section link|#Orthogonal complements}}
            page, sec = page.split('#', 1)
            secs = [sec] + secs
        return (page + ': ' if page and secs else page) + ', '.join(secs)
    if n in ('rlp', 'rugby league position'):  # {{rlp|hb}} -> halfback; {{rlp|lk|sr}} -> lock or second-row
        pos = [x for x in (ptxt(t, i, ctx) for i in range(1, 5) if t.has(str(i))) if x]
        return ' or '.join(RL_POSITIONS.get(x.lower(), x) for x in pos)
    if n in ('lnl', 'line link'):  # {{lnl|BJS|Daxing}} -> Daxing line
        name = ptxt(t, 2, ctx)
        return name + ' line' if name and not name.lower().endswith('line') else name
    if n == 'okina':
        return "'"
    if n in CHEM_SHORT:
        return CHEM_SHORT[n]
    if n in ('nuclide', 'isotope', 'element-isotope', 'simplenuclide', 'simplenuclide2'):
        a, b = ptxt(t, 1, ctx), ptxt(t, 2, ctx)
        return '%s-%s' % (a[:1].upper() + a[1:], b) if b else a
    if n == 'music':
        k = ptxt(t, 1, ctx).lower()
        if k == 'time':
            return '%s/%s' % (ptxt(t, 2, ctx), ptxt(t, 3, ctx))
        return MUSIC.get(k, '')
    if n in ('tlit', 'transliteration', 'transl', 'lang-latn'):
        return ptxt(t, 3, ctx) if t.has('3') else ptxt(t, 2, ctx)
    if n in ('bibleverse', 'bibleref', 'bibleref2', 'bible verse', 'bibleverse-nb', 'bibleref2-nb'):
        # {{bibleverse-nb||Jeremiah|31:30–33|HE}} -> Jeremiah 31:30-33 (the last code names a translation)
        parts = [ptxt(t, i, ctx) for i in (1, 2, 3)]
        return ' '.join(x for x in parts if x and not re.match(r'^[A-Z]{2,6}$', x))
    if n in ('pprime', 'dprime', 'double prime', '″'):
        return '"'
    if n in ('prime', '′'):
        return "'"
    # typographic quotes, so that tidy() cannot take them for italic markup ('' / ''')
    if n in ('"\'', "\" '"):
        return '“‘'
    if n in ('\'"', "' \""):
        return '’”'
    if n in ("'", "'s", '’', '‘'):
        return '’' + ('s' if n == "'s" else '')
    if n == '"':
        return '”'
    if n == 'isbn':
        return 'ISBN ' + ptxt(t, 1, ctx)
    if n in ('us patent', 'u.s. patent', 'us patent reference'):
        return 'U.S. Patent ' + ptxt(t, 1, ctx)
    if n == 'm':  # {{M|w|7.9}} -> Mw 7.9 (earthquake magnitude); {{M|?|8.5}} -> M 8.5
        scale, val = ptxt(t, 1, ctx), ptxt(t, 2, ctx)
        return 'M' + ('' if scale == '?' else scale) + (' ' + val if val else '')
    if n == 'delta':
        return 'd' + ptxt(t, 1, ctx) + ptxt(t, 2, ctx)
    if n in ('a.k.a.', 'aka'):
        return 'a.k.a.'
    if n in ('year', 'currentyear', 'current year'):
        return '2026'
    if n == 'currency':  # {{Currency|1.5 million|code=euro}}, {{Currency|amount=13 million|code=US}}
        code = (ptxt(t, 2, ctx) or named(t, 'code', ctx) or 'USD').lower()
        code = {'euro': 'eur', 'us': 'usd', 'uk': 'gbp', 'pound': 'gbp', 'yen': 'jpy'}.get(code, code)
        return CURRENCY_PREFIX.get(code, code.upper() + ' ') + (ptxt(t, 1, ctx) or named(t, 'amount', ctx))
    if n in ('a£', 'au£', 'nz£'):  # {{A£|4000}}: the Australian (New Zealand) pound, used until 1966 (1967)
        return '%s %s pounds' % (ptxt(t, 1, ctx), 'New Zealand' if n.startswith('nz') else 'Australian')
    if n == 'track gauge':
        return re.sub(r'(\d)\s*(mm|m|ft|in)\b', r'\1 \2', ptxt(t, 1, ctx))
    if n in ('visible anchor', 'avoid wrap', 'nwbt', 'nbt', 'bts', 'subatomic particle', 'anchor text', 'vanchor',
             'nowrap2', 'flagathlete', 'sortname', 'sort', 'nihongo2', 'wikt-lang'):
        if n in ('sort',):
            return ptxt(t, 2, ctx) or ptxt(t, 1, ctx)
        if n == 'sortname':
            return ' '.join(x for x in (ptxt(t, 1, ctx), ptxt(t, 2, ctx)) if x)
        if n == 'wikt-lang':
            return ptxt(t, 2, ctx)
        return ptxt(t, 1, ctx)
    if n in ('background color', 'bgcolor', 'highlight'):
        return ptxt(t, 2, ctx) or ptxt(t, 1, ctx)
    if n == 'oeis':
        return 'OEIS ' + (named(t, 'id', ctx) or ptxt(t, 1, ctx))
    if n == 'norm':
        return '||%s||' % ptxt(t, 1, ctx)
    if n == 'abs':
        return '|%s|' % ptxt(t, 1, ctx)
    if n in ('overline', 'overset', 'underline', 'strikethrough', 'strike', 'u', 'nobreak', 'bracket', 'brackets'):
        s = ptxt(t, 1, ctx)
        return '[%s]' % s if n in ('bracket', 'brackets') else s
    if n == 'sqrt':
        return 'sqrt(%s)' % ptxt(t, 1, ctx)
    if n in ('sfrac', 'tfrac', 'dfrac'):
        a, b, c = ptxt(t, 1, ctx), ptxt(t, 2, ctx), ptxt(t, 3, ctx)
        return '%s %s/%s' % (a, b, c) if c else ('%s/%s' % (a, b) if b else '1/' + a)
    if n == 'coord':
        return coord_text(t, ctx)
    if n == 'pi':
        return 'pi'
    if n in ('langle', 'rangle'):
        return '<' if n == 'langle' else '>'
    if n in ('tmath', 'math2'):  # LaTeX, like <math>: {{tmath|1= a_{11} }} -> a_11
        raw = str(t.get('1').value).strip() if t.has('1') else ''
        s = latex_text(raw)
        return MATH_TABLE.get(raw, s) if s == '[formula]' else s
    if n in ('times', '×'):  # {{times|2|3}} -> 2 x 3, {{×|13.2|9.2}}; plain {{times}} is the sign
        parts = [x for x in (ptxt(t, i, ctx) for i in range(1, 10) if t.has(str(i))) if x]
        return ' x '.join(parts) if parts else ' x '
    if n in ('degree', 'deg', '°'):
        return ' degrees'
    if n in ('plusminus', 'pm', '±'):
        return '+/-'
    if n in ('nee', 'née', 'ne'):
        return 'nee ' + ptxt(t, 1, ctx)
    if n in ('fb', 'fbw', 'flagioc', 'flagioc2', 'flagcountry2', 'flagiocmedalist', 'flagioc2team', 'fba', 'bb', 'hb',
             'vb', 'flagiocathlete', 'ru', 'ruw', 'rl', 'rlw', 'cr', 'crw', 'ih', 'fh',
             'nwrut', 'nrut', 'nrlt', 'nwrlt'):  # {{ru|ENG}} -> England, {{nwrut|Australia}} -> Australia
        v = ptxt(t, 1, ctx)
        return COUNTRIES.get(v, v)
    if n in ('rws', 'stn', 'stnlnk', 'rwsa', 'lrs', 'uk-stn', 'uk stn', 'bss', 'tws', 'fed',
             'reporting mark', 'uci team code', 'mlbt', 'nfl', 'nba', 'tram'):
        return ptxt(t, 1, ctx)
    if n in ('oldstyledate', 'oldstyledatenodash', 'osd', 'old style date'):
        a, y, b = ptxt(t, 1, ctx), ptxt(t, 2, ctx), ptxt(t, 3, ctx)  # 22 July [O.S. 12 July] 1596
        return ' '.join(x for x in (a, '[O.S. %s]' % b if b else '', y) if x)
    if n == 'oldstyledatedy':  # {{OldStyleDateDY|25 January|1742|14 January 1741}}: the years differ
        a, y, b = ptxt(t, 1, ctx), ptxt(t, 2, ctx), ptxt(t, 3, ctx)
        return ' '.join(x for x in (a, y, '[O.S. %s]' % b if b else '') if x)
    if n == 'oldstyledateny':  # {{OldStyleDateNY|18 May|6 May}}: no year
        a, b = ptxt(t, 1, ctx), ptxt(t, 2, ctx)
        return ' '.join(x for x in (a, '[O.S. %s]' % b if b else '') if x)
    if n == 'rating':
        return '%s/%s' % (ptxt(t, 1, ctx), ptxt(t, 2, ctx))
    if n in ('plural form', 'pl.', 'plural'):
        return 'plural'
    if n in ('singular', 'sg.'):
        return 'singular'
    if n == 'pop density':
        try:
            prec = int(named(t, 'prec', ctx) or 0)
            v = _num(ptxt(t, 1, ctx)) / _num(ptxt(t, 2, ctx))
            return '%.*f/%s' % (prec, v, UNITS.get(ptxt(t, 3, ctx), (ptxt(t, 3, ctx),))[0])
        except (ValueError, ZeroDivisionError):
            return ''
    if n in TICKERS and str(t.name).strip()[:1].isupper():  # {{NYSE|IBM}} -> NYSE: IBM
        codes = [x for x in (_strip(render(p.value, ctx)) for p in t.params if not p.showkey) if x]
        return '%s: %s' % (TICKERS[n], ', '.join(codes)) if codes else ''
    if n in SEASON_YEAR:  # {{mlby|1973}}, {{by|1966}}: a season year linked to its season article
        y = ptxt(t, 1, ctx)
        if re.fullmatch(r'\d{4}', y):
            return ptxt(t, 2, ctx) or y
    if n in SUITS:  # card suits; render() puts a space after a number: 3{{spades}} -> 3 spades
        return SUITS[n]
    if n in ('harvtxt', 'harvard citation text', 'harvcoltxt', 'harvcol txt', 'harvtxt*'):
        return harv_text(t, ctx)
    if n == 'mp':  # provisional designation: {{mp|1970 OH}}, {{mp|2003 CN|16}} -> 2003 CN16
        return ptxt(t, 1, ctx) + ptxt(t, 2, ctx)
    if n == 'momp':  # {{MoMP|2032|naming citation}}: a link to the Meanings of minor-planet names
        return ptxt(t, 2, ctx) or 'Meanings of minor-planet names'
    if n in ('mpl', 'mpl-'):  # minor planets: {{mpl|2003 EL|61}} -> 2003 EL61, {{mpl-|19308|1996 TO|66}}
        a, b, c = ptxt(t, 1, ctx), ptxt(t, 2, ctx), ptxt(t, 3, ctx)
        if c:
            num, name = a, b + c
        elif b and re.fullmatch(r'\d+', a):
            num, name = a, b
        else:
            num, name = '', a + b
        return name if not num else ('(%s) %s' if n == 'mpl' else '%s %s') % (num, name)
    if n.startswith('cite ') or n in ('citation', 'cite'):
        return cite_text(t, ctx)
    if n == '=':
        return '='
    if n == '!':
        return '|'
    raw = str(t.name).strip()
    if len(raw) == 3 and raw.isupper() and raw in COUNTRIES and raw not in ('WHO', 'EUR') and not t.params:
        return COUNTRIES[raw]  # {{FRA}} -> France ({{who}} is a cleanup tag, not the organization)
    # {{hbwy|EGY}}, {{Ruw7|AND}}: a national team written as a country code -> Egypt, Andorra.
    # Not for flag icons, which stand next to the name.
    if len(n) <= 12 and not re.search(r'icon|deco|image|flag|portal|map|main|seed', n):
        vals = [p for p in t.params if not p.showkey]
        if 1 <= len(vals) <= 2:
            code = render(vals[0].value, ctx).strip()
            if len(code) == 3 and code.isupper() and code in COUNTRIES:
                return COUNTRIES[code]
    return ''


def script_text(tag, s, out):
    """Superscripts and subscripts in running text: 10<sup>17</sup> -> 10^17, ''r''<sup>2</sup> -> r^2,
    ''a''<sub>''ij''</sub> -> a_ij; chemical formulas stay plain (H<sub>2</sub>O -> H2O)."""
    tail, k = '', len(out) - 1  # the text just before, skipping empty pieces (dropped refs, templates)
    while k >= 0 and len(tail) < 4:
        tail, k = out[k] + tail, k - 1
    prev = re.sub(r"'+$", '', tail)[-1:]
    bare = s.replace("''", '').strip()
    if tag == 'sup' and re.fullmatch(r'(?:\[\d{1,3}\])+', bare):
        return ''  # typed-in footnote marks: <sup>[1][2]</sup>
    if prev in ('\n', LI):  # a footnote mark opening a line: <sup>1</sup>Did not start
        return bare + ' ' if tag == 'sup' and re.fullmatch(r'\d{1,2}|[a-z*]', bare) else s
    if not (prev.isalnum() or prev in ')]'):  # ('' = the start of a link or template text: ^14C stays)
        return s
    if tag == 'sup':
        return '^' + bare if re.match(r'^[-+−]?\d+(?:\.\d+)?$', bare) else s  # 10^5.7
    if not re.match(r'^[A-Za-z0-9+−-]{1,6}$', bare):
        return s
    if (bare.isdigit() and prev.isdigit()) or \
            ((prev.isupper() or prev in ')]') and re.match(r'^\d*[nmxy]?(?:[+−-]\d+)?$', bare)):
        return bare  # H2O, Ca(OH)2, NOx, CnH2n+2
    return '_' + bare


def render(code, ctx):
    out = []
    for node in code.nodes:
        if isinstance(node, Text):
            out.append(str(node.value))
        elif isinstance(node, Wikilink):
            title = html.unescape(render(node.title, ctx)).strip()
            low = title.lower()
            if low.startswith(DROP_LINK_NS):
                continue  # pictures and categorization
            if node.text is not None:
                out.append(render(node.text, ctx))
                continue
            # [[wikt:algology]] -> algology; [[fr:Paris]] (interlanguage) -> dropped. A space after the colon
            # means an ordinary title such as [[Kingsman: The Secret Service]].
            prefix = re.match(r'^([a-z][a-z-]{0,15}):(?! )', low)
            if prefix:
                if prefix.group(1) in SISTER_NS:
                    out.append(title.split(':', 1)[1].split('#')[0])
                    continue
                if re.match(r'^[a-z]{2,3}(-[a-z]{2,8})?$', prefix.group(1)):
                    continue
            title = re.sub(r'^:(category|file|image):', '', title.lstrip(':') if title.startswith(':') else title,
                           flags=re.I)
            title = re.sub(r'^(category|file|image):', '', title, flags=re.I)
            out.append(title.split('#')[0] if not title.startswith('#') else title[1:])
        elif isinstance(node, ExternalLink):
            if node.title is not None:
                out.append(render(node.title, ctx))
        elif isinstance(node, Template):
            try:
                s = tpl(node, ctx)
            except Exception:
                s = ''
            name = tname(node)
            if name == 'su' and (node.has('p') or node.has('b')):  # stacked: {{su|p=G|b=1}} -> ^G_1
                p, b = named(node, 'p', ctx), named(node, 'b', ctx)
                s = ('^' + p if p else '') + ('_' + b if b else '')
            elif name in ('sup', 'su', 'sub'):
                s = script_text('sub' if name == 'sub' else 'sup', s, out)
            elif name in ('i sup', 'isup', 'i sub', 'isub'):
                v = ptxt(node, 1, ctx)
                s = ('_' if 'sub' in name else '^') + v if v else ''
            elif name in ('frac', 'sfrac', 'tfrac', 'fraction') and s[:1].isdigit() and out and out[-1][-1:].isdigit():
                s = ' ' + s  # 3{{frac|1|2}} -> 3 1/2
            elif name in ('ipa', 'ipa link') and not s:
                m = PRONOUNCED.search(''.join(out[-3:]))
                if m and not m.group(1):  # "is pronounced {{IPA|fr|nɑ̃t}}" keeps the sound; "(pronounced ...)" goes
                    s = '/%s/' % ptxt(node, 2, ctx).strip('/[] ')
            elif name.startswith('ipac-') and not s:
                m = PRONOUNCED.search(''.join(out[-3:]))
                if m and not m.group(1):
                    s = ipac_text(node, ctx)  # "REO pronounced {{IPAc-en|...}}, not letter by letter"
            elif name in SUITS and out and out[-1][-1:].isdigit():
                s = ' ' + s
            if not s and out and out[-1].endswith("''"):
                s = QSEP
            out.append(s)
        elif isinstance(node, Tag):
            tag = str(node.tag).strip().lower()
            if node.wiki_markup:
                wm = str(node.wiki_markup)
                if wm in ('#', '*') and out and out[-1] in ('\n' + LI, '\n' + LI + OL, NEST):
                    out.append(NEST)  # ** or #*: one level deeper
                    continue
                if wm == '#':
                    out.append('\n' + LI + OL)
                    continue
                if tag == 'li' or wm == '*':
                    out.append('\n' + LI)
                    continue
                if tag == 'dt' or wm == ';':  # ";Term": a bold pseudo-heading; clean() calls it level DT_LEVEL
                    out.append('\n\x10%d' % DT_LEVEL)
                    continue
                if tag == 'dd' or wm == ':':
                    out.append('\n')
                    continue
                if tag == 'hr':
                    out.append('\n')
                    continue
                if tag == 'table':
                    out.append('\n' + TABLE + '\n')
                    continue
                if node.contents is not None:
                    out.append(render(node.contents, ctx))
                continue
            if tag == 'table':
                out.append('\n' + TABLE + '\n')
                continue
            if tag in SKIP_TAGS:
                continue
            if tag == 'br':
                out.append(BR)
                continue
            if tag == 'math' or tag == 'chem' or tag == 'ce':
                raw = str(node.contents) if node.contents is not None else ''
                s = latex_text(raw)
                if s == '[formula]':
                    s = MATH_TABLE.get(raw.strip(), s)
                if s[:1] in ('|', '!'):
                    s = MATHL + s
                block = 'block' in str(node.get('display').value).lower() if node.has('display') else False
                out.append('\n' + s + '\n' if block else s)
                continue
            if tag in CODE_TAGS:
                code = html.unescape(str(node.contents)) if node.contents is not None else ''
                if node.has('inline') or '\n' not in code.strip():
                    out.append(' '.join(code.split()))
                else:
                    lines = [l.rstrip() for l in code.strip('\n').split('\n')]
                    if len(lines) > MAX_CODE_LINES:
                        lines = lines[:MAX_CODE_LINES] + ['...']
                    out.append('\n' + '\n'.join(CODE + l for l in lines if l.strip()) + '\n')
                continue
            if tag in ('onlyinclude', 'noinclude'):  # shown on the page itself
                if node.contents is not None:
                    out.append(render(node.contents, ctx))
                continue
            if tag in ('li', 'dt'):
                out.append('\n' + LI)
                if node.contents is not None:
                    out.append(render(node.contents, ctx))
                continue
            if tag in INLINE_TAGS or tag in ('dd', 'ul', 'ol', 'dl'):
                if node.contents is not None:
                    s = render(node.contents, ctx)
                    if tag == 'nowiki' and s in ("'", "'s"):  # ''Lost''<nowiki>'</nowiki>s: an apostrophe
                        s = '’' + s[1:]
                    if tag == 'sup' and re.fullmatch(r':\s*[\divxlc][\divxlc\s,–-]*', s.strip()):
                        continue  # <ref .../><sup>:275-276</sup>: the page of the reference
                    if tag in ('sup', 'sub'):
                        s = script_text(tag, s, out)
                    out.append('\n' + s + '\n' if tag in ('blockquote', 'poem', 'div', 'p', 'center') else s)
                continue
            continue
        elif isinstance(node, Heading):
            out.append('\n' + ('\x10%d' % min(node.level, 6)) + render(node.title, ctx).strip() + '\n')
        elif isinstance(node, HTMLEntity):
            try:
                out.append(node.normalize())
            except Exception:
                pass
        elif isinstance(node, (Comment, Argument)):
            continue
        else:
            out.append(str(node))
    return ''.join(out)


JUNK_LINE = re.compile(r'^\s*(\{\||\|\}|\|-|\|\+|!|\{\{|\}\}|\||thumb\||__[A-Z]+__)')
# A line of nothing but stray punctuation (code closers like ")" "]" "};" are not in it)
PUNCT_LINE = re.compile(r'(?:[.,;:\s-]|\[\.\.\.\]|\(\s*[.,;:]*\s*\))+')
ASCII_ALNUM = re.compile(r'[A-Za-z0-9]')
SPACES = re.compile(r'[ \t\u00a0\u2009\u200a\u2002\u2003\u202f]+')


TABLE_INTRO = re.compile(r'(?:as follows|below|the following(?: table)?)\.$|\b(?:table|chart)s? (?:below|above)\b|'
                         r'\bfollowing (?:table|chart)\b')
# Lines that only describe a removed table or track list ("Scores and results list Mexico's goal tally first.",
# "Disc 1: Disc 2:")
TABLE_CAPTION = re.compile(r'(?:Statistics accurate as of|Appearances and goals by|Scores? and results? list|'
                           r'As of match played|Updated to match played|Correct as of match|Key:?$|Legend:?$|'
                           r'(?:(?:Disc|CD|Side|LP)\s*[\w.]{0,6}\s*:\s*){2,}$)',
                           re.I)
INFL_PAREN = re.compile(r'\s*\([^()]*' + INFL + r'[^()]*\)')
INFL_PHRASE = re.compile(r',?\s*(?:or |about |roughly |approximately |around |nearly |over |some |almost )?'
                         r'(?:equivalent to |the equivalent of |worth )?(?:US|A|C|NZ)?[$£€]?\s*' + INFL +
                         r'(?:\s*(?:million|billion|trillion|bn|m))?(?:\s+in\s+(?:\d{4}|' + INFL + r')'
                         r'(?:\s+(?:dollars|pounds|terms))?)?')


def _dangling_slash(m):
    """ "(gyo-za/)" after the Japanese went: drop the slash; "pronounced (/'tani/)": keep the closing one."""
    i = m.start()
    j = max(m.string.rfind('(', 0, i), m.string.rfind(';', 0, i))
    return m.group(0) if m.string.count('/', j + 1, i) % 2 else ''


PRONOUNCED = re.compile(r'(\(\s*(?:(?:commonly|usually|locally|often|sometimes|also|natively) )?)?'
                        r'\bpronounced(?: as)?\s*\(?\s*$')


def tidy(s):
    if KILL in s:  # "It has a population of {{Slovak municipality|p}} people": drop the whole sentence
        s = ' '.join(x for x in re.split(r'(?<=[.!?])\s+(?=[A-Z"(])', s) if KILL not in x)
    if INFL in s:  # inflation-adjusted amounts cannot be computed offline: drop the whole fragment
        s = re.sub(r'\(\s*[^();]*' + INFL + r'[^();]*;\s*', '(', s)  # "(equivalent to $X in Y; by 2014, ...)"
        s = re.sub(r';\s*[^();]*' + INFL + r'[^();]*\)', ')', s)
        s = INFL_PAREN.sub('', s)
        s = INFL_PHRASE.sub('', s).replace(INFL, '')
    s = SPACES.sub(' ', s)
    s = strip_quotes(s).replace(QSEP, '')
    s = re.sub(r'__[A-Z]+__', '', s)  # __NOTOC__ and other magic words
    s = re.sub(r'</?(?:onlyinclude|includeonly|noinclude)\s*/?>', '', s)  # unpaired transclusion tags
    s = re.sub(r'\[(?:not found in source|citation needed|clarification needed|dubious|failed verification|'
               r'verification needed|page needed|better source needed|according to whom\?|who\?|when\?|which\?|'
               r'by whom\?|original research\?|full citation needed)\]', '', s, flags=re.I)  # typed-in tags
    # "(Arabic: ; 1939" -> "(; 1939", "(simplified Chinese: ·)" -> "()": labels whose text was removed
    s = re.sub(r'(?<=[(;,])\s*[A-Za-z][A-Za-z ]{1,25}:[\s\-·・.]*(?=[;,)])', '', s)
    # A dropped word before a comma: "( or , Siyue)" -> "(Siyue)", "; or , me khrueang" -> "; or me khrueang".
    # Done once, before the brackets below are emptied ("or (), ->" keeps its comma), and never for
    # "(or, in some versions, ...)" or "X; or, The Y" (no space before the comma).
    s = re.sub(r'\(\s+(?:or|and)\s+,\s*', '(', s)
    s = re.sub(r'\b(or|and)\s+,\s*', r'\1 ', s)
    for _ in range(2):  # brackets emptied by dropped pronunciations, references and scripts
        # "Japanese: shimezi, or; Chinese: /)" after the Chinese characters went: dangling "or" and "/"
        s = re.sub(r'\s*/\s*(?=[;)])', _dangling_slash, s)
        s = re.sub(r'[,;]\s*(?:or|and)\s*(?=[;)])', '', s)
        s = re.sub(r'(?<=[(;,])\s*[A-Za-z][A-Za-z ]{1,25}:[\s\-·・./]*(?=[;,)])', '', s)
        s = re.sub(r'\(\s*[,;:]+\s*', '(', s)
        s = re.sub(r'\s*[,;:]+\s*\)', ')', s)
        s = re.sub(r'\(\s*(?:(?:commonly|also|locally|usually|often|sometimes|natively) )?'
                   r'(?:or|and|pronounced|listen|help|info|e\.g\.|i\.e\.|see|cf\.)?\s*\)', '', s)
        s = re.sub(r';\s*;', ';', s)
        s = re.sub(r'\(\s*(?:(?:commonly|also|locally|usually|often|sometimes|natively) )?pronounced(?: as)?\s*[;,]\s*',
                   '(', s)  # "(pronounced; born 28 June 1965)": the sound itself was dropped
        s = re.sub(r';\s*,\s*', '; ', s)  # "(motoesai rap chang;, win motoesai; or, me khrueang)"
        s = re.sub(r'\[\s*[,;:]*\s*\]', '', s)
        s = re.sub(r'\s*\(\s*[·・/,;:]+\s*\)', '', s)  # but not "(...)" or "(--)"
        s = re.sub(r'(^|[\s(])""(?=[\s,.;:)]|$)', r'\1', s)  # a title in removed script: "" -> nothing
    s = re.sub(r'\s+([,;:)]|\.(?![.\w]))', r'\1', s)  # but not before an ellipsis, ".45 ACP" or ".NET"
    s = re.sub(r'([(])\s+', r'\1', s)
    s = re.sub(r',\s*,', ',', s)
    s = re.sub(r',\s*(;|\.(?!\.\.))', r'\1', s)
    s = re.sub(r'(?<!\.)\.\.(?!\.)', '.', s)
    s = re.sub(r'^[,;:]\s*', '', s)
    s = re.sub(r'((?:[a-z]{2}|\d{2}|\)))([.?!])([A-Z][a-z])', r'\1\2 \3', s)  # "ever.Bringing" after a dropped <ref>
    return s.strip()


def dedupe(text):
    """'Apollon, Apollon' (a word and its identical transliteration) -> 'Apollon'. Runs after unidecode.
    Whole words only, and the repeat must end the phrase, so "Haute-Loire, Loire-Atlantique",
    "Bank of China, China's" and "Gadus, Gadus chalcogrammus" stay as they are.
    "Anton Nikolov Donchev (Anton Nikolov Donchev, 14 September 1930" (a Cyrillic name spelled out) loses the
    repeat too."""
    text = re.sub(r"(?<![\w'-])(?<!, )([A-Z][A-Za-z'-]{2,}(?: [A-Z][A-Za-z'-]{2,})?), \1(?=[;:,.)]|$)(?!, \1)",
                  r'\1', text, flags=re.M)  # but not "Hey, Hey, Hey, Hey"
    text = re.sub(r"(?<![\w'-])((?:[A-Z][A-Za-z'.-]+ ){0,3}[A-Z][A-Za-z'-]{2,}) \(\1[,;] ", r'\1 (', text)
    text = re.sub(r"^([A-Z][A-Za-z'-]{2,}) or \1(?![\w'-])", r'\1', text, flags=re.M)  # Nirmanakaya or Nirmanakaya
    return re.sub(r"(?<![\w'-])((?:[A-Z][A-Za-z'.-]+ ){0,3}[A-Z][A-Za-z'-]{2,}) \(\1\)", r'\1', text)


def strip_quotes(line):
    """Remove '' and ''' (italic and bold markup) the way MediaWiki pairs them, keeping real apostrophes:
    ''TV Guide'''s -> TV Guide's, '''Bob''''s -> Bob's."""
    if "''" not in line:
        return line
    line = re.sub(r"'{6,}", '', line)  # empty bold or italic pairs left around removed text
    line = re.sub(r"(?<!')''''(?![A-Za-z'])", '', line)  # exactly four, not inside ''''' (bold italic)
    arr = re.split(r"('{2,})", line)
    n_italic = n_bold = 0
    for i in range(1, len(arr), 2):
        if len(arr[i]) == 4:  # an apostrophe and bold
            arr[i - 1] += "'"
            arr[i] = "'''"
        k = len(arr[i])
        n_italic += k in (2, 5)
        n_bold += k in (3, 5)
    if n_italic % 2 and n_bold % 2:  # one ''' is really an apostrophe and '' (MediaWiki's doQuotes)
        single = multi = space = -1
        for i in range(1, len(arr), 2):
            if len(arr[i]) == 3:
                x1, x2 = arr[i - 1][-1:], arr[i - 1][-2:-1]
                if x1 == ' ':
                    space = i if space == -1 else space
                elif x2 == ' ':
                    single = i
                    break
                elif multi == -1:
                    multi = i
        j = single if single > -1 else multi if multi > -1 else space
        if j > -1:
            arr[j] = "''"
            arr[j - 1] += "'"
    return ''.join(arr[0::2])


SYMBOLS = {
    '⇒': ' => ', '→': ' -> ', '←': ' <- ', '⇔': ' <=> ', '↔': ' <-> ', '⇐': ' <= ',
    '∈': ' in ', '∉': ' not in ', '∀': 'for all ', '∃': 'there exists ', '≠': ' != ',
    '≈': ' ~ ', '∞': 'infinity', '√': 'sqrt', '∑': 'sum ', '∫': 'integral ',
    '∧': ' and ', '∨': ' or ', '¬': 'not ', '∩': ' intersect ', '∪': ' union ',
    '⊂': ' subset of ', '⊆': ' subset of ', '∅': 'empty set', '≡': ' == ', '∝': ' ~ ',
    '£': 'GBP ', '¥': 'JPY ', '₹': 'Rs ', '₩': 'KRW ', '₽': 'RUB ', '₱': 'PHP ',
    '₪': 'ILS ', '₦': 'NGN ', '₺': 'TRY ', 'ə': 'e', '″': '"', '·': '-',
    '⋅': ' . ', '∘': ' o ', '∇': 'nabla ', '∂': 'd', '∏': 'product ', '∠': 'angle ',
    '⟨': '<', '⟩': '>', '‖': '||', '∓': '-/+', '・': '-', '§': 'Sec.', '¶': 'para.', '¢': ' cents',
    '\u201e': '"', '\u201a': "'", '「': '"', '」': '"', '『': '"', '』': '"', '《': '"', '》': '"', '〈': '"', '〉': '"', '【': '[', '】': ']',
    'ʾ': "'", 'ʿ': "'", 'ʔ': "'", 'ʕ': "'", 'ʼ': "'",
    '♭': 'b', '♯': '#', '♮': '', '‰': ' per mille', '∆': 'Δ',  # B♭ trumpet -> Bb, not "B"
}
GREEK_LETTER_NAMES = {
    'α': 'alpha', 'β': 'beta', 'γ': 'gamma', 'δ': 'delta', 'ε': 'epsilon', 'ϵ': 'epsilon',
    'ζ': 'zeta', 'η': 'eta', 'θ': 'theta', 'ϑ': 'theta', 'ι': 'iota', 'κ': 'kappa',
    'λ': 'lambda', 'μ': 'mu', 'ν': 'nu', 'ξ': 'xi', 'π': 'pi', 'ρ': 'rho',
    'σ': 'sigma', 'ς': 'sigma', 'τ': 'tau', 'υ': 'upsilon', 'φ': 'phi', 'ϕ': 'phi',
    'χ': 'chi', 'ψ': 'psi', 'ω': 'omega', 'Γ': 'Gamma', 'Δ': 'Delta', 'Θ': 'Theta',
    'Λ': 'Lambda', 'Ξ': 'Xi', 'Π': 'Pi', 'Σ': 'Sigma', 'Φ': 'Phi', 'Ψ': 'Psi',
    'Ω': 'Omega',
}
# A Greek letter standing alone (a symbol such as lambda or Delta) gets its name; Greek words, which may
# mix in accented or IPA letters, are left to unidecode.
GREEK_ANY = 'Ͱ-Ͽἀ-῿À-ɏɐ-ʯ'
LONE_GREEK = re.compile(r'(?<![%s])([%s])(?![%s])' % (GREEK_ANY, ''.join(GREEK_LETTER_NAMES), GREEK_ANY))
MICRO = re.compile(r'(?<=[\d\s(])[µμ](?=(?:m|g|s|l|L|A|V|W|F|H|J|K|C|M|T|Pa|mol|Sv|Gy|Hz|in)\b)')


def ascii_symbols(text):
    """Map what unidecode gets wrong (micro -> 'm', pound -> 'PS', lone Greek letters...) before it runs."""
    text = MICRO.sub('u', text)
    text = re.sub(r'(?<=\d)\s?[\u00c5\u212b](?![A-Za-z])', ' angstroms', text)  # 2.00 angstroms, not "2.00A"
    text = re.sub(r'(?<=\d)·(?=\d)', lambda m: ' x ' if text.startswith('10^', m.end()) or re.search(
        r'\^[\d.]*$', text[max(0, m.start() - 8):m.start()]) else '.', text)  # 1·97 million, but 2^3·163
    text = re.sub(r'\b([Nn])°\s*', r'\1o. ', text)
    text = re.sub(r'°\s*([CFK])\b', r' \1', text)
    text = re.sub(r'°(?=\s*[NSEW]\b)', ' ', text)
    text = re.sub(r'°(?=\d)', ' degrees ', text)  # 35°20'N
    text = text.replace('°', ' degrees')
    text = re.sub(r'(?<=\d)\s?€', ' EUR', text).replace('€', 'EUR ')  # 100€, €2 million: unidecode leaves no space
    text = re.sub(r'†\s*(?=\d{3,4}\b)', 'd. ', text)  # "Rosemarie Hora † 2007"; other daggers mark extinct taxa
    for k, v in SYMBOLS.items():
        if k in text:
            text = text.replace(k, v)

    def name(m):
        prev, nxt = text[m.start() - 1:m.start()], text[m.end():m.end() + 1]
        if prev.isalpha() and nxt.isalpha():  # inside a word (Qλdans, SΛMSUNG): just transliterate
            return unidecode(m.group(1))
        nm = GREEK_LETTER_NAMES[m.group(1)]
        return nm + (' ' if nxt.isalpha() and nxt.isascii() else '')
    return LONE_GREEK.sub(name, text)


BR_PREFIX = re.compile('^(?:\x10\\d|%s%s?%s*)' % (LI, OL, NEST))


def _br_line(line):
    """A line break inside a list item or heading joins the parts: "Hannibal Hamlin (1861-1865)",
    "...in the IPA; Latin alpha was also used..."; anywhere else it starts a new line."""
    if BR not in line:
        return line
    m = BR_PREFIX.match(line)
    if not m:
        if JUNK_LINE.match(line):  # table-row residue ("| {{|Act 1921|...|note4={{br}}(Repealed by ...) }}"):
            return line.replace(BR, ' ')  # one line, so that clean() drops all of it
        return line.replace(BR, '\n')
    out = ''
    for part in line[m.end():].split(BR):
        part = part.strip()
        if not part:
            continue
        if not out:
            out = part
        elif out[-1] in '.,;:!?([-/' or part[0] in '()[],.;:!?-/' or part[0].islower():
            out += ' ' + part
        elif part[0].isupper() and len(part.split()) >= 4 and part[-1] in '.!?"':
            out += '. ' + part  # "...must know the rule. This is a very difficult condition..."
        else:
            out += '; ' + part
    return m.group(0) + out


def clean(wikitext):
    """Returns (text, flags). text uses the line markers described in the module docstring."""
    ctx = Ctx()
    wikitext = re.sub(r'\[\[([^\[\]\n|]{1,200})\n\|', r'[[\1|', wikitext)  # link split across lines
    code = mwp.parse(wikitext, skip_style_tags=True)
    raw = render(code, ctx)
    if BR in raw:
        raw = '\n'.join(_br_line(line) for line in raw.split('\n'))
    items = []  # (kind, level, text): kind 'h' heading, 'li' list item, 'p' paragraph, 'table' a removed table
    ambiguous = []  # indexes of headings in AMBIGUOUS_SECTIONS
    drop_level = 0
    for line in raw.split('\n'):
        if line.startswith('\x10'):
            level = int(line[1])
            head = tidy(line[2:])
            if drop_level and level > drop_level:
                continue
            drop_level = 0
            key = head.lower().strip(' :')
            if key in DROP_SECTIONS and key not in AMBIGUOUS_SECTIONS:
                drop_level = level
                continue
            head = tidy(drop_han(head))
            if head:
                items.append(('h', level, head))
                if key in AMBIGUOUS_SECTIONS:
                    ambiguous.append(len(items) - 1)
            continue
        if drop_level:
            continue
        if line == TABLE:
            items.append(('table', 0, ''))
            continue
        if line.startswith(CODE):
            items.append(('p', 0, line[1:]))
            continue
        li = line.startswith(LI)
        body = line[1:] if li else line
        numbered = body.startswith(OL)
        if numbered:
            body = body[1:]
        nested = body.startswith(NEST)
        body = body.lstrip(NEST)
        if JUNK_LINE.match(body):
            continue
        body = tidy(drop_han(body))  # Chinese characters: unidecode's readings are unreliable
        if not body or body in ('*', '#', ':', ';', '-'):
            continue
        if not ASCII_ALNUM.search(body) and PUNCT_LINE.fullmatch(unidecode(body)):
            # "." ",," "[...]" left where a formula, picture or Chinese text was removed; a lone full stop
            # ends the paragraph before it
            if body == '.' and items and items[-1][0] == 'p' and items[-1][2][-1:] not in '.!?:;':
                items[-1] = ('p', 0, items[-1][2] + '.')
            continue
        if re.fullmatch(r'(?:Sources?|Notes?)\s*:?', body) or (len(body) < 200 and TABLE_CAPTION.match(body)):
            continue  # "<small>Source:<ref>...</ref></small>" and other captions of removed tables
        items.append(('nest' if nested else 'ol' if numbered else 'li' if li else 'p', 0, body))
    for i in reversed(ambiguous):  # a list of books under "Literature": drop; prose: keep
        level = items[i][1]
        j = i + 1
        while j < len(items) and not (items[j][0] == 'h' and items[j][1] <= level):
            j += 1
        body = [s for kind, _, s in items[i + 1:j] if kind != 'h']
        prose = sum(len(s) for kind, _, s in items[i + 1:j] if kind == 'p')
        books = sum(bool(BIBLIO.search(s)) for s in body)
        if prose < 200 and (items[i][2].lower() != 'literature' or not body or books * 2 >= len(body)):
            del items[i:j]
    # A removed table leaves a mark only where the text before it introduces it ("...are shown below:").
    kept = []
    for kind, level, s in items:
        if kind == 'table':
            if kept and kept[-1][0] == 'p' and (kept[-1][2].endswith(':') or TABLE_INTRO.search(kept[-1][2])):
                kept.append(('p', 0, '[table omitted]'))
            continue
        kept.append((kind, level, s))
    items = kept
    # drop headings with nothing under them (subsections that have text count as something)
    out = []
    number = 0
    for i, (kind, level, s) in enumerate(items):
        if kind == 'ol':
            number += 1
        elif kind != 'nest':
            number = 0
        if kind == 'nest':
            out.append(LI2 + s)
            continue
        if kind == 'h':
            j = i + 1  # ";Women" ";Track events" over a removed table: all go; over a list: all stay
            while j < len(items) and items[j][0] == 'h' and items[j][1] >= min(level + 1, DT_LEVEL):
                j += 1
            if j >= len(items) or items[j][0] == 'h':
                continue
            out.append((H2 if level <= 2 else H3) + s)
        elif kind == 'ol':
            out.append('%s%d. %s' % (LI, number, s))
        else:
            out.append((LI if kind == 'li' else '') + s)
    text = '\n'.join(out)
    text = ascii_symbols(html.unescape(text))
    text = unidecode(text)
    text = text.replace('\r', '')
    text = re.sub(r'[^\x01-\x03\x05\n\x20-\x7e]', '', text)
    text = re.sub(r'[ \t]{2,}', ' ', text)
    text = re.sub(r'[ \t]\([ \t]*[,;]*[ \t]*\)', '', text)  # "U+2744 ()" after a symbol unidecode drops (not "main()")
    text = dedupe(text)
    return text, ctx.flags


def ascii_title(title):
    return re.sub(r'[^\x20-\x7e]', '', unidecode(title)).strip()


if __name__ == '__main__':
    import sys
    import time
    for path in sys.argv[1:]:
        w = open(path, encoding='utf-8').read()
        t0 = time.time()
        text, flags = clean(w)
        dt = time.time() - t0
        print('=== %s  in=%d out=%d  %.0f ms  flags=%s' % (path.split('/')[-1], len(w), len(text), dt * 1000,
                                                         sorted(flags)))
        show = text.replace(H2, '## ').replace(H3, '### ').replace(LI, '  * ')
        print(show[:1800])
        print('...')
