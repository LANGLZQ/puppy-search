# 搜索学习记录（2026-12-22）

## 来源
- 网页横评：开源 Google 替代对比（SearXNG/Whoogle/Marginalia/MetaGer）、
  HomelabCompass 自托管搜索（SearXNG/Whoogle/YaCy）、SearXNG vs Whoogle 2026、
  Brave vs DuckDuckGo 官方对比、隐私搜索引擎排行
- 引擎层：Meilisearch / Typesense / Elasticsearch / Tantivy 对比（BM25、即时搜索、容错）
- GitHub：context-search-engine（FTS5 BM25+混合检索）、agent-search-core
  （自有爬虫+FTS5）、cc-search（零依赖 FTS5）、FreeInternetSearchEngine
  （礼貌爬虫+FTS5）、infomesh（P2P+FTS5）

## 学了什么
- YaCy / Marginalia / Brave：自有爬虫+独立索引才是真独立 → 我们自己爬自己索引，
  不聚合别人结果（SearXNG/Whoogle 是元搜索/代理，不学套壳路线）
- SearXNG：无追踪、无广告、分类标签、JSON API → 隐私模式、分类、API
- Meilisearch/Typesense：打字即搜、容错纠错、高亮 → 建议、编辑距离纠错、高亮摘要
- Elasticsearch/Tantivy：BM25、字段加权 → FTS5 bm25(标题×10)
- contextsearch：AND 太严自动放宽 OR、结果给理由 → 我们同样放宽，显示相关度
- FreeInternetSearchEngine：robots 遵守、死链修剪 → 礼貌爬虫
- DuckDuckGo：!bang/即时答案思路 → 计算器/换算即时答案卡片（本地算）
- 不学：广告竞价排名、追踪画像、会员墙

## v1.1 自动喂种子（2026-12-22）
- 来源：YaCy（种子/起始 URL、专家爬取任务深度与每域上限、调度器定时重爬保鲜、
  对等共享索引）、Marginalia（人工精选、文本型小站优先、自有爬虫）、
  SearXNG 引擎清单（来源按分类组织、可逐个启用/禁用/加权）、
  自托管搜索横评（YaCy 是真独立索引、SearXNG 只是元搜索前端）
- 学了：内置分类种子清单一键喂（百科/开发/开源/科技/博客/学术/生活）、
  每站页数深度上限+礼貌限速、种子启用/禁用与导入导出、
  软件内调度定时增量重爬 + 系统计划任务命令（schtasks/crontab）
- 不学：对等共享先不做（路线图 v1.3）、不聚合别人结果、不绕 robots

## v1.2 加强（2026-12-22 本轮搜索）
来源（网络+GitHub，逐家抽优点）：
- SearXNG：70+ 引擎元搜索、无追踪、分类标签、JSON API；无自有索引
  （cloudraptor.io/self-hosted-search-engine、danian.co 开源隐私搜索、
  opensource.jvkings.store Google 替代横评）→ 学分类/API，不学聚合套壳
- Whoogle：Google 代理去广告去追踪、!bang、站点屏蔽；2026 已归档停更
  （Google 封无 JS 抓取）→ 学站点屏蔽（做成权重/屏蔽），不学代理路线
- YaCy：自有爬虫+P2P 索引、专家爬取（起始 URL/sitemap/深度/每域上限）、
  调度重爬、Robinson 私有模式（repocloud.io/details/yacy）→ 学 sitemap 喂种子
- Marginalia：自有爬虫、人工精选、文本小站优先、非商业内容优先
  → 学精选种子+域名质量微调，不学只收小站
- Brave：自有独立索引、Goggles 用户重排规则（提升/降权/过滤）、
  Discussions（eztoolset/bushe/decidestack Brave vs DDG 对比）
  → 学 Goggles 式站点权重/屏蔽
- DuckDuckGo：!bang、Instant Answers（百余数据源）、隐私
  → 学即时答案扩展（离线翻译/日期/百分比，本地算不联网）
- Google/Baidu：sitemap.xml/robots 发现、中文分词+停用词、近重复去重、
  站点质量信号（CSDN 中文分词/倒排索引/TF-IDF 去重实战文）
  → 学 sitemap 解析、词典分词、SimHash/Jaccard 聚类；不学竞价排名/广告
- Meilisearch/Typesense：打字即搜、容错、分面 facet、hybrid 语义比
  （kayavak 混合搜索、ivinco ES 替代、8bit7 引擎对比）
  → 学分面 chips、语义/混合模式切换
- Elasticsearch/Tantivy：BM25、字段加权、RRF 融合 BM25+向量、聚合分面
  → 学 RRF 融合（BM25 名次+TF-IDF 名次）、标题加权（已有）
- GitHub：FreeInternetSearchEngine（礼貌爬虫+sitemap 发现+死链修剪+FTS5）、
  agent-search-core（自有爬虫+FTS5/向量+BM25余弦混合+站点/sitemap 白名单）、
  SearchMesh（FTS5+robots+sitemap 起始点+RRF）、HoardCore（FTS5+向量 RRF+
  sitemapindex 递归）、MacHunt（FTS5 trigram 本地搜索）
  → 学 sitemapindex 递归一层、混合检索、本地优先
本轮落地：sitemap 解析喂种子、中文词典最大匹配+停用词、站点权重/屏蔽+
域名质量分、近重复聚类（SimHash+Jaccard）、TF-IDF 余弦语义/RRF 混合+
相似文档、离线词典翻译/日期/百分比即时答案、结果分面与排序、UI 卡片化。
不学：广告竞价、会员墙、追踪画像、聚合别人结果冒充自有索引。
诚实短板：词表数百词远不及 jieba；TF-IDF 是词频向量不是神经 embedding；
离线词典仅常用词；天气需联网数据源未做；索引规模仍靠自己爬。

## v1.3 Elasticsearch 式加强（2026-12-22 本轮搜索）
来源（网络+GitHub，逐家抽优点，只学思路自写、不抄代码）：
- Elasticsearch（重点，elastic.co Python DSL 教程/华为云实战/CSDN bool 实战）：
  bool 查询 must（计分）/filter（不计分精确过滤）/should（加分）/
  must_not、multi_match 字段 boost（title^3）、terms/date_histogram
  聚合做分面、highlight 片段截断、synonym token filter、indices stats/
  cluster health、function_score 新鲜度衰减 → 落地：JSON DSL 子集
  （bool 嵌套+match/multi_match/match_phrase/term/terms/range/match_all）、
  分面聚合、 多片段高亮、同义词扩展、权重参数化、stats/health
- OpenSearch（Apache-2.0 的 ES fork，ivinco/selfhostatlas 对比）：
  同 DSL/聚合/k-NN、Dashboards → 学 DSL 兼容形状与健康可视化思路；
  不学分布式分片/副本（单机本地索引不需要，诚实不做）
- Meilisearch（官方对比页 meilisearch.dev）：分面、synonyms 设置、
  可排序 ranking rules、query field weights、高亮 → 学同义词词典
  可增删、权重可调、分面 chips；不学其专有排序管线
- Typesense（对比横评）：query_by_weights 字段权重、facet counts、
  synonyms、typo tolerance → 学权重校验与分面计数；容错已有纠错不重复
- Apache Solr（Lucene 系）：最完整的 faceting（嵌套/统计）、edismax
  字段加权、spellcheck、JSON Request API → 学分面维度（站点/类型/时间）；
  不学 SolrCloud/ZooKeeper 集群运维
- GitHub 同类：narminj/searchly-api（ES bool/function_score/aggs/
  post_filter/highlight/synonym_graph/alias 零停机迁移）、
  jarir2020/jarir-ahmed-search（统一 Query builder：field boosts/
  exact filters/分页）、monkeyscloud/monkeyslegion-search（fluent
  facet/highlight/aggregate、date_histogram）→ 学 post_filter 式
  「分面与结果同条件统计」、DSL 字段白名单、聚合命名 buckets 形状
本轮落地：分面聚合（站点/类型/来源/时间，聚类前统计）、查询 DSL
（bool/must/should/filter/must_not+aggs+highlight+weights，非法安全报错）、
多片段高亮（标题+正文）、索引统计/健康（green/yellow/red）、
同义词词典（内置16组+自定义持久化）、排序权重可调（校验）；
CLI/API/GUI/Web 均有入口，47 测试全过。
没做（诚实）：分布式分片/副本/集群健康多节点、search_after 深分页、
function_score 脚本、nested/pipeline 聚合、向量 k-NN（仍 TF-IDF）、
同义词图多词短语的索引期扩展（只做查询期扩展）、DSL 全量评估上限
20000 篇（本地规模够用，大索引需倒排求交优化）。
不学：广告竞价、会员墙、追踪画像、抄任何一家代码（许可证合规自写）。

## v1.4 轮（2026-12-22 晚上轮）
来源（逐家抽优点，只学思路自写、不抄代码）：
- SearXNG（ithub.directory/search-engines/searxng、cloudraptor.io/
  self-hosted-search-engine）：bang 类别快捷（!news 等）、OpenSearch
  浏览器集成、JSON/RSS 输出、无追踪分类 → 落地：内部 bang 限定
  kind/source/图片、/opensearch.xml + head link rel=search；
  不学元搜索聚合（我们是自有索引，bang 只限自有库）
- Meilisearch（meilisearch.dev/blog/March-2026-updates 等）：
  _rankingScore 得分明细排查排名、ranking rules 可调 → 落地：
  score_breakdown 分量明细（components 之和=score）；ranking
  rules 的可调权重 v1.3 已有不重复
- Typesense：text_match 评分、字段权重定位哪一字段贡献最大
  → 落地：explain detail 带 title/body 权重与 raw_bm25，
  方便定位标题还是正文在起作用
- YaCy（cloudraptor.io 横评）：自有爬虫、Robinson 私有模式
  （只搜自己索引）→ 印证自有索引路线；本轮 RSS 摄入是给
  私有索引多一路喂料（订阅源条目入自有库）
- Elasticsearch：_explain 评分解释（逐分量拆 BM25/加权）
  → 只学思路自写 explain，公式与分量在结果里自洽可核
本轮落地：bang 快捷（链式/未知不吞/!img 走图片）、RSS/Atom 摄入
（XXE 拒绝/上限/去重）、explain 评分明细、OpenSearch 集成；
CLI/Web/GUI 提示同步，63 测试全过。
没做（诚实）：bang 跳外部站（DDG 式 !g 跳 Google——与自有索引
定位不符，不做）、RSS 定时订阅管理/OPML 导入（先单次摄入）、
explain 的逐词 TF/IDF 拆解（只到分量级）、搜索结果 RSS 输出。
不学：广告竞价、会员墙、追踪画像、聚合别人结果、抄任何一家代码。

## v1.5 调研（2026-12-23 助手五C组：RAG问答管线）
真实搜索：RAGFlow RAG document understanding、RAG evaluation RAGAS recall@k MRR。
- RAGFlow（infiniflow，Apache-2.0）：深文档理解（版式/表格/OCR）、模板切块
  （naive/book/paper/manual/qa/table）、混合检索+重排、可溯源引用
  → 落地：四种切块策略（段落/标题/固定/问答对）+混合检索+引用拼装。
  没做：OCR/版式/表格识别、cross-encoder 重排、GraphRAG（需模型与重依赖）。
- RAGAS/LlamaIndex/Anyscale 评估：recall@k/precision@k/MRR/hit-rate、
  faithfulness 需 LLM 评审 → 落地：四项检索指标+逐题明细。
  没做：LLM 忠实度评审（无内置模型，不假装）。
- LlamaIndex/LangChain：切块+向量+引用管线 → 落地：prompt 拼装供接本地模型。
诚实：TF-IDF 余弦是词面向量非神经 embedding；无模型时抽取式回答。
不学：云托管付费层、广告会员。只学机制自写。
