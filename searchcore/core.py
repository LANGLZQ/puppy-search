"""小狗搜索核心：自有爬虫 + SQLite FTS5 索引 + BM25 排序。纯标准库。

中文分词策略（诚实说明）：无词典分词器，索引用 CJK 单字+相邻双字组（bigram），
英文/数字按词切分。查询同样切分后进 FTS5，效果接近 n-gram 检索，
不如 jieba/IK 等词典分词精准，但零依赖、召回高。
"""
import ast, datetime, email.utils, gzip, hashlib, html, json, math, os, re, sqlite3
import threading, time
import urllib.parse, urllib.request, urllib.robotparser
import xml.etree.ElementTree as ET
from collections import Counter, deque
from html.parser import HTMLParser

from .lexicon import EN_ZH, STOPWORDS_CN, STOPWORDS_EN, ZH_EN, ZH_WORDS
from .seeds import BUILTIN_SEEDS, CATEGORIES, builtin_seed_dicts

VERSION = "1.5.0"
UA = "PuppySearch/1.4 (+https://github.com/LANGLZQ/puppy-search)"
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


def segment_chinese(text):
    """内置词典最大匹配分词（长词优先）；未登录串按双字组切，保召回。"""
    out, i = [], 0
    text = text or ""
    n = len(text)
    maxlen = max((len(w) for w in ZH_WORDS), default=2)
    while i < n:
        if not CJK.match(text[i]):
            i += 1
            continue
        hit = None
        for length in range(min(maxlen, n - i), 1, -1):
            cand = text[i:i + length]
            if cand in ZH_WORDS:
                hit = cand
                break
        if hit:
            out.append(hit)
            i += len(hit)
        elif i + 1 < n and CJK.match(text[i + 1]):
            out.append(text[i:i + 2])
            i += 1
        else:
            out.append(text[i])
            i += 1
    return out


def tokenize(text):
    """FTS5 token：英文词 + CJK 单字/双字组 + 词典词（v1.2）。

    词典词是增量 token：旧索引没有它也不会漏检（查询不强制要求，
    见 query_tokens）；跑 reindex 后词典词进索引、BM25 更准。
    """
    text = (text or "").lower()
    toks = WORD.findall(text)
    toks += CJK.findall(text)
    for m in re.finditer(r"[\u4e00-\u9fff\u3400-\u4dbf]{2,}", text):
        s = m.group()
        toks += [s[i:i + 2] for i in range(len(s) - 1)]
    toks += [w for w in segment_chinese(text) if len(w) >= 2]
    return toks


def query_tokens(term):
    """查询侧切分（v1.2）：去中英停用词；多字中文只用双字组（兼容旧索引、
    比单字 AND 更精准）；单字查询保留单字；纯停用词回退原切分不空查。"""
    term = (term or "").lower().strip()
    toks = [w for w in WORD.findall(term) if w not in STOPWORDS_EN]
    for m in re.finditer(r"[\u4e00-\u9fff\u3400-\u4dbf]+", term):
        s = m.group()
        if s in STOPWORDS_CN:
            continue
        while len(s) > 1 and s[-1] in STOPWORDS_CN:
            s = s[:-1]
        while len(s) > 1 and s[0] in STOPWORDS_CN:
            s = s[1:]
        if len(s) == 1:
            if s not in STOPWORDS_CN:
                toks.append(s)
        else:
            toks += [s[i:i + 2] for i in range(len(s) - 1)
                     if s[i:i + 2] not in STOPWORDS_CN]
    if not toks:
        toks = WORD.findall(term) + CJK.findall(term)
    return list(dict.fromkeys(toks))


# ---------- v1.3 Elasticsearch 式：同义词 / 权重 / 高亮 / 分面 ----------
# 内置同义词组（自写小词表；用户可在库里增删，见 Index.add_synonym）。
# 只做查询扩展（OR），不改索引，删词即时生效、无需 reindex。
BUILTIN_SYNONYMS = [
    ["电脑", "计算机", "computer", "pc"],
    ["手机", "移动电话", "smartphone"],
    ["人工智能", "ai"],
    ["机器学习", "ml"],
    ["搜索引擎", "search engine"],
    ["爬虫", "crawler", "spider"],
    ["编程", "程序设计", "coding"],
    ["新闻", "资讯"],
    ["图片", "图像", "照片"],
    ["文件", "文档"],
    ["下载", "download"],
    ["音乐", "歌曲"],
    ["游戏", "game"],
    ["视频", "影片"],
    ["软件", "software", "app"],
    ["网站", "web site", "website"],
]

DEFAULT_WEIGHTS = {"title": 10.0, "body": 1.0, "freshness": 1.0,
                   "site": 1.0, "quality": 1.0}
_WEIGHT_RANGES = {"title": (0.0, 100.0), "body": (0.0, 100.0),
                  "freshness": (0.0, 10.0), "site": (0.0, 10.0),
                  "quality": (0.0, 10.0)}


def validate_weights(weights=None):
    """排序权重参数化+校验（学 ES multi_match 字段 boost / Typesense
    query_by_weights）：未知键/非数字/越界/标题正文全零 -> ValueError。"""
    out = dict(DEFAULT_WEIGHTS)
    if weights is None:
        return out
    if not isinstance(weights, dict):
        raise ValueError("weights 必须是对象，如 {\"title\": 5, \"body\": 1}")
    for k, v in weights.items():
        if k not in _WEIGHT_RANGES:
            raise ValueError(f"未知权重字段 {k!r}，可用：{sorted(_WEIGHT_RANGES)}")
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"权重 {k} 必须是数字，收到 {v!r}")
        lo, hi = _WEIGHT_RANGES[k]
        if not math.isfinite(v) or not (lo <= v <= hi):
            raise ValueError(f"权重 {k} 须在 {lo}..{hi} 之间，收到 {v}")
        out[k] = float(v)
    if out["title"] == 0 and out["body"] == 0:
        raise ValueError("title 与 body 权重不能同时为 0")
    return out


def highlight_fragments(text, terms, fragment_size=180, num_fragments=3,
                        pre="**", post="**"):
    """多片段高亮（学 ES highlight fragment_size/number_of_fragments）：
    围绕不同命中位置切片段、合并重叠、按命中词覆盖数排序。"""
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return []
    fragment_size = max(40, min(2000, int(fragment_size)))
    num_fragments = max(1, min(10, int(num_fragments)))
    uniq = [t for t in sorted({str(t) for t in terms if t},
                               key=len, reverse=True)]
    low = text.lower()
    hits = []  # (pos, term)
    for t in uniq:
        start = 0
        while True:
            p = low.find(t.lower(), start)
            if p < 0:
                break
            hits.append((p, t))
            start = p + max(1, len(t))
            if len(hits) > 500:
                break
    if not hits:  # 中文双字组命中但整词不在：退到首字定位
        for t in uniq:
            for ch in t:
                p = low.find(ch.lower())
                if p >= 0:
                    hits.append((p, ch))
                    break
    if not hits:
        frag = text[:fragment_size] + ("…" if len(text) > fragment_size else "")
        return [frag]
    hits.sort()
    windows = []
    for pos, _t in hits:
        s = max(0, pos - fragment_size // 3)
        e = min(len(text), s + fragment_size)
        s = max(0, e - fragment_size)
        if windows and s <= windows[-1][1]:
            windows[-1] = (windows[-1][0], max(windows[-1][1], e))
        else:
            windows.append((s, e))
    scored = []
    for s, e in windows:
        seg_low = low[s:e]
        cover = sum(1 for t in uniq if t.lower() in seg_low)
        cnt = sum(1 for p, _ in hits if s <= p < e)
        scored.append((-(cover * 100 + cnt), s, e))
    scored.sort()
    out = []
    pat = ("|".join(re.escape(t) for t in uniq)) if uniq else None
    for _sc, s, e in scored[:num_fragments]:
        frag = text[s:e]
        if pat:  # 单次交替匹配，避免嵌套高亮
            frag = re.sub(pat, lambda m: pre + m.group() + post,
                          frag, flags=re.I)
        out.append(("…" if s > 0 else "") + frag
                   + ("…" if e < len(text) else ""))
    return out


def time_facets(rows, now=None):
    """时间分面（学 ES date_histogram 的粗粒度版）：近1天/7天/30天/更早
    + 按月桶（最近 12 个有数据的月份）。rows 为含 fetched_at 的行/dict。"""
    now = now or time.time()
    buckets = [("last_day", "近1天", 86400), ("last_week", "近7天", 7 * 86400),
               ("last_month", "近30天", 30 * 86400)]
    counts = {k: 0 for k, _l, _s in buckets}
    counts["older"] = 0
    months = Counter()
    for r in rows:
        ts = r["fetched_at"] or 0
        placed = False
        for k, _l, span in buckets:
            if now - ts <= span:
                counts[k] += 1
                placed = True
                break
        if not placed:
            counts["older"] += 1
        if ts:
            months[time.strftime("%Y-%m", time.localtime(ts))] += 1
    labels = {k: l for k, l, _s in buckets}
    labels["older"] = "30天以前"
    return {
        "ranges": [{"bucket": k, "label": labels[k], "count": counts[k]}
                   for k in ("last_day", "last_week", "last_month", "older")],
        "months": [{"month": m, "count": c}
                   for m, c in sorted(months.items(), reverse=True)[:12]],
    }


def build_facets(rows, now=None):
    """分面聚合（学 ES terms aggregation）：站点/类型/来源/时间，
    在聚类折叠前对全部命中文档统计，数字与真实命中一致。"""
    return {
        "sites": [{"site": k, "count": v} for k, v in
                  Counter(r["site"] for r in rows).most_common(10)],
        "kinds": [{"kind": k, "count": v} for k, v in
                  Counter(r["kind"] for r in rows).most_common()],
        "sources": [{"source": k, "count": v} for k, v in
                    Counter(r["source"] for r in rows).most_common()],
        "times": time_facets(rows, now),
    }


EMPTY_FACETS = {"sites": [], "kinds": [], "sources": [],
                "times": {"ranges": [], "months": []}}


class DSLError(ValueError):
    """查询 DSL 非法：带路径说明，调用方应回 400/报错而不是崩溃。"""


def simhash64(text):
    """64 位 SimHash（学 Google 网页去重）：近重复文档汉明距离小。"""
    vec = [0.0] * 64
    for tok, cnt in Counter(tokenize(text)).items():
        h = int(hashlib.md5(tok.encode("utf-8")).hexdigest()[:16], 16)
        w = 1 + math.log1p(cnt)
        for i in range(64):
            vec[i] += w if (h >> i) & 1 else -w
    out = 0
    for i, v in enumerate(vec):
        if v > 0:
            out |= 1 << i
    return out


def hamming(a, b):
    return bin(a ^ b).count("1")


def parse_sitemap(text):
    """解析 sitemap.xml / sitemapindex（学 YaCy/FreeInternetSearchEngine）。

    返回 {"urls":[{loc,lastmod,priority}], "sitemaps":[loc,...]}，
    容忍命名空间与 .gz 字节；坏 XML 时正则兜底抽 <loc>。
    """
    if isinstance(text, bytes):
        if text[:2] == b"\x1f\x8b":
            try:
                text = gzip.decompress(text)
            except Exception:
                return {"urls": [], "sitemaps": []}
        text = text.decode("utf-8", "ignore")
    text = (text or "").strip()
    if not text:
        return {"urls": [], "sitemaps": []}
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        locs = [html.unescape(x) for x in
                re.findall(r"<loc>\s*([^<]+?)\s*</loc>", text)]
        if "sitemapindex" in text[:2000]:
            return {"urls": [], "sitemaps": locs}
        return {"urls": [{"loc": x, "lastmod": "", "priority": None}
                         for x in locs], "sitemaps": []}

    def tag(el):
        return el.tag.rsplit("}", 1)[-1].lower()

    urls, sitemaps = [], []
    for child in root:
        entry = {tag(el): (el.text or "").strip() for el in child}
        loc = entry.get("loc", "")
        if not loc:
            continue
        if tag(child) == "sitemap":
            sitemaps.append(loc)
        else:
            try:
                pri = float(entry["priority"]) if entry.get("priority") else None
            except ValueError:
                pri = None
            urls.append({"loc": loc, "lastmod": entry.get("lastmod", ""),
                         "priority": pri})
    urls.sort(key=lambda u: -(u["priority"] or 0.5))
    return {"urls": urls, "sitemaps": sitemaps}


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


# ---------- v1.4：内部 bang 快捷（学 SearXNG/DDG !bang，只限自有索引） ----------
# !news/!video/!file/!web 限定 kind；!local 限定 source=file；
# !img/!images 走图片搜索（alt/文件名索引）。可链式（条件取交集，
# 多个 kind bang 以最后一个为准）；未知 bang 不静默吞掉——保留为普通
# 搜索词并记入 bangs["unknown"] 告知调用方。引号短语内的 ! 不解析。
BANG_KINDS = {"news": "news", "video": "video", "file": "file", "web": "web"}
BANG_HELP = ("bang 快捷：!news 新闻 · !video 视频 · !file 文件 · !web 网页 · "
             "!local 本地文件 · !img 图片（可链式，如「!news 搜索引擎」；"
             "未知 !xxx 按普通词搜）")


def parse_bangs(q):
    """解析查询中的 bang，返回 (去掉已知 bang 的查询, 解析结果 dict)。

    解析结果：{applied:[...], kind, source, image, unknown:[...]}，
    search() 原样带回，CLI/Web/GUI 据此提示用户实际生效的限定。"""
    info = {"applied": [], "kind": None, "source": None,
            "image": False, "unknown": []}
    kept = []
    for seg in re.split(r'("[^"]*")', q or ""):
        if seg.startswith('"'):
            kept.append(seg)
            continue
        for w in seg.split():
            m = re.fullmatch(r"!([A-Za-z][A-Za-z0-9_-]*)", w)
            if not m:
                kept.append(w)
                continue
            name = m.group(1).lower()
            if name in BANG_KINDS:
                info["kind"] = BANG_KINDS[name]  # 多个 kind：最后一个为准
                info["applied"].append("!" + name)
            elif name == "local":
                info["source"] = "file"
                info["applied"].append("!local")
            elif name in ("img", "images", "image"):
                info["image"] = True
                info["applied"].append("!" + name)
            else:  # 未知 bang：保留为普通词，不静默吞掉
                info["unknown"].append("!" + name)
                kept.append(w)
    return " ".join(kept), info


# ---------- v1.4：RSS/Atom 订阅源摄入（自有索引的另一路喂料） ----------
FEED_MAX_BYTES = 5_000_000     # feed 文本上限（字符数近似字节）
FEED_MAX_ENTRIES = 200         # 单次摄入条目上限，超出截断
_FEED_TITLE_MAX, _FEED_LINK_MAX, _FEED_BODY_MAX = 300, 2000, 20000


def _strip_html(text):
    """去 HTML 标签+解实体+压空白（feed summary 常带标记）。"""
    _t, body, _l, _i = extract_html(text or "")
    return re.sub(r"\s+", " ", body).strip()


def _feed_date(raw):
    """RSS pubDate（RFC822）/ Atom published（ISO8601）-> 时间戳或 None。"""
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        dt = None
    if dt is None:
        try:
            dt = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.timestamp()


def parse_feed(text):
    """解析 RSS 2.0 / Atom，返回 [{title,link,summary,published},...]。

    安全：含 DOCTYPE/ENTITY 一律拒绝（防 XXE/实体膨胀，抛 ValueError）；
    条目数与各字段长度有上限。published 为时间戳或 None。坏 XML 抛
    ValueError（不静默返回空，调用方能报错给用户）。"""
    if isinstance(text, bytes):
        text = text.decode("utf-8", "ignore")
    text = (text or "").strip()
    if not text:
        raise ValueError("feed 内容为空")
    if len(text) > FEED_MAX_BYTES:
        raise ValueError(f"feed 太大（上限 {FEED_MAX_BYTES} 字符）")
    if re.search(r"<!\s*(DOCTYPE|ENTITY)", text, re.I):
        raise ValueError("拒绝含 DOCTYPE/ENTITY 的 feed（防 XXE）")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise ValueError(f"feed 不是合法 XML：{e}") from e

    def tag(el):
        return el.tag.rsplit("}", 1)[-1].lower()

    def child_text(el, names):
        for c in el:
            if tag(c) in names and (c.text or "").strip():
                return c.text.strip()
        return ""

    entries = []
    # RSS: rss/channel/item；Atom: feed/entry。按 item/entry 收集兼容两者。
    items = [el for el in root.iter() if tag(el) in ("item", "entry")]
    for item in items[:FEED_MAX_ENTRIES]:
        title = _strip_html(child_text(item, ("title",)))
        link = child_text(item, ("link",))
        if not link:  # Atom：<link href=... rel=alternate>
            links = [c for c in item if tag(c) == "link" and c.get("href")]
            pick = next((c for c in links
                         if c.get("rel") in (None, "alternate")),
                        links[0] if links else None)
            link = pick.get("href", "").strip() if pick is not None else ""
        summary = _strip_html(child_text(
            item, ("description", "summary", "content", "encoded")))
        published = _feed_date(child_text(
            item, ("pubdate", "published", "updated", "date")))
        entries.append({
            "title": title[:_FEED_TITLE_MAX],
            "link": link[:_FEED_LINK_MAX],
            "summary": summary[:_FEED_BODY_MAX],
            "published": published,
        })
    return entries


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
        CREATE TABLE IF NOT EXISTS site_weights(
          site TEXT PRIMARY KEY, weight REAL DEFAULT 0, blocked INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS synonyms(
          term TEXT, synonym TEXT, PRIMARY KEY(term, synonym));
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

    def ingest_feed_text(self, text, source_url=""):
        """把 RSS/Atom 条目作为文档入索引（v1.4）。

        kind 按链接判定（doc_kind，如新闻站->news、视频站->video）；
        相对链接用 source_url 补全；重复摄入同一链接靠 add_document
        的 URL 唯一+内容哈希去重，不产生重复文档、内容没变计 unchanged。
        返回 {entries, added, updated, unchanged, skipped, source_url}。"""
        entries = parse_feed(text)  # XXE/坏 XML 在此抛 ValueError
        added = updated = unchanged = skipped = 0
        for e in entries:
            link = e["link"]
            if source_url and link:
                link = urllib.parse.urljoin(source_url, link)
            url = normalize_url(link) if link else None
            if not url:
                skipped += 1
                continue
            existed = self.db.execute(
                "SELECT 1 FROM docs WHERE url=?", (url,)).fetchone()
            title = e["title"] or url
            body = e["summary"] or title
            changed = self.add_document(
                url, title, body, source="web",
                fetched_at=e["published"] if e["published"] else None)
            if not changed:
                unchanged += 1
            elif existed:
                updated += 1
            else:
                added += 1
        return {"entries": len(entries), "added": added, "updated": updated,
                "unchanged": unchanged, "skipped": skipped,
                "source_url": source_url}

    # ---------- 查询解析 ----------
    @staticmethod
    def parse_query(q):
        """高级语法：\"短语\" -排除 site:域名 filetype:扩展名 kind:video/news/file"""
        phrases = re.findall(r'"([^"]+)"', q)
        q2 = re.sub(r'"[^"]+"', " ", q)
        q2, bangs = parse_bangs(q2)  # v1.4 bang；未知 bang 保留为普通词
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
                "site": site, "filetype": filetype,
                "kind": kind or bangs["kind"],  # 显式 kind: 优先于 bang
                "source": bangs["source"], "bangs": bangs}

    # ---------- 同义词词典（学 ES synonym token filter / Meilisearch synonyms） ----------
    def synonym_groups(self):
        """内置组 + 用户组（并查集合并重叠组），返回 [[词,...],...]。"""
        parent = {}

        def find(x):
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        for group in BUILTIN_SYNONYMS:
            for w in group[1:]:
                union(group[0].lower(), w.lower())
        for r in self.db.execute("SELECT term,synonym FROM synonyms"):
            union(r["term"], r["synonym"])
        groups = {}
        for w in list(parent):
            groups.setdefault(find(w), []).append(w)
        return sorted((sorted(g) for g in groups.values() if len(g) > 1),
                      key=lambda g: g[0])

    def expand_term(self, term):
        """一个查询词 -> 同义词组（含自身）；不在词典里返回 [term]。"""
        t = (term or "").strip().lower()
        for g in self.synonym_groups():
            if t in g:
                return g
        return [term] if term else []

    def add_synonym(self, term, synonym):
        a, b = (term or "").strip().lower(), (synonym or "").strip().lower()
        if not a or not b or a == b:
            raise ValueError("同义词两个词都要填且不能相同")
        if len(a) > 50 or len(b) > 50:
            raise ValueError("同义词太长（上限 50 字）")
        self.db.execute("INSERT OR IGNORE INTO synonyms VALUES(?,?)", (a, b))
        self.db.commit()
        return {"term": a, "synonym": b, "group": self.expand_term(a)}

    def remove_synonym(self, term, synonym):
        a, b = (term or "").strip().lower(), (synonym or "").strip().lower()
        cur = self.db.execute(
            "DELETE FROM synonyms WHERE (term=? AND synonym=?) "
            "OR (term=? AND synonym=?)", (a, b, b, a))
        self.db.commit()
        return cur.rowcount > 0

    def list_synonyms(self):
        return {"builtin": BUILTIN_SYNONYMS,
                "custom": [dict(r) for r in self.db.execute(
                    "SELECT term,synonym FROM synonyms ORDER BY term,synonym")],
                "groups": self.synonym_groups()}

    def _match_expr(self, parsed, op="AND", expand_synonyms=True):
        parts = []
        for t in parsed["terms"]:
            alts = self.expand_term(t) if expand_synonyms else [t]
            alt_exprs = []
            for alt in alts:
                toks = query_tokens(alt)
                if toks:
                    alt_exprs.append("(" + " AND ".join(
                        f'"{x}"' for x in toks) + ")")
            if alt_exprs:
                parts.append("(" + " OR ".join(dict.fromkeys(alt_exprs)) + ")"
                             if len(alt_exprs) > 1 else alt_exprs[0])
        for t in parsed["phrases"]:  # 短语不扩展，保持精确
            toks = query_tokens(t)
            if toks:
                parts.append("(" + " AND ".join(f'"{x}"' for x in toks) + ")")
        return f" {op} ".join(parts)

    def search(self, q, page=1, per_page=10, site=None, source=None, kind=None,
               since=None, record=True, sort="relevance", mode="keyword",
               cluster=True, weights=None, expand_synonyms=True,
               highlight_fragments_n=3, explain=False):
        """mode: keyword=BM25 / semantic=TF-IDF余弦 / hybrid=RRF融合两者。
        sort: relevance / newest / oldest。cluster: 近重复聚类折叠。
        weights: {title,body,freshness,site,quality} 可调权重（校验见
        validate_weights，非法抛 ValueError）。expand_synonyms: 同义词扩展。
        explain: True 时每条结果带 score_breakdown（学 ES _explain /
        Meilisearch _rankingScore）：components 各分量之和 = score。
        查询可带 bang（!news/!local/!img 等，见 parse_bangs），解析
        结果在返回的 bangs 字段；!img 直接走图片搜索。"""
        wts = validate_weights(weights)
        parsed = self.parse_query(q)
        bangs = parsed["bangs"]
        site = site or parsed["site"]
        explicit_kind = kind
        kind = kind or parsed["kind"]
        source = source or parsed["source"]  # !local -> source=file
        bang_hint = None
        if bangs["unknown"]:
            bang_hint = ("未知 bang " + " ".join(bangs["unknown"])
                         + " 已按普通词搜索。" + BANG_HELP)
        if bangs["image"] and not explicit_kind:
            # !img/!images：走图片搜索（alt/文件名），结果形状与文档
            # 结果对齐（kind=image），并在 bang_hint 说明。
            img = self.search_images(
                " ".join(parsed["terms"] + parsed["phrases"]),
                page=page, per_page=per_page)
            results = [{
                "id": r["id"], "url": r["img_url"], "title": r["alt"] or r["img_url"],
                "site": urllib.parse.urlsplit(r["page_url"]).netloc,
                "source": "web", "kind": "image", "fetched_at": None,
                "score": round(-r["bm"], 3), "semantic": None, "weight": 0.0,
                "quality": 0.0, "dupes": 0, "dupe_urls": [],
                "snippet": r["alt"], "page_url": r["page_url"],
                "highlight": {"title": [], "body": [r["alt"]]},
            } for r in img["results"]]
            if explain:
                for r in results:
                    r["score_breakdown"] = {
                        "total": r["score"],
                        "components": {"bm25": r["score"]},
                        "formula": "图片 alt/文件名 BM25（取负）",
                        "detail": {}}
            if record and q.strip():
                self.db.execute("INSERT INTO history VALUES(?,?)",
                                (q.strip(), time.time()))
                self.db.commit()
            return {"total": img["total"], "page": page,
                    "per_page": per_page,
                    "pages": max(1, math.ceil(img["total"] / per_page)),
                    "results": results, "parsed": parsed, "mode": mode,
                    "sort": sort, "facets": dict(EMPTY_FACETS),
                    "weights": wts, "expanded_terms": {},
                    "bangs": bangs,
                    "bang_hint": "已切换图片搜索（按 alt/文件名索引）。"}
        if mode not in ("keyword", "semantic", "hybrid"):
            mode = "keyword"
        expanded = {}
        hl_terms = list(parsed["terms"] + parsed["phrases"])
        if expand_synonyms:
            for t in parsed["terms"]:
                group = self.expand_term(t)
                if len(group) > 1:
                    expanded[t] = group
                    hl_terms += [g for g in group if g not in hl_terms]
        expr = self._match_expr(parsed, expand_synonyms=expand_synonyms)
        rows = []
        if expr and mode != "semantic":
            rows = self._run_match(expr, site, source, kind, since,
                                   wts["title"], wts["body"])
            if len(rows) < 3:  # AND 太严则放宽为 OR（学 contextsearch）
                rows_or = self._run_match(
                    self._match_expr(parsed, "OR", expand_synonyms),
                    site, source, kind, since, wts["title"], wts["body"])
                if len(rows_or) > len(rows):
                    rows = rows_or
        # TF-IDF 语义分（轻量向量：词频向量余弦，非神经 embedding，诚实标注）
        sem = {}
        if mode in ("semantic", "hybrid"):
            sem = self.semantic_scores(" ".join(hl_terms))
            have = {r["id"] for r in rows}
            extra_ids = [i for i, sc in sem.items() if sc > 0.05 and i not in have]
            if extra_ids:
                ph = ",".join("?" * len(extra_ids[:200]))
                for r in self.db.execute(
                        f"SELECT *, 0.0 AS bm FROM docs WHERE id IN ({ph})",
                        extra_ids[:200]):
                    if site and site not in r["site"]:
                        continue
                    if source and r["source"] != source:
                        continue
                    if kind and r["kind"] != kind:
                        continue
                    if since and r["fetched_at"] < since:
                        continue
                    rows.append(r)
        if not rows:
            return {"total": 0, "page": page, "per_page": per_page, "pages": 1,
                    "results": [], "parsed": parsed, "mode": mode,
                    "weights": wts, "expanded_terms": expanded,
                    "facets": dict(EMPTY_FACETS),
                    "bangs": bangs, "bang_hint": bang_hint}
        site_weights = self.site_weight_map()
        quality = self.domain_quality_map()
        out = []
        for r in rows:
            text = ((r["title"] or "") + "\n" + (r["body"] or "")).lower()
            if any(e.lower() in text for e in parsed["exclude"]):
                continue
            if parsed["filetype"] and not r["url"].lower().split("?")[0].endswith(
                    "." + parsed["filetype"]):
                continue
            if any(p.lower() not in text for p in parsed["phrases"]):
                continue
            w = site_weights.get(r["site"], {})
            if w.get("blocked"):
                continue  # Goggles 式屏蔽站点
            out.append(r)
        now = time.time()
        # RRF 融合名次（学 Elasticsearch hybrid RRF）：BM25 名次 + TF-IDF 名次
        bm_rank = {r["id"]: i + 1 for i, r in
                   enumerate(sorted(out, key=lambda x: x["bm"]))}
        sem_rank = {i: n + 1 for n, (i, _) in enumerate(
            sorted(sem.items(), key=lambda kv: -kv[1]))}
        scored = []
        for r in out:
            fresh = 0.3 * math.exp(-max(0, now - r["fetched_at"]) / (86400 * 30))
            w = site_weights.get(r["site"], {}).get("weight", 0.0)
            qual = quality.get(r["site"], 0.0)
            fresh *= wts["freshness"]
            w *= wts["site"]
            qual *= wts["quality"]
            # explain 分量（学 ES _explain）：components 之和 = 对外 score
            # （=-内部 score，越大越相关）；detail 是不参与求和的原始量。
            detail = {"raw_bm25": round(r["bm"], 6),
                      "title_weight": wts["title"], "body_weight": wts["body"],
                      "freshness_weight": wts["freshness"],
                      "site_weight_raw": w, "site_weight_mult": wts["site"],
                      "quality_raw": round(quality.get(r["site"], 0.0), 6),
                      "quality_mult": wts["quality"],
                      "semantic_raw": round(sem.get(r["id"], 0.0), 6)}
            if mode == "semantic":
                comp = {"semantic": sem.get(r["id"], 0.0) * 10,
                        "freshness": fresh, "site_weight": w * 0.5,
                        "quality": qual}
                formula = "score = 语义余弦×10 + 新鲜度 + 站点权重×0.5 + 质量分"
                score = -sum(comp.values())
            elif mode == "hybrid":
                rrf = (1.0 / (60 + bm_rank.get(r["id"], 999))
                       + 1.0 / (60 + sem_rank.get(r["id"], 999)))
                detail.update({"bm25_rank": bm_rank.get(r["id"]),
                               "semantic_rank": sem_rank.get(r["id"])})
                comp = {"rrf": rrf * 1000, "freshness": fresh,
                        "site_weight": w * 0.01, "quality": qual * 0.01}
                formula = "score = RRF(BM25名次,语义名次)×1000 + 新鲜度 + 站点权重×0.01 + 质量分×0.01"
                score = -sum(comp.values())
            else:
                # bm25 越小越相关；站点权重/域名质量/新鲜度作加分（减分值）
                comp = {"bm25": -r["bm"], "freshness": fresh,
                        "site_weight": w * 0.5, "quality": qual}
                formula = "score = -BM25(标题/正文加权) + 新鲜度 + 站点权重×0.5 + 质量分"
                score = -sum(comp.values())
            breakdown = {"total": round(-score, 6),
                         "components": {k: round(v, 6) for k, v in comp.items()},
                         "formula": formula, "detail": detail}
            scored.append([score, r, [], breakdown])  # [分, 行, 近重复, 明细]
        scored.sort(key=lambda x: x[0])
        facets = build_facets([x[1] for x in scored], now)  # 聚类前聚合
        if cluster:
            scored = self._cluster(scored)
        if sort == "newest":
            scored.sort(key=lambda x: -x[1]["fetched_at"])
        elif sort == "oldest":
            scored.sort(key=lambda x: x[1]["fetched_at"])
        total = len(scored)
        start = (page - 1) * per_page
        results = []
        for score, r, dupes, breakdown in scored[start:start + per_page]:
            body_frags = highlight_fragments(
                r["body"] if any(t.lower() in (r["body"] or "").lower()
                                 for t in hl_terms)
                else ((r["title"] or "") + "。" + (r["body"] or "")),
                hl_terms, num_fragments=highlight_fragments_n)
            results.append({
                "id": r["id"], "url": r["url"], "title": r["title"] or r["url"],
                "site": r["site"], "source": r["source"], "kind": r["kind"],
                "fetched_at": r["fetched_at"], "score": round(-score, 3),
                "semantic": round(sem.get(r["id"], 0.0), 3) if sem else None,
                "weight": site_weights.get(r["site"], {}).get("weight", 0.0),
                "quality": round(quality.get(r["site"], 0.0), 3),
                "dupes": len(dupes),
                "dupe_urls": [d["url"] for d in dupes[:5]],
                "snippet": body_frags[0] if body_frags else "",
                "highlight": {
                    "title": highlight_fragments(
                        r["title"] or r["url"], hl_terms,
                        fragment_size=200, num_fragments=1),
                    "body": body_frags},
            })
            if explain:
                results[-1]["score_breakdown"] = breakdown
        if record and q.strip():
            self.db.execute("INSERT INTO history VALUES(?,?)", (q.strip(), now))
            self.db.commit()
        return {"total": total, "page": page, "per_page": per_page,
                "pages": max(1, math.ceil(total / per_page)),
                "results": results, "parsed": parsed, "mode": mode,
                "sort": sort, "facets": facets, "weights": wts,
                "expanded_terms": expanded,
                "bangs": bangs, "bang_hint": bang_hint}

    @staticmethod
    def _cluster(scored):
        """近重复聚类：同哈希 / SimHash 汉明<=3 / token 集 Jaccard>=0.85
        （短文档 SimHash 不稳，Jaccard 兜底）折叠到最优一条。"""
        kept, hashes, sims, toksets = [], set(), [], []
        for item in scored:
            r = item[1]
            if r["hash"] in hashes:
                for k in kept:
                    if k[1]["hash"] == r["hash"]:
                        k[2].append(r)
                        break
                continue
            text = (r["title"] or "") + " " + (r["body"] or "")[:3000]
            sh = simhash64(text)
            toks = {t for t in tokenize(text) if len(t) >= 2}
            merged = False
            for k, ksh, ktoks in zip(kept, sims, toksets):
                jac = (len(toks & ktoks) / len(toks | ktoks)
                       if toks and ktoks else 0)
                if hamming(sh, ksh) <= 3 or jac >= 0.85:
                    k[2].append(r)
                    merged = True
                    break
            if not merged:
                kept.append(item)
                hashes.add(r["hash"])
                sims.append(sh)
                toksets.append(toks)
        return kept

    # ---------- 查询 DSL（学 ES/OpenSearch bool query 子集） ----------
    def search_dsl(self, dsl, record=False):
        """JSON 查询 DSL。支持顶层 {query,from,size,sort,aggs,highlight,
        weights,expand_synonyms}；query 支持 bool(must/should/filter/
        must_not/minimum_should_match，可嵌套)、match、multi_match、
        match_phrase、term、terms、range(fetched_at)、match_all。
        非法 DSL 抛 DSLError（不崩、不拼 SQL、字段白名单）。"""
        t0 = time.time()
        if isinstance(dsl, str):
            try:
                dsl = json.loads(dsl)
            except json.JSONDecodeError as e:
                raise DSLError(f"DSL 不是合法 JSON：{e}") from e
        if not isinstance(dsl, dict):
            raise DSLError("DSL 顶层必须是 JSON 对象")
        unknown = set(dsl) - {"query", "from", "size", "sort", "aggs",
                              "aggregations", "highlight", "weights",
                              "expand_synonyms", "cluster"}
        if unknown:
            raise DSLError(f"DSL 未知顶层字段：{sorted(unknown)}")
        query = dsl.get("query", {"match_all": {}})
        frm, size = dsl.get("from", 0), dsl.get("size", 10)
        for name, v, hi in (("from", frm, 100000), ("size", size, 100)):
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= hi:
                raise DSLError(f"{name} 须是 0..{hi} 的整数")
        if size == 0:
            raise DSLError("size 不能为 0")
        try:
            wts = validate_weights(dsl.get("weights"))
        except ValueError as e:
            raise DSLError(str(e)) from e
        hl = dsl.get("highlight") or {}
        if not isinstance(hl, dict) or set(hl) - {
                "fragment_size", "number_of_fragments", "pre_tags", "post_tags"}:
            raise DSLError("highlight 只支持 fragment_size/number_of_fragments/"
                           "pre_tags/post_tags")
        frag_size = hl.get("fragment_size", 180)
        frag_n = hl.get("number_of_fragments", 3)
        if not isinstance(frag_size, int) or not 40 <= frag_size <= 2000:
            raise DSLError("highlight.fragment_size 须是 40..2000 整数")
        if not isinstance(frag_n, int) or not 1 <= frag_n <= 10:
            raise DSLError("highlight.number_of_fragments 须是 1..10 整数")
        pre = str(hl.get("pre_tags", "**"))[:20]
        post = str(hl.get("post_tags", "**"))[:20]
        expand = bool(dsl.get("expand_synonyms", True))
        hl_terms = []
        self._dsl_validate(query, "query", hl_terms, expand)
        sort = self._dsl_sort(dsl.get("sort"))
        aggs_spec = dsl.get("aggs", dsl.get("aggregations"))
        self._dsl_validate_aggs(aggs_spec)
        # 本地索引规模下全量评估（上限 20000 篇，诚实标注）；屏蔽站点排除
        rows = self.db.execute(
            "SELECT * FROM docs ORDER BY id LIMIT 20000").fetchall()
        blocked = {s for s, w in self.site_weight_map().items() if w["blocked"]}
        scored = []
        for r in rows:
            if r["site"] in blocked:
                continue
            ok, score = self._dsl_eval(query, r, wts, expand)
            if ok:
                scored.append([score, r, []])
        facets = build_facets([x[1] for x in scored])
        aggregations = self._dsl_aggs(aggs_spec, [x[1] for x in scored])
        if dsl.get("cluster"):
            scored = self._cluster(
                sorted(scored, key=lambda x: -x[0]))
        if sort == "newest":
            scored.sort(key=lambda x: -x[1]["fetched_at"])
        elif sort == "oldest":
            scored.sort(key=lambda x: x[1]["fetched_at"])
        else:
            scored.sort(key=lambda x: -x[0])
        total = len(scored)
        results = []
        for score, r, dupes in scored[frm:frm + size]:
            frags = highlight_fragments(r["body"] or "", hl_terms,
                                        frag_size, frag_n, pre, post)
            results.append({
                "id": r["id"], "url": r["url"], "title": r["title"] or r["url"],
                "site": r["site"], "source": r["source"], "kind": r["kind"],
                "fetched_at": r["fetched_at"], "score": round(score, 3),
                "dupes": len(dupes),
                "snippet": frags[0] if frags else "",
                "highlight": {
                    "title": highlight_fragments(
                        r["title"] or r["url"], hl_terms, 200, 1, pre, post),
                    "body": frags}})
        if record:
            self.db.execute("INSERT INTO history VALUES(?,?)",
                            (json.dumps(dsl, ensure_ascii=False)[:500], time.time()))
            self.db.commit()
        return {"total": total, "from": frm, "size": size,
                "page": frm // size + 1,
                "pages": max(1, math.ceil(total / size)),
                "results": results, "facets": facets,
                "aggregations": aggregations, "weights": wts,
                "highlight_terms": hl_terms,
                "took_ms": round((time.time() - t0) * 1000, 1)}

    @staticmethod
    def _dsl_sort(sort):
        if sort is None or sort in ("relevance", "_score"):
            return "relevance"
        if sort in ("newest", "oldest"):
            return sort
        if isinstance(sort, list) and len(sort) == 1 and isinstance(sort[0], dict):
            (field, order), = sort[0].items()
            if field in ("fetched_at", "date") and order in ("asc", "desc"):
                return "oldest" if order == "asc" else "newest"
            if field == "_score" and order in ("asc", "desc"):
                return "relevance"
        raise DSLError("sort 只支持 relevance/newest/oldest 或 "
                       "[{\"fetched_at\":\"desc\"}]")

    def _dsl_validate_aggs(self, spec):
        if spec is None:
            return
        if not isinstance(spec, dict) or len(spec) > 10:
            raise DSLError("aggs 须是对象（最多 10 个）")
        for name, agg in spec.items():
            if not isinstance(agg, dict) or len(agg) != 1:
                raise DSLError(f"aggs.{name} 须是单键对象")
            (kind, body), = agg.items()
            if kind == "terms":
                if not isinstance(body, dict) or body.get("field") not in (
                        "site", "kind", "source"):
                    raise DSLError(f"aggs.{name}.terms.field 只支持 site/kind/source")
                sz = body.get("size", 10)
                if not isinstance(sz, int) or not 1 <= sz <= 100:
                    raise DSLError(f"aggs.{name}.terms.size 须是 1..100")
            elif kind == "date_histogram":
                if not isinstance(body, dict) or body.get("field") not in (
                        "fetched_at", "date") or body.get(
                        "interval", "month") not in ("day", "week", "month", "year"):
                    raise DSLError(f"aggs.{name}.date_histogram 字段/间隔非法")
            else:
                raise DSLError(f"aggs.{name} 不支持 {kind!r}，只支持 "
                               "terms/date_histogram")

    @staticmethod
    def _dsl_aggs(spec, rows):
        if not spec:
            return {}
        out = {}
        for name, agg in spec.items():
            (kind, body), = agg.items()
            if kind == "terms":
                field = body["field"]
                out[name] = {"buckets": [
                    {"key": k, "doc_count": v} for k, v in
                    Counter(r[field] for r in rows).most_common(
                        body.get("size", 10))]}
            else:
                interval = body.get("interval", "month")
                fmt = {"day": "%Y-%m-%d", "month": "%Y-%m",
                       "year": "%Y", "week": "%Y-W%W"}[interval]
                buckets = Counter(
                    time.strftime(fmt, time.localtime(r["fetched_at"]))
                    for r in rows if r["fetched_at"])
                out[name] = {"buckets": [
                    {"key": k, "doc_count": buckets[k]}
                    for k in sorted(buckets, reverse=True)[:60]]}
        return out

    _DSL_FIELDS = {"title", "body", "site", "kind", "source", "url"}

    def _dsl_validate(self, node, path, hl_terms, expand, depth=0):
        if depth > 8:
            raise DSLError(f"{path} 嵌套太深（上限 8 层）")
        if not isinstance(node, dict) or len(node) != 1:
            raise DSLError(f"{path} 须是单键查询对象，如 {{\"match\": \"词\"}}")
        (kind, body), = node.items()
        if kind == "bool":
            if not isinstance(body, dict) or not body:
                raise DSLError(f"{path}.bool 须是非空对象")
            unknown = set(body) - {"must", "should", "filter", "must_not",
                                   "minimum_should_match"}
            if unknown:
                raise DSLError(f"{path}.bool 未知子句：{sorted(unknown)}")
            for clause in ("must", "should", "filter", "must_not"):
                subs = body.get(clause)
                if subs is None:
                    continue
                if isinstance(subs, dict):
                    subs = [subs]
                if not isinstance(subs, list) or not subs or len(subs) > 50:
                    raise DSLError(f"{path}.bool.{clause} 须是非空数组（≤50）")
                for i, sub in enumerate(subs):
                    self._dsl_validate(sub, f"{path}.bool.{clause}[{i}]",
                                       hl_terms, expand, depth + 1)
            msm = body.get("minimum_should_match")
            if msm is not None and (isinstance(msm, bool)
                                    or not isinstance(msm, int) or msm < 0):
                raise DSLError(f"{path}.bool.minimum_should_match 须是非负整数")
        elif kind in ("match", "match_phrase", "multi_match"):
            text, fields = self._dsl_match_parts(kind, body, path)
            for t in text.split():
                if t not in hl_terms:
                    hl_terms.append(t)
                if expand and kind == "match":
                    for g in self.expand_term(t):
                        if g not in hl_terms:
                            hl_terms.append(g)
        elif kind in ("term", "terms"):
            if not isinstance(body, dict) or len(body) != 1:
                raise DSLError(f"{path}.{kind} 须是 {{字段: 值}}")
            (field, value), = body.items()
            if field not in self._DSL_FIELDS:
                raise DSLError(f"{path}.{kind} 字段只支持 {sorted(self._DSL_FIELDS)}")
            vals = value if kind == "terms" else [value]
            if not isinstance(vals, list) or not vals or len(vals) > 50 or \
                    any(not isinstance(v, (str, int, float)) for v in vals):
                raise DSLError(f"{path}.{kind} 值非法")
        elif kind == "range":
            if not isinstance(body, dict) or len(body) != 1:
                raise DSLError(f"{path}.range 须是 {{字段: {{gte/lt...}}}}")
            (field, bounds), = body.items()
            if field not in ("fetched_at", "date"):
                raise DSLError(f"{path}.range 只支持 fetched_at")
            if not isinstance(bounds, dict) or not bounds or \
                    set(bounds) - {"gt", "gte", "lt", "lte"}:
                raise DSLError(f"{path}.range 边界只支持 gt/gte/lt/lte")
            for v in bounds.values():
                self._dsl_date(v, path)  # 校验可解析
        elif kind == "match_all":
            if body not in ({}, None):
                raise DSLError(f"{path}.match_all 须是空对象")
        else:
            raise DSLError(f"{path} 不支持查询类型 {kind!r}，支持 bool/match/"
                           "multi_match/match_phrase/term/terms/range/match_all")

    def _dsl_match_parts(self, kind, body, path):
        """match 的三种写法统一成 (文本, [(字段,boost),...])。"""
        if isinstance(body, str):
            text, fields = body, ["title", "body"]
        elif isinstance(body, dict) and kind == "multi_match":
            if set(body) - {"query", "fields"} or not isinstance(
                    body.get("query"), str):
                raise DSLError(f"{path}.multi_match 须含 query 字符串")
            text, fields = body["query"], body.get("fields", ["title", "body"])
        elif isinstance(body, dict) and len(body) == 1:
            (field, value), = body.items()
            if isinstance(value, dict):
                if set(value) - {"query", "boost"} or not isinstance(
                        value.get("query"), str):
                    raise DSLError(f"{path}.{kind}.{field} 须含 query")
                boost = value.get("boost", 1)
                text, fields = value["query"], [f"{field}^{boost}"]
            else:
                text, fields = value, [field]
        else:
            raise DSLError(f"{path}.{kind} 写法非法")
        if not isinstance(text, str) or not text.strip() or len(text) > 500:
            raise DSLError(f"{path}.{kind} 查询文本须是 1..500 字")
        if not isinstance(fields, list) or not fields or len(fields) > 5:
            raise DSLError(f"{path}.{kind}.fields 须是非空数组")
        parsed = []
        for f in fields:
            if not isinstance(f, str):
                raise DSLError(f"{path}.{kind}.fields 须是字符串")
            name, _, boost = f.partition("^")
            if name not in ("title", "body"):
                raise DSLError(f"{path}.{kind} 字段只支持 title/body，收到 {name!r}")
            try:
                b = float(boost) if boost else 1.0
            except ValueError:
                raise DSLError(f"{path}.{kind} boost 不是数字：{f!r}") from None
            if not 0 <= b <= 100:
                raise DSLError(f"{path}.{kind} boost 须在 0..100")
            parsed.append((name, b))
        return text, parsed

    @staticmethod
    def _dsl_date(value, path="range"):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        if isinstance(value, str):
            m = re.fullmatch(r"now(?:-(\d+)([dwmy]))?", value.strip())
            if m:
                span = {"d": 86400, "w": 7 * 86400, "m": 30 * 86400,
                        "y": 365 * 86400}
                return time.time() - (int(m.group(1)) * span[m.group(2)]
                                      if m.group(1) else 0)
            for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
                try:
                    return time.mktime(time.strptime(value.strip(), fmt))
                except ValueError:
                    continue
        raise DSLError(f"{path} 日期非法：{value!r}（用时间戳/2026-12-22/now-7d）")

    def _dsl_eval(self, node, r, wts, expand):
        """返回 (是否命中, 分数)。filter 不计分，must_not 命中即排除。"""
        (kind, body), = node.items()
        if kind == "match_all":
            return True, 1.0
        if kind == "bool":
            score = 0.0
            for clause in ("must", "filter"):
                subs = body.get(clause) or []
                if isinstance(subs, dict):
                    subs = [subs]
                for sub in subs:
                    ok, sc = self._dsl_eval(sub, r, wts, expand)
                    if not ok:
                        return False, 0.0
                    if clause == "must":
                        score += sc
            subs = body.get("must_not") or []
            if isinstance(subs, dict):
                subs = [subs]
            for sub in subs:
                if self._dsl_eval(sub, r, wts, expand)[0]:
                    return False, 0.0
            subs = body.get("should") or []
            if isinstance(subs, dict):
                subs = [subs]
            hits = 0
            for sub in subs:
                ok, sc = self._dsl_eval(sub, r, wts, expand)
                if ok:
                    hits += 1
                    score += sc
            has_must = bool(body.get("must") or body.get("filter"))
            msm = body.get("minimum_should_match",
                           0 if has_must else (1 if subs else 0))
            if hits < msm:
                return False, 0.0
            return True, score if score else 1.0
        if kind in ("match", "multi_match", "match_phrase"):
            text, fields = self._dsl_match_parts(kind, body, "query")
            score, matched_any = 0.0, False
            for field, boost in fields:
                hay = (r[field] or "").lower()
                hay_toks = set(tokenize(hay))
                fw = wts[field] * boost
                if kind == "match_phrase":
                    if text.lower() in hay:
                        matched_any = True
                        score += fw * (1 + hay.count(text.lower()))
                    continue
                # match：每个词（或其同义词任一）都要在该字段出现（AND）
                terms_ok, field_score = True, 0.0
                for t in text.split():
                    alts = self.expand_term(t) if expand else [t]
                    best = 0
                    for alt in alts:
                        toks = query_tokens(alt)
                        if toks and all(tok in hay or tok in hay_toks
                                        for tok in toks):
                            best = max(best, hay.count(alt.lower()) or 1)
                    if not best:
                        terms_ok = False
                        break
                    field_score += fw * (1 + math.log1p(best))
                if terms_ok:
                    matched_any = True
                    score += field_score
            return matched_any, score
        if kind in ("term", "terms"):
            (field, value), = body.items()
            vals = value if kind == "terms" else [value]
            hay = str(r[field] or "").lower()
            return any(hay == str(v).lower() for v in vals), 1.0
        if kind == "range":
            (_field, bounds), = body.items()
            ts = r["fetched_at"] or 0
            for op, v in bounds.items():
                bound = self._dsl_date(v)
                if op == "gt" and not ts > bound:
                    return False, 0.0
                if op == "gte" and not ts >= bound:
                    return False, 0.0
                if op == "lt" and not ts < bound:
                    return False, 0.0
                if op == "lte" and not ts <= bound:
                    return False, 0.0
            return True, 1.0
        return False, 0.0  # validate 已拦截，这里兜底

    # ---------- 站点权重 / 域名质量（Brave Goggles / Kagi 式） ----------
    def set_site_weight(self, site, weight=0.0, blocked=False):
        site = (site or "").strip().lower()
        site = urllib.parse.urlsplit(site).netloc or site
        site = site.split("/")[0]
        if not site:
            return None
        weight = max(-3.0, min(3.0, float(weight)))
        self.db.execute(
            "INSERT INTO site_weights(site,weight,blocked) VALUES(?,?,?) "
            "ON CONFLICT(site) DO UPDATE SET weight=excluded.weight, "
            "blocked=excluded.blocked", (site, weight, 1 if blocked else 0))
        self.db.commit()
        return {"site": site, "weight": weight, "blocked": bool(blocked)}

    def remove_site_weight(self, site):
        site = (site or "").strip().lower().split("/")[0]
        cur = self.db.execute("DELETE FROM site_weights WHERE site=?", (site,))
        self.db.commit()
        return cur.rowcount > 0

    def list_site_weights(self):
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM site_weights ORDER BY weight DESC, site")]

    def site_weight_map(self):
        return {r["site"]: {"weight": r["weight"], "blocked": bool(r["blocked"])}
                for r in self.db.execute("SELECT * FROM site_weights")}

    def domain_quality_map(self):
        """域名质量分（自动、小幅）：https/.edu/.gov/.org 加分，正文太短减分。
        只作排序微调（±0.3 量级），不搞竞价式大权重。"""
        out = {}
        for r in self.db.execute(
                "SELECT site, COUNT(*) c, AVG(LENGTH(body)) avglen, "
                "SUM(url LIKE 'https://%') https_c FROM docs "
                "WHERE source='web' GROUP BY site"):
            site = r["site"] or ""
            q = 0.0
            if site.endswith((".edu", ".gov", ".edu.cn", ".gov.cn")):
                q += 0.25
            elif site.endswith(".org"):
                q += 0.1
            if r["c"] and r["https_c"] == r["c"]:
                q += 0.05
            if (r["avglen"] or 0) >= 800:
                q += 0.1
            elif (r["avglen"] or 0) < 120:
                q -= 0.15
            if any(k in site for k in ("spam", "casino", "porn", "seo-")):
                q -= 0.3
            out[site] = max(-0.3, min(0.4, q))
        return out

    # ---------- TF-IDF 语义（轻量向量余弦） ----------
    def _tfidf(self, limit=3000):
        docs = list(self.db.execute(
            "SELECT id,title,body FROM docs ORDER BY id LIMIT ?", (limit,)))
        df = Counter()
        tfs = {}
        for r in docs:
            tf = Counter(tokenize((r["title"] or "") + " " + (r["title"] or "")
                                  + " " + (r["body"] or "")[:6000]))
            # 去停用词/单字噪声，向量更干净
            tf = Counter({k: v for k, v in tf.items()
                          if k not in STOPWORDS_EN and k not in STOPWORDS_CN
                          and len(k) >= 2})
            tfs[r["id"]] = tf
            df.update(tf.keys())
        n = max(1, len(docs))
        vecs = {}
        for did, tf in tfs.items():
            vec = {k: (1 + math.log(v)) * math.log((n + 1) / (df[k] + 1) + 1)
                   for k, v in tf.items()}
            norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
            vecs[did] = ({k: v / norm for k, v in vec.items()}, df, n)
        return vecs

    def semantic_scores(self, q):
        """查询 TF-IDF 向量与各文档余弦相似度 {doc_id: 0..1}。"""
        vecs = self._tfidf()
        if not vecs:
            return {}
        df, n = next(iter(vecs.values()))[1:]
        qtf = Counter(t for t in tokenize(q)
                      if t not in STOPWORDS_EN and t not in STOPWORDS_CN
                      and len(t) >= 2)
        if not qtf:
            return {}
        qvec = {k: (1 + math.log(v)) * math.log((n + 1) / (df.get(k, 0) + 1) + 1)
                for k, v in qtf.items()}
        qnorm = math.sqrt(sum(v * v for v in qvec.values())) or 1.0
        qvec = {k: v / qnorm for k, v in qvec.items()}
        return {did: sum(qv * vec.get(k, 0.0) for k, qv in qvec.items())
                for did, (vec, _, _) in vecs.items()}

    def similar(self, doc_id, limit=8):
        """与某篇最相似的文档（TF-IDF 余弦，学 Meilisearch similar/相关推荐）。"""
        vecs = self._tfidf()
        if doc_id not in vecs:
            return []
        base = vecs[doc_id][0]
        scored = []
        for did, (vec, _, _) in vecs.items():
            if did == doc_id:
                continue
            small, big = (base, vec) if len(base) < len(vec) else (vec, base)
            sc = sum(v * big.get(k, 0.0) for k, v in small.items())
            if sc > 0.03:
                scored.append((sc, did))
        scored.sort(reverse=True)
        out = []
        for sc, did in scored[:limit]:
            r = self.snapshot(did)
            if r:
                out.append({"id": did, "url": r["url"],
                            "title": r["title"] or r["url"], "site": r["site"],
                            "kind": r["kind"], "similarity": round(sc, 3)})
        return out

    def rebuild_index(self):
        """用当前分词器重建 FTS（升级分词后跑一次，词典词进索引）。"""
        n = 0
        for r in list(self.db.execute("SELECT id,title,body FROM docs")):
            self.db.execute("DELETE FROM fts WHERE rowid=?", (r["id"],))
            self.db.execute(
                "INSERT INTO fts(rowid,title_t,body_t) VALUES(?,?,?)",
                (r["id"], _fts_text(r["title"] or ""), _fts_text(r["body"] or "")))
            n += 1
        self.db.commit()
        return {"reindexed": n}

    def _run_match(self, expr, site, source, kind, since,
                   title_weight=10.0, body_weight=1.0):
        sql = ("SELECT d.*, bm25(fts, ?, ?) AS bm FROM fts "
               "JOIN docs d ON d.id=fts.rowid WHERE fts MATCH ?")
        args = [float(title_weight), float(body_weight), expr]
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
        """索引统计（学 ES indices stats）：文档/大小/最近爬取/分布。"""
        one = lambda s, a=(): self.db.execute(s, a).fetchone()[0]
        docs = one("SELECT COUNT(*) FROM docs")
        try:
            db_bytes = (os.path.getsize(self.db_path)
                        if self.db_path != ":memory:" else
                        one("PRAGMA page_count") * one("PRAGMA page_size"))
        except OSError:
            db_bytes = 0
        now = time.time()
        return {"version": VERSION, "docs": docs,
                "web": one("SELECT COUNT(*) FROM docs WHERE source='web'"),
                "files": one("SELECT COUNT(*) FROM docs WHERE source='file'"),
                "images": one("SELECT COUNT(*) FROM images"),
                "sites": one("SELECT COUNT(DISTINCT site) FROM docs"),
                "seed_count": one("SELECT COUNT(*) FROM seeds"),
                "seeds_enabled": one("SELECT COUNT(*) FROM seeds WHERE enabled=1"),
                "last_feed_at": self.get_meta("last_feed_at"),
                "db_bytes": db_bytes,
                "db_mb": round(db_bytes / 1048576, 3),
                "avg_body_chars": round(one(
                    "SELECT COALESCE(AVG(LENGTH(body)),0) FROM docs"), 1),
                "empty_body": one(
                    "SELECT COUNT(*) FROM docs WHERE body IS NULL OR LENGTH(body)<2"),
                "short_body": one(
                    "SELECT COUNT(*) FROM docs WHERE LENGTH(body)<20"),
                "last_fetched_at": one("SELECT MAX(fetched_at) FROM docs"),
                "oldest_fetched_at": one("SELECT MIN(fetched_at) FROM docs"),
                "last_seed_crawled": one("SELECT MAX(last_crawled) FROM seeds"),
                "stale_docs_90d": one(
                    "SELECT COUNT(*) FROM docs WHERE fetched_at<?",
                    (now - 90 * 86400,)),
                "history": one("SELECT COUNT(*) FROM history"),
                "favorites": one("SELECT COUNT(*) FROM favorites"),
                "synonym_groups": len(self.synonym_groups()),
                "custom_synonyms": one("SELECT COUNT(*) FROM synonyms"),
                "kinds": {r["kind"]: r["c"] for r in self.db.execute(
                    "SELECT kind,COUNT(*) c FROM docs GROUP BY kind")},
                "top_sites": [{"site": r["site"], "count": r["c"]}
                              for r in self.db.execute(
                    "SELECT site,COUNT(*) c FROM docs GROUP BY site "
                    "ORDER BY c DESC LIMIT 10")],
                "seeds": [r["url"] for r in self.db.execute(
                    "SELECT url FROM seeds WHERE enabled=1 ORDER BY category,url")]}

    def health(self):
        """索引健康（学 ES cluster health 的单机版）：green/yellow/red+原因。"""
        st = self.stats()
        reasons = []
        try:
            integrity = self.db.execute("PRAGMA quick_check").fetchone()[0]
        except sqlite3.Error as e:
            integrity = f"error: {e}"
        status = "green"
        if integrity != "ok":
            status = "red"
            reasons.append(f"数据库完整性检查失败：{integrity}")
        if st["docs"] == 0:
            status = "yellow" if status == "green" else status
            reasons.append("索引为空，先喂种子或索引本地文件")
        if st["docs"] and st["stale_docs_90d"] == st["docs"]:
            status = "yellow" if status == "green" else status
            reasons.append("全部文档超过 90 天未更新，建议重爬")
        if st["docs"] and st["empty_body"] > st["docs"] // 2:
            status = "yellow" if status == "green" else status
            reasons.append("过半文档正文为空，可能是抓取质量问题")
        if not reasons:
            reasons.append("索引正常")
        return {"status": status, "reasons": reasons, "integrity": integrity,
                "version": VERSION, "docs": st["docs"],
                "db_bytes": st["db_bytes"], "db_mb": st["db_mb"],
                "sites": st["sites"], "images": st["images"],
                "last_fetched_at": st["last_fetched_at"],
                "last_feed_at": st["last_feed_at"],
                "stale_docs_90d": st["stale_docs_90d"],
                "empty_body": st["empty_body"]}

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
    """单片段摘要（向后兼容）：取高亮片段里覆盖最好的一段。"""
    frags = highlight_fragments(body, terms, fragment_size=width,
                                num_fragments=1, pre=mark[0], post=mark[1])
    return frags[0] if frags else ""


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


def translate_offline(word):
    """离线小词典翻译（学 DuckDuckGo 即时答案；查不到返回 None，不编造）。"""
    w = (word or "").strip().strip("?？。!！")
    if not w:
        return None
    if w.lower() in EN_ZH:
        return {"type": "translate", "text": f"{w} → {EN_ZH[w.lower()]}（离线词典）"}
    if w in ZH_EN:
        return {"type": "translate", "text": f"{w} → {ZH_EN[w]}（离线词典）"}
    # 多词英文逐词拼（仅当每词都查得到）
    parts = w.lower().split()
    if len(parts) > 1 and all(x in EN_ZH for x in parts):
        return {"type": "translate",
                "text": f"{w} → {' '.join(EN_ZH[x].split('；')[0] for x in parts)}（离线词典逐词）"}
    return None


def instant_answer(q):
    q = q.strip()
    # 离线翻译：翻译 hello / hello 中文 / 中文翻译 搜索 / translate dog
    m = re.fullmatch(r"(?:翻译|translate)\s+(.+)", q, re.I) or \
        re.fullmatch(r"(.+?)\s*(?:中文|英文|英语|汉语)(?:怎么说|翻译)?", q) or \
        re.fullmatch(r"(?:中文翻译|英文翻译)\s+(.+)", q)
    if m:
        r = translate_offline(m.group(1))
        if r:
            return r
        return {"type": "translate",
                "text": f"离线词典里没有「{m.group(1).strip()}」（词表有限，不联网不编造）"}
    # 本地日期时间（不联网）
    if q in ("今天几号", "今天日期", "今天星期几", "星期几", "现在几点",
             "现在时间", "几点", "today", "date", "time"):
        now = datetime.datetime.now()
        wk = "一二三四五六日"[now.weekday()]
        return {"type": "datetime",
                "text": now.strftime(f"%Y-%m-%d 星期{wk} %H:%M:%S（本机时间）")}
    # 百分比：200的15% / 15% of 200
    m = re.fullmatch(r"([\d.]+)\s*的\s*([\d.]+)\s*%", q) or \
        re.fullmatch(r"([\d.]+)\s*%\s*of\s*([\d.]+)", q, re.I)
    if m:
        a, b = float(m.group(1)), float(m.group(2))
        val = a * b / 100 if "的" in q else a / 100 * b
        return {"type": "calc", "text": f"{q} = {val:g}"}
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
            raw = r.read(5_000_000)
            if raw[:2] == b"\x1f\x8b":  # sitemap.xml.gz
                try:
                    raw = gzip.decompress(raw)
                except Exception:
                    pass
            charset = r.headers.get_content_charset() or "utf-8"
            return r.status, ctype, raw.decode(charset, "ignore")

    def discover_sitemap_urls(self, seed_url, limit=200):
        """sitemap 发现（v1.2）：robots.txt 的 Sitemap: 行 + /sitemap.xml，
        sitemapindex 递归一层。守 robots、走同一限速 _fetch，只取同站 URL。"""
        seed = normalize_url(seed_url)
        if not seed:
            return []
        p = urllib.parse.urlsplit(seed)
        host = p.netloc
        self._allowed(seed)  # 先读 robots（顺带拿到 Sitemap 行）
        candidates = []
        rp = self._robots.get(host)
        try:
            candidates += list(rp.site_maps() or []) if rp else []
        except Exception:
            pass
        candidates.append(f"{p.scheme}://{host}/sitemap.xml")
        found, seen_maps, queue = [], set(), deque()
        for c in candidates:
            u = normalize_url(c)
            if u and u not in seen_maps:
                seen_maps.add(u)
                queue.append((u, 0))
        while queue and len(found) < limit:
            map_url, depth = queue.popleft()
            if not self._allowed(map_url):
                continue
            try:
                status, _, text = self._fetch(map_url)
            except Exception:
                continue
            if status != 200:
                continue
            parsed = parse_sitemap(text)
            for entry in parsed["urls"]:
                u = normalize_url(entry["loc"])
                if u and urllib.parse.urlsplit(u).netloc == host \
                        and u not in found:
                    found.append(u)
                    if len(found) >= limit:
                        break
            if depth < 1:  # sitemapindex 只递归一层，防爆炸
                for sub in parsed["sitemaps"][:20]:
                    u = normalize_url(sub)
                    if u and u not in seen_maps:
                        seen_maps.add(u)
                        queue.append((u, depth + 1))
        return found[:limit]

    def crawl(self, seeds, use_sitemap=False, sitemap_limit=200):
        queue = deque()
        seen = set()
        seed_hosts = set()
        seed_urls = []
        for s in seeds:
            u = normalize_url(s)
            if u and u not in seen:
                seen.add(u); queue.append((u, 0)); seed_urls.append(u)
                seed_hosts.add(urllib.parse.urlsplit(u).netloc)
        sitemap_found = 0
        if use_sitemap:
            for u in seed_urls:
                for su in self.discover_sitemap_urls(u, limit=sitemap_limit):
                    if su not in seen:
                        seen.add(su)
                        queue.append((su, 1))
                        sitemap_found += 1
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
                "queued_left": len(queue), "sitemap_found": sitemap_found}


def feed_seeds(index, categories=None, max_pages_per_seed=20, max_depth=1,
               delay=1.0, fetcher=None, progress=None, install_builtin=True,
               use_sitemap=False):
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
            r = crawler.crawl([s["url"]], use_sitemap=use_sitemap)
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
