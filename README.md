# 🐶 小狗搜索 puppy-search

**真正自有爬虫 + 自有索引 + 自有排序的搜索引擎**——不是套壳调用别人搜索结果。
无广告、无竞价排名、无追踪。纯 Python 标准库（sqlite3 FTS5），零第三方依赖。

> 诚实说明：规模远不及 Google/Baidu。它爬你给的种子站点、索引你的本地文件，
> 在你自己的索引里搜索。种子越多、爬得越久，索引越大。

## 功能

- **🌱 自动喂种子**：内置 36 个公开种子站点（百科/开发/开源/科技/博客/学术/生活
  分类标注），一键装清单并逐站爬取建索引；种子可增删、启用/禁用、导入/导出
- **定时自动重爬**：软件内调度（GUI 开关）或系统计划任务（schtasks/crontab
  命令一键生成），增量更新保鲜
- **爬虫**：种子 URL 队列、遵守 robots.txt、同域限速（默认每站 1 秒 1 页）、
  深度/页数限制、URL 去重、提取标题/正文/链接/图片 alt，增量更新（内容没变跳过）
- **索引**：SQLite FTS5 倒排索引；中文内置词典最大匹配+单字/双字组兜底、
  查询去中英停用词（见下）；BM25 + 标题加权（×10）+ 新鲜度 + 站点权重/域名质量分
- **sitemap 喂种子**：解析 robots 的 `Sitemap:` 行与 `/sitemap.xml`（含
  sitemapindex 递归一层、.gz、priority 优先），同站 URL 入爬取队列，守 robots 限速
- **站点权重/屏蔽**（Brave Goggles 式）：域名加分/降权（-3..3）或屏蔽；
  自动域名质量分（.edu/.gov/https/正文长度，小幅微调）
- **结果聚类**：近重复（同哈希/SimHash/Jaccard）折叠为一条并标注「+N 相似」
- **语义/混合检索**：TF-IDF 余弦（轻量词频向量，非神经 embedding）+
  BM25 与语义 RRF 融合；相似文档推荐；排序（相关度/最新/最旧）
- **分面聚合**（Elasticsearch 式）：搜索结果附站点/类型/来源/时间分面
  （近1天/7天/30天/更早 + 按月桶），聚类折叠前统计、数字真实
- **查询 DSL**：JSON bool 查询（must/should/filter/must_not/
  minimum_should_match，可嵌套）+ match/multi_match（字段 boost）/
  match_phrase/term/terms/range（fetched_at，支持 `now-7d`）/match_all，
  aggs（terms/date_histogram）、highlight、sort、from/size；非法 DSL
  安全报错（CLI 退出码 2 / API 400），不崩、不拼 SQL、字段白名单
- **多片段高亮**：标题+正文多片段（fragment_size/number_of_fragments/
  pre/post_tags 可调），按命中覆盖排序；`highlight` 字段 + 兼容 `snippet`
- **同义词词典**：内置 16 组（电脑=计算机=computer 等）+ 自定义增删持久化，
  查询自动 OR 扩展（`--no-synonyms` 可关），不改索引、无需 reindex
- **排序权重可调**：标题/正文 BM25 权重 + 新鲜度/站点/质量倍率参数化，
  带范围校验（非法报错）；CLI/API/Web/GUI 均有入口
- **索引统计/健康**：文档数、库大小、平均正文、最近爬取、过期文档、
  类型/站点分布；健康 green/yellow/red + 原因 + 完整性检查
- **搜索**：网页界面（本地 http）+ GUI + CLI；关键词高亮摘要、分页、站点过滤、
  分类标签（全部/网页/新闻/视频/本地文件/图片）、快照查看（存正文）
- **高级语法**：`"短语"`、`-排除词`、`site:域名`、`filetype:md`、`kind:video/news/file`
- **bang 快捷**（SearXNG/DDG 式，只限自有索引）：`!news/!video/!file/!web`
  限定类型、`!local` 只搜本地文件、`!img/!images` 走图片搜索；可链式
  （`!news 搜索引擎`，条件取交集、多个 kind 以最后一个为准）；未知
  `!xxx` 保留为普通词并提示，不静默吞掉
- **RSS/Atom 摄入**：订阅源条目入自有索引（`rss` 命令，文件或 URL；
  kind 按链接判定、去 HTML、重复摄入去重；拒绝 DOCTYPE/ENTITY 防 XXE）
- **评分解释 explain**：每条结果可看 `score_breakdown` 分量明细
  （BM25/新鲜度/站点权重/质量分，或语义/RRF），分量之和 = score
- **OpenSearch 集成**：网页版 `/opensearch.xml`，浏览器可把小狗搜索
  加为搜索引擎（查询走 `/search?q={searchTerms}`）
- **图片搜索**：按图片 alt 文本 + 文件名索引
- **本地文件索引**：指定文件夹的 txt/md/代码文件，与网页结果分开标注，增量更新
- **搜索建议**（历史+标题）、**纠错**（编辑距离「你是不是要找」）、**相关搜索**
- **热搜榜**（本地统计）、**收藏 / 历史**、**隐私模式**（不记历史）
- **即时答案**：计算器 `12*8`、单位换算 `5 km to mile`、百分比 `200的15%`、
  离线词典翻译 `翻译 puppy` / `中文翻译 搜索`、本地日期 `今天星期几`（全本地，不联网）
- **深色模式**（网页版 + GUI）
- **JSON API**：供其他小狗软件调用（见下）

## 用法

```bash
python puppy_search.py            # GUI（无参数，点「🌱 自动喂种子」）
python puppy_search.py feed                       # 自动喂种子：装内置清单+逐站爬取
python puppy_search.py feed --category 百科 --category 科技   # 只喂某几类
python puppy_search.py seeds                      # 种子列表（分类/启用/上次爬取）
python puppy_search.py seeds --add https://example.com --category 博客 --name 示例
python puppy_search.py seeds --disable https://example.com/   # 禁用（--enable 恢复）
python puppy_search.py seeds --export seeds.json  # 导出（.txt 也可以）
python puppy_search.py seeds --import seeds.json  # 导入
python puppy_search.py schedule --every-hours 24 --daemon    # 软件内定时重爬
python puppy_search.py schedule --commands        # 生成系统计划任务命令
python puppy_search.py crawl                      # 爬种子站点（只爬启用的）
python puppy_search.py crawl https://example.com --depth 2 --max-pages 50
python puppy_search.py index-files ~/Documents    # 索引本地文件夹
python puppy_search.py crawl https://example.com --sitemap   # 先解析 sitemap 喂种子
python puppy_search.py sitemap https://example.com/          # 只列 sitemap URL
python puppy_search.py search 搜索引擎
python puppy_search.py search 爬虫 索引 --mode hybrid         # keyword/semantic/hybrid
python puppy_search.py search 计算机                          # 同义词扩展（电脑/computer）
python puppy_search.py search python --title-weight 0 --body-weight 5  # 权重可调
python puppy_search.py dsl '{"query":{"bool":{"must":[{"match":"搜索引擎"}],"must_not":[{"term":{"kind":"video"}}]},"aggs":{"by_site":{"terms":{"field":"site"}}}}'
python puppy_search.py synonyms --add 教程 指南               # 同义词增删（--remove）
python puppy_search.py health                                 # 索引健康 green/yellow/red
python puppy_search.py weights --set example.com 1.5         # 站点加分（--block 屏蔽）
python puppy_search.py similar 1                             # 与文档1相似的
python puppy_search.py reindex                               # 升级分词后重建索引
python puppy_search.py search "python 教程" site:python.org
python puppy_search.py search '!news 搜索引擎'          # bang：只看新闻（!local/!img/!video 同理）
python puppy_search.py search 搜索引擎 --explain        # 评分明细（分量之和=score）
python puppy_search.py rss feed.xml                     # 摄入 RSS/Atom 文件（也可给 URL）
python puppy_search.py images 小狗
python puppy_search.py serve                      # 网页版 http://127.0.0.1:8765/（含 /seeds 种子页）
python puppy_search.py stats / hot / history / favorites
```

索引数据库默认在 `~/.puppy-search/index.db`（可用 `PUPPY_SEARCH_HOME` 改目录）。

## JSON API（只监听 127.0.0.1:8765）

| 接口 | 说明 |
|---|---|
| `GET /api/search?q=&page=&kind=&site=&mode=&sort=&private=1&title_weight=&body_weight=&synonyms=0&explain=1` | 搜索+分面+高亮+同义词+即时答案；q 可带 bang，返回 `bangs`；`explain=1` 带评分明细 |
| `GET /opensearch.xml` | OpenSearchDescription（浏览器加搜索引擎用） |
| `POST /api/dsl`（JSON 体）/ `GET /api/dsl?dsl=` | 查询 DSL（bool/aggs/highlight/weights），非法回 400 |
| `GET/POST /api/synonyms` | 同义词词典查看/增删（POST `{term,synonym}`，`remove:1` 删除） |
| `GET /api/health` | 索引健康 green/yellow/red+原因 |
| `GET /api/similar?id=` | 相似文档（TF-IDF） |
| `GET /api/weights?site=&weight=&blocked=1` | 站点权重/屏蔽/质量分 |
| `GET /api/images?q=` | 图片搜索 |
| `GET /api/suggest?q=` | 搜索建议 |
| `GET /api/hot` / `/api/stats` | 热搜 / 索引统计 |
| `GET /api/favorite?url=&title=` | 收藏（`&remove=1` 取消） |
| `GET /api/seeds`（`?builtin=1` 先装内置清单） | 种子分类与列表 |
| `POST /api/feed` | 后台自动喂种子（状态看 `/api/seeds` 的 feed 字段） |

## 中文分词说明

零依赖内置词表（数百常用词，`searchcore/lexicon.py`）：词典最大匹配让
「搜索引擎/机器学习」成为完整 token，CJK 单字+双字组兜底未登录词；
查询侧去掉中英停用词、多字词只用双字组（兼容旧索引）。词表远小于
jieba，长句/生词仍不如大词典分词。升级后跑 `reindex` 让词典词进索引。

## 路线图（还没做，不假装）

- ~~v1.1 自动喂种子+定时重爬~~、~~v1.2 sitemap/词典分词/站点权重/聚类/
  TF-IDF 语义混合/离线翻译~~、~~v1.3 分面聚合/查询 DSL/多片段高亮/
  同义词/权重可调/索引健康~~、~~v1.4 bang 快捷/RSS 摄入/explain/
  OpenSearch~~（已完成）
- v1.5：可选 jieba/本地 embedding 增强、中文拼写纠错、天气即时答案（需联网数据源）、RSS 定时订阅/OPML
- v1.6：分布式/P2P 索引共享（YaCy 式）
- v2.0：安卓版、与小狗工作台内嵌整合

## 开发

```bash
python -m unittest discover -s tests -v   # 63 个测试
python build.py                            # PyInstaller 打包
```

无广告、无捆绑、无弹窗。爬虫遵守 robots.txt 并限速，请勿用它骚扰网站。

## RAG问答管线（v1.5）
`python -m searchcore.rag demo|eval|ask "问题" --files a.md b.txt|chunk <文件> --strategy heading|gui`。
切块策略+BM25/TF-IDF 混合检索+引用出处+recall@k/MRR 评估。
诚实：无内置大模型时抽取式回答（原文摘录+引用），非生成式。
