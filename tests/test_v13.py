import json, os, sys, threading, time, unittest, urllib.error, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from searchcore.core import (DSLError, Index, highlight_fragments,
                             validate_weights)
from searchcore.web import make_handler
from http.server import ThreadingHTTPServer

NOW = time.time()
DAY = 86400


class TestV13(unittest.TestCase):
    def setUp(self):
        self.idx = Index(":memory:")
        self.idx.add_document("https://a.example/python", "Python 教程",
                              "Python 编程语言入门 搜索引擎 爬虫 索引",
                              fetched_at=NOW - 3600)
        self.idx.add_document("https://b.example/pc", "电脑选购指南",
                              "计算机硬件 电脑 配置 搜索引擎",
                              fetched_at=NOW - 3 * DAY)
        self.idx.add_document("https://www.youtube.com/watch?v=1", "搜索引擎视频",
                              "搜索引擎 原理 视频讲解", fetched_at=NOW - 60 * DAY)
        self.idx.add_document("file:///tmp/notes.md", "notes.md",
                              "搜索引擎 笔记 python", source="file",
                              fetched_at=NOW - 200 * DAY)

    def test_facets_site_kind_source_time(self):
        r = self.idx.search("搜索引擎", record=False, cluster=False)
        fac = r["facets"]
        self.assertEqual(sum(f["count"] for f in fac["sites"]), r["total"])
        kinds = {f["kind"]: f["count"] for f in fac["kinds"]}
        self.assertEqual(kinds.get("video"), 1)
        self.assertEqual(kinds.get("file"), 1)
        ranges = {f["bucket"]: f["count"] for f in fac["times"]["ranges"]}
        self.assertEqual(ranges["last_day"], 1)
        self.assertEqual(ranges["last_week"], 1)   # 3 天前（互斥桶）
        self.assertEqual(ranges["older"], 2)       # 60 天 + 200 天
        self.assertTrue(fac["times"]["months"])
        self.assertIn("sources", fac)

    def test_dsl_bool_must_filter_must_not(self):
        r = self.idx.search_dsl({"query": {"bool": {
            "must": [{"match": "搜索引擎"}],
            "filter": [{"term": {"kind": "web"}}],
            "must_not": [{"term": {"site": "b.example"}}]}}})
        self.assertEqual([x["site"] for x in r["results"]], ["a.example"])
        self.assertIn("facets", r)
        self.assertIn("took_ms", r)

    def test_dsl_should_minimum_and_nested(self):
        r = self.idx.search_dsl({"query": {"bool": {
            "should": [{"match": "python"}, {"match": "电脑"}],
            "minimum_should_match": 1}}})
        self.assertGreaterEqual(r["total"], 2)
        r2 = self.idx.search_dsl({"query": {"bool": {
            "must": [{"bool": {"should": [{"match": "python"},
                                          {"match": "电脑"}]}}],
            "must_not": [{"match_phrase": {"body": "硬件"}}]}}})
        self.assertFalse(any("b.example" in x["url"] for x in r2["results"]))

    def test_dsl_range_terms_aggs_sort(self):
        r = self.idx.search_dsl({
            "query": {"bool": {
                "must": [{"match_all": {}}],
                "filter": [{"range": {"fetched_at": {"gte": "now-7d"}}},
                           {"terms": {"kind": ["web", "video"]}}]}},
            "sort": [{"fetched_at": "desc"}],
            "aggs": {"by_site": {"terms": {"field": "site"}},
                     "by_month": {"date_histogram": {
                         "field": "fetched_at", "interval": "month"}}}})
        self.assertEqual(r["total"], 2)
        self.assertEqual(r["results"][0]["site"], "a.example")
        self.assertTrue(r["aggregations"]["by_site"]["buckets"])
        self.assertTrue(r["aggregations"]["by_month"]["buckets"])

    def test_dsl_multi_match_boost_and_highlight_opts(self):
        r = self.idx.search_dsl({
            "query": {"multi_match": {"query": "python",
                                      "fields": ["title^5", "body"]}},
            "highlight": {"fragment_size": 80, "number_of_fragments": 2,
                          "pre_tags": "<em>", "post_tags": "</em>"}})
        self.assertGreaterEqual(r["total"], 1)
        self.assertIn("<em>", r["results"][0]["highlight"]["title"][0])

    def test_dsl_illegal_safe_error(self):
        bad = ['not json', {"query": {"nope": {}}},
               {"query": {"bool": {"must": [{"match": {"evil": "x"}}]}}},
               {"query": {"bool": {"bogus": []}}}, {"size": 0},
               {"query": {"range": {"body": {"gte": 1}}}},
               {"query": {"term": {"password": "x"}}},
               {"unknown_top": 1}, {"weights": {"title": 999}},
               {"aggs": {"x": {"terms": {"field": "body"}}}}]
        for dsl in bad:
            with self.assertRaises(DSLError, msg=str(dsl)):
                self.idx.search_dsl(dsl)

    def test_synonyms_builtin_and_custom(self):
        r = self.idx.search("计算机", record=False)
        self.assertIn("计算机", r["expanded_terms"])
        self.assertTrue(any("b.example" in x["url"] for x in r["results"]))
        r_off = self.idx.search("硬件", record=False, expand_synonyms=False)
        self.assertEqual(r_off["expanded_terms"], {})
        self.idx.add_synonym("教程", "指南")
        r2 = self.idx.search("教程", record=False)
        self.assertTrue(any("b.example" in x["url"] for x in r2["results"]))
        self.assertTrue(self.idx.remove_synonym("指南", "教程"))
        with self.assertRaises(ValueError):
            self.idx.add_synonym("同", "同")

    def test_weights_validation_and_effect(self):
        self.assertEqual(validate_weights({"title": 5})["body"], 1.0)
        for bad in ({"title": -1}, {"title": 101}, {"nope": 1},
                    {"title": 0, "body": 0}, {"title": "x"}, "nope"):
            with self.assertRaises(ValueError):
                validate_weights(bad)
        with self.assertRaises(ValueError):
            self.idx.search("python", record=False, weights={"title": -5})
        r = self.idx.search("python", record=False,
                            weights={"title": 0, "body": 5, "freshness": 0})
        self.assertEqual(r["weights"]["title"], 0.0)
        self.assertGreaterEqual(r["total"], 1)

    def test_highlight_multiple_fragments(self):
        body = ("搜索引擎甲 " + "填充文字。" * 60 + "搜索引擎乙 "
                + "填充文字。" * 60 + "搜索引擎丙")
        frags = highlight_fragments(body, ["搜索引擎"], fragment_size=80,
                                    num_fragments=3)
        self.assertEqual(len(frags), 3)
        self.assertTrue(all("**搜索引擎**" in f for f in frags))
        r = self.idx.search("搜索引擎", record=False)
        self.assertIn("highlight", r["results"][0])
        self.assertIn("**", r["results"][0]["highlight"]["title"][0]
                      + r["results"][0]["snippet"])

    def test_stats_and_health(self):
        st = self.idx.stats()
        self.assertEqual(st["docs"], 4)
        self.assertGreater(st["db_bytes"], 0)
        self.assertIsNotNone(st["last_fetched_at"])
        self.assertEqual(st["kinds"].get("video"), 1)
        self.assertTrue(st["top_sites"])
        self.assertGreaterEqual(st["synonym_groups"], 10)
        h = self.idx.health()
        self.assertEqual(h["status"], "green")
        self.assertEqual(h["integrity"], "ok")
        empty = Index(":memory:")
        self.assertEqual(empty.health()["status"], "yellow")

    def test_web_v13_api(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.idx))
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            def get(path):
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}{path}", timeout=5) as r:
                    return r.read().decode()

            def post(path, payload):
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}",
                    data=json.dumps(payload).encode(),
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=5) as r:
                    return json.loads(r.read().decode())

            health = json.loads(get("/api/health"))
            self.assertEqual(health["status"], "green")
            self.assertIn("groups", json.loads(get("/api/synonyms")))
            dsl = post("/api/dsl", {"query": {"bool": {
                "must": [{"match": "搜索引擎"}],
                "must_not": [{"term": {"kind": "video"}}]}}})
            self.assertGreaterEqual(dsl["total"], 1)
            self.assertFalse(any(x["kind"] == "video"
                                 for x in dsl["results"]))
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                post("/api/dsl", {"query": {"bogus": {}}})
            self.assertEqual(ctx.exception.code, 400)
            syn = post("/api/synonyms", {"term": "教程", "synonym": "指南"})
            self.assertTrue(syn["ok"])
            data = json.loads(get(
                "/api/search?q=python&private=1&title_weight=0&body_weight=5"))
            self.assertEqual(data["weights"]["title"], 0.0)
            self.assertIn("times", data["facets"])
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                get("/api/search?q=python&title_weight=999")
            self.assertEqual(ctx.exception.code, 400)
            page = get("/search?q=%E6%90%9C%E7%B4%A2%E5%BC%95%E6%93%8E")
            self.assertIn("分面", page)
            self.assertIn("排序权重", page)
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()
