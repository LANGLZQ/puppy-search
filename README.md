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
- **索引**：SQLite FTS5 倒排索引；中文用单字+双字组切分（无词典分词，见下）；
  BM25 排序 + 标题加权（×10）+ 新鲜度加分；同内容不同 URL 自动去重
- **搜索**：网页界面（本地 http）+ GUI + CLI；关键词高亮摘要、分页、站点过滤、
  分类标签（全部/网页/新闻/视频/本地文件/图片）、快照查看（存正文）
- **高级语法**：`"短语"`、`-排除词`、`site:域名`、`filetype:md`、`kind:video/news/file`
- **图片搜索**：按图片 alt 文本 + 文件名索引
- **本地文件索引**：指定文件夹的 txt/md/代码文件，与网页结果分开标注，增量更新
- **搜索建议**（历史+标题）、**纠错**（编辑距离「你是不是要找」）、**相关搜索**
- **热搜榜**（本地统计）、**收藏 / 历史**、**隐私模式**（不记历史）
- **即时答案**：计算器 `12*8`、单位换算 `5 km to mile` / `100 斤 to kg`（本地算）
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
python puppy_search.py search 搜索引擎
python puppy_search.py search "python 教程" site:python.org
python puppy_search.py images 小狗
python puppy_search.py serve                      # 网页版 http://127.0.0.1:8765/（含 /seeds 种子页）
python puppy_search.py stats / hot / history / favorites
```

索引数据库默认在 `~/.puppy-search/index.db`（可用 `PUPPY_SEARCH_HOME` 改目录）。

## JSON API（只监听 127.0.0.1:8765）

| 接口 | 说明 |
|---|---|
| `GET /api/search?q=&page=&kind=&site=&source=&private=1` | 搜索结果 + 即时答案 + 纠错 + 相关搜索 |
| `GET /api/images?q=` | 图片搜索 |
| `GET /api/suggest?q=` | 搜索建议 |
| `GET /api/hot` / `/api/stats` | 热搜 / 索引统计 |
| `GET /api/favorite?url=&title=` | 收藏（`&remove=1` 取消） |
| `GET /api/seeds`（`?builtin=1` 先装内置清单） | 种子分类与列表 |
| `POST /api/feed` | 后台自动喂种子（状态看 `/api/seeds` 的 feed 字段） |

## 中文分词说明

没有引入 jieba 等词典分词器（保持零依赖）。索引用 CJK 单字 + 相邻双字组，
查询同样切分，接近 n-gram 检索：召回高、短词精准，长句不如词典分词。
路线图里有可选 jieba 增强。

## 路线图（还没做，不假装）

- ~~v1.1 自动喂种子+定时重爬~~（已完成）；下一步：可选 jieba 中文分词、
  sitemap.xml 发现、拼写纠错中文版
- v1.2：向量语义搜索（本地 embedding 可选）、结果聚类、站点权重自定义（Goggles 式）
- v1.3：分布式/P2P 索引共享（YaCy 式）、天气/翻译即时答案（需联网数据源）
- v2.0：安卓版、与小狗工作台内嵌整合

## 开发

```bash
python -m unittest discover -s tests -v   # 26 个测试
python build.py                            # PyInstaller 打包
```

无广告、无捆绑、无弹窗。爬虫遵守 robots.txt 并限速，请勿用它骚扰网站。
