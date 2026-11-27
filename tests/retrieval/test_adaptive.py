"""Adaptive Retrieval：意图分类、预算、置信度、降级。不调用模型。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent.knowledge.adaptive import (
    CONFIDENCE_FLOOR,
    classify_query,
    retrieve,
    strategy_for,
)
from agent.knowledge.hybrid import Doc
from agent.knowledge.store import KnowledgeStore


class ClassifyTests(unittest.TestCase):
    def test_timestamp_is_exact(self) -> None:
        self.assertEqual(classify_query("2026-12-05T21:00:00+08:00"), "exact_fact")

    def test_id_is_exact(self) -> None:
        self.assertEqual(classify_query("operation_id=op_7f31"), "exact_fact")

    def test_path_is_exact(self) -> None:
        self.assertEqual(classify_query("vault/项目/例会.md"), "exact_fact")

    def test_short_term_is_exact(self) -> None:
        self.assertEqual(classify_query("回滚"), "exact_fact")

    def test_constraint(self) -> None:
        self.assertEqual(classify_query("必须包含灰度批次"), "constraint")

    def test_history(self) -> None:
        self.assertEqual(classify_query("上次聊的检索方案"), "history")

    def test_semantic(self) -> None:
        self.assertEqual(classify_query("发布时间为什么推迟"), "semantic")

    def test_default(self) -> None:
        self.assertEqual(classify_query("预算审批流程"), "default")

    def test_empty(self) -> None:
        self.assertEqual(classify_query(""), "default")


class StrategyTests(unittest.TestCase):
    def test_exact_fact_is_cheapest(self) -> None:
        exact = strategy_for("exact_fact")
        semantic = strategy_for("semantic")
        self.assertLess(exact["top_k"], semantic["top_k"])
        self.assertFalse(exact["vector"])

    def test_unknown_intent_falls_back(self) -> None:
        self.assertEqual(strategy_for("nope"), strategy_for("default"))


class RetrieveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.docs = [
            Doc(id="a", text="上线窗口改到 2026-12-05T21:00:00+08:00", title="上线窗口"),
            Doc(id="b", text="灰度批次与回滚检查项", title="发布计划"),
            Doc(id="c", text="本周会议纪要与预算", title="例会"),
        ]

    def test_respects_top_k(self) -> None:
        result = retrieve("上线窗口", self.docs, {"a": 0.9, "b": 0.1, "c": 0.2})
        self.assertLessEqual(len(result.ids), strategy_for(result.intent)["top_k"])

    def test_agreement_raises_confidence(self) -> None:
        agree = retrieve("回滚", self.docs, {"a": 0.1, "b": 0.9, "c": 0.2}, intent="constraint")
        self.assertGreater(agree.confidence, 0.0)
        self.assertEqual(agree.ids[0], "b")

    def test_fallback_adds_second_channel(self) -> None:
        # exact_fact 只开 FTS；查询词在文档里不存在 → 置信度 0 → 补向量
        result = retrieve(
            "完全匹配不到的字符串",
            self.docs,
            {"a": 0.9, "b": 0.1, "c": 0.2},
            intent="exact_fact",
        )
        self.assertTrue(result.fallback_used)
        self.assertIn("vector", result.channels)
        self.assertEqual(result.ids[0], "a")

    def test_confidence_below_floor_triggers_fallback(self) -> None:
        result = retrieve("回滚", self.docs, {"a": 0.1, "b": 0.9}, intent="exact_fact")
        if result.confidence < CONFIDENCE_FLOOR:
            self.assertTrue(result.fallback_used)

    def test_empty_docs(self) -> None:
        result = retrieve("x", [], {})
        self.assertEqual(result.ids, [])
        self.assertEqual(result.confidence, 0.0)


class StoreIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = KnowledgeStore(root=Path(self._tmp.name))
        self.store._vindex = None
        for text, title in [
            ("上线窗口改到了周五晚上九点", "上线窗口"),
            ("灰度批次与回滚检查项", "发布计划"),
        ]:
            self.store.remember(
                user_id="u1", group_id="private", text=text, title=title,
                kind="note", source="test",
            )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_adaptive_mode_returns_records(self) -> None:
        with patch.dict(os.environ, {"QQ_RETRIEVAL": "adaptive"}):
            hits = self.store.recall(user_id="u1", query="回滚", top_k=2, touch=False)
        self.assertTrue(hits)
        self.assertEqual(hits[0][0].title, "发布计划")

    def test_visibility_still_enforced(self) -> None:
        with patch.dict(os.environ, {"QQ_RETRIEVAL": "adaptive"}):
            other = self.store.recall(user_id="u2", query="回滚", top_k=2, touch=False)
        self.assertEqual(other, [])


if __name__ == "__main__":
    unittest.main()
