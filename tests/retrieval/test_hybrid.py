"""混合检索：FTS5 trigram、RRF、rerank、以及 KnowledgeStore 的接入。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent.knowledge.hybrid import Doc, FTSIndex, Doc as _Doc, hybrid_rank, rrf_fuse
from agent.knowledge.store import KnowledgeStore


class FTSIndexTests(unittest.TestCase):
    def setUp(self) -> None:
        self.docs = [
            Doc(id="a", text="上线窗口改到了周五晚上九点", title="上线窗口"),
            Doc(id="b", text="灰度批次与回滚检查项", title="发布计划"),
            Doc(id="c", text="本周会议纪要与预算", title="例会"),
        ]
        self.index = FTSIndex(self.docs)

    def tearDown(self) -> None:
        self.index.close()

    def test_long_query_matches(self) -> None:
        hits = self.index.search("上线窗口")
        self.assertEqual([doc_id for doc_id, _ in hits], ["a"])

    def test_short_query_falls_back_to_substring(self) -> None:
        # trigram 只索引 3 字以上；两字词必须走子串兜底
        hits = self.index.search("回滚")
        self.assertEqual([doc_id for doc_id, _ in hits], ["b"])

    def test_empty_query_is_empty(self) -> None:
        self.assertEqual(self.index.search(""), [])
        self.assertEqual(self.index.search("   "), [])


class RRFTests(unittest.TestCase):
    def test_agreement_wins(self) -> None:
        # 两路都把 a 排第一，a 必然高于 b
        fused = rrf_fuse([["a", "b"], ["a", "b"]])
        self.assertGreater(fused["a"], fused["b"])

    def test_opposite_orders_tie(self) -> None:
        # 两路排名相反时，RRF 对两者是对称的
        fused = rrf_fuse([["a", "b"], ["b", "a"]])
        self.assertAlmostEqual(fused["a"], fused["b"])

    def test_only_in_one_list_still_scored(self) -> None:
        fused = rrf_fuse([["a"], ["b"]])
        self.assertEqual(fused["a"], fused["b"])

    def test_weights_shift_ranking(self) -> None:
        fused = rrf_fuse([["a"], ["b"]], weights=[1.0, 3.0])
        self.assertGreater(fused["b"], fused["a"])


class HybridRankTests(unittest.TestCase):
    def setUp(self) -> None:
        self.docs = [
            Doc(id="a", text="上线窗口改到了周五晚上九点", title="上线窗口"),
            Doc(id="b", text="灰度批次与回滚检查项", title="发布计划"),
        ]

    def test_fts_rescues_keyword_match_vector_missed(self) -> None:
        # 向量把 a 排第一，但查询是「回滚」，只有 b 含这个词
        ranked = hybrid_rank("回滚", self.docs, {"a": 0.9, "b": 0.1}, top_k=2)
        self.assertEqual(ranked[0][0], "b")

    def test_rerank_prefers_literal_overlap(self) -> None:
        ranked = hybrid_rank(
            "回滚检查项", self.docs, {"a": 0.5, "b": 0.5}, top_k=2, use_rerank=True
        )
        self.assertEqual(ranked[0][0], "b")

    def test_empty_docs(self) -> None:
        self.assertEqual(hybrid_rank("x", [], {}), [])


class StoreHybridTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = KnowledgeStore(root=Path(self._tmp.name))
        self.store._vindex = None  # 不碰全局向量索引
        for text, title in [
            ("上线窗口改到了周五晚上九点", "上线窗口"),
            ("灰度批次与回滚检查项", "发布计划"),
            ("本周会议纪要与预算", "例会"),
        ]:
            self.store.remember(
                user_id="u1",
                group_id="private",
                text=text,
                title=title,
                kind="note",
                source="test",
            )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _recall(self, query: str, mode: str):
        with patch.dict(os.environ, {"QQ_RETRIEVAL": mode}):
            return self.store.recall(user_id="u1", query=query, top_k=3, touch=False)

    def test_hybrid_surfaces_keyword_hit(self) -> None:
        hits = self._recall("回滚", "hybrid")
        self.assertTrue(hits)
        self.assertEqual(hits[0][0].title, "发布计划")

    def test_hybrid_rerank_surfaces_keyword_hit(self) -> None:
        hits = self._recall("回滚", "hybrid_rerank")
        self.assertTrue(hits)
        self.assertEqual(hits[0][0].title, "发布计划")

    def test_vector_mode_still_works(self) -> None:
        hits = self._recall("上线窗口", "vector")
        self.assertTrue(hits)
        self.assertEqual(hits[0][0].title, "上线窗口")

    def test_visibility_is_still_enforced(self) -> None:
        hits = self._recall("回滚", "hybrid")
        self.assertTrue(all(record.user_id == "u1" for record, _ in hits))
        with patch.dict(os.environ, {"QQ_RETRIEVAL": "hybrid"}):
            other = self.store.recall(user_id="u2", query="回滚", top_k=3, touch=False)
        self.assertEqual(other, [])


if __name__ == "__main__":
    unittest.main()
