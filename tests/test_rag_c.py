import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from searchcore.rag import RagIndex, chunk_document, evaluate, demo_index, tokenize

class T(unittest.TestCase):
    def test_fixed_overlap(self):
        cs=chunk_document("a"*1000,"d","fixed",size=300,overlap=50)
        self.assertGreater(len(cs),3); self.assertEqual(cs[1]["start"],250)
    def test_paragraph(self):
        cs=chunk_document("第一段内容。\n\n第二段内容。","d","paragraph",size=600)
        self.assertEqual(len(cs),1); self.assertIn("第二段",cs[0]["text"])
    def test_heading_strategy(self):
        cs=chunk_document("# 甲\n甲内容。\n\n# 乙\n乙内容。","d","heading")
        heads=[c["heading"] for c in cs]; self.assertIn("甲",heads); self.assertIn("乙",heads)
    def test_qa_strategy(self):
        cs=chunk_document("Q: 一？\nA: 答一。\nQ: 二？\nA: 答二。","d","qa")
        self.assertEqual(len(cs),2)
    def test_bad_strategy(self):
        with self.assertRaises(ValueError): chunk_document("x","d","nope")
        with self.assertRaises(ValueError): chunk_document("x","d","fixed",size=100,overlap=100)
    def test_search_hybrid_explain(self):
        idx=demo_index(); hits=idx.search("压缩工具修复")
        self.assertTrue(hits); self.assertEqual(hits[0]["source"],"压缩.md")
        for k in ("bm25","tfidf_cosine","bm25_rank","score"): self.assertIn(k,hits[0])
    def test_answer_citations(self):
        r=demo_index().answer("压缩工具有什么功能")
        self.assertIn("[1]",r["answer"]); self.assertTrue(r["citations"])
        self.assertEqual(r["mode"],"extractive"); self.assertIn("抽取式",r["note"])
    def test_answer_refuses_unknown(self):
        r=demo_index().answer("火星殖民计划细节")
        self.assertEqual(r["citations"],[]); self.assertIn("不编造",r["answer"])
    def test_readd_replaces(self):
        idx=RagIndex(); idx.add_document("旧内容甲","a.md"); n=len(idx.chunks)
        idx.add_document("新内容乙","a.md"); self.assertEqual(len(idx.chunks),n)
        self.assertIn("新内容",idx.chunks[0]["text"])
    def test_evaluate_metrics(self):
        idx=demo_index()
        res=evaluate(idx,[{"query":"压缩修复","relevant":["压缩.md"]},
                          {"query":"搜索引擎排序","relevant":["搜索.md"]}],k=3)
        self.assertEqual(res["hit_rate"],1.0); self.assertGreater(res["mrr"],0.5)
        self.assertIn("recall@k",res)
    def test_evaluate_empty(self):
        with self.assertRaises(ValueError): evaluate(demo_index(),[])
    def test_prompt_has_citation_instruction(self):
        p=demo_index().prompt("压缩")
        self.assertIn("[1]",p); self.assertIn("不知道",p)
    def test_alpha_validation(self):
        with self.assertRaises(ValueError): demo_index().search("压缩",alpha=2)
    def test_tokenize_cn(self):
        self.assertIn("压缩",tokenize("压缩工具"))
if __name__=="__main__": unittest.main()
