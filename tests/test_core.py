import json, os, sys, tempfile, threading, unittest, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from searchcore.core import (Crawler, Index, edit_distance, extract_html,
                             instant_answer, normalize_url, tokenize)
from searchcore.web import make_handler
from http.server import ThreadingHTTPServer


class TestSearch(unittest.TestCase):
    def setUp(self):
        self.idx = Index(":memory:")
        self.idx.add_document("https://a.example/python", "Python 教程",
                              "Python 编程语言入门，适合初学者学习编程。")
        self.idx.add_document("https://b.example/cooking", "家常菜谱",
                              "红烧肉的做法，编程之余也要吃饭。")
        self.idx.add_document("https://a.example/advanced", "高级编程",
                              "深入 Python 性能优化与搜索引擎原理。")

    def test_tokenize_cjk_bigram(self):
        toks = tokenize("搜索引擎 search")
        self.assertIn("搜索", toks)
        self.assertIn("search", toks)

    def test_search_ranking_title_weight(self):
        r = self.idx.search("Python", record=False)
        self.assertGreaterEqual(r["total"], 2)
        self.assertIn("Python", r["results"][0]["title"])

    def test_search_chinese_and_highlight(self):
        r = self.idx.search("编程", record=False)
        self.assertGreaterEqual(r["total"], 2)
        self.assertIn("**编程**", r["results"][0]["snippet"])

    def test_advanced_syntax(self):
        self.idx.add_document("https://a.example/note.md", "笔记", "搜索引擎笔记内容")
        r = self.idx.search("编程 site:a.example", record=False)
        self.assertTrue(all("a.example" in x["url"] for x in r["results"]))
        r = self.idx.search("编程 -菜谱", record=False)
        self.assertFalse(any("cooking" in x["url"] for x in r["results"]))
        r = self.idx.search('"搜索引擎原理"', record=False)
        self.assertEqual(r["total"], 1)
        r = self.idx.search("搜索引擎 filetype:md", record=False)
        self.assertEqual(r["total"], 1)

    def test_incremental_update_skip(self):
        self.assertFalse(self.idx.add_document(
            "https://a.example/python", "Python 教程",
            "Python 编程语言入门，适合初学者学习编程。"))
        self.assertTrue(self.idx.add_document(
            "https://a.example/python", "Python 教程 v2", "新内容 机器学习"))

    def test_pagination_and_snapshot(self):
        r = self.idx.search("编程", page=2, per_page=2, record=False)
        self.assertEqual(r["page"], 2)
        doc = self.idx.snapshot(r["results"][0]["id"]) if r["results"] else None
        self.assertTrue(doc and doc["body"])

    def test_images(self):
        self.idx.add_document("https://a.example/pics", "图集", "可爱的小狗图片",
                              images=[("https://a.example/puppy-dog.jpg", "小狗 puppy")])
        r = self.idx.search_images("小狗")
        self.assertEqual(r["total"], 1)
        self.assertIn("puppy", r["results"][0]["img_url"])

    def test_suggest_hot_related_favorite(self):
        self.idx.search("python 教程")
        self.idx.search("python 入门")
        self.idx.search("python 教程")
        self.assertIn("python 教程", self.idx.suggest("python"))
        self.assertEqual(self.idx.hot()[0]["q"], "python 教程")
        self.assertIn("python 入门", self.idx.related("python 教程"))
        self.idx.add_favorite("https://a.example/python", "Python 教程")
        self.assertEqual(len(self.idx.favorites()), 1)

    def test_private_no_history(self):
        self.idx.search("秘密查询", record=False)
        self.assertFalse(any(h["q"] == "秘密查询" for h in self.idx.history()))

    def test_did_you_mean(self):
        self.assertEqual(edit_distance("pythn", "python"), 1)
        self.assertEqual(self.idx.did_you_mean("pythn"), "python")

    def test_instant_answer(self):
        self.assertEqual(instant_answer("12*8")["text"], "12*8 = 96")
        self.assertIn("3.10686", instant_answer("5 km to mile")["text"])
        self.assertIsNone(instant_answer("今天天气"))
        self.assertIsNone(instant_answer("__import__('os')"))

    def test_kind_filter(self):
        self.idx.add_document("https://www.bilibili.com/video/1", "编程视频", "编程教学视频")
        r = self.idx.search("编程", kind="video", record=False)
        self.assertEqual(r["total"], 1)
        self.assertEqual(r["results"][0]["kind"], "video")

    def test_local_files(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "note.md"), "w", encoding="utf-8").write("本地笔记 搜索引擎")
            open(os.path.join(d, "code.py"), "w").write("# python code search\n")
            r = self.idx.index_files(d)
            self.assertEqual(r["indexed"], 2)
            r2 = self.idx.index_files(d)
            self.assertEqual(r2["unchanged"], 2)
            res = self.idx.search("搜索引擎", source="file", record=False)
            self.assertEqual(res["total"], 1)
            self.assertEqual(res["results"][0]["site"], "本地文件")

    def test_extract_and_normalize(self):
        title, body, links, images = extract_html(
            "<title>标题</title><script>bad</script><p>正文</p>"
            "<a href='/x'>x</a><img src='a.jpg' alt='猫'>")
        self.assertEqual(title, "标题")
        self.assertIn("正文", body)
        self.assertNotIn("bad", body)
        self.assertEqual(images[0][1], "猫")
        self.assertIsNone(normalize_url("ftp://x"))
        self.assertEqual(normalize_url("HTTPS://A.COM/p#f"), "https://a.com/p")


class TestCrawler(unittest.TestCase):
    def test_crawl_robots_depth_dedupe(self):
        pages = {
            "http://site.test/robots.txt": (200, "text/plain",
                                             "User-agent: *\nDisallow: /private\n"),
            "http://site.test/": (200, "text/html",
                "<title>首页</title><p>搜索引擎首页</p>"
                "<a href='/a'>a</a><a href='/private'>p</a>"
                "<a href='http://other.test/'>外站</a><img src='dog.png' alt='小狗'>"),
            "http://site.test/a": (200, "text/html",
                "<title>A页</title><p>爬虫与索引</p><a href='/'>回首页</a>"),
            "http://site.test/private": (200, "text/html", "<title>私密</title>秘密"),
        }
        idx = Index(":memory:")
        c = Crawler(idx, delay=0, max_pages=10, max_depth=2,
                    fetcher=lambda u: pages.get(u, (404, "text/html", "")))
        r = c.crawl(["http://site.test/"])
        self.assertEqual(r["crawled"], 2)
        self.assertEqual(r["skipped_robots"], 1)
        self.assertEqual(idx.search("搜索引擎", record=False)["total"], 1)
        self.assertEqual(idx.search("秘密", record=False)["total"], 0)
        self.assertEqual(idx.search_images("小狗")["total"], 1)


class TestWebApi(unittest.TestCase):
    def test_api_and_pages(self):
        idx = Index(":memory:")
        idx.add_document("https://a.example/x", "Python 搜索", "搜索引擎与 Python")
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(idx))
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
        try:
            def get(path):
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}",
                                            timeout=5) as r:
                    return r.read().decode()
            self.assertIn("小狗搜索", get("/"))
            page = get("/search?q=Python")
            self.assertIn("<mark>Python</mark>", page)
            data = json.loads(get("/api/search?q=Python&private=1"))
            self.assertEqual(data["total"], 1)
            self.assertIn("suggestions", json.loads(get("/api/suggest?q=py")))
            self.assertIn("docs", json.loads(get("/api/stats")))
            self.assertIn("搜索引擎与", get("/snapshot?id=1"))
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()
