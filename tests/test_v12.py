import gzip, json, os, sys, threading, unittest, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from searchcore.core import (Crawler, Index, hamming, instant_answer,
                             parse_sitemap, query_tokens, segment_chinese,
                             simhash64, tokenize)
from searchcore.web import make_handler
from http.server import ThreadingHTTPServer

SITEMAP = """<?xml version="1.0"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
 <url><loc>http://site.test/a</loc><lastmod>2026-12-01</lastmod>
      <priority>0.9</priority></url>
 <url><loc>http://site.test/b</loc><priority>0.5</priority></url>
 <url><loc>http://other.test/x</loc></url>
</urlset>"""
SITEMAP_INDEX = """<?xml version="1.0"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
 <sitemap><loc>http://site.test/sitemap-pages.xml</loc></sitemap>
</sitemapindex>"""


class TestV12(unittest.TestCase):
    def setUp(self):
        self.idx = Index(":memory:")
        self.idx.add_document("https://a.example/python", "Python 教程",
                              "Python 编程语言入门 搜索引擎 爬虫 索引 排序")
        self.idx.add_document("https://b.example/cooking", "家常菜谱",
                              "红烧肉的做法 家常菜 美食")
        self.idx.add_document("https://c.example/search", "搜索引擎原理",
                              "搜索引擎 爬虫 索引 BM25 排序 相关度")

    def test_segment_and_query_tokens(self):
        self.assertIn("搜索引擎原理", segment_chinese("搜索引擎原理"))
        self.assertIn("搜索引擎", segment_chinese("搜索引擎技术"))
        self.assertIn("机器学习", segment_chinese("机器学习入门"))
        self.assertIn("搜索引擎", tokenize("搜索引擎"))
        toks = query_tokens("搜索引擎的")
        self.assertIn("搜索", toks)
        self.assertNotIn("的", toks)
        self.assertNotIn("搜", toks)  # 多字不用单字 AND
        self.assertEqual(query_tokens("the python"), ["python"])
        self.assertTrue(query_tokens("的"))  # 纯停用词回退不空

    def test_parse_sitemap(self):
        r = parse_sitemap(SITEMAP)
        self.assertEqual(r["urls"][0]["loc"], "http://site.test/a")  # priority 优先
        self.assertEqual(r["urls"][0]["lastmod"], "2026-12-01")
        r2 = parse_sitemap(SITEMAP_INDEX)
        self.assertEqual(r2["sitemaps"], ["http://site.test/sitemap-pages.xml"])
        r3 = parse_sitemap(gzip.compress(SITEMAP.encode()))
        self.assertEqual(len(r3["urls"]), 3)
        self.assertEqual(parse_sitemap("")["urls"], [])
        self.assertIn("http://x.test/1",
                      [u["loc"] for u in parse_sitemap(
                          "<urlset><url><loc>http://x.test/1</loc>")["urls"]])

    def test_sitemap_crawl_local(self):
        pages = {
            "http://site.test/robots.txt": (
                200, "text/plain",
                "User-agent: *\nDisallow: /private\n"
                "Sitemap: http://site.test/sitemap.xml\n"),
            "http://site.test/sitemap.xml": (200, "application/xml", SITEMAP_INDEX),
            "http://site.test/sitemap-pages.xml": (200, "application/xml", SITEMAP),
            "http://site.test/": (200, "text/html", "<title>首页</title>搜索引擎首页"),
            "http://site.test/a": (200, "text/html", "<title>A</title>爬虫索引甲"),
            "http://site.test/b": (200, "text/html", "<title>B</title>排序算法乙"),
            "http://site.test/private": (200, "text/html", "<title>P</title>秘密"),
        }
        idx = Index(":memory:")
        c = Crawler(idx, delay=0, max_pages=10, max_depth=1,
                    fetcher=lambda u: pages.get(u, (404, "text/html", "")))
        urls = c.discover_sitemap_urls("http://site.test/")
        self.assertEqual(urls, ["http://site.test/a", "http://site.test/b"])
        r = c.crawl(["http://site.test/"], use_sitemap=True)
        self.assertEqual(r["sitemap_found"], 2)
        self.assertEqual(idx.search("爬虫索引甲", record=False)["total"], 1)
        self.assertEqual(idx.search("秘密", record=False)["total"], 0)

    def test_site_weights_and_block(self):
        self.idx.set_site_weight("b.example", 3)
        self.idx.set_site_weight("https://spam.example/x", 0, blocked=True)
        self.assertEqual(self.idx.list_site_weights()[0]["site"], "b.example")
        self.idx.add_document("https://spam.example/python", "Python 广告",
                              "Python 编程 搜索引擎")
        r = self.idx.search("Python", record=False)
        self.assertFalse(any("spam" in x["url"] for x in r["results"]))
        self.assertTrue(self.idx.remove_site_weight("b.example"))

    def test_clustering_near_dupes(self):
        body = "搜索引擎 爬虫 索引 排序 相关度 BM25 倒排索引 文档 检索 查询"
        self.idx.add_document("https://d.example/1", "搜索技术", body)
        self.idx.add_document("https://e.example/2", "搜索技术转载", body + "。")
        self.assertLessEqual(hamming(simhash64(body), simhash64(body + "。")), 3)
        r = self.idx.search("搜索引擎", record=False)
        self.assertTrue(any(x["dupes"] >= 1 for x in r["results"]))
        r2 = self.idx.search("搜索引擎", record=False, cluster=False)
        self.assertGreater(r2["total"], r["total"])

    def test_semantic_hybrid_similar(self):
        sem = self.idx.search("爬虫 索引", record=False, mode="semantic")
        self.assertGreaterEqual(sem["total"], 1)
        self.assertIsNotNone(sem["results"][0]["semantic"])
        hy = self.idx.search("搜索引擎", record=False, mode="hybrid")
        self.assertGreaterEqual(hy["total"], 1)
        doc_id = hy["results"][0]["id"]
        sim = self.idx.similar(doc_id)
        self.assertTrue(all(s["id"] != doc_id for s in sim))

    def test_sort_and_facets(self):
        r = self.idx.search("搜索引擎", record=False, sort="newest")
        self.assertIn("facets", r)
        self.assertTrue(r["facets"]["sites"])

    def test_instant_translate_datetime_percent(self):
        self.assertIn("小狗", instant_answer("翻译 puppy")["text"])
        self.assertIn("search", instant_answer("中文翻译 搜索")["text"])
        self.assertIn("没有", instant_answer("翻译 zzzqqq")["text"])
        self.assertIn("星期", instant_answer("今天星期几")["text"])
        self.assertEqual(instant_answer("200的15%")["text"], "200的15% = 30")
        self.assertIsNone(instant_answer("今天天气怎么样"))

    def test_reindex(self):
        self.assertEqual(self.idx.rebuild_index()["reindexed"], 3)
        self.assertGreaterEqual(
            self.idx.search("搜索引擎", record=False)["total"], 1)

    def test_web_v12_api(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.idx))
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            def get(path):
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}{path}", timeout=5) as r:
                    return r.read().decode()
            data = json.loads(get("/api/search?q=%E6%90%9C%E7%B4%A2&mode=hybrid&private=1"))
            self.assertEqual(data["mode"], "hybrid")
            self.assertIn("facets", data)
            self.assertIn("similar", json.loads(get("/api/similar?id=1")))
            self.assertIn("weights", json.loads(get("/api/weights")))
            page = get("/search?q=Python&mode=semantic")
            self.assertIn("语义TF-IDF", page)
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()
