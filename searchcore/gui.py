"""tkinter GUI：搜索 / 自动喂种子 / 种子管理 / 定时重爬 / 热搜收藏。"""
import threading, webbrowser
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from .core import (BANG_HELP, Crawler, DSLError, RecrawlScheduler,
                   feed_seeds, instant_answer)


def run_gui(index):
    root = tk.Tk()
    root.title("🐶 小狗搜索")
    root.geometry("860x620")
    dark = {"on": False}
    style = ttk.Style(root)

    top = ttk.Frame(root, padding=10); top.pack(fill="x")
    ttk.Label(top, text="🐶 小狗搜索", font=("", 16, "bold")).pack(side="left")
    qvar = tk.StringVar()
    entry = ttk.Entry(top, textvariable=qvar, font=("", 13))
    entry.pack(side="left", fill="x", expand=True, padx=8)
    private = tk.BooleanVar()
    ttk.Checkbutton(top, text="隐私", variable=private).pack(side="left")
    hybrid = tk.BooleanVar()
    ttk.Checkbutton(top, text="混合语义", variable=hybrid).pack(side="left")
    use_sitemap = tk.BooleanVar(value=True)
    ttk.Checkbutton(top, text="sitemap", variable=use_sitemap).pack(side="left")

    status = ttk.Label(root, text="", padding=(10, 2))
    status.pack(side="bottom", fill="x")
    out = tk.Text(root, wrap="word", font=("", 11))
    out.pack(fill="both", expand=True, padx=10, pady=6)
    out.tag_configure("title", font=("", 12, "bold"), foreground="#1a5fb4")
    out.tag_configure("url", foreground="#2a7d2a", font=("", 9))
    out.tag_configure("hl", background="#ffe58a")

    sched = {"obj": None}

    def refresh_status():
        st = index.stats()
        auto = " · 定时重爬开" if sched["obj"] and sched["obj"].running else ""
        status.config(text=f"索引 {st['docs']} 篇（网页 {st['web']} / 文件 {st['files']} / "
                           f"图片 {st['images']}）· {st['sites']} 个站点 · "
                           f"种子 {st['seeds_enabled']}/{st['seed_count']}{auto} · 无广告无竞价")

    def show(text):
        out.delete("1.0", "end"); out.insert("end", text)

    def do_search(*_):
        q = qvar.get().strip()
        if not q:
            return
        res = index.search(q, per_page=20, record=not private.get(),
                           mode="hybrid" if hybrid.get() else "keyword")
        out.delete("1.0", "end")
        inst = instant_answer(q)
        if inst:
            out.insert("end", f"💡 {inst['text']}\n\n")
        dym = index.did_you_mean(q)
        if dym and res["total"] < 3:
            out.insert("end", f"你是不是要找：{dym}\n\n")
        out.insert("end", f"共 {res['total']} 条\n")
        fac = res.get("facets", {})
        if fac.get("sites"):
            out.insert("end", "分面 站点：" + " · ".join(
                f"{f['site']}({f['count']})" for f in fac["sites"])
                + " | 类型：" + " · ".join(
                f"{f['kind']}({f['count']})" for f in fac["kinds"])
                + " | 时间：" + " · ".join(
                f"{f['label']}({f['count']})"
                for f in fac["times"]["ranges"] if f["count"]) + "\n")
        if res.get("expanded_terms"):
            out.insert("end", f"同义词扩展：{res['expanded_terms']}\n")
        out.insert("end", "\n")
        for r in res["results"]:
            tag = "本地文件" if r["source"] == "file" else r["kind"]
            extra = f" +{r['dupes']}相似已折叠" if r.get("dupes") else ""
            out.insert("end", f"[{r['id']}] {r['title']}  [{tag}]{extra}\n", "title")
            out.insert("end", r["url"] + "\n", "url")
            for i, seg in enumerate(r["snippet"].split("**")):
                out.insert("end", seg, "hl" if i % 2 else "")
            out.insert("end", "\n\n")
        rel = index.related(q)
        if rel:
            out.insert("end", "相关搜索：" + " · ".join(rel) + "\n")
        refresh_status()

    def bg(fn, done_msg):
        def work():
            try:
                r = fn()
                root.after(0, lambda: (show(done_msg(r)), refresh_status()))
            except Exception as e:
                root.after(0, lambda: messagebox.showerror("出错", str(e)))
        threading.Thread(target=work, daemon=True).start()
        show("正在工作…（爬取遵守 robots.txt 并限速）")

    def do_crawl():
        seeds = index.stats()["seeds"]
        bg(lambda: Crawler(index, delay=1.0, max_pages=50, max_depth=2).crawl(
               seeds, use_sitemap=use_sitemap.get()),
           lambda r: f"爬取完成：抓了 {r['crawled']} 页，更新索引 {r['updated']} 篇，"
                     f"robots 跳过 {r['skipped_robots']}，错误 {r['errors']}")

    def do_feed():
        lines = []
        def prog(s, r):
            if r is not None:
                lines.append(f"[{s['category']}] {s['name'] or s['url']}："
                             f"抓 {r['crawled']} 更新 {r['updated']}")
                root.after(0, lambda: show("🌱 自动喂种子中…\n" + "\n".join(lines)))
        bg(lambda: feed_seeds(index, progress=prog,
                              use_sitemap=use_sitemap.get()),
           lambda r: "🌱 自动喂种子完成\n" + "\n".join(lines) +
                     f"\n\n{r['seeds']} 个站，抓 {r['crawled']} 页，更新 {r['updated']} 篇，"
                     f"索引共 {r['docs']} 篇。现在可以搜了。")

    def do_seeds():
        win = tk.Toplevel(root)
        win.title("种子管理")
        win.geometry("720x480")
        lb = tk.Listbox(win, font=("", 10))
        lb.pack(fill="both", expand=True, padx=8, pady=8)
        state = {"seeds": []}

        def reload():
            state["seeds"] = index.list_seeds()
            lb.delete(0, "end")
            for s in state["seeds"]:
                lb.insert("end", f"{'✓' if s['enabled'] else '✗'} [{s['category']}] "
                                 f"{s['name'] or '-'}  {s['url']}")
            refresh_status()

        def selected():
            sel = lb.curselection()
            return state["seeds"][sel[0]] if sel else None

        def toggle():
            s = selected()
            if s:
                index.set_seed_enabled(s["url"], not s["enabled"]); reload()

        def add():
            url = simpledialog.askstring("加种子", "种子 URL：", parent=win)
            if url:
                cat = simpledialog.askstring("分类", "分类（默认自定义）：",
                                             parent=win) or "自定义"
                index.add_seed(url, cat); reload()

        def remove():
            s = selected()
            if s and messagebox.askyesno("删种子", f"删除 {s['url']}？", parent=win):
                index.remove_seed(s["url"]); reload()

        def export():
            path = filedialog.asksaveasfilename(
                parent=win, defaultextension=".json",
                filetypes=[("JSON", "*.json"), ("文本", "*.txt")])
            if path:
                fmt = "txt" if path.endswith(".txt") else "json"
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(index.export_seeds(fmt))
                messagebox.showinfo("导出", f"已导出到 {path}", parent=win)

        def import_():
            path = filedialog.askopenfilename(parent=win)
            if path:
                with open(path, encoding="utf-8") as fh:
                    r = index.import_seeds(fh.read())
                messagebox.showinfo("导入", f"新增 {r['added']}，跳过 {r['skipped']}",
                                    parent=win)
                reload()

        bar2 = ttk.Frame(win, padding=8); bar2.pack(fill="x")
        for label, cmd in [("装内置清单", lambda: (index.install_builtin_seeds(), reload())),
                           ("启用/禁用", toggle), ("添加", add), ("删除", remove),
                           ("导入", import_), ("导出", export)]:
            ttk.Button(bar2, text=label, command=cmd).pack(side="left", padx=3)
        reload()

    def do_schedule():
        if sched["obj"] and sched["obj"].running:
            sched["obj"].stop()
            show("定时自动重爬已关。")
        else:
            hours = simpledialog.askfloat("定时重爬", "每隔几小时自动喂种子？",
                                          initialvalue=24, minvalue=1, parent=root)
            if not hours:
                return
            sched["obj"] = RecrawlScheduler(index, interval_hours=hours)
            sched["obj"].start(run_immediately=False)
            show(f"定时自动重爬已开：每 {hours:g} 小时增量喂种子"
                 "（只在软件运行时有效；关机也跑用 CLI schedule --commands）。")
        refresh_status()

    def do_files():
        folder = filedialog.askdirectory(title="选择要索引的文件夹")
        if folder:
            bg(lambda: index.index_files(folder),
               lambda r: f"本地索引完成：新增/更新 {r['indexed']} 个文件，"
                         f"未变化跳过 {r['unchanged']} 个")

    def do_weights():
        site = simpledialog.askstring(
            "站点权重", "域名（如 example.com）：", parent=root)
        if not site:
            return
        act = simpledialog.askstring(
            "站点权重", "输入权重 -3..3，或 block=屏蔽，remove=删除：",
            parent=root)
        if act is None:
            return
        act = act.strip().lower()
        if act == "block":
            index.set_site_weight(site, 0, blocked=True)
        elif act == "remove":
            index.remove_site_weight(site)
        else:
            try:
                index.set_site_weight(site, float(act))
            except ValueError:
                messagebox.showerror("出错", "权重要是数字 / block / remove")
                return
        lines = ["⚖️ 站点权重（Goggles 式，正加分负降权）"] + [
            f"{w['site']}  {w['weight']:+g}" + (" [屏蔽]" if w["blocked"] else "")
            for w in index.list_site_weights()]
        show("\n".join(lines) if len(lines) > 1 else "暂无自定义权重")

    def do_health():
        h = index.health()
        st = index.stats()
        show(f"索引健康：{h['status']}（{'；'.join(h['reasons'])}）\n"
             f"文档 {st['docs']} 篇 · {st['sites']} 个站点 · 图片 {st['images']}"
             f" · 数据库 {st['db_mb']} MB\n"
             f"平均正文 {st['avg_body_chars']} 字 · 90天未更新 {st['stale_docs_90d']} 篇"
             f" · 同义词组 {st['synonym_groups']} 组\n"
             f"类型分布：{st['kinds']}")

    def do_synonyms():
        act = simpledialog.askstring(
            "同义词", "加同义词填「词=同义词」，只看词典直接确定：",
            parent=root)
        if act and "=" in act:
            a, b = act.split("=", 1)
            try:
                index.add_synonym(a, b)
            except ValueError as e:
                messagebox.showerror("出错", str(e))
                return
        data = index.list_synonyms()
        show(f"同义词词典（{len(data['groups'])} 组，查询自动扩展）\n"
             + "\n".join(" = ".join(g) for g in data["groups"]))

    def do_dsl():
        raw = simpledialog.askstring(
            "DSL 查询",
            'JSON，如 {"query":{"bool":{"must":[{"match":"搜索引擎"}],'
            '"must_not":[{"term":{"kind":"video"}}]}}}',
            parent=root)
        if not raw:
            return
        try:
            res = index.search_dsl(raw)
        except DSLError as e:
            messagebox.showerror("DSL 错误", str(e))
            return
        lines = [f"DSL 命中 {res['total']} 条（{res['took_ms']} ms）", ""]
        for r in res["results"]:
            lines.append(f"[{r['id']}] {r['title']}  分{r['score']}")
            lines.append(r["url"])
            lines.append(r["snippet"])
            lines.append("")
        show("\n".join(lines))

    def do_hot():
        lines = ["🔥 热搜（本地统计）"] + [f"{h['q']}  {h['count']} 次" for h in index.hot()]
        lines += ["", "⭐ 收藏"] + [f"{f['title'] or f['url']}\n  {f['url']}"
                                    for f in index.favorites()]
        lines += ["", "🕘 历史"] + [h["q"] for h in index.history()]
        show("\n".join(lines))

    def toggle_dark():
        dark["on"] = not dark["on"]
        bgc, fgc = ("#1b1e24", "#e6e6e6") if dark["on"] else ("white", "black")
        root.configure(bg=bgc)
        out.configure(bg=bgc, fg=fgc, insertbackground=fgc)

    bar = ttk.Frame(root, padding=(10, 0)); bar.pack(fill="x")
    bar2 = ttk.Frame(root, padding=(10, 4)); bar2.pack(fill="x")
    ttk.Button(top, text="搜索", command=do_search).pack(side="left", padx=4)
    for label, cmd in [("🌱 自动喂种子", do_feed), ("种子管理", do_seeds),
                       ("定时重爬", do_schedule), ("爬种子站点", do_crawl),
                       ("索引本地文件夹", do_files),
                       ("热搜/收藏/历史", do_hot), ("站点权重", do_weights),
                       ("深色", toggle_dark),
                       ("打开网页版", lambda: webbrowser.open("http://127.0.0.1:8765/"))]:
        ttk.Button(bar, text=label, command=cmd).pack(side="left", padx=3)
    ttk.Label(bar2, text="高级：").pack(side="left")
    for label, cmd in [("索引健康", do_health), ("同义词", do_synonyms),
                       ("DSL查询", do_dsl)]:
        ttk.Button(bar2, text=label, command=cmd).pack(side="left", padx=3)
    entry.bind("<Return>", do_search)
    entry.focus_set()
    show("搜自己爬的索引。先点「🌱 自动喂种子」一键装内置清单并爬取建索引。\n"
         "高级语法：\"短语\" -排除 site:域名 filetype:md kind:video/news/file\n"
         "试试 12*8、5 km to mile、翻译 puppy、今天星期几\n"
         + BANG_HELP + "\n"
         "v1.4：bang 快捷/RSS 摄入(CLI rss)/评分解释 explain/OpenSearch")
    refresh_status()
    root.mainloop()
