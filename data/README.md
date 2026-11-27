# Data

All files here, and the summaries file published separately, are under CC BY-SA 4.0 and contain or are
derived from text written by Wikipedia contributors. See `../DATA-LICENSE.md`.

| File | What it is | Made by |
|---|---|---|
| `math-table.jsonl` | 115,105 LaTeX formulas from English Wikipedia (`<math>`), each with a one-line ASCII version for a small screen: `{"latex": "\\sum_{i=1}^n x_i", "text": "sum_(i=1)^n x_i"}`. Covers the formulas the cleaner's own LaTeX converter cannot render; the 154 others still show `[formula]`. | gpt-6-sol (AI), `tools/math_rewrite.py` |
| `country-codes.json` | 3,186 country codes and the names they stand for, from Wikipedia's `Template:Country data …` redirects. | `tools/scan_dump.py` |
| `vital-level3-titles.json` | The titles of Wikipedia's Vital articles, level 3. | `tools/vital_titles.py` |
| `summaries-gpt-6-sol.jsonl` (separate download, 216 MB) | 764,395 lines, one JSON object each: `{"title", "rank", "summary"}`, where `rank` is the article's place in the list it was chosen from. The summaries are 2-3 sentences, at most about 55 words, written from each article's lead section. The last 366 lines are the date pages' "On this day" digests (`{"title", "summary"}`, with ` \| ` between the events). | gpt-6-sol (AI), `tools/summarize.py`, `tools/date_digests.py` |

The AI-written texts were checked by spot checks and automatic filters (for example, a digest event is
dropped if its year does not appear in the source page), not one by one. They can contain mistakes.

All of it was made from the English Wikipedia dump of 1 November 2026.
