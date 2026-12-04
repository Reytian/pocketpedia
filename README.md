# PocketPedia

An offline English Wikipedia for the [M5Stack Cardputer ADV](https://docs.m5stack.com/), the little
ESP32-S3 computer with a keyboard. The whole encyclopedia (7.25 million articles, 17.2 million searchable
titles and redirects) lives on the microSD card as clean plain text. 764,389 articles start with a short
summary, and the home screen offers **Today in history** and **Surprise me**.

中文说明见 [README.zh.md](README.zh.md).

| Home | Search |
|---|---|
| ![Home screen with Today in history and Surprise me](screenshots/home.png) | ![Search results for "world war i"](screenshots/search.png) |
| **Article, 16 px text (default)** | **The same article at 20 px** |
| ![Seven Years' War at 16 px, starting with its summary](screenshots/text-16px.png) | ![Seven Years' War at 20 px](screenshots/text-20px.png) |

## Features

- **Search** by typing the start of a title, case-insensitive. Redirects are in the index too, so `wwii`
  opens World War II.
- **Clean text.** Images, tables, infoboxes, references, external links and navigation boxes are gone.
  Dates, unit conversions, country codes and hundreds of other templates are rendered as text. Headings
  and two levels of lists are kept. Math formulas appear as one line of ASCII
  (`sum_(i=1)^n x_i`). A removed table leaves a dim `[table omitted]` only where the sentence before it
  introduces it.
- **Summaries.** A 2-3 sentence SUMMARY precedes 764,389 articles: the most read, Wikipedia's vital
  articles (levels 3-5), every featured and good article, the longest ones and the most linked ones.
  They are AI-written (see [Data](#data-and-licences)).
- **Today in history** opens today's date page (e.g. *November 27*), which starts with ON THIS DAY: five
  or six notable events picked from that day's list. The Cardputer has no battery-backed clock, so the
  reader asks for the date, or fetches it over Wi-Fi (NTP) if you have set up a network. A typed date,
  optionally with the time (`11-28 21:30`), sets the chip's clock. It keeps running until you switch the
  Cardputer off, also through restarts into other apps from M5Launcher, and turns to the next day at
  midnight. Without a time, noon is assumed.
- **Surprise me** opens a random featured or good article (57,255 of them).
- **Six text sizes** from 12 to 24 px (16 px by default), and adjustable brightness. The reader remembers
  both.

## What you need

- An M5Stack Cardputer ADV. The original Cardputer has not been tested.
- A microSD card formatted FAT32 with at least 12 GB free. The database is 10.8 GB in six data files of
  at most 1.9 GB each, because FAT32 cannot hold files of 4 GB or more.
- A computer with [PlatformIO](https://platformio.org/) to build the firmware, and a USB card reader to
  copy the database (the Cardputer's own USB drive mode is far too slow for 10 GB).

## Install

1. **Firmware.** `cd firmware && pio run -t upload` builds it and flashes it as the only program on the
   device. If you use [M5Launcher](https://github.com/bmorcelli/M5Stick-Launcher), copy
   `firmware/.pio/build/cardputer-adv/firmware.bin` to the SD card and install it from Launcher instead.
2. **Database.** Download the prebuilt one from Hugging Face,
   [Reytian/pocketpedia-enwiki-20261101](https://huggingface.co/datasets/Reytian/pocketpedia-enwiki-20261101)
   (10.8 GB), or build it yourself (see below). Copy the `wiki` folder to the root of the SD card, so that
   the card has `/wiki/W000.dat`, `/wiki/wiki.idx` and so on.
   `tools/copy_to_sd.py` copies it and reads every 8 MB block back to check it, which matters with cheap
   card readers.

## Keys

| | Home and search results | Article |
|---|---|---|
| Up / down | `;` `.` | `;` `.` (or `fn`+`;` `fn`+`.`) |
| Page up / down | `fn`+`,` `fn`+`/` | `,` `/` |
| Open, next page | Enter | Enter (at the end of a part: the next part) |
| Text size / brightness | | `-` `=` / `[` `]` |
| Surprise me | Tab | Tab |
| Back | | `del` or `` ` `` |
| Clear the search box | `fn`+`` ` `` | |

While a title is being typed, `fn`+`.` and `fn`+`;` type a full stop or semicolon (`St. Louis`). Long
articles are split into parts of about 24 KB; the header shows which part you are in.

**Wi-Fi** (only for the date): on the date screen press Tab, enter the network name and password (`opt`
shows or hides it), then Enter. The network is kept in the device's flash, unencrypted, and is used only
to fetch the time.

The reader also has a command interface on the USB serial port for testing (`help` lists the commands);
`tools/device/wr.py` and `tools/device/shot.py` drive it from a computer, and `tools/device/kbdtest.py`
checks the keyboard reader.

## Building the database

The tools in `tools/` (Python 3.13, `pip install -r tools/requirements.txt`) turn the official Wikipedia
dump into the `/wiki/` database. In outline:

1. Download the 71 parts of `enwiki-20261101-pages-articles` (25.9 GB) from dumps.wikimedia.org and
   check their SHA-1 sums.
2. `scan_dump.py` reads them once for link counts, country-code redirects and the math formulas that the
   cleaner cannot render (about 17 minutes).
3. `build_shards.py` cleans every article with `wikiclean.py` and compresses it (about 1.5-2 hours on a
   10-core Mac).
4. `assemble.py` writes the data files, the index and `wiki.sum` (a few minutes); `verify_db.py` reads it
   back the way the firmware does.
5. `copy_to_sd.py` copies it to the card.

`data/math-table.jsonl` (the ASCII rewrites of 115,105 formulas) and `data/country-codes.json` are used
by the cleaner. The summaries file (`summaries-gpt-6-sol.jsonl`, 216 MB) is too big for this repository
and is published separately; give it to `assemble.py`. You can also write your own with
`summarize.py`, which calls a model through the OpenAI Codex CLI (with a ChatGPT plan, about 3,000
summaries a minute with 64 parallel sessions).

[`tools/README.md`](tools/README.md) (in Chinese) has every step in detail, the cleaning rules, and how
the cleaner was checked: seven rounds of model audits on random articles, diffs of old and new cleaner
output on about 3,000 sample articles before every rebuild, and whole-database scans for leftover markup.
The database format is described at the top of [`firmware/src/main.cpp`](firmware/src/main.cpp).

## Data and licences

- **Code** (`firmware/`, `tools/`): MIT, see [LICENSE](LICENSE).
- **Data** (the database, the summaries, `data/`): CC BY-SA 4.0, because it is Wikipedia's text. It
  contains text written by Wikipedia contributors. The summaries, the ON THIS DAY digests and the formula
  rewrites were generated by an AI model (gpt-6-sol) and can contain mistakes. See
  [DATA-LICENSE.md](DATA-LICENSE.md).
- **Fonts and libraries**: see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

Wikipedia is a trademark of the Wikimedia Foundation. This project is not affiliated with or endorsed by
the Wikimedia Foundation.
