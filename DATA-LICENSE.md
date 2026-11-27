# Data licence

Everything PocketPedia shows comes from English Wikipedia, so the data is under the same licence as
Wikipedia's text: **Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)**,
https://creativecommons.org/licenses/by-sa/4.0/

This covers:

- the files in `data/` (`math-table.jsonl`, `country-codes.json`, `vital-level3-titles.json`);
- the AI-written summaries (`summaries-gpt-6-sol.jsonl`, published separately because of its size);
- any `/wiki/` database built with the tools in this repository, including a prebuilt one.

If you share any of it, or something made from it, keep this licence and the attribution below.

## Attribution

Contains text from English Wikipedia (https://en.wikipedia.org/), written by Wikipedia contributors and
licensed under CC BY-SA 4.0. Source: the Wikimedia dump of 1 November 2026
(`enwiki-20261101-pages-articles`). Each article's authors are listed in its history on Wikipedia.

## What was changed

- The wikitext was converted to plain ASCII text for a 240 x 135 pixel screen. Images, tables,
  infoboxes, references, external links, categories and navigation boxes were removed. Templates for
  dates, unit conversions, country codes and the like were rendered as text. Characters that do not
  transliterate well (Chinese, Arabic, Hebrew, Thai and others) were removed, and other non-ASCII
  letters were transliterated ("Koln" for "Köln").
- **AI-generated content.** The 2-3 sentence summaries shown before 764,389 articles, the "On this day"
  digests at the top of the 366 date pages, and the one-line ASCII versions of 115,105 math formulas
  were written by an AI model (gpt-6-sol, through the OpenAI Codex CLI) from the Wikipedia text. They
  were not reviewed one by one and can contain mistakes. The article text itself was not rewritten by AI.
- `country-codes.json` maps country codes to names, taken from Wikipedia's own `Template:Country data`
  redirects; `vital-level3-titles.json` lists titles from Wikipedia's Vital articles project.

## Trademarks

Wikipedia is a trademark of the Wikimedia Foundation. PocketPedia is not affiliated with or endorsed by
the Wikimedia Foundation; it only reuses Wikipedia's freely licensed text.
