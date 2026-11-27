"""S4：计划依赖状态版本，事实变化后必须失效并重规划。"""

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

TOOLS: list[dict] = []


def _stop(text: str = "done") -> dict:
    return {"role": "assistant", "content": text}


class PlanLifecycleTests(unittest.TestCase):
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

    def _turn(self, text: str) -> object:
        with patch("agent.policies.react.model_step", lambda m, t=None, **k: _stop()):
            return self.orchestrator.run_turn(
                task_id="t1", text=text, tools=TOOLS, handlers={}, max_rounds=2
            )

    def _records(self, outcome) -> list[dict]:
        return trace_store.read_trace(outcome.trace_id)["records"]

    def test_first_turn_creates_plan_with_dependencies(self) -> None:
        outcome = self._turn("数据库用 SQLite。")
        created = [r for r in self._records(outcome) if r["type"] == "plan.created"]
        self.assertEqual(len(created), 1)
        self.assertGreaterEqual(created[0]["dependencies"], 1)
        self.assertEqual(created[0]["cause"], "initial")
        self.assertIn("plan_id", created[0])

    def test_fact_change_invalidates_plan_and_replans(self) -> None:
        first = self._turn("数据库用 SQLite。")
        first_plan = self.orchestrator._plans["t1"].plan_id

        second = self._turn("数据库改成 PostgreSQL。")
        records = self._records(second)
        invalidated = [r for r in records if r["type"] == "plan.invalidated"]
        self.assertEqual(len(invalidated), 1)
        self.assertIn("fact_changed:database@default", invalidated[0]["reason"])
        self.assertEqual(invalidated[0]["plan_id"], first_plan)

        created = [r for r in self._records(second) if r["type"] == "plan.created"]
        self.assertTrue(any(r.get("cause") == "replan" for r in created))
        self.assertNotEqual(self.orchestrator._plans["t1"].plan_id, first_plan)
        self.assertNotEqual(first.trace_id, second.trace_id)

    def test_unrelated_turn_keeps_plan(self) -> None:
        self._turn("数据库用 SQLite。")
        plan_before = self.orchestrator._plans["t1"].plan_id
        outcome = self._turn("你好")
        records = self._records(outcome)
        self.assertFalse([r for r in records if r["type"] == "plan.invalidated"])
        self.assertEqual(self.orchestrator._plans["t1"].plan_id, plan_before)

    def test_plan_records_state_version(self) -> None:
        outcome = self._turn("数据库用 SQLite。")
        created = next(r for r in self._records(outcome) if r["type"] == "plan.created")
        self.assertGreaterEqual(created["task_state_version"], 2)


if __name__ == "__main__":
    unittest.main()
