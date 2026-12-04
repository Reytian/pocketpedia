# PocketPedia（口袋百科）

给 M5Stack Cardputer ADV 用的离线英文维基百科。整部百科（725 万篇条目，连同重定向共 1,725 万个可搜索的标题）以干净的纯文本存在 microSD 卡上；其中 764,389 篇正文前面有一段摘要；首页有 **Today in history**（历史上的今天）和 **Surprise me**（随机看一篇）。

English: [README.md](README.md).

| 首页 | 搜索 |
|---|---|
| ![首页：Today in history 和 Surprise me](screenshots/home.png) | ![搜索 world war i 的结果](screenshots/search.png) |
| **正文，16 像素（默认）** | **同一篇，20 像素** |
| ![Seven Years' War，开头是摘要](screenshots/text-16px.png) | ![Seven Years' War，20 像素](screenshots/text-20px.png) |

## 功能

- **搜索**：打标题的开头，不分大小写。重定向也在索引里，打 `wwii` 会打开 World War II。
- **干净的正文**：去掉了图片、表格、信息框、参考文献、外链和导航框；日期、单位换算、国家代码等几百种模板写成了文字；保留小标题和两级列表；数学公式写成一行 ASCII（`sum_(i=1)^n x_i`）。
- **摘要**：764,389 篇条目开头有 2～3 句摘要（SUMMARY）：浏览量最高的、维基百科选定的基础条目（Level 3～5）、全部特色和优良条目、最长的和被链接最多的条目。摘要由 AI 写成，见下面「数据和许可」。
- **Today in history**：打开今天的日期页（比如 November 27），开头的 ON THIS DAY 是从这一天的大事里挑出的五六件。Cardputer 没有断电后还走时的时钟，所以阅读器会请你输入日期；设置了 Wi‑Fi 的话就联网（NTP）对时。输入的日期会写进芯片时钟，也可以带上时间（`11-28 21:30`）。这个时钟在关掉电源开关之前一直走，在 M5Launcher 里切换应用也不会丢，到了午夜会翻到第二天；只输日期时按中午 12 点算。
- **Surprise me**：随机打开一篇特色条目或优良条目（共 57,255 篇）。
- **字号**：12～24 像素六档，默认 16；亮度可调；都会记住。

## 需要什么

- 一台 M5Stack Cardputer ADV。老款 Cardputer 没有试过。
- 一张 FAT32 格式、至少空出 12 GB 的 microSD 卡。数据库 10.8 GB，分成 6 个数据文件，每个不到 1.9 GB（FAT32 放不下 4 GB 以上的文件）。
- 装了 [PlatformIO](https://platformio.org/) 的电脑用来编译固件，再加一个 USB 读卡器拷数据库（Cardputer 自己的 U 盘模式拷 10 GB 太慢）。

## 安装

1. **固件**：`cd firmware && pio run -t upload`，编译后作为机器上唯一的程序刷进去。如果用 [M5Launcher](https://github.com/bmorcelli/M5Stick-Launcher)，就把 `firmware/.pio/build/cardputer-adv/firmware.bin` 拷到卡上，在 Launcher 里安装。
2. **数据库**：从 Hugging Face 下载建好的（[Reytian/pocketpedia-enwiki-20261101](https://huggingface.co/datasets/Reytian/pocketpedia-enwiki-20261101)，10.8 GB），或者自己建（见下面），把 `wiki` 文件夹拷到卡的根目录，也就是卡上要有 `/wiki/W000.dat`、`/wiki/wiki.idx` 等文件。`tools/copy_to_sd.py` 拷完会把每 8 MB 读回来核对，便宜的读卡器偶尔会读错，这一步有用。

## 按键

| | 首页和搜索结果 | 正文 |
|---|---|---|
| 上 / 下 | `;` `.` | `;` `.`（或 `fn`+`;` `fn`+`.`） |
| 翻页 | `fn`+`,` `fn`+`/` | `,` `/` |
| 打开 / 下一页 | Enter | Enter（读到一部分的末尾进下一部分） |
| 字号 / 亮度 | | `-` `=` / `[` `]` |
| 随机条目 | Tab | Tab |
| 返回 | | `del` 或 `` ` `` |
| 清空搜索框 | `fn`+`` ` `` | |

打标题时要输入句点或分号（比如 St. Louis），按 `fn`+`.` 或 `fn`+`;`。长条目分成每部分约 24 KB，标题栏右边显示第几部分。

**Wi‑Fi**（只用来对时）：在输入日期的那一页按 Tab，填网络名和密码（`opt` 显示或隐藏密码），按 Enter。网络名和密码存在机器的闪存里，没有加密，只用来取时间。

阅读器在 USB 串口上还有一套测试用的命令（输入 `help` 能看到），电脑上用 `tools/device/wr.py` 和 `tools/device/shot.py` 操作，`tools/device/kbdtest.py` 测键盘。

## 建数据库

`tools/` 里的脚本（Python 3.13，`pip install -r tools/requirements.txt`）把维基百科的官方导出做成 `/wiki/` 数据库：下载 `enwiki-20261101-pages-articles` 的 71 个分卷（25.9 GB）并核对 SHA-1；`scan_dump.py` 扫一遍；`build_shards.py` 清洗、压缩（10 核的 Mac 约 1.5～2 小时）；`assemble.py` 合并成数据库；`verify_db.py` 核对；`copy_to_sd.py` 拷进卡。每一步的细节、清洗规则和检查清洗效果的方法写在 [`tools/README.md`](tools/README.md)。

`data/` 里的 `math-table.jsonl`（115,105 个公式的 ASCII 写法）和 `country-codes.json` 清洗时会用到。摘要文件 `summaries-gpt-6-sol.jsonl`（216 MB）太大，不放在仓库里，另外发布；建库时交给 `assemble.py`。也可以用 `summarize.py` 通过 OpenAI Codex CLI 自己写。

## 数据和许可

- **程序**（`firmware/`、`tools/`）：MIT，见 [LICENSE](LICENSE)。
- **数据**（数据库、摘要、`data/`）：CC BY-SA 4.0，因为内容是维基百科的文字，作者是维基百科的贡献者。摘要、ON THIS DAY 和公式的改写是 AI 模型（gpt-6-sol）生成的，可能有错。见 [DATA-LICENSE.md](DATA-LICENSE.md)。
- **字体和程序库**：见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。

Wikipedia 是维基媒体基金会的商标。本项目与维基媒体基金会无关，也没有得到它的认可。
