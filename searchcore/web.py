"""本地网页界面 + JSON API（供其他小狗软件调用）。只监听 127.0.0.1。"""
import html, json, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from .core import BANG_HELP, DSLError, feed_seeds, instant_answer, parse_bangs

CSS = """
body{font-family:system-ui,'Microsoft YaHei',sans-serif;margin:0;background:#fff;color:#222}
body.dark{background:#1b1e24;color:#e6e6e6}
a{color:#1a5fb4} body.dark a{color:#7ab3f0}
.top{padding:14px 20px;border-bottom:1px solid #ddd;display:flex;gap:10px;align-items:center;flex-wrap:wrap;position:sticky;top:0;background:inherit;z-index:5;backdrop-filter:blur(6px)}
body.dark .top{border-color:#333}
.logo{font-size:22px;font-weight:700}
input[type=text]{flex:1;min-width:220px;padding:10px 14px;font-size:16px;border:1px solid #bbb;border-radius:24px;background:inherit;color:inherit}
button{padding:9px 18px;border:0;border-radius:24px;background:#1a5fb4;color:#fff;cursor:pointer}
.wrap{max-width:820px;margin:0 auto;padding:18px}
.r{margin:14px 0;padding:12px 14px;border:1px solid #e3e3e3;border-radius:12px}body.dark .r{border-color:#333}.r .t{font-size:18px}.r .u{color:#2a7d2a;font-size:13px;word-break:break-all}
body.dark .r .u{color:#8fce8f}
mark{background:#ffe58a;color:#000;padding:0 1px}
.tag{font-size:12px;border:1px solid #999;border-radius:8px;padding:0 6px;margin-left:6px}
.card{border:1px solid #ccc;border-radius:12px;padding:14px;margin:14px 0;font-size:18px}
body.dark .card{border-color:#444}
.tabs a{margin-right:10px;text-decoration:none;padding:4px 10px;border-radius:14px}.tabs a.on{background:#1a5fb4;color:#fff}.chip{display:inline-block;border:1px solid #bbb;border-radius:14px;padding:2px 10px;margin:2px 4px 2px 0;font-size:13px;text-decoration:none}button:hover{opacity:.88}input[type=text]:focus{outline:2px solid #1a5fb4}#sug div{padding:3px 0}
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


def opensearch_xml(base_url=""):
    """OpenSearchDescription（学 SearXNG 浏览器集成）：浏览器可把小狗
    搜索加为搜索引擎，查询走 /search?q={searchTerms}。base_url 为
    http://host:port（handler 按 Host 头拼），空则相对路径。"""
    base = html.escape(base_url.rstrip("/"), quote=True)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<OpenSearchDescription xmlns="http://a9.com/-/spec/opensearch/1.1/">\n'
            '  <ShortName>小狗搜索</ShortName>\n'
            '  <Description>小狗搜索 puppy-search：自有索引，无广告无竞价</Description>\n'
            '  <InputEncoding>UTF-8</InputEncoding>\n'
            f'  <Url type="text/html" template="{base}/search?q={{searchTerms}}"/>\n'
            f'  <Url type="application/opensearchdescription+xml" rel="self" '
            f'template="{base}/opensearch.xml"/>\n'
            '</OpenSearchDescription>\n')


def _page(title, body):
    return (f"<!doctype html><html lang=zh><head><meta charset=utf-8>"
            f'<link rel="search" type="application/opensearchdescription+xml" '
            f'title="小狗搜索" href="/opensearch.xml">'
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
                          "kind:video/news/file；试试 12*8、5 km to mile、"
                          "翻译 puppy、今天星期几</p>"
                          f"<p class=mut>{BANG_HELP}</p>"
                          "<p class=mut>v1.4：bang 快捷 · RSS/Atom 摄入（CLI rss）· "
                          "评分解释 explain · OpenSearch 浏览器集成"
                          "（/opensearch.xml）。无广告无会员。</p>"
                          f"<p class=mut>索引健康：{index.health()['status']} · "
                          f"{st['db_mb']} MB · <a href='/api/health'>health</a> · "
                          f"<a href='/api/synonyms'>同义词</a> · "
                          f"<a href='/api/stats'>stats</a></p></div>")
                return self._send(_page("小狗搜索", body))
            if p.path == "/opensearch.xml":
                host = self.headers.get("Host") or "127.0.0.1:8765"
                return self._send(opensearch_xml(f"http://{host}"),
                                  "application/opensearchdescription+xml; "
                                  "charset=utf-8")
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
                try:
                    wts = {k: float(get(k + "_weight")) for k in
                           ("title", "body", "freshness", "site", "quality")
                           if get(k + "_weight")}
                    res = index.search(
                        q, page=int(get("page", "1") or 1),
                        per_page=min(50, int(get("per_page", "10") or 10)),
                        site=get("site") or None, kind=get("kind") or None,
                        source=get("source") or None,
                        mode=get("mode") or "keyword",
                        sort=get("sort") or "relevance",
                        record=get("private") != "1",
                        weights=wts or None,
                        expand_synonyms=get("synonyms") != "0",
                        explain=get("explain") == "1")
                except (ValueError, TypeError) as e:
                    return self._json({"error": str(e)}, code=400)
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
            if p.path == "/api/health":
                return self._json(index.health())
            if p.path == "/api/synonyms":
                return self._json(index.list_synonyms())
            if p.path == "/api/dsl":
                try:
                    return self._json(index.search_dsl(get("dsl")))
                except DSLError as e:
                    return self._json({"error": str(e)}, code=400)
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
            if p.path == "/api/similar":
                return self._json({"similar": index.similar(
                    int(get("id", "0") or 0))})
            if p.path == "/api/weights":
                if get("site"):
                    if get("remove") == "1":
                        index.remove_site_weight(get("site"))
                    else:
                        index.set_site_weight(
                            get("site"), float(get("weight", "0") or 0),
                            blocked=get("blocked") == "1")
                return self._json({"weights": index.list_site_weights(),
                                   "quality": index.domain_quality_map()})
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
            if p.path in ("/api/dsl", "/api/synonyms"):
                try:
                    length = min(int(self.headers.get("Content-Length") or 0),
                                 65536)
                    payload = json.loads(
                        self.rfile.read(length).decode("utf-8") or "{}")
                except (ValueError, UnicodeDecodeError) as e:
                    return self._json({"error": f"请求体不是合法 JSON：{e}"},
                                      code=400)
                try:
                    if p.path == "/api/dsl":
                        return self._json(index.search_dsl(payload))
                    if payload.get("remove"):
                        ok = index.remove_synonym(payload.get("term", ""),
                                                  payload.get("synonym", ""))
                        return self._json({"ok": ok,
                                           **index.list_synonyms()})
                    added = index.add_synonym(payload.get("term", ""),
                                              payload.get("synonym", ""))
                    return self._json({"ok": True, "added": added,
                                       **index.list_synonyms()})
                except (DSLError, ValueError) as e:
                    return self._json({"error": str(e)}, code=400)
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
            clean_q, bangs = parse_bangs(q)
            if bangs["image"] and not kind:
                kind = "image"  # !img 走图片搜索（core 同语义）
            mode = get("mode") or "keyword"
            sort = get("sort") or "relevance"
            page = int(get("page", "1") or 1)
            tabs = ""
            for k, label in [("", "全部"), ("web", "网页"), ("news", "新闻"),
                             ("video", "视频"), ("file", "本地文件"), ("image", "图片")]:
                href = f"/search?q={urllib.parse.quote(q)}&kind={k}" + ("&private=1" if private else "")
                tabs += (f"<a class='{'on' if (kind or '') == k else ''}' "
                         f"href='{href}'>{label}</a>")
            mtabs = ""
            for mv, label in [("keyword", "关键词"), ("semantic", "语义TF-IDF"),
                              ("hybrid", "混合RRF")]:
                href = (f"/search?q={urllib.parse.quote(q)}&kind={kind or ''}"
                        f"&mode={mv}&sort={sort}"
                        + ("&private=1" if private else ""))
                mtabs += (f"<a class='{'on' if mode == mv else ''}' "
                          f"href='{href}'>{label}</a>")
            for sv, label in [("relevance", "相关度"), ("newest", "最新"),
                              ("oldest", "最旧")]:
                href = (f"/search?q={urllib.parse.quote(q)}&kind={kind or ''}"
                        f"&mode={mode}&sort={sv}"
                        + ("&private=1" if private else ""))
                mtabs += (f"<a class='{'on' if sort == sv else ''}' "
                          f"href='{href}'>{label}</a>")
            head = (_top(q, private)
                    + f"<div class=wrap><div class=tabs>{tabs}</div>"
                    + f"<div class=tabs style='margin-top:6px'>{mtabs}</div>")
            if kind == "image":
                res = index.search_images(clean_q if bangs["image"] else q,
                                          page=page)
                items = "".join(
                    f"<div><a href='{html.escape(r['page_url'], quote=True)}'>"
                    f"<img class=thumb src='{html.escape(r['img_url'], quote=True)}' "
                    f"alt='{html.escape(r['alt'], quote=True)}'></a>"
                    f"<div class=mut>{html.escape(r['alt'][:60])}</div></div>"
                    for r in res["results"])
                return self._send(_page(q + " - 图片",
                    head + f"<p class=mut>图片 {res['total']} 张（按 alt/文件名索引）</p>"
                    f"<div class=grid>{items or '没有图片结果，先爬一些带图页面'}</div></div>"))
            try:
                wts = {k: float(get(k + "_weight")) for k in ("title", "body")
                       if get(k + "_weight")}
                res = index.search(q, page=page, kind=kind, record=not private,
                                   mode=mode, sort=sort, weights=wts or None,
                                   expand_synonyms=get("synonyms") != "0")
            except (ValueError, TypeError) as e:
                return self._send(_page("参数错误", head +
                    f"<p>权重参数错误：{html.escape(str(e))}</p></div>"),
                    code=400)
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
            parts.append(f"<p class=mut>{BANG_HELP}</p>")
            if res.get("bangs", {}).get("applied"):
                parts.append("<p class=mut>bang 生效："
                             + html.escape(" ".join(res["bangs"]["applied"]))
                             + "</p>")
            if res.get("bang_hint"):
                parts.append(f"<p class=mut>{html.escape(res['bang_hint'])}</p>")
            fac = res.get("facets", {})
            chips = "".join(
                f"<a class=chip href='/search?q={urllib.parse.quote(q + ' site:' + f['site'])}'>"
                f"{html.escape(f['site'])} {f['count']}</a>"
                for f in fac.get("sites", []))
            chips += "".join(
                f"<a class=chip href='/search?q={urllib.parse.quote(q)}&kind={f['kind']}'>"
                f"{html.escape(f['kind'])} {f['count']}</a>"
                for f in fac.get("kinds", []))
            chips += "".join(
                f"<span class=chip>{html.escape(f['label'])} {f['count']}</span>"
                for f in fac.get("times", {}).get("ranges", []) if f["count"])
            if chips:
                parts.append(f"<div><span class=mut>分面：</span>{chips}</div>")
            if res.get("expanded_terms"):
                parts.append("<p class=mut>同义词扩展：" + html.escape(
                    str(res["expanded_terms"])) + "</p>")
            parts.append(
                "<details><summary class=mut>排序权重（标题/正文）</summary>"
                f"<form action=/search method=get>"
                f"<input type=hidden name=q value='{html.escape(q, quote=True)}'>"
                "标题 <input name=title_weight size=4 value='10'> "
                "正文 <input name=body_weight size=4 value='1'> "
                "<label><input type=checkbox name=synonyms value=0>关闭同义词</label> "
                "<button>按权重重搜</button></form></details>")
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
                    + "".join(f"<div class=mut>{_mark(html.escape(f))}</div>"
                              for f in r.get("highlight", {}).get("body", [])[1:])
                    + f"<div class=mut><a href='/snapshot?id={r['id']}'>快照</a> · "
                    f"<a href='{fav}'>收藏</a> · "
                    f"<a href='/api/similar?id={r['id']}'>相似文档</a> · "
                    f"相关度 {r['score']}"
                    + (f" · 语义 {r['semantic']}" if r.get("semantic") is not None else "")
                    + (f" · +{r['dupes']} 条相似已折叠" if r.get("dupes") else "")
                    + (f" · 站点权重 {r['weight']:+g}" if r.get("weight") else "")
                    + "</div></div>")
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
                nav += f"<a href='/search?q={urllib.parse.quote(q)}&kind={kind or ''}&mode={mode}&sort={sort}&page={page-1}'>上一页</a> "
            if page < res["pages"]:
                nav += f"<a href='/search?q={urllib.parse.quote(q)}&kind={kind or ''}&mode={mode}&sort={sort}&page={page+1}'>下一页</a>"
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
