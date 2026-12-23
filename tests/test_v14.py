import json, os, sys, threading, time, unittest, urllib.request
import xml.etree.ElementTree as ET
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from searchcore.core import Index, parse_bangs, parse_feed
from searchcore.web import make_handler, opensearch_xml
from http.server import ThreadingHTTPServer

NOW = time.time()

RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>示例订阅</title>
<item><title>搜索引擎新动态</title>
<link>https://news.example.com/post/1</link>
<description>&lt;p&gt;搜索引擎 &lt;b&gt;索引&lt;/b&gt; 更新&lt;/p&gt;</description>
<pubDate>Mon, 22 Dec 2026 10:00:00 GMT</pubDate></item>
<item><title>视频教程</title>
<link>https://www.youtube.com/watch?v=9</link>
<description>爬虫视频讲解</description></item>
<item><title>无链接条目</title><description>应被跳过</description></item>
</channel></rss>"""

ATOM = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Atom 示例</title>
<entry><title>Atom 文章</title>
<link rel="alternate" href="https://blog.example.org/atom1"/>
<summary>Atom 摘要 搜索引擎</summary>
<published>2026-12-22T08:00:00Z</published></entry>
<entry><title>相对链接</title><link href="/rel2"/>
<content>相对链接正文</content><updated>2026-12-21T08:00:00+08:00</updated></entry>
</feed>"""


class TestBang(unittest.TestCase):
    def setUp(self):
        self.idx = Index(":memory:")
        self.idx.add_document("https://news.example.com/a", "搜索引擎新闻",
                              "搜索引擎 最新动态", fetched_at=NOW)
        self.idx.add_document("https://a.example/b", "搜索引擎教程",
                              "搜索引擎 入门指南", fetched_at=NOW)
        self.idx.add_document("https://www.youtube.com/watch?v=1",
                              "搜索引擎视频", "搜索引擎 原理", fetched_at=NOW)
        self.idx.add_document("file:///tmp/notes.md", "notes.md",
                              "搜索引擎 笔记", source="file", fetched_at=NOW)
        self.idx.add_document("https://a.example/pic", "小狗页", "小狗照片",
                              images=[("https://a.example/dog.jpg",
                                       "小狗 puppy")])

    def urls(self, q, **kw):
        r = self.idx.search(q, record=False, cluster=False, **kw)
        return r, [x["url"] for x in r["results"]]

    def test_bang_kind_filters(self):
        r, urls = self.urls("!news 搜索引擎")
        self.assertEqual(urls, ["https://news.example.com/a"])
        self.assertEqual(r["bangs"]["applied"], ["!news"])
        self.assertEqual(r["bangs"]["kind"], "news")
        _, urls = self.urls("!video 搜索引擎")
        self.assertEqual(urls, ["https://www.youtube.com/watch?v=1"])
        _, urls = self.urls("!web 搜索引擎")
        self.assertIn("https://a.example/b", urls)
        self.assertNotIn("https://news.example.com/a", urls)
        _, urls = self.urls("!file 搜索引擎")
        self.assertEqual(urls, ["file:///tmp/notes.md"])

    def test_bang_local_source(self):
        r, urls = self.urls("!local 搜索引擎")
        self.assertEqual(urls, ["file:///tmp/notes.md"])
        self.assertEqual(r["bangs"]["source"], "file")

    def test_bang_chain_intersection(self):
        # 链式取交集：新闻 ∩ 本地文件 = 空；本地 ∩ 文件 = 本地文件
        r, _ = self.urls("!news !local 搜索引擎")
        self.assertEqual(r["total"], 0)
        self.assertEqual(r["bangs"]["applied"], ["!news", "!local"])
        _, urls = self.urls("!local !file 搜索引擎")
        self.assertEqual(urls, ["file:///tmp/notes.md"])

    def test_bang_image_goes_to_image_search(self):
        r, urls = self.urls("!img 小狗")
        self.assertTrue(r["bangs"]["image"])
        self.assertEqual(urls, ["https://a.example/dog.jpg"])
        self.assertEqual(r["results"][0]["kind"], "image")
        self.assertIn("图片", r["bang_hint"])
        r2, _ = self.urls("!images 小狗")
        self.assertEqual(r2["total"], 1)

    def test_unknown_bang_kept_as_term_and_reported(self):
        clean, info = parse_bangs("!foo 搜索引擎")
        self.assertEqual(info["unknown"], ["!foo"])
        self.assertIn("!foo", clean)  # 不静默吞掉
        r, _ = self.urls("!foo 搜索引擎")
        self.assertEqual(r["bangs"]["unknown"], ["!foo"])
        self.assertIn("未知 bang", r["bang_hint"])

    def test_bang_in_phrase_not_parsed_and_explicit_kind_wins(self):
        clean, info = parse_bangs('"!news 搜索引擎"')
        self.assertEqual(info["applied"], [])
        r, urls = self.urls("!news 搜索引擎", kind="web")
        self.assertEqual(urls, ["https://a.example/b"])  # 显式参数优先


class TestFeed(unittest.TestCase):
    def setUp(self):
        self.idx = Index(":memory:")

    def test_parse_rss(self):
        entries = parse_feed(RSS)
        self.assertEqual(len(entries), 3)
        e = entries[0]
        self.assertEqual(e["title"], "搜索引擎新动态")
        self.assertEqual(e["link"], "https://news.example.com/post/1")
        self.assertEqual(e["summary"], "搜索引擎 索引 更新")  # 去 HTML 标签
        self.assertIsNotNone(e["published"])

    def test_parse_atom(self):
        entries = parse_feed(ATOM)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["link"],
                         "https://blog.example.org/atom1")
        self.assertIn("Atom 摘要", entries[0]["summary"])
        self.assertIsNotNone(entries[0]["published"])
        self.assertEqual(entries[1]["link"], "/rel2")

    def test_parse_feed_rejects_xxe_and_bad_xml(self):
        with self.assertRaises(ValueError):
            parse_feed('<!DOCTYPE rss [<!ENTITY xxe SYSTEM '
                       '"file:///etc/passwd">]><rss><channel>'
                       '<item><title>&xxe;</title></item></channel></rss>')
        with self.assertRaises(ValueError):
            parse_feed("<rss><channel><item>没闭合")
        with self.assertRaises(ValueError):
            parse_feed("")

    def test_parse_feed_limits(self):
        items = (f"<item><title>{'长' * 500}</title>"
                 f"<link>https://x.example/0</link>"
                 f"<description>{'文' * 30000}</description></item>"
                 + "".join(
                     f"<item><title>t{i}</title>"
                     f"<link>https://x.example/{i}</link></item>"
                     for i in range(1, 250)))
        entries = parse_feed(f"<rss><channel>{items}</channel></rss>")
        self.assertEqual(len(entries), 200)          # 条目上限
        self.assertLessEqual(len(entries[0]["title"]), 300)
        self.assertLessEqual(len(entries[0]["summary"]), 20000)

    def test_ingest_and_dedup(self):
        r = self.idx.ingest_feed_text(RSS)
        self.assertEqual((r["entries"], r["added"], r["skipped"]), (3, 2, 1))
        # kind 按链接判定：新闻站 news、youtube video
        kinds = {row["url"]: row["kind"] for row in
                 self.idx.db.execute("SELECT url,kind FROM docs")}
        self.assertEqual(kinds["https://news.example.com/post/1"], "news")
        self.assertEqual(kinds["https://www.youtube.com/watch?v=9"], "video")
        # 重复摄入不产生重复文档
        r2 = self.idx.ingest_feed_text(RSS)
        self.assertEqual((r2["added"], r2["updated"], r2["unchanged"]),
                         (0, 0, 2))
        self.assertEqual(self.idx.stats()["docs"], 2)
        # 内容变了计 updated，仍不增文档数
        r3 = self.idx.ingest_feed_text(RSS.replace("&lt;/b&gt; 更新", "&lt;/b&gt; 排序"))
        self.assertEqual(r3["updated"], 1)
        self.assertEqual(self.idx.stats()["docs"], 2)
        # 摄入后可搜（且 bang 能限定）
        res = self.idx.search("!news 搜索引擎", record=False)
        self.assertEqual(res["total"], 1)

    def test_ingest_atom_relative_link(self):
        r = self.idx.ingest_feed_text(
            ATOM, source_url="https://blog.example.org/feed.xml")
        self.assertEqual(r["added"], 2)
        urls = {row["url"] for row in
                self.idx.db.execute("SELECT url FROM docs")}
        self.assertIn("https://blog.example.org/rel2", urls)


class TestExplainAndOpenSearch(unittest.TestCase):
    def setUp(self):
        self.idx = Index(":memory:")
        self.idx.add_document("https://a.example/python", "Python 教程",
                              "Python 编程 搜索引擎 爬虫", fetched_at=NOW)
        self.idx.add_document("https://b.example/pc", "电脑指南",
                              "计算机 搜索引擎 配置", fetched_at=NOW - 86400)
        self.idx.set_site_weight("a.example", 1.0)

    def test_explain_components_sum_to_score_all_modes(self):
        for mode in ("keyword", "semantic", "hybrid"):
            r = self.idx.search("搜索引擎", record=False, cluster=False,
                                mode=mode, explain=True)
            self.assertTrue(r["results"], mode)
            for x in r["results"]:
                b = x["score_breakdown"]
                self.assertAlmostEqual(sum(b["components"].values()),
                                       b["total"], places=5, msg=mode)
                self.assertAlmostEqual(b["total"], x["score"], places=2,
                                       msg=mode)
                self.assertIn("formula", b)
        kw = self.idx.search("搜索引擎", record=False, explain=True)
        comp = kw["results"][0]["score_breakdown"]["components"]
        for k in ("bm25", "freshness", "site_weight", "quality"):
            self.assertIn(k, comp)
        hy = self.idx.search("搜索引擎", record=False, mode="hybrid",
                             explain=True)
        self.assertIn("rrf",
                      hy["results"][0]["score_breakdown"]["components"])

    def test_no_explain_no_breakdown(self):
        r = self.idx.search("搜索引擎", record=False)
        self.assertNotIn("score_breakdown", r["results"][0])

    def test_opensearch_xml_content(self):
        xml = opensearch_xml("http://127.0.0.1:8765")
        root = ET.fromstring(xml)  # 合法 XML
        self.assertTrue(root.tag.endswith("OpenSearchDescription"))
        self.assertIn("/search?q={searchTerms}", xml)
        self.assertIn("小狗搜索", xml)

    def test_web_opensearch_explain_and_bang_hint(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.idx))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            with urllib.request.urlopen(base + "/opensearch.xml") as resp:
                body = resp.read().decode()
                self.assertIn("opensearchdescription",
                              resp.headers["Content-Type"])
            self.assertIn("/search?q={searchTerms}", body)
            with urllib.request.urlopen(base + "/") as resp:
                home = resp.read().decode()
            self.assertIn('rel="search"', home)
            self.assertIn("/opensearch.xml", home)
            self.assertIn("!news", home)  # bang 用法提示
            q = urllib.parse.quote("搜索引擎")
            with urllib.request.urlopen(
                    f"{base}/api/search?q={q}&explain=1&private=1") as resp:
                data = json.loads(resp.read())
            self.assertIn("score_breakdown", data["results"][0])
            self.assertIn("bangs", data)
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()
