"""RAG 问答管线（v1.5 新增，助手五C组独立模块）。

对标 RAGFlow（深文档理解/模板切块/混合检索/可溯源引用）与
RAGAS/LlamaIndex 评估（recall@k/MRR/hit-rate）——只学机制，
自写实现。功能：文档切块策略（段落/标题结构/固定窗+重叠/问答对）、
混合检索（BM25 + TF-IDF 余弦"向量式"打分，RRF 融合，分项可解释）、
引用出处拼装（[n] 标记+来源文件/块号/偏移）、召回质量评估集
（recall@k/precision@k/MRR/hit-rate）、抽取式回答。
诚实标注：无内置大模型时回答是抽取式（直接摘录原文句+引用），
不是生成式回答；TF-IDF 余弦是词面向量，不是神经 embedding。
用法: python -m searchcore.rag --help
"""
from __future__ import annotations
import argparse, hashlib, json, math, re, sys
from collections import Counter
from pathlib import Path

STOP = set("的了是在和与或也都就而及把被让给对从到这那一个有没不很会要想什么怎么为什么吗呢吧啊请帮".split()) | {"the", "a", "an", "is", "are", "to", "of", "and", "or", "in", "on", "for", "what", "how", "why"}


def tokenize(text):
    text = text.lower()
    toks = re.findall(r"[a-z0-9_][a-z0-9_\-\.]*", text)
    for run in re.findall(r"[\u4e00-\u9fff]+", text):
        toks += [run[i:i + 2] for i in range(len(run) - 1)] or [run]
    return [t for t in toks if t not in STOP]


# ---------- 切块策略 ----------
def _mk(source, idx, text, start, strategy, heading=""):
    return {"id": f"{source}#{idx}", "source": source, "index": idx, "text": text.strip(),
            "start": start, "end": start + len(text), "strategy": strategy, "heading": heading}


def chunk_document(text, source="doc", strategy="paragraph", size=600, overlap=80):
    """strategy: paragraph 段落优先 / heading 按标题结构 / fixed 固定窗 / qa 问答对。"""
    if strategy not in ("paragraph", "heading", "fixed", "qa"):
        raise ValueError("strategy 须为 paragraph/heading/fixed/qa")
    if size < 50 or overlap < 0 or overlap >= size:
        raise ValueError("size>=50 且 0<=overlap<size")
    chunks, idx = [], 0
    if strategy == "fixed":
        step = size - overlap
        for start in range(0, max(1, len(text)), step):
            piece = text[start:start + size]
            if piece.strip():
                chunks.append(_mk(source, idx, piece, start, strategy)); idx += 1
            if start + size >= len(text):
                break
        return chunks
    if strategy == "qa":
        pairs = re.split(r"\n(?=(?:Q|问)[:：])", text)
        pos = 0
        for pair in pairs:
            at = text.find(pair, pos); pos = at + len(pair)
            if pair.strip():
                # 过长问答对再按固定窗切，保结构优先
                if len(pair) <= size * 2:
                    chunks.append(_mk(source, idx, pair, at, strategy)); idx += 1
                else:
                    for sub in chunk_document(pair, source, "fixed", size, overlap):
                        sub["index"] = idx; sub["id"] = f"{source}#{idx}"; sub["start"] += at
                        chunks.append(sub); idx += 1
        return chunks
    # paragraph / heading：先分段（heading 时标题开启新段并记 heading）
    units, heading, pos = [], "", 0
    for block in re.split(r"\n\s*\n", text):
        at = text.find(block, pos) if block else pos; pos = at + len(block)
        if not block.strip():
            continue
        m = re.match(r"^(#{1,6})\s+(.+)", block.strip())
        if strategy == "heading" and m:
            heading = m.group(2).strip()
        units.append((block.strip(), at, heading))
    buf, buf_start, buf_heading = "", 0, ""
    def flush():
        nonlocal buf, idx
        if buf.strip():
            chunks.append(_mk(source, idx, buf, buf_start, strategy, buf_heading)); idx += 1
            buf = buf[-overlap:] if overlap else ""  # 段间重叠保留上下文
    for block, at, hd in units:
        if strategy == "heading" and hd != buf_heading and buf.strip():
            flush(); buf = ""
        if len(block) > size:  # 超长段落固定窗切
            if buf.strip(): flush(); buf = ""
            for sub in chunk_document(block, source, "fixed", size, overlap):
                sub["index"] = idx; sub["id"] = f"{source}#{idx}"
                sub["start"] += at; sub["heading"] = hd; sub["strategy"] = strategy
                chunks.append(sub); idx += 1
            buf_heading = hd; continue
        if buf and len(buf) + len(block) + 2 > size:
            flush()
        if not buf.strip():
            buf_start, buf_heading = at, hd
        buf = (buf + "\n\n" + block) if buf.strip() else block
    if buf.strip():
        chunks.append(_mk(source, idx, buf, buf_start, strategy, buf_heading))
    return [c for c in chunks if c["text"]]


# ---------- 混合检索 ----------
class RagIndex:
    def __init__(self):
        self.chunks = []
        self._tf, self._df, self._avg_len = [], Counter(), 0.0

    def add_document(self, text, source="doc", strategy="paragraph", size=600, overlap=80):
        new = chunk_document(text, source, strategy, size, overlap)
        # 同 source 重加 = 替换旧块（增量更新，不堆重复）
        self.chunks = [c for c in self.chunks if c["source"] != source] + new
        self._rebuild()
        return len(new)

    def add_file(self, path, strategy="paragraph", size=600, overlap=80):
        p = Path(path)
        return self.add_document(p.read_text(encoding="utf-8", errors="replace"),
                                 p.name, strategy, size, overlap)

    def _rebuild(self):
        self._tf, self._df = [], Counter()
        total = 0
        for c in self.chunks:
            tf = Counter(tokenize(c["heading"] + " " + c["text"]))
            self._tf.append(tf); total += sum(tf.values())
            for t in tf: self._df[t] += 1
        self._avg_len = total / len(self.chunks) if self.chunks else 0.0

    def _idf(self, t):
        n = len(self.chunks)
        return math.log(1 + (n - self._df.get(t, 0) + 0.5) / (self._df.get(t, 0) + 0.5)) + 1

    def search(self, query, limit=5, alpha=0.5):
        """BM25 + TF-IDF 余弦，RRF 融合；alpha 为 BM25 权重（0~1）。分项可解释。"""
        if not 0 <= alpha <= 1:
            raise ValueError("alpha 须在 0~1")
        qtoks = tokenize(query)
        if not qtoks or not self.chunks:
            return []
        qtf = Counter(qtoks)
        bm25, cosine = [], []
        qvec = {t: qtf[t] * self._idf(t) for t in qtf}
        qnorm = math.sqrt(sum(v * v for v in qvec.values())) or 1.0
        for i, tf in enumerate(self._tf):
            dl = sum(tf.values()) or 1
            b = 0.0
            for t in qtf:
                f = tf.get(t, 0)
                if f:
                    b += self._idf(t) * f * 2.5 / (f + 1.5 * (0.25 + 0.75 * dl / (self._avg_len or 1)))
            dot = sum(qvec[t] * tf.get(t, 0) * self._idf(t) for t in qtf)
            dnorm = math.sqrt(sum((v * self._idf(t)) ** 2 for t, v in tf.items())) or 1.0
            bm25.append(b); cosine.append(dot / (qnorm * dnorm))
        def ranks(scores):
            order = sorted(range(len(scores)), key=lambda i: -scores[i])
            return {i: r + 1 for r, i in enumerate(order) if scores[i] > 0}
        rb, rc = ranks(bm25), ranks(cosine)
        out = []
        for i in set(rb) | set(rc):
            rrf = alpha / (60 + rb.get(i, 10 ** 6)) + (1 - alpha) / (60 + rc.get(i, 10 ** 6))
            out.append({**self.chunks[i], "score": round(rrf, 6),
                        "bm25": round(bm25[i], 4), "tfidf_cosine": round(cosine[i], 4),
                        "bm25_rank": rb.get(i), "cosine_rank": rc.get(i)})
        out.sort(key=lambda x: -x["score"])
        return out[:limit]

    def answer(self, query, limit=3):
        """抽取式回答：摘录最相关原文句 + [n] 引用 + 出处表。无命中诚实拒答。"""
        hits = self.search(query, limit=limit)
        if not hits:
            return {"answer": "知识库里没有找到相关内容，无法回答（不编造）。",
                    "citations": [], "mode": "extractive", "note": "无内置大模型：抽取式回答"}
        qtoks = set(tokenize(query))
        parts, citations = [], []
        for n, h in enumerate(hits, 1):
            sentences = [s.strip() for s in re.split(r"(?<=[。！？.!?])\s*|\n+", h["text"]) if s.strip()]
            best = max(sentences, key=lambda s: len(qtoks & set(tokenize(s))), default=h["text"][:200])
            parts.append(f"{best} [{n}]")
            citations.append({"n": n, "source": h["source"], "chunk": h["id"],
                              "heading": h["heading"], "start": h["start"], "end": h["end"],
                              "score": h["score"]})
        return {"answer": " ".join(parts), "citations": citations, "mode": "extractive",
                "note": "无内置大模型：以上为原文摘录+引用（抽取式），非生成式回答；接本地模型后可在此基础上生成"}

    def prompt(self, query, limit=5):
        """给大模型的带引用上下文拼装（接 Ollama 等时用）。"""
        hits = self.search(query, limit=limit)
        ctx = "\n\n".join(f"[{n}]（来源 {h['source']}#{h['index']}）{h['text']}"
                           for n, h in enumerate(hits, 1))
        return (f"请仅依据以下资料回答，引用处标注 [n]，资料不足时明说不知道。\n\n{ctx}\n\n问题：{query}"
                if hits else f"（无相关资料）问题：{query}")


# ---------- 召回质量评估 ----------
def evaluate(index: RagIndex, cases, k=5):
    """cases: [{query, relevant: [chunk_id 或 source,...]}] → recall/precision/MRR/hit-rate。
    relevant 可写 chunk id（source#n）或 source 名（该来源任一块算相关）。"""
    if not cases:
        raise ValueError("评估集不能为空")
    per, tot = [], Counter()
    for case in cases:
        rel = set(case["relevant"])
        hits = index.search(case["query"], limit=k)
        flags = [1 if (h["id"] in rel or h["source"] in rel) else 0 for h in hits]
        n_rel_chunks = sum(1 for c in index.chunks if c["id"] in rel or c["source"] in rel) or len(rel)
        recall = sum(flags) / n_rel_chunks
        precision = sum(flags) / k
        rr = next((1 / (i + 1) for i, f in enumerate(flags) if f), 0.0)
        hit = 1.0 if any(flags) else 0.0
        per.append({"query": case["query"], "recall@k": round(recall, 4),
                    "precision@k": round(precision, 4), "rr": round(rr, 4), "hit": hit,
                    "top": [h["id"] for h in hits]})
        tot.update(recall=recall, precision=precision, mrr=rr, hit=hit)
    n = len(cases)
    return {"k": k, "cases": n, "recall@k": round(tot["recall"] / n, 4),
            "precision@k": round(tot["precision"] / n, 4), "mrr": round(tot["mrr"] / n, 4),
            "hit_rate": round(tot["hit"] / n, 4), "per_case": per,
            "note": "检索质量指标；不等于回答忠实度（需人工/大模型评审）"}


def demo_index():
    idx = RagIndex()
    idx.add_document("# 压缩工具\n小狗压缩工具支持 ZIP 压缩与解压，带修复损坏压缩包功能。\n\n# 隐私\n全部本地运行，无广告无捆绑，不上传文件。", "压缩.md", "heading")
    idx.add_document("小狗搜索有自有爬虫与 FTS5 索引，用 BM25 排序，无竞价排名。", "搜索.md")
    idx.add_document("Q: 怎么备份？\nA: 导出 zip 备份到本地。\nQ: 要联网吗？\nA: 不需要，离线可用。", "问答.txt", "qa")
    return idx


def launch_gui():
    import tkinter as tk
    from tkinter import filedialog, ttk
    idx = demo_index()
    root = tk.Tk(); root.title("小狗搜索 · RAG问答"); root.geometry("720x500")
    top = ttk.Frame(root, padding=8); top.pack(fill="x")
    entry = ttk.Entry(top); entry.pack(side="left", fill="x", expand=True)
    out = tk.Text(root, wrap="word"); out.pack(fill="both", expand=True, padx=8, pady=8)
    def show(s): out.delete("1.0", "end"); out.insert("end", s)
    def ask():
        r = idx.answer(entry.get())
        show(r["answer"] + "\n\n出处：" + json.dumps(r["citations"], ensure_ascii=False) + "\n" + r["note"])
    def add():
        for p in filedialog.askopenfilenames(filetypes=[("文本", "*.txt *.md")]):
            idx.add_file(p)
        show(f"已索引 {len(idx.chunks)} 块")
    ttk.Button(top, text="提问", command=ask).pack(side="left", padx=4)
    ttk.Button(top, text="加文档", command=add).pack(side="left")
    show("演示知识库已载入。抽取式回答+引用（无内置大模型，不冒充生成）。")
    root.mainloop()


def main(argv=None):
    p = argparse.ArgumentParser(prog="searchcore.rag", description="RAG问答管线（切块/混合检索/引用/评估）")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("chunk", help="看切块结果"); c.add_argument("file")
    c.add_argument("--strategy", default="paragraph", choices=["paragraph", "heading", "fixed", "qa"])
    c.add_argument("--size", type=int, default=600); c.add_argument("--overlap", type=int, default=80)
    a = sub.add_parser("ask", help="对文件提问（抽取式+引用）"); a.add_argument("question")
    a.add_argument("--files", nargs="*", default=[]); a.add_argument("--strategy", default="paragraph")
    a.add_argument("--alpha", type=float, default=0.5)
    e = sub.add_parser("eval", help="跑内置演示评估集")
    sub.add_parser("demo", help="演示全流程")
    sub.add_parser("gui", help="图形界面")
    args = p.parse_args(argv)
    try:
        if args.cmd == "chunk":
            text = Path(args.file).read_text(encoding="utf-8", errors="replace")
            for ch in chunk_document(text, Path(args.file).name, args.strategy, args.size, args.overlap):
                print(f"--- {ch['id']} [{ch['start']}:{ch['end']}] {ch['heading']}\n{ch['text'][:300]}")
        elif args.cmd == "ask":
            idx = RagIndex()
            if args.files:
                for f in args.files: idx.add_file(f, args.strategy)
            else:
                idx = demo_index()
            hits = idx.search(args.question, alpha=args.alpha)
            for h in hits:
                print(f"{h['id']} score={h['score']} bm25={h['bm25']}(#{h['bm25_rank']}) tfidf={h['tfidf_cosine']}(#{h['cosine_rank']})")
            r = idx.answer(args.question)
            print("\n回答（抽取式）：", r["answer"]); print("出处：", json.dumps(r["citations"], ensure_ascii=False))
            print(r["note"])
        elif args.cmd in ("eval", "demo"):
            idx = demo_index()
            cases = [{"query": "压缩工具修复", "relevant": ["压缩.md"]},
                     {"query": "搜索引擎排序", "relevant": ["搜索.md"]},
                     {"query": "怎么备份", "relevant": ["问答.txt"]},
                     {"query": "火星殖民计划", "relevant": ["不存在.md"]}]
            print(json.dumps(evaluate(idx, cases, k=3), ensure_ascii=False, indent=1))
            if args.cmd == "demo":
                print(idx.answer("压缩工具有什么功能")["answer"])
        elif args.cmd == "gui": launch_gui()
    except (ValueError, OSError) as e:
        print(f"错误：{e}", file=sys.stderr); return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
