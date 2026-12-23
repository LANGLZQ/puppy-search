# 更新日志

## v1.5.0（2026-12-23 助手五C组）
- RAG 问答管线（对标 RAGFlow + RAGAS/LlamaIndex 评估，独立模块 searchcore/rag.py）：
  切块策略（段落/标题结构/固定窗+重叠/问答对）、混合检索（BM25+TF-IDF 余弦
  向量式打分，RRF 融合，alpha 可调，分项可解释）、引用出处拼装（[n]+来源/
  块号/偏移）、召回评估集（recall@k/precision@k/MRR/hit-rate）、抽取式回答
  （诚实标注无内置大模型时为原文摘录非生成）、给大模型的带引用 prompt 拼装。
  CLI: python -m searchcore.rag chunk/ask/eval/demo/gui。
- 测试 63 → 77（新增 test_rag_c.py 14 个），全过；CLI demo/ask 自我使用通过。
## v1.4.0（2026-12-22）
调研 SearXNG/Meilisearch/Typesense/YaCy/Elasticsearch 后落地
（见 RESEARCH.md「v1.4 轮」），真实现不刷版本：
- 内部 bang 快捷（学 SearXNG/DDG，只限自有索引）：`!news/!video/!file/
  !web` 限定 kind、`!local` 限定本地文件、`!img/!images` 走图片搜索；
  可链式（交集、多个 kind 以最后一个为准）；未知 bang 保留为普通词并
  明确提示不静默吞；`search()` 返回 `bangs`/`bang_hint`，CLI/Web/GUI
  提示文案同步（BANG_HELP）
- RSS/Atom 订阅源摄入：`parse_feed` 解析 RSS2.0/Atom（title/link/
  summary/content/published），拒绝 DOCTYPE/ENTITY 防 XXE，条目≤200、
  字段截断、去 HTML；`Index.ingest_feed_text` 入索引（kind 按链接判定、
  相对链接补全、重复摄入去重计 unchanged）；CLI `rss <文件或URL>`
- 评分解释 explain（学 ES _explain/Meilisearch _rankingScore）：
  `search(..., explain=True)` 每条带 `score_breakdown`，components
  （bm25/新鲜度/站点权重/质量分，或语义/RRF 分量）之和 = score，
  detail 给原始量与权重；CLI `search --explain`、API `explain=1`
- OpenSearch 浏览器集成（学 SearXNG）：Web `/opensearch.xml`
  （OpenSearchDescription 指向 `/search?q={searchTerms}`），页面 head
  加 `link rel=search`，浏览器可把小狗搜索加为搜索引擎
- 63 个测试全过（新增 test_v14.py 16 个）；临时 DB 自我使用
  （CLI rss 摄入本地 feed + bang 搜索 + --explain）

## v1.3.0（2026-12-22）
调研 Elasticsearch（重点）/OpenSearch/Meilisearch/Typesense/Solr 等后落地
（见 RESEARCH.md），真实现不刷版本：
- 分面聚合：结果附站点/类型/来源/时间分面（近1天/7天/30天/更早+按月），
  聚类折叠前对全部命中统计；CLI/Web chips/GUI 同步显示
- 查询 DSL：JSON bool（must/should/filter/must_not/minimum_should_match，
  可嵌套）+ match/multi_match（title^boost）/match_phrase/term/terms/
  range（fetched_at，now-7d）/match_all，aggs terms/date_histogram、
  highlight/sort/from/size/weights；非法 DSL 安全报错不崩（字段白名单、
  不拼 SQL）；CLI `dsl`、API `POST /api/dsl`、GUI「DSL查询」
- 高亮片段增强：标题+正文多片段、fragment_size/number_of_fragments/
  pre/post_tags 可调、按覆盖排序；结果新增 `highlight`，`snippet` 兼容
- 索引统计/健康：文档数/库大小/平均正文/最近爬取/过期/分布；
  `health` green/yellow/red+原因+完整性检查（CLI/API/GUI/Web）
- 别名/同义词词典：内置 16 组+自定义增删持久化，查询 OR 扩展
  （`synonyms` CLI、`/api/synonyms`、GUI；`--no-synonyms` 可关）
- 排序权重可调：title/body/freshness/site/quality 参数化+范围校验，
  CLI `--title-weight` 等、API 参数、Web 权重表单
- 47 个测试全过；本地临时索引自我使用（DSL/分面/同义词/权重/健康/Web）

## v1.2.0（2026-12-22）
调研 SearXNG/Whoogle/YaCy/Marginalia/Brave/DuckDuckGo/Google/Baidu 与
Meilisearch/Typesense/Elasticsearch/Tantivy 及 GitHub 同类后落地（见 RESEARCH.md）：
- sitemap.xml 解析喂种子：robots `Sitemap:` 行 + `/sitemap.xml`、sitemapindex
  递归一层、.gz、priority 优先；`crawl/feed --sitemap`、`sitemap` 命令；守 robots 限速
- 中文分词改进：内置词典最大匹配（lexicon.py 数百词）+ 单字/双字组兜底，
  查询去中英停用词；`reindex` 重建索引让词典词进 FTS（旧索引不漏检）
- 站点权重/域名质量分（Goggles 式）：`weights --set/--block`、Web/GUI 入口、
  自动质量分（.edu/.gov/https/正文长度小幅微调），屏蔽站点不出现在结果
- 结果去重聚类：同哈希/SimHash 汉明≤3/token Jaccard≥0.85 折叠，标注「+N 相似」
- TF-IDF 语义检索：余弦相似 `--mode semantic`、BM25+语义 RRF 融合
  `--mode hybrid`、相似文档 `similar <id>`（词频向量，非神经 embedding）
- 即时答案扩展：离线英汉词典翻译（查不到老实说）、本地日期星期、百分比
- UI：Web 卡片化结果、模式/排序切换、站点分面 chips、聚类/权重标注、
  粘性顶栏；GUI 混合语义/sitemap 开关、站点权重对话框
- 36 个测试全过；本地测试站自我使用（sitemap 爬取/搜索/混合/权重/相似/翻译）

## v1.1.0（2026-12-22）
自动喂种子：不用再自己找种子站。
- 内置 36 个公开种子站点，按百科/开发/开源/科技/博客/学术/生活分类标注
  （学 YaCy 种子清单、Marginalia 人工精选、SearXNG 分类组织）
- 一键「自动喂种子」：装清单 → 逐站爬取建索引（每站页数/深度上限、
  遵守 robots、礼貌限速、单站失败不拖垮整批、记录每站上次爬取状态）
- 种子管理：增删、启用/禁用、按分类查看、导入/导出（JSON/txt）
- 定时自动重爬：软件内调度（GUI 开关 / `schedule --daemon`）+
  系统计划任务命令生成（Windows schtasks、Linux/macOS crontab，
  `schedule --commands`；`schedule --once` 给计划任务调用）
- 入口：CLI `feed/seeds/schedule`、GUI 按钮+种子管理窗口、
  网页 `/seeds` 页与 `/api/seeds`、`POST /api/feed`
- 旧库自动迁移种子表（补分类等列），不丢已有种子

## v1.0.0（2026-12-22）
首版：自有爬虫 + 自有索引 + 自有排序，不是套壳。
- 爬虫：种子队列、robots.txt 遵守、限速、深度/同域限制、去重、增量更新
- 索引：SQLite FTS5 倒排、中文单字+双字组切分、BM25+标题加权+新鲜度排序
- 搜索：网页界面 + GUI + CLI、高亮摘要、分页、分类（网页/新闻/视频/文件/图片）、快照
- 高级语法："短语" -排除 site: filetype: kind:
- 图片搜索（alt/文件名）、本地文件索引、建议/纠错/相关搜索
- 热搜榜（本地）、收藏/历史、隐私模式、计算器/单位换算即时答案、深色模式
- JSON API 供其他小狗软件调用
