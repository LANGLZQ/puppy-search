"""本地网页界面 + JSON API（供其他小狗软件调用）。只监听 127.0.0.1。"""
import html, json, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from .core import feed_seeds, instant_answer

CSS = """
body{font-family:system-ui,'Microsoft YaHei',sans-serif;margin:0;background:#fff;color:#222}
body.dark{background:#1b1e24;color:#e6e6e6}
a{color:#1a5fb4} body.dark a{color:#7ab3f0}
.top{padding:14px 20px;border-bottom:1px solid #ddd;display:flex;gap:10px;align-items:center;flex-wrap:wrap}
body.dark .top{border-color:#333}
.logo{font-size:22px;font-weight:700}
input[type=text]{flex:1;min-width:220px;padding:10px 14px;font-size:16px;border:1px solid #bbb;border-radius:24px;background:inherit;color:inherit}
button{padding:9px 18px;border:0;border-radius:24px;background:#1a5fb4;color:#fff;cursor:pointer}
.wrap{max-width:820px;margin:0 auto;padding:18px}
.r{margin:18px 0}.r .t{font-size:18px}.r .u{color:#2a7d2a;font-size:13px}
body.dark .r .u{color:#8fce8f}
mark{background:#ffe58a;color:#000;padding:0 1px}
.tag{font-size:12px;border:1px solid #999;border-radius:8px;padding:0 6px;margin-left:6px}
.card{border:1px solid #ccc;border-radius:12px;padding:14px;margin:14px 0;font-size:18px}
body.dark .card{border-color:#444}
.tabs a{margin-right:14px;text-decoration:none}
.mut{color:#888;font-size:13px}
img.thumb{max-width:180px;max-height:140px;border-radius:8px}
.grid{display:flex;flex-wrap:wrap;gap:14px}
pre{white-space:pre-wrap;word-break:break-word}
"""

JS = """
const q=document.getElementById('q'),box=document.getElementById('sug');
q.addEventListener('input',async()=>{const v=q.value.trim();
 if(!v){box.innerHTML='';return;}
 const r=await fetch('/api/suggest?q='+encodeURIComponent(v));const d=await r.json();
 box.innerHTML=d.suggestions.map(s=>'<div><a href="/search?q='+encodeURIComponent(s)+'">'+s.replace(/</g,'&lt;')+'</a></div>').join('');});
if(localStorage.getItem('dark')==='1')document.body.classList.add('dark');
function toggleDark(){document.body.classList.toggle('dark');
 localStorage.setItem('dark',document.body.classList.contains('dark')?'1':'0');}
"""


def _page(title, body):
    return (f"<!doctype html><html lang=zh><head><meta charset=utf-8>"
            f"<title>{html.escape(title)}</title><style>{CSS}</style></head>"
            f"<body>{body}<script>{JS}</script></body></html>")


def _top(q="", private=False):
    chk = " checked" if private else ""
    return (f"<div class=top><span class=logo>🐶 小狗搜索</span>"
            f"<form action=/search method=get style='display:flex;gap:8px;flex:1'>"
            f"<input id=q type=text name=q value=\"{html.escape(q, quote=True)}\" "
            f"placeholder='搜自己爬的索引，无广告无竞价' autocomplete=off>"
            f"<label class=mut><input type=checkbox name=private value=1{chk}>隐私</label>"
            f"<button>搜索</button></form>"
            f"<a href='#' onclick='toggleDark();return false'>深色</a></div>"
            f"<div id=sug class=wrap style='padding-top:4px'></div>")


def make_handler(index):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, body, ctype="text/html; charset=utf-8", code=200):
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _json(self, obj, code=200):
            self._send(json.dumps(obj, ensure_ascii=False),
                       "application/json; charset=utf-8", code)

        def do_GET(self):
            p = urllib.parse.urlsplit(self.path)
            qs = urllib.parse.parse_qs(p.query)
            get = lambda k, d="": qs.get(k, [d])[0]
            if p.path == "/":
                st = index.stats()
                hot = "".join(f"<div><a href='/search?q={urllib.parse.quote(h['q'])}'>"
                              f"{html.escape(h['q'])}</a> <span class=mut>{h['count']} 次</span></div>"
                              for h in index.hot())
                favs = "".join(f"<div><a href='{html.escape(f['url'], quote=True)}'>"
                               f"{html.escape(f['title'] or f['url'])}</a></div>"
                               for f in index.favorites())
                body = (_top() + "<div class=wrap>"
                        f"<p class=mut>自有索引：{st['docs']} 篇（网页 {st['web']} / 本地文件 "
                        f"{st['files']} / 图片 {st['images']}），{st['sites']} 个站点。"
                        "规模远不及 Google/Baidu，靠自己爬、自己索引。</p>"
                        + (f"<h3>🔥 热搜（本地）</h3>{hot}" if hot else "")
                        + (f"<h3>⭐ 收藏</h3>{favs}" if favs else "")
                        + f"<p><a href='/seeds'>🌱 种子管理 / 自动喂种子</a> "
                          f"<span class=mut>（启用 {st['seeds_enabled']}/{st['seed_count']} 个）</span></p>"
                        + "<p class=mut>高级语法：\"短语\" -排除 site:域名 filetype:md "
                          "kind:video/news/file；试试算 12*8 或 5 km to mile</p></div>")
                return self._send(_page("小狗搜索", body))
            if p.path == "/search":
                return self._search_page(get)
            if p.path == "/snapshot":
                doc = index.snapshot(int(get("id", "0") or 0))
                if not doc:
                    return self._send(_page("快照", _top() + "<div class=wrap>没有这篇快照</div>"), code=404)
                body = (_top() + "<div class=wrap>"
                        f"<h2>{html.escape(doc['title'] or doc['url'])}</h2>"
                        f"<p class=mut>快照存于 {time.strftime('%Y-%m-%d %H:%M', time.localtime(doc['fetched_at']))}"
                        f" · <a href='{html.escape(doc['url'], quote=True)}'>原链接</a></p>"
                        f"<pre>{html.escape(doc['body'])}</pre></div>")
                return self._send(_page("快照 - " + (doc["title"] or ""), body))
            if p.path == "/api/search":
                q = get("q")
                res = index.search(q, page=int(get("page", "1") or 1),
                                   per_page=min(50, int(get("per_page", "10") or 10)),
                                   site=get("site") or None, kind=get("kind") or None,
                                   source=get("source") or None,
                                   record=get("private") != "1")
                res["instant"] = instant_answer(q)
                res["did_you_mean"] = index.did_you_mean(q)
                res["related"] = index.related(q)
                res.pop("parsed", None)
                return self._json(res)
            if p.path == "/api/images":
                return self._json(index.search_images(get("q"),
                                  page=int(get("page", "1") or 1)))
            if p.path == "/api/suggest":
                return self._json({"suggestions": index.suggest(get("q"))})
            if p.path == "/api/hot":
                return self._json({"hot": index.hot()})
            if p.path == "/api/stats":
                return self._json(index.stats())
            if p.path == "/seeds":
                rows = ""
                for s in index.list_seeds():
                    last = (time.strftime("%m-%d %H:%M",
                                          time.localtime(s["last_crawled"]))
                            if s["last_crawled"] else "未爬")
                    rows += (f"<div class=r><span class=tag>{html.escape(s['category'])}</span> "
                             f"{'✓' if s['enabled'] else '✗'} "
                             f"<b>{html.escape(s['name'] or '-')}</b> "
                             f"<a href='{html.escape(s['url'], quote=True)}'>"
                             f"{html.escape(s['url'])}</a> "
                             f"<span class=mut>{html.escape(s['note'] or '')} · {last} "
                             f"{html.escape(s['last_status'] or '')}</span></div>")
                body = (_top() + "<div class=wrap><h2>🌱 种子管理</h2>"
                        "<p class=mut>内置清单按分类精选公开站点；爬取遵守 robots 并限速。"
                        "增删/导入导出用 CLI <code>seeds</code> 或 GUI。</p>"
                        "<button onclick=\"fetch('/api/feed',{method:'POST'})"
                        ".then(r=>r.json()).then(d=>alert(d.msg))\">一键自动喂种子</button>"
                        f"{rows or '<p>还没有种子，点上面按钮装内置清单。</p>'}</div>")
                return self._send(_page("种子管理 - 小狗搜索", body))
            if p.path == "/api/seeds":
                if get("builtin") == "1":
                    index.install_builtin_seeds()
                return self._json({"categories": index.seed_categories(),
                                   "seeds": index.list_seeds(),
                                   "feed": index._feed_state})
            if p.path == "/api/favorite":
                url, title = get("url"), get("title")
                if get("remove") == "1":
                    index.remove_favorite(url)
                elif url:
                    index.add_favorite(url, title)
                return self._json({"favorites": index.favorites()})
            return self._send(_page("404", _top() + "<div class=wrap>页面不存在</div>"), code=404)

        def do_POST(self):
            p = urllib.parse.urlsplit(self.path)
            if p.path == "/api/feed":
                if index._feed_state["running"]:
                    return self._json({"ok": False, "msg": "正在喂种子，等它跑完"})
                index._feed_state["running"] = True

                def work():
                    try:
                        r = feed_seeds(index)
                        index._feed_state["last"] = {
                            k: r[k] for k in ("seeds", "crawled", "updated",
                                              "errors", "docs")}
                    except Exception as e:
                        index._feed_state["last"] = {"error": str(e)}
                    finally:
                        index._feed_state["running"] = False

                threading.Thread(target=work, daemon=True).start()
                return self._json({"ok": True,
                                   "msg": "开始自动喂种子（后台爬取，稍后刷新看索引）"})
            return self._json({"ok": False, "msg": "未知接口"}, code=404)

        def _search_page(self, get):
            q = get("q")
            private = get("private") == "1"
            kind = get("kind") or None
            page = int(get("page", "1") or 1)
            tabs = ""
            for k, label in [("", "全部"), ("web", "网页"), ("news", "新闻"),
                             ("video", "视频"), ("file", "本地文件"), ("image", "图片")]:
                href = f"/search?q={urllib.parse.quote(q)}&kind={k}" + ("&private=1" if private else "")
                tabs += f"<a href='{href}'>{'<b>' if (kind or '') == k else ''}{label}{'</b>' if (kind or '') == k else ''}</a>"
            head = _top(q, private) + f"<div class=wrap><div class=tabs>{tabs}</div>"
            if kind == "image":
                res = index.search_images(q, page=page)
                items = "".join(
                    f"<div><a href='{html.escape(r['page_url'], quote=True)}'>"
                    f"<img class=thumb src='{html.escape(r['img_url'], quote=True)}' "
                    f"alt='{html.escape(r['alt'], quote=True)}'></a>"
                    f"<div class=mut>{html.escape(r['alt'][:60])}</div></div>"
                    for r in res["results"])
                return self._send(_page(q + " - 图片",
                    head + f"<p class=mut>图片 {res['total']} 张（按 alt/文件名索引）</p>"
                    f"<div class=grid>{items or '没有图片结果，先爬一些带图页面'}</div></div>"))
            res = index.search(q, page=page, kind=kind, record=not private)
            parts = [head]
            inst = instant_answer(q)
            if inst:
                parts.append(f"<div class=card>💡 {html.escape(inst['text'])}</div>")
            dym = index.did_you_mean(q)
            if dym and res["total"] < 3:
                parts.append(f"<p>你是不是要找：<a href='/search?q={urllib.parse.quote(dym)}'>"
                             f"{html.escape(dym)}</a></p>")
            parts.append(f"<p class=mut>共 {res['total']} 条 · 第 {page}/{res['pages']} 页"
                         + (" · 隐私模式（不记历史）" if private else "") + "</p>")
            for r in res["results"]:
                snip = html.escape(r["snippet"]).replace("**", "<mark>", 1)
                # 成对替换高亮
                snip = _mark(html.escape(r["snippet"]))
                fav = (f"/api/favorite?url={urllib.parse.quote(r['url'])}"
                       f"&title={urllib.parse.quote(r['title'])}")
                parts.append(
                    f"<div class=r><div class=t><a href='{html.escape(r['url'], quote=True)}'>"
                    f"{html.escape(r['title'])}</a><span class=tag>"
                    f"{'本地文件' if r['source'] == 'file' else r['kind']}</span></div>"
                    f"<div class=u>{html.escape(r['url'][:90])}</div>"
                    f"<div>{snip}</div>"
                    f"<div class=mut><a href='/snapshot?id={r['id']}'>快照</a> · "
                    f"<a href='{fav}'>收藏</a> · 相关度 {r['score']}</div></div>")
            if not res["results"]:
                parts.append("<p>索引里没有。先用 <code>crawl</code> 爬种子站点，"
                             "或 <code>index-files</code> 索引本地文件夹。</p>")
            rel = index.related(q)
            if rel:
                parts.append("<h4>相关搜索</h4>" + " · ".join(
                    f"<a href='/search?q={urllib.parse.quote(x)}'>{html.escape(x)}</a>"
                    for x in rel))
            nav = ""
            if page > 1:
                nav += f"<a href='/search?q={urllib.parse.quote(q)}&kind={kind or ''}&page={page-1}'>上一页</a> "
            if page < res["pages"]:
                nav += f"<a href='/search?q={urllib.parse.quote(q)}&kind={kind or ''}&page={page+1}'>下一页</a>"
            parts.append(f"<p>{nav}</p></div>")
            return self._send(_page(q + " - 小狗搜索", "".join(parts)))
    return H


def _mark(escaped):
    parts = escaped.split("**")
    out = []
    for i, seg in enumerate(parts):
        out.append(seg)
        if i < len(parts) - 1:
            out.append("<mark>" if i % 2 == 0 else "</mark>")
    if len(parts) % 2 == 0:
        out.append("</mark>")
    return "".join(out)


def serve(index, host="127.0.0.1", port=8765):
    srv = ThreadingHTTPServer((host, port), make_handler(index))
    print(f"小狗搜索网页界面：http://{host}:{port}/  (Ctrl+C 停止)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return srv
