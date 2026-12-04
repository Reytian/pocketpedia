# 数据库的构建脚本

（English overview: `../README.md`.）

把英文维基百科的官方导出（2026-11-01，`pages-articles` 的 71 个分卷，共 25.9 GB）做成阅读器用的 `/wiki/` 数据库。数据格式写在 `../firmware/src/main.cpp` 开头的注释里。

依赖：Python 3.13，`pip install -r requirements.txt`（mwparserfromhell 0.7.2、Unidecode 1.4.0）。写摘要、改写公式和审查清洗效果要装好并登录 Codex CLI。这几个脚本每批调用一次 `codex exec`，每次都是一个新会话；命令行由 `codexcmd.py` 统一拼，它把 `~/.codex/config.toml` 里的 MCP 服务器全部关掉（批处理用不到工具）。不关的话，每个会话都要起一套 Node 进程，2026-11-27 同时跑 30 多个会话时机器负载超过了 100，建库也慢了一倍。它还关掉纯文本提示用不到的功能（浏览器和电脑操作、apps 和插件、hooks、启动时给登录 shell 拍快照等）：同样一句话的提示，开着要 43～51 秒，关掉后 18～26 秒。npm 装的 `codex` 只是个启动原生程序的 Node 脚本，这里直接调原生程序，每个会话省一个约 45 MB 的 Node 进程。

## 步骤

1. **下载**：分卷清单和 SHA-1 在 `https://dumps.wikimedia.org/enwiki/20261101/dumpstatus.json` 的 `jobs.articlesdump.files` 里。每个分卷下载后都要和 SHA-1 核对。在 Mac 上 3 路并行约 6 MB/s。
2. **扫描**（可选，但第 3 步会用到它的结果）：`scan_dump.py scan 下载目录/*.bz2` 读一遍全部分卷（8 个进程约 17 分钟），写出三样东西：
   - `country-codes.json`：国家代码和国名的对照（取自维基百科自己的重定向 `Template:Country data AUT` → `…Austria`，共 3186 个）。拷到 `../data/country-codes.json`，清洗时 `{{flagcountry|AUT}}`、`{{FRA}}` 就会写成 Austria、France。
   - `formulas.jsonl`：清洗程序转不成文字、只能显示 `[formula]` 的 `<math>` 公式（11.5 万个）。见下面「用模型改写公式」。
   - `inlinks.tsv`：每个条目被多少篇条目链接，用来挑下一批写摘要的条目。
3. **清洗**：`build_shards.py 下载目录 shards 9`。用 9 个进程，把每个分卷里的条目清洗成纯 ASCII 正文（`wikiclean.py`）：去掉图片、表格、信息框、参考文献、外链和分类；日期、单位换算等模板改成文字；标题、小标题、列表和二级列表各有一个标记字符。然后按 24 KB 一块压缩。重定向另存一份。它会盯着下载目录里的 `download.log`，哪个分卷下完就处理哪个。在 10 核的 Mac 上约 1.5 小时。`../data/` 里有 `math-table.jsonl` 和 `country-codes.json` 就会用上。
   清洗时的几条规则：
   - 表格整个去掉；只有前一段以冒号结尾（「……如下表：」）时留一行 `[table omitted]`，免得那句话悬空。只说明被删表格的一行（`Source:`、`Scores and results list …`、`Statistics accurate as of …`）也去掉。
   - `;Term` 这种加粗的伪标题，后面有正文就当小标题，后面什么都没有（底下原来是表格）就去掉。
   - `Literature`、`Sources`、`Notes` 这几个标题可能是书目，也可能是正文（比如「流行文化」下的 `===Literature===`）：底下几乎没有段落文字才去掉。
   - 实时数据算不出来的模板（`{{Slovak municipality|p}}` 的人口这类）连同所在的句子一起去掉；通胀换算只去掉那个片段。
   - 中文、日文汉字、阿拉伯文、希伯来文、泰文等转写不好的文字去掉（单个字母保留，比如讲字母的条目里的 alif (')）；给了罗马字的用罗马字。
   - 列表项里的换行（`<br>`、`{{br}}`）接成一行：后面是括号或小写字母就接一个空格（「Hannibal Hamlin (1861-1865)」），后面是完整的句子就用句号，否则用分号。正文里的换行仍然换行。表格残留的行（以 `|`、`!`、`{{` 开头，清洗时整行去掉）里的换行不拆开，免得换行后面那半行漏出来，比如法令列表里一行行的「(Repealed by …) }}」。
   - 只剩标点的行（`.`、`...`、`,,`、`[...]`，公式、图片或汉字去掉后留下的）去掉；单独一个句号接到前一段末尾。代码里常见的 `)`、`]`、`};` 不算。
   - 讲字母和读音的写法：`{{angbr|a}}`（⟨a⟩）写成 `<a>`，`{{IPAblink|a}}` 写成 `[a]`，`{{IPAslink|a}}` 写成 `/a/`。以前这些都被丢掉，字母条目里会出现「In English, is the indefinite article」这样缺字的句子。
4. **合并**：`assemble.py shards summaries.jsonl wiki` 生成 `W000.dat`、`W001.dat`…（每个不到 1.9 GB，因为 FAT32 单个文件不能超过 4 GB），`wiki.idx`、`wiki.ptr`、`wiki.top`、`wiki.good`、`wiki.sum` 和 `info.txt`，另外在旁边写一份 `wiki-articles.tsv`（每篇条目在哪个文件的什么位置，不用拷进卡）。约 4 分钟。
5. **核对**：`verify_db.py wiki "seven years' war" wwii "november 26"` 按设备的方式查找、打开、解压（连同摘要），并抽查 200 篇。再用 `junk_scan.py 上一版/wiki wiki` 和上一版比一遍残留（见最后「用模型审查清洗效果」的最后一段）。
6. **拷进 SD 卡**：卡插在读卡器上（Launcher 的 USB 模式太慢），运行 `copy_to_sd.py wiki /Volumes/CARDPUTER/wiki`。它先写进 `/wiki.new/`，再绕过 Mac 的文件缓存把每 8 MB 读回来和原件比对：读到不一样的先重读（这个读卡器偶尔读错，卡上其实是对的），重读三次还不对才重写那一块。全部对上之后才把旧的 `/wiki/` 改名为 `/wiki.old/`、`/wiki.new/` 改名为 `/wiki/`。它不删任何东西，`/wiki.old/` 确认新数据能用后自己删。中途断了再运行一遍就接着做。10.5 GB 约要半小时（写约 11 MB/s，读约 18 MB/s）。

## 摘要

摘要单独放在 `wiki.sum` 里，不在大数据文件里。以后摘要多了，只要重新生成这一个文件（几十 MB）拷进卡的 `/wiki/`，用 Launcher 的 USB 模式也行：

```bash
make_sum.py wiki-articles.tsv summaries.jsonl wiki.sum
```

`make_sum.py` 和 `assemble.py` 只读一个摘要文件，几批摘要要先按顺序接成一个（同一个标题以后面的为准，所以日期页的「On this day」放最后）。2026-11-27 那次是这样接的：

```bash
cat summaries.jsonl summaries-l5.jsonl summaries-t4a.jsonl summaries-t4b.jsonl \
    summaries-t5a.jsonl summaries-t5b.jsonl summaries-t6a.jsonl summaries-t6b.jsonl digests.jsonl > all-summaries.jsonl
```

前两个是热门、基础条目（Level 3～5）和特色、优良条目（共 106,544 篇），`t4` 是最长的 160,291 篇，`t5` 是被链接最多、还没有摘要的 249,005 篇（2026-11-27 凌晨额度用完时写完了 35,880 篇，上午额度恢复后写完），`t6` 是接下来被链接最多的 248,190 篇（链接数 8,981 到 53；排名时把 `t5` 的导语也当作已有摘要排除），最后是 366 个日期页。接好的文件存成 `../data/summaries-gpt-6-sol.jsonl`：写完 `t5` 时共 516,206 篇，写完 `t6` 时共 764,395 篇；2026-11-27 下午的 v7 数据库里有 764,389 篇摘要（6 个标题找不到条目），`wiki.sum` 175 MB。2026-11-27 上午的 v6 数据库接的是当时写好的 321,961 行，其中 321,955 篇有摘要（6 个标题找不到条目）。

1. **选条目**，按优先次序分几批：
   - `rank_popular.py pop`：最近 36 个月每月浏览量前 1000 的条目，加总排序。
   - `vital_titles.py 4 vital4.json "Seven Years' War"`：维基百科选定的基础条目（Vital articles）。Level 3 约 1000 篇，Level 4 约 1 万篇，Level 5 约 5 万篇；后面可以加几个额外的标题，排在最前面。只看浏览量会偏向当下热门的人物、影视和新闻，基础条目补上了历史、科学这些经典主题。
   - `leads_from_shards.py … --good`：全部特色条目和优良条目，也就是 Surprise me 会挑的那些。
   - 最长的条目。
   - `rank_inlinks.py scan/inlinks.tsv shards ranked.json --top 250000 --exclude 已有摘要.jsonl`：按被链接的次数排，跳过已经有摘要的。
2. **取导语**：`leads_from_shards.py shards leads.jsonl --ranked ranked.json --exclude summaries.jsonl` 从清洗好的分片里取每篇开头的正文（不联网）。`fetch_leads.py` 是早先用维基百科 API 取导语的版本。
3. **写摘要**：`summarize.py leads.jsonl summaries.jsonl --workers 10 --batch 40` 用 Codex CLI 调 gpt-6-sol（推理强度 low，只读沙箱），为每篇写 2～3 句、不超过 55 个词的摘要。中断了可以接着跑；遇到用量上限会自己等（2 分钟起，最长 30 分钟一次），额度恢复后接着写。10 个并发约每分钟 560 篇，两批同时跑也没碰到限流；2026-11-27 上午两批各开 24 个并发（`--workers 24`），合计约每分钟 1,270 篇，同样没碰到限流。并发多了瓶颈在本机：每个会话约 180 MB 内存，见开头关于 MCP 服务器的说明。改用 `codexcmd.py` 的精简调用后，两批各 32 个并发合计约每分钟 3,200 篇；这差不多到顶了，新开 32 个会话的那一刻碰到过几次 429（Too Many Requests），脚本等 2 分钟后照常接着写。
4. **On this day**：`date_digests.py shards digests.jsonl` 让模型从 366 个日期页（如 November 26）的 Events 里各挑 5～6 件最值得知道的事，写成「年份: 一句话」，用 `|` 隔开当作这一页的摘要；模型给的年份必须在原页里出现过，否则丢掉那一条。阅读器把这种摘要显示成「ON THIS DAY」下的列表。
5. 写好的摘要都存在 `../data/summaries-gpt-6-sol.jsonl` 里，重建时直接用，不用再调模型。

## 用模型改写公式

`scan_dump.py` 找出的公式交给 `math_rewrite.py scan/formulas.jsonl math-table.jsonl --workers 12`：每次 60 个（或 6000 个字符），让 gpt-6-sol 写成小屏幕上能读的 ASCII 线性写法，比如 `\sum_{i=1}^n x_i` → `sum_(i=1)^n x_i`，矩阵写成 `[[a, b], [c, d]]`，分段函数写成 `1 if x > 0; 0 otherwise`。模型常在回答里夹着 Unicode 符号，先把常见的换成提示里要的 ASCII 写法（希腊字母写名字，`≤` 写 `<=`，`→` 写 `->`，`²` 写 `^2`……）；换完仍超过 400 个字符（`--max-text`，提示里要求 300 以内）、带非 ASCII 字符或还留着 LaTeX 命令（`\alpha` 这类）的丢掉，那几个公式仍显示 `[formula]`。反斜杠本身可以留：它是差集的写法（`X \ C`）。早先的版本见到反斜杠就丢，丢掉的大多是差集公式。丢掉的回答和原因记在 `math-table.dropped.jsonl`，每次开跑先按现在的规则重判一遍，过关的收回去，其余的跳过，加 `--retry-dropped` 才重问。可以中断后接着跑。先按出现次数、再按条目重要性排好次序（`formulas-ordered.jsonl`），重要的先改。把结果拷到 `../data/math-table.jsonl`，重做第 3 步以后的步骤。2026-11-27 上午的 v6 数据库用的还是 115,259 个里改写好的 103,964 个（90%）。当天上午额度恢复后全部改完：115,105 个（99.9%）有了 ASCII 写法，另有 125 个的 LaTeX 超过 1,500 个字符（`--max-latex`）没有送去改，29 个回答不合格，这些仍显示 `[formula]`；2026-11-27 下午的 v7 数据库用上了。改写到 87% 时抽查过：2,358 篇抽样条目里 `<math>` 用了 3,167 次，只剩 14 处显示 `[formula]`。

## 用模型审查清洗效果

`audit_sample.py` 从几个分卷里抽条目（每卷 40 篇随机加 20 篇基础条目），存下原始 wikitext 和清洗结果；`audit_llm.py` 让 gpt-6-sol 逐篇对照，列出清洗后丢掉的字词、残留的标记和读不通的句子（不算有意删掉的信息框、表格、参考文献等）。据此修改 `wikiclean.py`，再重跑第 3 步以后的步骤。

改清洗程序时，先拿新旧两版在所有抽样条目上各跑一遍，逐条看变化（加了什么、少了什么），确认没有改坏别的地方，再重建。每轮都用没看过的新分卷抽样，免得只修了眼前这几篇。

第 7 轮（2026-11-27 上午，v6 的清洗程序）从 20 个没抽过的分卷抽了 1,189 篇，80% 没有任何问题（第 6 轮约 75%），模型列出 300 处。大半是有意的删除（`{{langx}}` 里的西里尔、阿拉伯文原名，`{{IPA}}` 音标，表格）或只出现一两次的模板。据此补上的：化学式 `{{chem|Al(CH|3|CO|2|)|3}}` 原来只剩第一段「Al(CH」、`{{chem2}}` 里的 `\s` `\d` 键；地震震级 `{{M|w|7.9}}` 丢了数字；`{{Currency|1.5 million|code=euro}}` 被写成美元、`amount=` 的金额丢了；`{{A£|4000}}`（澳镑）；`{{tmath}}` 改走公式那一套；`{{times|2|3}}` `{{×|13.2|9.2}}`（矩阵大小、尺寸）；`{{SimpleNuclide}}`；`{{char|–}}`；`{{respell}}` 里 `_` 是词间空格；`{{section link|页|节}}` 写成「页: 节」；小行星的暂定编号 `{{mp|2003 CN|16}}` 和 `{{MoMP}}`（小行星条目开头那句原来是「provisional designation, is a…」）；橄榄球联盟的位置 `{{rlp|hb}}` → halfback、`{{nwrut|Australia}}`；`{{tram}}` `{{lnl|BJS|Daxing}}`（Daxing line）；`{{IoMTT|2005}}`；`{{birth year from age at date}}`；`{{As of|…|since=y}}` 写成 since；`{{BH|7|614–615}}`；`{{cast list|…}}` 里的演员表；`{{val|e=45|u=joule}}` 写成 10^45；`<nowiki>'</nowiki>s` 的撇号；引用后面 `<sup>:275</sup>` 这样的页码去掉；`Literature cited` 节去掉；降号 `B♭` → Bb（原来变成「B」，「key of E♭」读成了 E 调）、`‰` → per mille、`€` 后面加空格、年份前的 `†` → d.。对比时改坏过两处，又改了回来：`†` 在生物分类里表示灭绝，只有后面跟着年份才是「去世」；`<nowiki>''</nowiki>` 是原文要显示的两个撇号，只换单独一个撇号。

取第 6 批摘要的导语时又发现，年份条目（1984、1916……约 100 篇）开头多一行「the novel」「the radio frequency」：年份条目顶上的提示模板 `{{About year|1984|the novel|…}}` 被「名字以 year 结尾、第一个参数是年份」的赛季年份规则当成了正文。顺手扫了 v6 全库「正文第一行是短的小写片段」的条目（`firstline.py`，半分钟），又找到两类：宝石条目开头的「diamonds」（`{{Diamonds}}` 是导航框，不是扑克花色 `{{diams}}`），以及 `{{rquote|right|…}}` 把对齐参数「right」当成了引文。三处都已修好。

另一个找问题的办法是数「正文里渲染成空的模板」：对抽样条目里前后都有文字的模板调用 `wikiclean.tpl()`，按名字统计哪些输出为空，排除脚注、维护标签这类本来就该去掉的，剩下的就是该补的（`{{fraction}}`、`{{height}}`、`{{sm}}`、`{{Ma}}`……）。列表项开头的模板单独数一遍（体育条目里的 `{{hbwy|EGY}}` 这类国家代码模板就是这样找到的）。

第三个办法是在建好的数据库里找「缺了一个词」的痕迹：`,,`、`in and and`、`from to.`、`such as,`、`pronounced.` 这类写法，十有八九是那里有个模板没转出来。抽几处回原文一看就知道是哪个模板。2026-11-27 这样补上了 `{{angbr|a}}`（字母条目里的 ⟨a⟩）、`{{harvtxt}}`（正文里点名的作者和年份）、`{{mpl}}`（小行星编号）、`{{BCE}}` `{{AH}}`（纪年）、`{{AFLW|Ade}}`（澳式足球女子联赛的球队）、`{{Date|October 7, 2017|MDY}}`、`{{Yuan}}` `{{Philippine peso}}`、扑克花色 `{{spades}}` `{{Diams}}`、`{{rn|IX}}`、棒球等赛季年份 `{{mlby|1973}}` `{{by|1966}}`（球员条目里的「from 1973 to 1992」）、股票代码 `{{NYSE|IBM}}`、橄榄球和板球的国家队 `{{ru|ENG}}` `{{cr|AUS}}`，以及 `pronounced` 后面的 `{{IPAc-en}}`。这次扫的是建好的数据库里两个数据文件开头的各几万篇；这些模板在随机抽样里太少，模型审查和模板统计都碰不到。

每次重建后还要用 `junk_scan.py 旧数据库 新数据库` 把两版的全部条目各扫一遍（空闲时每版不到一分钟），按类数残留的行：模板括号、`|参数=`、`|` 开头的行、只有标点的行、`,,,`、维基标记，再列出哪些条目变多了、各举一行。抽样对比查不到只出在一小类条目里的问题：2026-11-27 的 v5 改了换行的规则，437 个英国、威尔士和北爱尔兰的法令列表因此漏出约 3 万行「(Repealed by …) }}」，而 2,384 篇抽样条目里一篇法令列表也没有。代码示例、`|x|` 这样的公式也会算进去，所以要看哪些条目变多了，而不是看总数。

## 字体

阅读器正文有 12、14、16、18、20、24 像素六档（正文里按 `-` `=`），默认 16。M5GFX 自带的 DejaVu 只有 9、12、18、24，中间几档是 `make_font.py` 用同一个 DejaVuSans.ttf 转出来的 Adafruit GFX 字体（`../firmware/src/fonts/DejaVu14.h` 等，只含 ASCII，每档 1～2 KB）：

```bash
python make_font.py DejaVuSans.ttf 16 DejaVu16 ../firmware/src/fonts/DejaVu16.h
```

要 Pillow 和 matplotlib（matplotlib 里自带 DejaVuSans.ttf，也用它的 FreeType 取微调后的字宽）。转出来的字形和 M5GFX 的约定一致：单色渲染、裁到墨迹、字宽是微调后的宽度加 1 像素、行距是字号加 1；12 像素时 95 个字符里有 83 个和 M5GFX 的 DejaVu12 大小位置完全相同。原来默认的 12 像素在这块 1.14 英寸的屏幕上看着费劲，所以加了这几档、默认改成 16。

## 设备上的测试工具（`device/`）

阅读器在 USB 串口上有一套命令，输入 `help` 能看到。电脑上要先装 pyserial：

```bash
uv run --no-project --with pyserial python device/wr.py /dev/cu.usbmodem21101 10 "q world war" "o 123" dump
uv run --no-project --with pyserial python device/shot.py /dev/cu.usbmodem21101 screen.png "k {tab}"
```

`wr.py` 依次发送命令并打印回复，`shot.py` 截屏存成 PNG。`k` 命令模拟按键，`{enter}`、`{bs}`、`{esc}`、`{up}`、`{down}`、`{left}`、`{right}`、`{tab}`、`{opt}` 是特殊键，`{x*5}` 表示连按 5 次。Wi‑Fi 页显示着密码的时候，截屏会被拒绝；`wifi` 命令只显示密码的长度。

`k` 绕过键盘，直接把键交给界面。键盘本身（2026-12-04 起）由 `../firmware/src/kbd.cpp` 读，不再用 M5Cardputer 1.2.0 自带的 TCA8418 读法：那套读法等中断边沿置一个标志再读，按键事件要是恰好落在它回读中断状态和清掉标志之间，标志清了，中断线却一直是低电平，不会再有新的边沿，键盘从此没反应，按着的键也一直算按着，只能重启。现在直接看中断线的电平（低电平就是芯片里有事件），每 50 ms 左右再问一次芯片里存了几个事件兜底；芯片的 10 个事件的队列溢出过，就把所有键都算松开。和键盘有关的命令：

- `kbd`：读到的事件数、中断线电平、芯片寄存器、当前按着的键，以及库据此算出的 keysState（打出的字符、fn、shift 等）。`edge_irq=off` 说明库原来的中断已经摘掉了。
- `kbd log`：最近 96 个按键事件（时间、按下 `+` 或松开 `-`、哪个键、之后按着几个键）。手动按一阵键以后用它核对：每个按下都该有对应的松开，最后 `kbd` 显示 `held: none`。
- `kbd ev 8f 0f`：把原始的事件字节（键号是行×10+列+1，按下再加 0x80）交给同一个读键程序，和从芯片读到的一样处理；`kbd ovf` 假装队列溢出了。

`kbdtest.py` 用这两个命令测打字、shift 等修饰键、`fn` 组合、按住 `.` 连续滚动、一次塞进 10 个事件、两个键交叠着按（上一个还没松开就按下一个）、溢出、删除和打开条目，最后回到首页、清空搜索框：

```bash
uv run --no-project --with pyserial python device/kbdtest.py /dev/cu.usbmodem21101
```
