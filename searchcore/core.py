"""小狗搜索核心：自有爬虫 + SQLite FTS5 索引 + BM25 排序。纯标准库。

中文分词策略（诚实说明）：无词典分词器，索引用 CJK 单字+相邻双字组（bigram），
英文/数字按词切分。查询同样切分后进 FTS5，效果接近 n-gram 检索，
不如 jieba/IK 等词典分词精准，但零依赖、召回高。
"""
import ast, hashlib, html, json, math, os, re, sqlite3, threading, time
import urllib.parse, urllib.request, urllib.robotparser
from collections import Counter, deque
from html.parser import HTMLParser

from .seeds import BUILTIN_SEEDS, CATEGORIES, builtin_seed_dicts

VERSION = "1.1.0"
UA = "PuppySearch/1.1 (+https://github.com/LANGLZQ/puppy-search)"
DEFAULT_SEEDS = [
    "https://zh.wikipedia.org/wiki/搜索引擎",
    "https://www.python.org/",
    "https://docs.python.org/zh-cn/3/",
    "https://github.com/LANGLZQ",
]
CJK = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
WORD = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")
FILE_EXTS = {".txt", ".md", ".py", ".js", ".ts", ".html", ".htm", ".css",
             ".json", ".csv", ".log", ".rst", ".java", ".c", ".cpp", ".go", ".rs"}
VIDEO_HOSTS = ("youtube.com", "bilibili.com", "vimeo.com", "youku.com", "iqiyi.com")
NEWS_HOSTS = ("news.", "bbc.", "cnn.", "reuters.", "xinhuanet.", "people.com.cn",
              "thepaper.cn", "36kr.com", "ithome.com")


def tokenize(text):
    """切成 FTS5 token 列表：英文词 + CJK 单字与双字组。"""
    text = (text or "").lower()
    toks = WORD.findall(text)
    cjk = CJK.findall(text)
    toks += cjk
    # 双字组只取原文相邻汉字
    for m in re.finditer(r"[\u4e00-\u9fff\u3400-\u4dbf]{2,}", text):
        s = m.group()
        toks += [s[i:i + 2] for i in range(len(s) - 1)]
    return toks


def _fts_text(text):
    return " ".join(tokenize(text))


def normalize_url(url):
    p = urllib.parse.urlsplit(url.strip())
    if p.scheme not in ("http", "https") or not p.netloc:
        return None
    path = p.path or "/"
    return urllib.parse.urlunsplit((p.scheme, p.netloc.lower(), path, p.query, ""))


def doc_kind(url, source):
    if source == "file":
        return "file"
    host = urllib.parse.urlsplit(url).netloc.lower()
    if any(h in host for h in VIDEO_HOSTS):
        return "video"
    if any(h in host for h in NEWS_HOSTS) or "/news" in url:
        return "news"
    return "web"


class _Extractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title, self.text, self.links, self.images = [], [], [], []
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style", "noscript", "svg"):
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"])
        elif tag == "img":
            self.images.append((a.get("src", ""), a.get("alt", "") or a.get("title", "")))

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg") and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._skip:
            return
        s = data.strip()
        if not s:
            return
        (self.title if self._in_title else self.text).append(s)


def extract_html(raw):
    ex = _Extractor()
    try:
        ex.feed(raw)
    except Exception:
        pass
    return (" ".join(ex.title).strip(), "\n".join(ex.text), ex.links, ex.images)


class Index:
    def __init__(self, db_path):
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
        self.db = sqlite3.connect(self.db_path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS docs(
          id INTEGER PRIMARY KEY, url TEXT UNIQUE, title TEXT, body TEXT,
          source TEXT, site TEXT, kind TEXT, fetched_at REAL, hash TEXT);
        CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(title_t, body_t);
        CREATE TABLE IF NOT EXISTS images(
          id INTEGER PRIMARY KEY, doc_id INTEGER, img_url TEXT, alt TEXT, page_url TEXT);
        CREATE VIRTUAL TABLE IF NOT EXISTS img_fts USING fts5(alt_t);
        CREATE TABLE IF NOT EXISTS seeds(url TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS history(q TEXT, ts REAL);
        CREATE TABLE IF NOT EXISTS favorites(url TEXT PRIMARY KEY, title TEXT, ts REAL);
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
        """)
        # v1.1 种子表迁移：分类/名称/启用/内置/上次爬取（旧库自动补列）
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(seeds)")}
        for col, decl in [("category", "TEXT DEFAULT '自定义'"),
                          ("name", "TEXT DEFAULT ''"),
                          ("note", "TEXT DEFAULT ''"),
                          ("enabled", "INTEGER DEFAULT 1"),
                          ("builtin", "INTEGER DEFAULT 0"),
                          ("last_crawled", "REAL"),
                          ("last_status", "TEXT DEFAULT ''")]:
            if col not in cols:
                self.db.execute(f"ALTER TABLE seeds ADD COLUMN {col} {decl}")
        if not self.db.execute("SELECT 1 FROM seeds LIMIT 1").fetchone():
            self.db.executemany(
                "INSERT OR IGNORE INTO seeds(url,category,name) VALUES(?,?,?)",
                [(s, "默认", "") for s in DEFAULT_SEEDS])
        self.db.commit()
        self._feed_state = {"running": False, "last": None}

    # ---------- 索引写入 ----------
    def add_document(self, url, title, body, source="web", fetched_at=None, images=None):
        """增量更新：内容哈希未变则跳过。返回 True=已更新。"""
        h = hashlib.sha256((title + "\n" + body).encode("utf-8", "ignore")).hexdigest()
        row = self.db.execute("SELECT id,hash FROM docs WHERE url=?", (url,)).fetchone()
        if row and row["hash"] == h:
            return False
        site = urllib.parse.urlsplit(url).netloc.lower() if source == "web" else "本地文件"
        ts = fetched_at if fetched_at is not None else time.time()
        if row:
            did = row["id"]
            self.db.execute("UPDATE docs SET title=?,body=?,source=?,site=?,kind=?,"
                            "fetched_at=?,hash=? WHERE id=?",
                            (title, body, source, site, doc_kind(url, source), ts, h, did))
            self.db.execute("DELETE FROM fts WHERE rowid=?", (did,))
            for r in self.db.execute("SELECT id FROM images WHERE doc_id=?", (did,)):
                self.db.execute("DELETE FROM img_fts WHERE rowid=?", (r["id"],))
            self.db.execute("DELETE FROM images WHERE doc_id=?", (did,))
        else:
            cur = self.db.execute(
                "INSERT INTO docs(url,title,body,source,site,kind,fetched_at,hash)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (url, title, body, source, site, doc_kind(url, source), ts, h))
            did = cur.lastrowid
        self.db.execute("INSERT INTO fts(rowid,title_t,body_t) VALUES(?,?,?)",
                        (did, _fts_text(title), _fts_text(body)))
        for img_url, alt in (images or []):
            name = urllib.parse.unquote(os.path.basename(
                urllib.parse.urlsplit(img_url).path))
            label = (alt + " " + name).strip()
            if not label:
                continue
            cur = self.db.execute("INSERT INTO images(doc_id,img_url,alt,page_url)"
                                  " VALUES(?,?,?,?)", (did, img_url, label, url))
            self.db.execute("INSERT INTO img_fts(rowid,alt_t) VALUES(?,?)",
                            (cur.lastrowid, _fts_text(label)))
        self.db.commit()
        return True

    def index_files(self, folder, max_files=2000):
        n = skipped = 0
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__"]
            for f in files:
                if os.path.splitext(f)[1].lower() not in FILE_EXTS:
                    continue
                path = os.path.join(root, f)
                try:
                    if os.path.getsize(path) > 2_000_000:
                        continue
                    with open(path, encoding="utf-8", errors="ignore") as fh:
                        text = fh.read()
                except OSError:
                    continue
                if self.add_document("file://" + path, f, text, source="file",
                                     fetched_at=os.path.getmtime(path)):
                    n += 1
                else:
                    skipped += 1
                if n + skipped >= max_files:
                    return {"indexed": n, "unchanged": skipped}
        return {"indexed": n, "unchanged": skipped}

    # ---------- 查询解析 ----------
    @staticmethod
    def parse_query(q):
        """高级语法：\"短语\" -排除 site:域名 filetype:扩展名 kind:video/news/file"""
        phrases = re.findall(r'"([^"]+)"', q)
        q2 = re.sub(r'"[^"]+"', " ", q)
        site = filetype = kind = None
        exclude, terms = [], []
        for w in q2.split():
            lw = w.lower()
            if lw.startswith("site:"):
                site = lw[5:]
            elif lw.startswith("filetype:"):
                filetype = lw[9:].lstrip(".")
            elif lw.startswith("kind:"):
                kind = lw[5:]
            elif w.startswith("-") and len(w) > 1:
                exclude.append(w[1:])
            else:
                terms.append(w)
        return {"terms": terms, "phrases": phrases, "exclude": exclude,
                "site": site, "filetype": filetype, "kind": kind}

    def _match_expr(self, parsed, op="AND"):
        parts = []
        for t in parsed["terms"] + parsed["phrases"]:
            toks = tokenize(t)
            if toks:
                parts.append("(" + " AND ".join(f'"{x}"' for x in toks) + ")")
        return f" {op} ".join(parts)

    def search(self, q, page=1, per_page=10, site=None, source=None, kind=None,
               since=None, record=True):
        parsed = self.parse_query(q)
        site = site or parsed["site"]
        kind = kind or parsed["kind"]
        expr = self._match_expr(parsed)
        if not expr:
            return {"total": 0, "page": page, "results": [], "parsed": parsed}
        rows = self._run_match(expr, site, source, kind, since)
        if len(rows) < 3:  # AND 太严则放宽为 OR（学 contextsearch）
            rows_or = self._run_match(self._match_expr(parsed, "OR"),
                                      site, source, kind, since)
            if len(rows_or) > len(rows):
                rows = rows_or
        # 排除词 / filetype / 短语精确过滤
        out = []
        for r in rows:
            text = (r["title"] + "\n" + r["body"]).lower()
            if any(e.lower() in text for e in parsed["exclude"]):
                continue
            if parsed["filetype"] and not r["url"].lower().split("?")[0].endswith(
                    "." + parsed["filetype"]):
                continue
            if any(p.lower() not in text for p in parsed["phrases"]):
                continue
            out.append(r)
        now = time.time()
        scored = []
        seen_hash = set()
        for r in out:
            if r["hash"] in seen_hash:  # 同内容不同 URL 只出一条
                continue
            seen_hash.add(r["hash"])
            fresh = 0.3 * math.exp(-max(0, now - r["fetched_at"]) / (86400 * 30))
            scored.append((r["bm"] - fresh, r))  # bm25 越小越相关
        scored.sort(key=lambda x: x[0])
        total = len(scored)
        start = (page - 1) * per_page
        results = []
        for score, r in scored[start:start + per_page]:
            results.append({
                "id": r["id"], "url": r["url"], "title": r["title"] or r["url"],
                "site": r["site"], "source": r["source"], "kind": r["kind"],
                "fetched_at": r["fetched_at"], "score": round(-score, 3),
                "snippet": make_snippet(
                    r["body"] if any(t.lower() in r["body"].lower()
                                     for t in parsed["terms"] + parsed["phrases"])
                    else (r["title"] + "。" + r["body"]),
                    parsed["terms"] + parsed["phrases"]),
            })
        if record and q.strip():
            self.db.execute("INSERT INTO history VALUES(?,?)", (q.strip(), now))
            self.db.commit()
        return {"total": total, "page": page, "per_page": per_page,
                "pages": max(1, math.ceil(total / per_page)),
                "results": results, "parsed": parsed}

    def _run_match(self, expr, site, source, kind, since):
        sql = ("SELECT d.*, bm25(fts, 10.0, 1.0) AS bm FROM fts "
               "JOIN docs d ON d.id=fts.rowid WHERE fts MATCH ?")
        args = [expr]
        if site:
            sql += " AND d.site LIKE ?"; args.append("%" + site + "%")
        if source:
            sql += " AND d.source=?"; args.append(source)
        if kind:
            sql += " AND d.kind=?"; args.append(kind)
        if since:
            sql += " AND d.fetched_at>=?"; args.append(since)
        sql += " ORDER BY bm LIMIT 500"
        try:
            return self.db.execute(sql, args).fetchall()
        except sqlite3.OperationalError:
            return []

    def search_images(self, q, page=1, per_page=20):
        toks = tokenize(q)
        if not toks:
            return {"total": 0, "results": []}
        expr = " OR ".join(f'"{t}"' for t in toks)
        try:
            rows = self.db.execute(
                "SELECT i.*, bm25(img_fts) AS bm FROM img_fts JOIN images i "
                "ON i.id=img_fts.rowid WHERE img_fts MATCH ? ORDER BY bm LIMIT 500",
                (expr,)).fetchall()
        except sqlite3.OperationalError:
            rows = []
        uniq, seen = [], set()
        for r in rows:
            if r["img_url"] not in seen:
                seen.add(r["img_url"]); uniq.append(r)
        start = (page - 1) * per_page
        return {"total": len(uniq), "page": page,
                "results": [dict(r) for r in uniq[start:start + per_page]]}

    # ---------- 建议 / 纠错 / 相关 / 热搜 / 收藏 ----------
    def suggest(self, prefix, limit=8):
        prefix = prefix.strip().lower()
        if not prefix:
            return [r["q"] for r in self.db.execute(
                "SELECT q, COUNT(*) c FROM history GROUP BY q ORDER BY c DESC LIMIT ?",
                (limit,))]
        out = [r["q"] for r in self.db.execute(
            "SELECT q, COUNT(*) c FROM history WHERE lower(q) LIKE ? "
            "GROUP BY q ORDER BY c DESC LIMIT ?", (prefix + "%", limit))]
        if len(out) < limit:
            for r in self.db.execute(
                    "SELECT title FROM docs WHERE lower(title) LIKE ? LIMIT ?",
                    ("%" + prefix + "%", limit)):
                if r["title"] and r["title"] not in out:
                    out.append(r["title"])
                if len(out) >= limit:
                    break
        return out[:limit]

    def vocabulary(self):
        vocab = Counter()
        for r in self.db.execute("SELECT title FROM docs LIMIT 2000"):
            vocab.update(w for w in WORD.findall((r["title"] or "").lower())
                         if len(w) > 2)
        for r in self.db.execute("SELECT q FROM history"):
            vocab.update(WORD.findall(r["q"].lower()))
        return vocab

    def did_you_mean(self, q):
        """编辑距离纠错：英文词在词表里找距离<=2 的近词。"""
        vocab = self.vocabulary()
        changed, out = False, []
        for w in q.split():
            lw = w.lower()
            if lw in vocab or not re.fullmatch(r"[a-z]{3,}", lw):
                out.append(w); continue
            best, bestd = None, 3
            for v in vocab:
                if abs(len(v) - len(lw)) > 2:
                    continue
                d = edit_distance(lw, v)
                if d < bestd:
                    best, bestd = v, d
            if best:
                out.append(best); changed = True
            else:
                out.append(w)
        return " ".join(out) if changed else None

    def related(self, q, limit=6):
        toks = set(tokenize(q))
        cnt = Counter()
        for r in self.db.execute("SELECT q FROM history"):
            if r["q"].strip().lower() == q.strip().lower():
                continue
            if toks & set(tokenize(r["q"])):
                cnt[r["q"]] += 1
        return [k for k, _ in cnt.most_common(limit)]

    def hot(self, limit=10):
        return [{"q": r["q"], "count": r["c"]} for r in self.db.execute(
            "SELECT q, COUNT(*) c FROM history GROUP BY q ORDER BY c DESC, MAX(ts) DESC"
            " LIMIT ?", (limit,))]

    def history(self, limit=20):
        return [dict(r) for r in self.db.execute(
            "SELECT q, ts FROM history ORDER BY ts DESC LIMIT ?", (limit,))]

    def clear_history(self):
        self.db.execute("DELETE FROM history"); self.db.commit()

    def add_favorite(self, url, title=""):
        self.db.execute("INSERT OR REPLACE INTO favorites VALUES(?,?,?)",
                        (url, title, time.time())); self.db.commit()

    def remove_favorite(self, url):
        self.db.execute("DELETE FROM favorites WHERE url=?", (url,)); self.db.commit()

    def favorites(self):
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM favorites ORDER BY ts DESC")]

    def snapshot(self, doc_id):
        r = self.db.execute("SELECT * FROM docs WHERE id=?", (doc_id,)).fetchone()
        return dict(r) if r else None

    def stats(self):
        one = lambda s: self.db.execute(s).fetchone()[0]
        return {"docs": one("SELECT COUNT(*) FROM docs"),
                "web": one("SELECT COUNT(*) FROM docs WHERE source='web'"),
                "files": one("SELECT COUNT(*) FROM docs WHERE source='file'"),
                "images": one("SELECT COUNT(*) FROM images"),
                "sites": one("SELECT COUNT(DISTINCT site) FROM docs"),
                "seed_count": one("SELECT COUNT(*) FROM seeds"),
                "seeds_enabled": one("SELECT COUNT(*) FROM seeds WHERE enabled=1"),
                "last_feed_at": self.get_meta("last_feed_at"),
                "seeds": [r["url"] for r in self.db.execute(
                    "SELECT url FROM seeds WHERE enabled=1 ORDER BY category,url")]}

    # ---------- 种子管理（v1.1 自动喂种子） ----------
    def get_meta(self, key, default=None):
        r = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default

    def set_meta(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, str(value)))
        self.db.commit()

    def list_seeds(self, category=None, enabled_only=False):
        sql = "SELECT * FROM seeds"
        where, args = [], []
        if category:
            where.append("category=?"); args.append(category)
        if enabled_only:
            where.append("enabled=1")
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY category, name, url"
        return [dict(r) for r in self.db.execute(sql, args)]

    def seed_categories(self):
        return [{"category": r["category"], "total": r["t"], "enabled": r["e"]}
                for r in self.db.execute(
                    "SELECT category, COUNT(*) t, SUM(enabled) e FROM seeds "
                    "GROUP BY category ORDER BY category")]

    def add_seed(self, url, category="自定义", name="", note="", builtin=0):
        u = normalize_url(url)
        if u:
            self.db.execute(
                "INSERT INTO seeds(url,category,name,note,enabled,builtin) "
                "VALUES(?,?,?,?,1,?) ON CONFLICT(url) DO UPDATE SET "
                "category=excluded.category, name=excluded.name, "
                "note=excluded.note, builtin=MAX(builtin,excluded.builtin)",
                (u, category or "自定义", name or "", note or "", builtin))
            self.db.commit()
        return u

    def remove_seed(self, url):
        u = normalize_url(url) or url
        cur = self.db.execute("DELETE FROM seeds WHERE url=?", (u,))
        self.db.commit()
        return cur.rowcount > 0

    def set_seed_enabled(self, url, enabled=True):
        u = normalize_url(url) or url
        cur = self.db.execute("UPDATE seeds SET enabled=? WHERE url=?",
                              (1 if enabled else 0, u))
        self.db.commit()
        return cur.rowcount > 0

    def set_category_enabled(self, category, enabled=True):
        cur = self.db.execute("UPDATE seeds SET enabled=? WHERE category=?",
                              (1 if enabled else 0, category))
        self.db.commit()
        return cur.rowcount

    def install_builtin_seeds(self, categories=None):
        """把内置种子清单装进种子表（已存在的只补分类信息，不覆盖启用状态）。"""
        before = self.db.execute("SELECT COUNT(*) FROM seeds").fetchone()[0]
        for s in builtin_seed_dicts(categories):
            u = normalize_url(s["url"])
            self.db.execute(
                "INSERT INTO seeds(url,category,name,note,enabled,builtin) "
                "VALUES(?,?,?,?,1,1) ON CONFLICT(url) DO UPDATE SET "
                "category=excluded.category, name=excluded.name, "
                "note=excluded.note, builtin=1",
                (u, s["category"], s["name"], s["note"]))
        self.db.commit()
        after = self.db.execute("SELECT COUNT(*) FROM seeds").fetchone()[0]
        return {"added": after - before, "total": after,
                "catalog": len(builtin_seed_dicts(categories))}

    def export_seeds(self, fmt="json"):
        seeds = self.list_seeds()
        if fmt == "txt":
            return "\n".join(
                f"{s['url']}\t{s['category']}\t{s['name']}" for s in seeds) + "\n"
        return json.dumps({"app": "puppy-search", "version": VERSION,
                           "seeds": [{k: s[k] for k in
                                      ("url", "category", "name", "note",
                                       "enabled", "builtin")} for s in seeds]},
                          ensure_ascii=False, indent=1)

    def import_seeds(self, text):
        """导入 JSON（export 格式/列表）或每行一个 URL（可带 tab 分类/名称）。"""
        added = skipped = 0
        items = []
        text = (text or "").strip()
        if text.startswith("{") or text.startswith("["):
            try:
                data = json.loads(text)
                items = data.get("seeds", []) if isinstance(data, dict) else data
            except json.JSONDecodeError:
                items = []
        if not items:
            for line in text.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = re.split(r"[\t,]", line)
                items.append({"url": parts[0].strip(),
                              "category": parts[1].strip() if len(parts) > 1 else "导入",
                              "name": parts[2].strip() if len(parts) > 2 else ""})
        for it in items:
            if isinstance(it, str):
                it = {"url": it}
            before = self.db.execute("SELECT 1 FROM seeds WHERE url=?",
                                     (normalize_url(it.get("url", "")) or "",)).fetchone()
            u = self.add_seed(it.get("url", ""), it.get("category") or "导入",
                              it.get("name") or "", it.get("note") or "",
                              int(it.get("builtin") or 0))
            if not u:
                skipped += 1
            elif before:
                skipped += 1
            else:
                added += 1
                if it.get("enabled") == 0:
                    self.set_seed_enabled(u, False)
        return {"added": added, "skipped": skipped}

    def mark_seed_crawled(self, url, status):
        self.db.execute("UPDATE seeds SET last_crawled=?, last_status=? WHERE url=?",
                        (time.time(), status, url))
        self.db.commit()


def edit_distance(a, b):
    if abs(len(a) - len(b)) > 3:
        return 99
    dp = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, dp[0] = dp[0], i
        for j, cb in enumerate(b, 1):
            cur = dp[j]
            dp[j] = min(dp[j] + 1, dp[j - 1] + 1, prev + (ca != cb))
            prev = cur
    return dp[-1]


def make_snippet(body, terms, width=180, mark=("**", "**")):
    body = re.sub(r"\s+", " ", body or "").strip()
    if not body:
        return ""
    low = body.lower()
    pos = -1
    for t in terms:
        p = low.find(t.lower())
        if p >= 0 and (pos < 0 or p < pos):
            pos = p
    if pos < 0:  # 中文双字组命中但整词不在：找首字
        for t in terms:
            for ch in t:
                p = low.find(ch.lower())
                if p >= 0:
                    pos = p; break
            if pos >= 0:
                break
    start = max(0, (pos if pos >= 0 else 0) - 50)
    snip = body[start:start + width]
    if start > 0:
        snip = "…" + snip
    if start + width < len(body):
        snip += "…"
    for t in sorted(set(terms), key=len, reverse=True):
        if t:
            snip = re.sub(re.escape(t), lambda m: mark[0] + m.group() + mark[1],
                          snip, flags=re.I)
    return snip


# ---------- 即时答案：计算器 / 单位换算（本地算，不联网） ----------
_UNITS = {  # 单位 -> (类别, 换算到基准的倍数)
    "km": ("len", 1000), "公里": ("len", 1000), "m": ("len", 1), "米": ("len", 1),
    "cm": ("len", 0.01), "厘米": ("len", 0.01), "mm": ("len", 0.001),
    "mile": ("len", 1609.344), "英里": ("len", 1609.344),
    "kg": ("mass", 1), "公斤": ("mass", 1), "g": ("mass", 0.001), "克": ("mass", 0.001),
    "斤": ("mass", 0.5), "lb": ("mass", 0.453592), "磅": ("mass", 0.453592),
    "l": ("vol", 1), "升": ("vol", 1), "ml": ("vol", 0.001), "毫升": ("vol", 0.001),
    "gb": ("data", 1024 ** 3), "mb": ("data", 1024 ** 2), "kb": ("data", 1024),
    "tb": ("data", 1024 ** 4), "byte": ("data", 1), "字节": ("data", 1),
}


def instant_answer(q):
    q = q.strip()
    m = re.fullmatch(r"([\d.]+)\s*([a-zA-Z\u4e00-\u9fff]+)\s*(?:=|to|换算成?|转)\s*"
                     r"([a-zA-Z\u4e00-\u9fff]+)", q)
    if m:
        val, a, b = float(m.group(1)), m.group(2).lower(), m.group(3).lower()
        if a in _UNITS and b in _UNITS and _UNITS[a][0] == _UNITS[b][0]:
            r = val * _UNITS[a][1] / _UNITS[b][1]
            return {"type": "convert", "text": f"{val:g} {a} = {r:g} {b}"}
    if re.fullmatch(r"[\d\s.+\-*/()^%]+", q) and re.search(r"[+\-*/^%]", q):
        try:
            tree = ast.parse(q.replace("^", "**"), mode="eval")
            val = _safe_eval(tree.body)
            return {"type": "calc", "text": f"{q} = {val:g}"}
        except Exception:
            return None
    return None


def _safe_eval(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        v = _safe_eval(node.operand)
        return v if isinstance(node.op, ast.UAdd) else -v
    if isinstance(node, ast.BinOp) and isinstance(
            node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod, ast.Pow)):
        a, b = _safe_eval(node.left), _safe_eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(b) > 100:
            raise ValueError("指数过大")
        return {ast.Add: a + b, ast.Sub: a - b, ast.Mult: a * b,
                ast.Div: a / b, ast.Mod: a % b, ast.Pow: a ** b}[type(node.op)]
    raise ValueError("不支持的表达式")


# ---------- 爬虫 ----------
class Crawler:
    def __init__(self, index, delay=1.0, max_pages=50, max_depth=2,
                 same_host=True, timeout=10, fetcher=None):
        self.index, self.delay = index, delay
        self.max_pages, self.max_depth = max_pages, max_depth
        self.same_host, self.timeout = same_host, timeout
        self.fetcher = fetcher  # 测试注入：url -> (status, ctype, text)
        self._robots = {}
        self._last = {}

    def _allowed(self, url):
        p = urllib.parse.urlsplit(url)
        host = p.netloc
        if host not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            rp.set_url(f"{p.scheme}://{host}/robots.txt")
            try:
                if self.fetcher:
                    st, _, txt = self.fetcher(f"{p.scheme}://{host}/robots.txt")
                    rp.parse(txt.splitlines() if st == 200 else [])
                else:
                    rp.read()
            except Exception:
                rp.parse([])
            self._robots[host] = rp
        return self._robots[host].can_fetch(UA, url)

    def _fetch(self, url):
        host = urllib.parse.urlsplit(url).netloc
        wait = self.delay - (time.time() - self._last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        self._last[host] = time.time()
        if self.fetcher:
            return self.fetcher(url)
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            ctype = r.headers.get_content_type()
            raw = r.read(2_000_000)
            charset = r.headers.get_content_charset() or "utf-8"
            return r.status, ctype, raw.decode(charset, "ignore")

    def crawl(self, seeds):
        queue = deque()
        seen = set()
        seed_hosts = set()
        for s in seeds:
            u = normalize_url(s)
            if u and u not in seen:
                seen.add(u); queue.append((u, 0))
                seed_hosts.add(urllib.parse.urlsplit(u).netloc)
        done = updated = skipped_robots = errors = 0
        while queue and done < self.max_pages:
            url, depth = queue.popleft()
            if not self._allowed(url):
                skipped_robots += 1
                continue
            try:
                status, ctype, text = self._fetch(url)
            except Exception:
                errors += 1
                continue
            done += 1
            if status != 200 or "html" not in ctype:
                continue
            title, body, links, images = extract_html(text)
            imgs = []
            for src, alt in images:
                iu = normalize_url(urllib.parse.urljoin(url, src)) if src else None
                if iu:
                    imgs.append((iu, alt))
            if self.index.add_document(url, title or url, body, images=imgs):
                updated += 1
            if depth >= self.max_depth:
                continue
            for href in links:
                u = normalize_url(urllib.parse.urljoin(url, href))
                if not u or u in seen:
                    continue
                if self.same_host and urllib.parse.urlsplit(u).netloc not in seed_hosts:
                    continue
                if re.search(r"\.(jpg|png|gif|css|js|zip|pdf|mp4)(\?|$)", u, re.I):
                    continue
                seen.add(u)
                queue.append((u, depth + 1))
        return {"crawled": done, "updated": updated,
                "skipped_robots": skipped_robots, "errors": errors,
                "queued_left": len(queue)}


def feed_seeds(index, categories=None, max_pages_per_seed=20, max_depth=1,
               delay=1.0, fetcher=None, progress=None, install_builtin=True):
    """一键自动喂种子：装内置清单 → 逐个爬启用的种子建索引（礼貌限速）。

    每站页数/深度有上限，遵守 robots；内容没变的页面增量跳过。
    progress(种子dict, 结果dict|None) 回调用于 GUI/CLI 显示进度。
    """
    installed = index.install_builtin_seeds(categories) if install_builtin else None
    seeds = index.list_seeds(enabled_only=True)
    if categories:
        seeds = [s for s in seeds if s["category"] in categories]
    total = {"seeds": len(seeds), "crawled": 0, "updated": 0,
             "skipped_robots": 0, "errors": 0, "per_seed": []}
    crawler = Crawler(index, delay=delay, max_pages=max_pages_per_seed,
                      max_depth=max_depth, same_host=True, fetcher=fetcher)
    for s in seeds:
        if progress:
            progress(s, None)
        try:
            r = crawler.crawl([s["url"]])
            status = (f"抓{r['crawled']}页 更新{r['updated']} "
                      f"robots跳过{r['skipped_robots']} 错误{r['errors']}")
        except Exception as e:  # 单站失败不拖垮整批
            r = {"crawled": 0, "updated": 0, "skipped_robots": 0, "errors": 1}
            status = f"失败：{e}"
        index.mark_seed_crawled(s["url"], status)
        for k in ("crawled", "updated", "skipped_robots", "errors"):
            total[k] += r[k]
        total["per_seed"].append({"url": s["url"], "name": s["name"],
                                  "category": s["category"], **r})
        if progress:
            progress(s, r)
    index.set_meta("last_feed_at", time.time())
    total["installed"] = installed
    total["docs"] = index.stats()["docs"]
    return total


class RecrawlScheduler:
    """软件内定时自动重爬（学 YaCy 调度器保鲜）：后台线程按间隔增量喂种子。

    只在软件运行时有效；关机也跑请用系统计划任务（seeds.schedule_commands）。
    """

    def __init__(self, index, interval_hours=24, feed_kwargs=None):
        self.index = index
        self.interval = max(60.0, float(interval_hours) * 3600)
        self.feed_kwargs = feed_kwargs or {}
        self._stop = threading.Event()
        self._thread = None
        self.last_run = None
        self.last_result = None
        self.next_run = None

    def run_once(self):
        r = feed_seeds(self.index, **self.feed_kwargs)
        self.last_run = time.time()
        self.last_result = r
        self.next_run = self.last_run + self.interval
        return r

    def _loop(self, run_immediately):
        if run_immediately:
            try:
                self.run_once()
            except Exception:
                pass
        else:
            self.next_run = time.time() + self.interval
        while not self._stop.wait(self.interval):
            try:
                self.run_once()
            except Exception:
                self.next_run = time.time() + self.interval

    def start(self, run_immediately=False):
        if self._thread and self._thread.is_alive():
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop,
                                        args=(run_immediately,), daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._stop.set()
        self.next_run = None

    @property
    def running(self):
        return bool(self._thread and self._thread.is_alive()
                    and not self._stop.is_set())

    def status(self):
        return {"running": self.running, "interval_hours": self.interval / 3600,
                "last_run": self.last_run, "next_run": self.next_run,
                "last_result": ({k: self.last_result[k] for k in
                                 ("seeds", "crawled", "updated", "errors")}
                                if self.last_result else None)}


def default_db_path():
    base = os.environ.get("PUPPY_SEARCH_HOME") or os.path.join(
        os.path.expanduser("~"), ".puppy-search")
    return os.path.join(base, "index.db")
