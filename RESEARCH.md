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
