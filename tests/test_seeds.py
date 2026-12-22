import json, os, sys, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from searchcore.core import Index, RecrawlScheduler, feed_seeds
from searchcore.seeds import BUILTIN_SEEDS, CATEGORIES, schedule_commands


def fake_site(host_pages):
    """host_pages: {host: {path: html}}，robots 全放行除 /private。"""
    def fetch(url):
        from urllib.parse import urlsplit
        p = urlsplit(url)
        if p.path == "/robots.txt":
            return 200, "text/plain", "User-agent: *\nDisallow: /private\n"
        page = host_pages.get(p.netloc, {}).get(p.path)
        if page is None:
            return 404, "text/html", ""
        return 200, "text/html", page
    return fetch


class TestBuiltinSeeds(unittest.TestCase):
    def test_catalog_shape(self):
        self.assertGreaterEqual(len(BUILTIN_SEEDS), 30)
        for cat in ("百科", "开发", "开源", "科技", "博客"):
            self.assertIn(cat, CATEGORIES)
        urls = [u for _, _, u, _ in BUILTIN_SEEDS]
        self.assertEqual(len(urls), len(set(urls)))
        self.assertTrue(all(u.startswith("https://") for u in urls))

    def test_install_and_categories(self):
        idx = Index(":memory:")
        r = idx.install_builtin_seeds()
        self.assertEqual(r["catalog"], len(BUILTIN_SEEDS))
        self.assertGreaterEqual(r["total"], len(BUILTIN_SEEDS))
        r2 = idx.install_builtin_seeds()  # 重装不重复
        self.assertEqual(r2["added"], 0)
        cats = {c["category"] for c in idx.seed_categories()}
        self.assertTrue({"百科", "科技"} <= cats)
        only = idx.list_seeds(category="百科")
        self.assertTrue(only and all(s["category"] == "百科" for s in only))
        self.assertTrue(all(s["builtin"] == 1 for s in only))

    def test_install_subset_and_preserve_disabled(self):
        idx = Index(":memory:")
        idx.install_builtin_seeds(categories=["百科"])
        self.assertEqual({s["category"] for s in idx.list_seeds()
                          if s["builtin"]}, {"百科"})
        url = idx.list_seeds(category="百科")[0]["url"]
        idx.set_seed_enabled(url, False)
        idx.install_builtin_seeds()  # 重装不覆盖禁用状态
        s = [x for x in idx.list_seeds() if x["url"] == url][0]
        self.assertEqual(s["enabled"], 0)


class TestSeedManagement(unittest.TestCase):
    def test_add_remove_enable(self):
        idx = Index(":memory:")
        u = idx.add_seed("https://blog.example.com/", "博客", "示例博客")
        self.assertEqual(u, "https://blog.example.com/")
        self.assertTrue(idx.set_seed_enabled(u, False))
        self.assertNotIn(u, idx.stats()["seeds"])
        self.assertTrue(idx.set_seed_enabled(u, True))
        self.assertIn(u, idx.stats()["seeds"])
        self.assertTrue(idx.remove_seed(u))
        self.assertFalse(idx.remove_seed(u))
        self.assertIsNone(idx.add_seed("ftp://bad"))

    def test_export_import_roundtrip(self):
        idx = Index(":memory:")
        idx.install_builtin_seeds(categories=["开发"])
        idx.add_seed("https://mine.example/", "自定义", "我的站")
        idx.set_seed_enabled("https://mine.example/", False)
        data = idx.export_seeds("json")
        idx2 = Index(":memory:")
        # 清掉默认种子模拟空库导入
        for s in idx2.list_seeds():
            idx2.remove_seed(s["url"])
        r = idx2.import_seeds(data)
        self.assertEqual(r["added"], idx.stats()["seed_count"])
        mine = [s for s in idx2.list_seeds() if "mine.example" in s["url"]][0]
        self.assertEqual(mine["enabled"], 0)
        self.assertEqual(mine["name"], "我的站")
        # txt 格式
        txt = idx.export_seeds("txt")
        idx3 = Index(":memory:")
        for s in idx3.list_seeds():
            idx3.remove_seed(s["url"])
        r3 = idx3.import_seeds(txt)
        self.assertEqual(r3["added"], idx.stats()["seed_count"])
        # 纯 URL 列表 + 注释行
        r4 = idx3.import_seeds("# 注释\nhttps://new.example/\nhttps://new.example/\n")
        self.assertEqual((r4["added"], r4["skipped"]), (1, 1))


class TestFeedSeeds(unittest.TestCase):
    def setUp(self):
        self.pages = {
            "a.test": {
                "/": "<title>甲站</title><p>搜索引擎与爬虫</p>"
                     "<a href='/x'>x</a><a href='/private'>p</a>",
                "/x": "<title>甲站内页</title><p>索引排序原理</p>",
                "/private": "<title>私密</title>绝密内容",
            },
            "b.test": {
                "/": "<title>乙站</title><p>Python 编程教程</p>",
            },
        }
        self.idx = Index(":memory:")
        for s in self.idx.list_seeds():
            self.idx.remove_seed(s["url"])
        self.idx.add_seed("http://a.test/", "测试", "甲站")
        self.idx.add_seed("http://b.test/", "测试", "乙站")
        self.idx.add_seed("http://off.test/", "测试", "禁用站")
        self.idx.set_seed_enabled("http://off.test/", False)

    def test_feed_local_sites(self):
        seen = []
        r = feed_seeds(self.idx, delay=0, fetcher=fake_site(self.pages),
                       install_builtin=False,
                       progress=lambda s, res: seen.append((s["name"], res)))
        self.assertEqual(r["seeds"], 2)  # 禁用的不爬
        self.assertEqual(r["crawled"], 3)
        self.assertEqual(r["skipped_robots"], 1)
        self.assertGreaterEqual(self.idx.search("搜索引擎", record=False)["total"], 1)
        self.assertEqual(self.idx.search("绝密", record=False)["total"], 0)
        self.assertTrue(all(s["last_crawled"] for s in self.idx.list_seeds()
                            if s["enabled"]))
        self.assertIsNotNone(self.idx.get_meta("last_feed_at"))
        self.assertEqual(len([x for x in seen if x[1] is not None]), 2)

    def test_feed_incremental_second_run(self):
        feed_seeds(self.idx, delay=0, fetcher=fake_site(self.pages),
                   install_builtin=False)
        r2 = feed_seeds(self.idx, delay=0, fetcher=fake_site(self.pages),
                        install_builtin=False)
        self.assertEqual(r2["updated"], 0)  # 内容没变，增量跳过
        self.pages["b.test"]["/"] = "<title>乙站</title><p>机器学习新内容</p>"
        r3 = feed_seeds(self.idx, delay=0, fetcher=fake_site(self.pages),
                        install_builtin=False)
        self.assertEqual(r3["updated"], 1)
        self.assertEqual(self.idx.search("机器学习", record=False)["total"], 1)

    def test_feed_installs_builtin_by_category(self):
        # 只装百科类并喂（fetcher 对外站全 404，不真爬外网）
        r = feed_seeds(self.idx, categories=["百科"], delay=0,
                       fetcher=lambda u: (404, "text/html", ""))
        self.assertGreater(r["installed"]["added"], 0)
        self.assertTrue(all(p["category"] == "百科" for p in r["per_seed"]))


class TestScheduler(unittest.TestCase):
    def test_run_once_and_commands(self):
        idx = Index(":memory:")
        for s in idx.list_seeds():
            idx.remove_seed(s["url"])
        idx.add_seed("http://a.test/", "测试", "甲站")
        pages = {"a.test": {"/": "<title>甲</title><p>定时重爬测试</p>"}}
        sched = RecrawlScheduler(idx, interval_hours=6, feed_kwargs={
            "delay": 0, "install_builtin": False,
            "fetcher": fake_site(pages)})
        r = sched.run_once()
        self.assertEqual(r["updated"], 1)
        st = sched.status()
        self.assertEqual(st["interval_hours"], 6)
        self.assertIsNotNone(st["next_run"])
        self.assertFalse(st["running"])
        cmds = schedule_commands("python", "puppy_search.py", 6)
        self.assertIn("schtasks", cmds["windows"])
        self.assertIn("*/6", cmds["linux_crontab"])
        self.assertIn("feed", cmds["windows"])

    def test_start_stop(self):
        idx = Index(":memory:")
        sched = RecrawlScheduler(idx, interval_hours=24,
                                 feed_kwargs={"install_builtin": False,
                                              "delay": 0,
                                              "fetcher": lambda u: (404, "text/html", "")})
        self.assertTrue(sched.start(run_immediately=True))
        for _ in range(50):
            if sched.last_run:
                break
            time.sleep(0.05)
        self.assertIsNotNone(sched.last_run)
        sched.stop()
        self.assertFalse(sched.running)


if __name__ == "__main__":
    unittest.main()
