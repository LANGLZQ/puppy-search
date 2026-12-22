import argparse, json, os, sys, time
from .core import (Crawler, Index, RecrawlScheduler, VERSION,
                   default_db_path, feed_seeds, instant_answer)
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
    s = sub.add_parser("search", help="搜索")
    s.add_argument("query", nargs="+")
    s.add_argument("--page", type=int, default=1)
    s.add_argument("--kind", choices=["web", "news", "video", "file"])
    s.add_argument("--site")
    s.add_argument("--days", type=float, help="只看最近 N 天")
    s.add_argument("--private", action="store_true", help="不记历史")
    s.add_argument("--json", action="store_true")
    im = sub.add_parser("images", help="图片搜索（alt/文件名）")
    im.add_argument("query", nargs="+")
    f = sub.add_parser("index-files", help="索引本地文件夹")
    f.add_argument("folder")
    sv = sub.add_parser("serve", help="启动本地网页界面+API")
    sv.add_argument("--port", type=int, default=8765)
    sub.add_parser("gui", help="图形界面")
    sub.add_parser("stats", help="索引统计")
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
                    max_depth=args.depth, same_host=not args.any_host).crawl(seeds)
        print(f"爬取完成：抓 {r['crawled']} 页，更新 {r['updated']} 篇，"
              f"robots 跳过 {r['skipped_robots']}，错误 {r['errors']}")
    elif args.cmd == "search":
        q = " ".join(args.query)
        since = time.time() - args.days * 86400 if args.days else None
        res = index.search(q, page=args.page, kind=args.kind, site=args.site,
                           since=since, record=not args.private)
        if args.json:
            res.pop("parsed", None)
            res["instant"] = instant_answer(q)
            print(json.dumps(res, ensure_ascii=False, indent=1))
        else:
            inst = instant_answer(q)
            if inst:
                print("💡", inst["text"])
            dym = index.did_you_mean(q)
            if dym and res["total"] < 3:
                print(f"你是不是要找：{dym}")
            print(f"共 {res['total']} 条（第 {res['page']}/{res['pages']} 页）")
            for r in res["results"]:
                print(f"\n{r['title']}  [{'本地文件' if r['source']=='file' else r['kind']}]")
                print(" ", r["url"])
                print(" ", r["snippet"])
            rel = index.related(q)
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
                       install_builtin=not args.no_builtin)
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
    elif args.cmd == "snapshot":
        doc = index.snapshot(args.id)
        print(doc["title"], "\n", doc["url"], "\n\n", doc["body"] if doc else "没有这篇")
    return 0


if __name__ == "__main__":
    sys.exit(main())
