"""Phase C：有界 ReAct 回退——连续失效后停用计划，不再重规划。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import agent.config as cfg
from agent.memory import session_state
from agent.observability import trace_store
from agent.orchestrator import Orchestrator
from agent.state.store import TaskStateStore


def _stop(text: str = "done") -> dict:
    return {"role": "assistant", "content": text}


class PlanFallbackTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old = cfg.QQ_RUNTIME
        cfg.QQ_RUNTIME = Path(self._tmp.name)
        trace_store._current.set(None)
        session_state.clear_all()
        self.orchestrator = Orchestrator(store=TaskStateStore())

    def tearDown(self) -> None:
        trace_store._current.set(None)
        session_state.clear_all()
        cfg.QQ_RUNTIME = self._old
        self._tmp.cleanup()

    def _turn(self, text: str):
        with patch("agent.policies.react.model_step", lambda m, t=None, **k: _stop()):
            return self.orchestrator.run_turn(task_id="t1", text=text, max_rounds=2)

    def _types(self, outcome) -> list[str]:
        return [r["type"] for r in trace_store.read_trace(outcome.trace_id)["records"]]

    def test_fallback_after_repeated_invalidation(self) -> None:
        self._turn("数据库用 MySQL。")
        second = self._turn("数据库用 PostgreSQL。")  # 第 1 次失效 → 重规划
        third = self._turn("数据库用 SQLite。")       # 第 2 次失效 → 回退
        types = self._types(third)
        self.assertIn("plan.fallback", types)
        self.assertTrue(self.orchestrator._plan_disabled.get("t1"))

        fourth = self._turn("数据库用 Redis。")       # 已回退：不再重规划
        records = trace_store.read_trace(fourth.trace_id)["records"]
        self.assertNotIn("plan.created", [r["type"] for r in records])
        self.assertNotIn("plan.invalidated", [r["type"] for r in records])
        plan_stage = [
            r for r in records
            if r["type"] == "stage.end" and r.get("stage") == "plan"
        ]
        self.assertTrue(plan_stage and plan_stage[0].get("plan_fallback"))

    def test_plan_created_twice_before_fallback(self) -> None:
        first = self._turn("数据库用 MySQL。")
        second = self._turn("数据库用 PostgreSQL。")
        created = self._types(first).count("plan.created") + self._types(second).count(
            "plan.created"
        )
        self.assertEqual(created, 2)

    def test_unrelated_turn_keeps_plan(self) -> None:
        first = self._turn("数据库用 MySQL。")
        second = self._turn("今天天气不错。")
        self.assertNotIn("plan.invalidated", self._types(second))
        self.assertNotIn("plan.fallback", self._types(second))


if __name__ == "__main__":
    unittest.main()
