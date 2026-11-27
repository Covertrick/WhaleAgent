"""Task-aware Context Optimizer：分块、打分、预算选择。"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent.compaction.compactor import ContextCompactor
from agent.compaction.optimizer import build_blocks, explain, optimize
from agent.compaction.tokens import count_messages


def _msgs() -> list[dict]:
    return [
        {"role": "system", "content": "系统提示"},
        {"role": "user", "content": "帮我把上线窗口同步进草稿"},
        {"role": "assistant", "content": "先读资料", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "read", "arguments": "{}"}}
        ]},
        {"role": "tool", "tool_call_id": "c1", "content": "截止 2026-12-05T21:00:00+08:00，operation_id=op_7f31"},
        {"role": "assistant", "content": "读完了，接下来写草稿"},
        {"role": "user", "content": "随便聊两句，今天天气不错，先不讨论"},
        {"role": "assistant", "content": "好的，那我们改天再聊这个"},
        {"role": "user", "content": "现在把草稿写出来"},
    ]


class BlockTests(unittest.TestCase):
    def test_tool_group_is_atomic(self) -> None:
        blocks = build_blocks(_msgs())
        groups = [b for b in blocks if b.kind == "tool_group"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0].messages), 2)
        self.assertIn("operation_id", groups[0].text)

    def test_system_is_pinned(self) -> None:
        blocks = build_blocks(_msgs())
        self.assertTrue(blocks[0].pinned)
        self.assertEqual(blocks[0].kind, "system")

    def test_orphan_tool_still_kept(self) -> None:
        blocks = build_blocks([{"role": "tool", "content": "孤立结果"}])
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0].kind, "tool")


class OptimizeTests(unittest.TestCase):
    def test_budget_respected(self) -> None:
        messages = [m for m in _msgs() if m.get("role") != "system"]
        kept = optimize(messages, task_text="草稿", budget_tokens=60)
        self.assertLessEqual(count_messages(kept), 60)

    def test_important_block_beats_filler(self) -> None:
        messages = [m for m in _msgs() if m.get("role") != "system"]
        kept = optimize(messages, task_text="上线窗口 草稿", budget_tokens=80)
        blob = json.dumps(kept, ensure_ascii=False)
        self.assertIn("operation_id", blob)

    def test_order_preserved(self) -> None:
        messages = [m for m in _msgs() if m.get("role") != "system"]
        kept = optimize(messages, task_text="草稿", budget_tokens=200)
        positions = [messages.index(m) for m in kept]
        self.assertEqual(positions, sorted(positions))

    def test_explain_marks_kept(self) -> None:
        rows = explain([m for m in _msgs() if m.get("role") != "system"], task_text="草稿", budget_tokens=80)
        self.assertTrue(any(row["kept"] for row in rows))
        self.assertTrue(any(not row["kept"] for row in rows))
        self.assertIn("density", rows[0])

    def test_empty(self) -> None:
        self.assertEqual(optimize([], task_text="x", budget_tokens=10), [])


class OptimizerCompactionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _compactor(self, budget: int) -> ContextCompactor:
        compactor = ContextCompactor(self.root / "t", self.root / "r")
        compactor.CONTEXT_TOKEN_LIMIT = budget
        return compactor

    def test_mode_switch_runs_optimizer(self) -> None:
        with patch.dict(os.environ, {"QQ_COMPACT_MODE": "optimizer"}):
            compactor = self._compactor(120)
            self.assertEqual(compactor.mode, "optimizer")
            out = compactor.prepare(_msgs(), "上线窗口同步")
        self.assertLess(len(out), len(_msgs()))
        self.assertIn("[[COMPACT_STATE]]", json.dumps(out, ensure_ascii=False))

    def test_latest_user_request_never_dropped(self) -> None:
        with patch.dict(os.environ, {"QQ_COMPACT_MODE": "optimizer"}):
            compactor = self._compactor(60)
            out = compactor.prepare(_msgs(), "现在把草稿写出来")
        blob = json.dumps(out, ensure_ascii=False)
        self.assertIn("现在把草稿写出来", blob)

    def test_constraints_survive_tiny_budget(self) -> None:
        messages = [
            {"role": "system", "content": "s"},
            {"role": "user", "content": "数据库不要用 MySQL。"},
        ] + [{"role": "user", "content": f"补充说明 {i}。"} for i in range(20)]
        with patch.dict(os.environ, {"QQ_COMPACT_MODE": "optimizer"}):
            compactor = self._compactor(40)
            out = compactor.prepare(messages, "整理方案")
        self.assertIn("MySQL", json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
