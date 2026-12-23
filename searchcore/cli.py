import argparse, json, os, sys, time, urllib.request
from .core import (BANG_HELP, FEED_MAX_BYTES, UA, Crawler, DSLError, Index,
                   RecrawlScheduler, VERSION, default_db_path, feed_seeds,
                   instant_answer, parse_bangs)
from .seeds import CATEGORIES, schedule_commands
from .web import serve


def main(argv=None):
    ap = argparse.ArgumentParser(prog="puppy-search", description="小狗搜索：自有爬虫+索引")
    ap.add_argument("--db", default=default_db_path())
    sub = ap.add_subparsers(dest="cmd")
    c = sub.add_parser("crawl", help="爬种子站点建索引")
    c.add_argument("urls", nargs="*")
    c.add_argument("--max-pages", type=int, default=50)
    c.add_argument("--depth", type=int, default=2)
    c.add_argument("--delay", type=float, default=1.0)
    c.add_argument("--any-host", action="store_true", help="允许跨站跟随链接")
    c.add_argument("--sitemap", action="store_true",
                   help="先解析 sitemap.xml 喂种子（robots Sitemap 行+/sitemap.xml）")
    s = sub.add_parser("search", help="搜索（" + BANG_HELP + "）")
    s.add_argument("query", nargs="+")
    s.add_argument("--page", type=int, default=1)
    s.add_argument("--kind", choices=["web", "news", "video", "file"])
    s.add_argument("--site")
    s.add_argument("--days", type=float, help="只看最近 N 天")
    s.add_argument("--private", action="store_true", help="不记历史")
    s.add_argument("--mode", choices=["keyword", "semantic", "hybrid"],
                   default="keyword", help="keyword=BM25 semantic=TF-IDF余弦 hybrid=RRF融合")
    s.add_argument("--sort", choices=["relevance", "newest", "oldest"],
                   default="relevance")
    s.add_argument("--no-cluster", action="store_true", help="不折叠近重复结果")
    s.add_argument("--title-weight", type=float, help="标题权重 0..100（默认10）")
    s.add_argument("--body-weight", type=float, help="正文权重 0..100（默认1）")
    s.add_argument("--freshness-weight", type=float, help="新鲜度倍率 0..10")
    s.add_argument("--no-synonyms", action="store_true", help="关闭同义词扩展")
    s.add_argument("--explain", action="store_true",
                   help="打印每条结果的评分明细（BM25/新鲜度/权重/质量分量）")
    s.add_argument("--json", action="store_true")
    im = sub.add_parser("images", help="图片搜索（alt/文件名）")
    im.add_argument("query", nargs="+")
    f = sub.add_parser("index-files", help="索引本地文件夹")
    f.add_argument("folder")
    sv = sub.add_parser("serve", help="启动本地网页界面+API")
    sv.add_argument("--port", type=int, default=8765)
    sub.add_parser("gui", help="图形界面")
    sub.add_parser("stats", help="索引统计（文档数/大小/最近爬取/分布）")
    sub.add_parser("health", help="索引健康 green/yellow/red")
    dl = sub.add_parser("dsl", help="JSON 查询 DSL（bool/must/should/filter/must_not）")
    dl.add_argument("query", nargs="?", help="DSL JSON 字符串")
    dl.add_argument("--file", help="从文件读 DSL JSON")
    sy = sub.add_parser("synonyms", help="同义词词典（查询扩展）")
    sy.add_argument("--add", nargs=2, metavar=("TERM", "SYNONYM"))
    sy.add_argument("--remove", nargs=2, metavar=("TERM", "SYNONYM"))
    sub.add_parser("hot", help="本地热搜榜")
    sub.add_parser("history", help="搜索历史")
    sub.add_parser("favorites", help="收藏列表")
    fd = sub.add_parser("feed", help="自动喂种子：装内置清单并爬取建索引")
    fd.add_argument("--category", action="append",
                    help=f"只喂某分类（可重复）：{'/'.join(CATEGORIES)}")
    fd.add_argument("--max-pages", type=int, default=20, help="每站最多页数")
    fd.add_argument("--depth", type=int, default=1)
    fd.add_argument("--delay", type=float, default=1.0, help="同站间隔秒（礼貌限速）")
    fd.add_argument("--no-builtin", action="store_true", help="不装内置清单，只爬现有种子")
    fd.add_argument("--sitemap", action="store_true", help="每站先解析 sitemap 喂种子")
    sd = sub.add_parser("seeds", help="种子站点管理")
    sd.add_argument("--add"); sd.add_argument("--remove")
    sd.add_argument("--category", default="自定义", help="配合 --add 的分类")
    sd.add_argument("--name", default="")
    sd.add_argument("--enable"); sd.add_argument("--disable")
    sd.add_argument("--builtin", action="store_true", help="装入内置种子清单")
    sd.add_argument("--list-category", help="只列某分类")
    sd.add_argument("--export", metavar="FILE", help="导出种子到文件（.txt 或 .json）")
    sd.add_argument("--import", dest="import_file", metavar="FILE", help="从文件导入种子")
    sc = sub.add_parser("schedule", help="定时自动重爬")
    sc.add_argument("--every-hours", type=float, default=24)
    sc.add_argument("--once", action="store_true", help="立即喂一次就退出（给系统计划任务用）")
    sc.add_argument("--daemon", action="store_true", help="软件内调度常驻（Ctrl+C 停）")
    sc.add_argument("--commands", action="store_true", help="打印系统计划任务命令")
    sc.add_argument("--max-pages", type=int, default=20)
    sc.add_argument("--depth", type=int, default=1)
    sc.add_argument("--delay", type=float, default=1.0)
    sm = sub.add_parser("sitemap", help="解析某站 sitemap.xml 列出 URL（不爬）")
    sm.add_argument("url")
    sm.add_argument("--limit", type=int, default=200)
    wt = sub.add_parser("weights", help="站点权重/屏蔽（Goggles 式）")
    wt.add_argument("--set", nargs=2, metavar=("SITE", "WEIGHT"),
                    help="权重 -3..3，正=加分负=降权")
    wt.add_argument("--block", metavar="SITE")
    wt.add_argument("--unblock", metavar="SITE")
    wt.add_argument("--remove", metavar="SITE")
    si = sub.add_parser("similar", help="与某篇文档最相似的（TF-IDF）")
    si.add_argument("id", type=int)
    sub.add_parser("reindex", help="用当前分词器重建索引（升级分词后跑一次）")
    rs = sub.add_parser("rss", help="摄入 RSS/Atom 订阅源（文件或 URL）入索引")
    rs.add_argument("source", help="feed 文件路径或 http(s) URL")
    rs.add_argument("--json", action="store_true")
    sn = sub.add_parser("snapshot", help="查看快照正文")
    sn.add_argument("id", type=int)
    sub.add_parser("version")
    args = ap.parse_args(argv)
    if args.cmd == "version" or not args.cmd:
        print(f"小狗搜索 puppy-search v{VERSION}")
        if not args.cmd:
            ap.print_help()
        return 0
    index = Index(args.db)
    if args.cmd == "crawl":
        seeds = args.urls or index.stats()["seeds"]
        r = Crawler(index, delay=args.delay, max_pages=args.max_pages,
                    max_depth=args.depth, same_host=not args.any_host
                    ).crawl(seeds, use_sitemap=args.sitemap)
        print(f"爬取完成：抓 {r['crawled']} 页，更新 {r['updated']} 篇，"
              f"robots 跳过 {r['skipped_robots']}，错误 {r['errors']}"
              + (f"，sitemap 发现 {r['sitemap_found']} 个 URL" if args.sitemap else ""))
    elif args.cmd == "search":
        q = " ".join(args.query)
        since = time.time() - args.days * 86400 if args.days else None
        wts = {k: v for k, v in (("title", args.title_weight),
                                  ("body", args.body_weight),
                                  ("freshness", args.freshness_weight))
               if v is not None}
        try:
            res = index.search(q, page=args.page, kind=args.kind, site=args.site,
                               since=since, record=not args.private,
                               mode=args.mode, sort=args.sort,
                               cluster=not args.no_cluster,
                               weights=wts or None,
                               expand_synonyms=not args.no_synonyms,
                               explain=args.explain)
        except ValueError as e:
            print("权重错误：", e)
            return 2
        clean_q, _bangs = parse_bangs(q)
        if args.json:
            res.pop("parsed", None)
            res["instant"] = instant_answer(clean_q)
            print(json.dumps(res, ensure_ascii=False, indent=1))
        else:
            inst = instant_answer(clean_q)
            if inst:
                print("💡", inst["text"])
            dym = index.did_you_mean(clean_q)
            if dym and res["total"] < 3:
                print(f"你是不是要找：{dym}")
            print(f"共 {res['total']} 条（第 {res['page']}/{res['pages']} 页）")
            if res.get("bangs", {}).get("applied"):
                print("bang 生效：" + " ".join(res["bangs"]["applied"])
                      + f"（kind={res['bangs']['kind']} "
                      f"source={res['bangs']['source']} "
                      f"image={res['bangs']['image']}）")
            if res.get("bang_hint"):
                print(res["bang_hint"])
            if res.get("expanded_terms"):
                print("同义词扩展：", res["expanded_terms"])
            fac = res.get("facets", {})
            if fac.get("sites"):
                print("分面 站点：" + " · ".join(
                    f"{f['site']}({f['count']})" for f in fac["sites"]))
                print("分面 类型：" + " · ".join(
                    f"{f['kind']}({f['count']})" for f in fac["kinds"])
                    + " | 时间：" + " · ".join(
                    f"{f['label']}({f['count']})"
                    for f in fac["times"]["ranges"] if f["count"]))
            for r in res["results"]:
                extra = f" +{r['dupes']}相似" if r.get("dupes") else ""
                print(f"\n[{r['id']}] {r['title']}  "
                      f"[{'本地文件' if r['source']=='file' else r['kind']}]{extra}")
                print(" ", r["url"])
                print(" ", r["snippet"])
                if args.explain and r.get("score_breakdown"):
                    b = r["score_breakdown"]
                    print("  评分明细 score =", b["total"], "=", " + ".join(
                        f"{k} {v:g}" for k, v in b["components"].items()))
                    print("   ", b["formula"], "| detail:", b["detail"])
            rel = index.related(clean_q)
            if rel:
                print("\n相关搜索：", " · ".join(rel))
    elif args.cmd == "images":
        res = index.search_images(" ".join(args.query))
        print(f"图片 {res['total']} 张")
        for r in res["results"]:
            print(r["alt"][:60], "\n ", r["img_url"], "\n  来自", r["page_url"])
    elif args.cmd == "index-files":
        r = index.index_files(args.folder)
        print(f"索引完成：新增/更新 {r['indexed']}，未变化 {r['unchanged']}")
    elif args.cmd == "serve":
        serve(index, port=args.port)
    elif args.cmd == "gui":
        from .gui import run_gui
        run_gui(index)
    elif args.cmd == "stats":
        print(json.dumps(index.stats(), ensure_ascii=False, indent=1))
    elif args.cmd == "health":
        h = index.health()
        print(f"索引健康：{h['status']}（{'；'.join(h['reasons'])}）")
        print(json.dumps(h, ensure_ascii=False, indent=1))
    elif args.cmd == "dsl":
        raw = args.query
        if args.file:
            with open(args.file, encoding="utf-8") as fh:
                raw = fh.read()
        if not raw:
            print('用法：dsl \'{"query":{"bool":{"must":[{"match":"搜索引擎"}]}}}\'')
            return 2
        try:
            res = index.search_dsl(raw)
        except DSLError as e:
            print("DSL 错误：", e)
            return 2
        print(json.dumps(res, ensure_ascii=False, indent=1))
    elif args.cmd == "synonyms":
        try:
            if args.add:
                print("已加同义词：", index.add_synonym(*args.add))
            if args.remove:
                print("已删同义词" if index.remove_synonym(*args.remove)
                      else "没找到这对自定义同义词（内置组不能删）")
        except ValueError as e:
            print("同义词错误：", e)
            return 2
        data = index.list_synonyms()
        print(f"同义词组 {len(data['groups'])} 组（内置 {len(data['builtin'])}"
              f" + 自定义 {len(data['custom'])} 对）：")
        for g in data["groups"]:
            print("  " + " = ".join(g))
    elif args.cmd == "hot":
        for h in index.hot():
            print(h["count"], h["q"])
    elif args.cmd == "history":
        for h in index.history():
            print(h["q"])
    elif args.cmd == "favorites":
        for f_ in index.favorites():
            print(f_["title"] or f_["url"], f_["url"])
    elif args.cmd == "feed":
        def prog(s, r):
            if r is None:
                print(f"🌱 [{s['category']}] {s['name'] or s['url']} …", flush=True)
            else:
                print(f"   抓 {r['crawled']} 页，更新 {r['updated']}，"
                      f"robots 跳过 {r['skipped_robots']}，错误 {r['errors']}")
        r = feed_seeds(index, categories=args.category,
                       max_pages_per_seed=args.max_pages, max_depth=args.depth,
                       delay=args.delay, progress=prog,
                       install_builtin=not args.no_builtin,
                       use_sitemap=args.sitemap)
        if r["installed"]:
            print(f"内置清单：新增 {r['installed']['added']} 个种子，"
                  f"共 {r['installed']['total']} 个")
        print(f"喂种子完成：{r['seeds']} 个站，抓 {r['crawled']} 页，"
              f"更新索引 {r['updated']} 篇，索引共 {r['docs']} 篇")
    elif args.cmd == "schedule":
        if args.commands:
            cmds = schedule_commands(sys.executable,
                                     os.path.abspath(sys.argv[0])
                                     if sys.argv and sys.argv[0].endswith(".py")
                                     else "puppy_search.py",
                                     args.every_hours, args.db)
            for k, v in cmds.items():
                print(f"[{k}] {v}")
            return 0
        sched = RecrawlScheduler(
            index, interval_hours=args.every_hours,
            feed_kwargs={"max_pages_per_seed": args.max_pages,
                         "max_depth": args.depth, "delay": args.delay})
        if args.once or not args.daemon:
            r = sched.run_once()
            print(f"定时重爬完成：{r['seeds']} 个站，抓 {r['crawled']} 页，"
                  f"更新 {r['updated']} 篇，索引共 {r['docs']} 篇")
        else:
            print(f"软件内调度启动：每 {args.every_hours:g} 小时自动喂种子，Ctrl+C 停止")
            sched.start(run_immediately=True)
            try:
                while True:
                    time.sleep(60)
            except KeyboardInterrupt:
                sched.stop(); print("已停止")
    elif args.cmd == "seeds":
        if args.builtin:
            r = index.install_builtin_seeds()
            print(f"内置清单已装入：新增 {r['added']}，共 {r['total']} 个种子")
        if args.add:
            print("已加种子：", index.add_seed(args.add, args.category, args.name))
        if args.remove:
            print("已删种子：" if index.remove_seed(args.remove) else "没找到：",
                  args.remove)
        if args.enable:
            print("已启用：" if index.set_seed_enabled(args.enable, True)
                  else "没找到：", args.enable)
        if args.disable:
            print("已禁用：" if index.set_seed_enabled(args.disable, False)
                  else "没找到：", args.disable)
        if args.export:
            fmt = "txt" if args.export.endswith(".txt") else "json"
            with open(args.export, "w", encoding="utf-8") as fh:
                fh.write(index.export_seeds(fmt))
            print(f"已导出 {index.stats()['seed_count']} 个种子到 {args.export}")
        if args.import_file:
            with open(args.import_file, encoding="utf-8") as fh:
                r = index.import_seeds(fh.read())
            print(f"导入完成：新增 {r['added']}，跳过 {r['skipped']}")
        cats = index.seed_categories()
        if cats:
            print("分类：" + " · ".join(
                f"{c['category']} {c['enabled']}/{c['total']}" for c in cats))
        acted = any([args.add, args.remove, args.enable, args.disable,
                      args.export, args.import_file])
        if acted and not args.list_category:
            return 0
        for s_ in index.list_seeds(category=args.list_category):
            mark = "✓" if s_["enabled"] else "✗"
            last = (time.strftime("%m-%d %H:%M", time.localtime(s_["last_crawled"]))
                    if s_["last_crawled"] else "未爬")
            print(f"{mark} [{s_['category']}] {s_['name'] or '-'} {s_['url']} "
                  f"（{last} {s_['last_status'] or ''}）")
    elif args.cmd == "sitemap":
        urls = Crawler(index, delay=1.0).discover_sitemap_urls(
            args.url, limit=args.limit)
        print(f"sitemap 共发现 {len(urls)} 个同站 URL（守 robots、已限速）：")
        for u in urls:
            print(" ", u)
    elif args.cmd == "weights":
        if args.set:
            print(index.set_site_weight(args.set[0], float(args.set[1])))
        if args.block:
            print(index.set_site_weight(args.block, 0, blocked=True))
        if args.unblock:
            print(index.set_site_weight(args.unblock, 0, blocked=False))
        if args.remove:
            print("已删权重" if index.remove_site_weight(args.remove) else "没找到")
        for w in index.list_site_weights():
            print(f"{w['site']}  权重 {w['weight']:+g}"
                  + ("  [已屏蔽]" if w["blocked"] else ""))
        if not index.list_site_weights():
            print("（暂无自定义权重；--set 域名 1.5 加分 / --block 域名 屏蔽）")
    elif args.cmd == "similar":
        rows = index.similar(args.id)
        print(f"与文档 {args.id} 相似 {len(rows)} 篇（TF-IDF 余弦）：")
        for r in rows:
            print(f"  [{r['id']}] {r['similarity']} {r['title']}\n    {r['url']}")
    elif args.cmd == "rss":
        src = args.source
        try:
            if src.startswith(("http://", "https://")):
                req = urllib.request.Request(src, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=15) as resp:
                    raw = resp.read(FEED_MAX_BYTES + 1)
                    charset = resp.headers.get_content_charset() or "utf-8"
                text = raw.decode(charset, "ignore")
                source_url = src
            else:
                with open(src, encoding="utf-8", errors="ignore") as fh:
                    text = fh.read(FEED_MAX_BYTES + 1)
                source_url = ""
            r = index.ingest_feed_text(text, source_url=source_url)
        except (OSError, ValueError) as e:
            print("RSS 摄入失败：", e)
            return 2
        if args.json:
            print(json.dumps(r, ensure_ascii=False))
        else:
            print(f"RSS 摄入完成：条目 {r['entries']}，新增 {r['added']}，"
                  f"更新 {r['updated']}，未变化 {r['unchanged']}，"
                  f"跳过 {r['skipped']}（无有效链接）")
    elif args.cmd == "reindex":
        print("重建索引完成：", index.rebuild_index())
    elif args.cmd == "snapshot":
        doc = index.snapshot(args.id)
        print(doc["title"], "\n", doc["url"], "\n\n", doc["body"] if doc else "没有这篇")
    return 0


if __name__ == "__main__":
    sys.exit(main())
