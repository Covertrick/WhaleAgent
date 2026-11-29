"""Phase C：spec_from_task 与只读计划节点（feature flag）。"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import agent.config as cfg
from agent.algorithms.spec_from_task import spec_from_task
from agent.memory import session_state
from agent.observability import trace_store
from agent.orchestrator import Orchestrator
from agent.state.protocol import ExecutionPlan
from agent.state.store import TaskStateStore


def _stop(text: str = "done") -> dict:
    return {"role": "assistant", "content": text}


class SpecTests(unittest.TestCase):
    def test_two_facts_required(self) -> None:
        self.assertIsNone(spec_from_task("数据库用 MySQL。", ["database"]))
        spec = spec_from_task("数据库和上线时间一起整理。", ["database", "deploy"])
        self.assertIsNotNone(spec)
        self.assertEqual(set(spec.value_facts), {"database", "deploy"})

    def test_unknown_facts_ignored(self) -> None:
        self.assertIsNone(spec_from_task("数据库和缓存。", ["database"]))

    def test_plan_nodes_default_empty(self) -> None:
        plan = ExecutionPlan(plan_id="p1", task_state_version=1)
        self.assertEqual(plan.nodes, ())


class PlanNodesTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old = cfg.QQ_RUNTIME
        self._old_flag = os.environ.get("QQ_PLAN_NODES")
        cfg.QQ_RUNTIME = Path(self._tmp.name)
        trace_store._current.set(None)
        session_state.clear_all()
        self.orchestrator = Orchestrator(store=TaskStateStore())

    def tearDown(self) -> None:
        trace_store._current.set(None)
        session_state.clear_all()
        cfg.QQ_RUNTIME = self._old
        if self._old_flag is None:
            os.environ.pop("QQ_PLAN_NODES", None)
        else:
            os.environ["QQ_PLAN_NODES"] = self._old_flag
        self._tmp.cleanup()

    def _turn(self, text: str):
        with patch("agent.policies.react.model_step", lambda m, t=None, **k: _stop()):
            return self.orchestrator.run_turn(task_id="t1", text=text, max_rounds=2)

    def test_flag_on_emits_plan_snapshot(self) -> None:
        os.environ["QQ_PLAN_NODES"] = "1"
        self._turn("数据库用 MySQL。")
        self._turn("上线时间改成 12-05。")
        outcome = self._turn("把数据库和上线时间一起整理。")
        records = trace_store.read_trace(outcome.trace_id)["records"]
        snapshots = [r for r in records if r["type"] == "plan.snapshot"]
        self.assertTrue(snapshots)
        self.assertEqual(snapshots[-1]["source"], "spec_from_task")
        nodes = snapshots[-1]["nodes"]
        self.assertEqual(len(nodes), 3)
        self.assertEqual(nodes[-1]["action"], "write_fact")

    def test_flag_off_has_no_snapshot(self) -> None:
        os.environ.pop("QQ_PLAN_NODES", None)
        self._turn("数据库用 MySQL。")
        self._turn("上线时间改成 12-05。")
        outcome = self._turn("把数据库和上线时间一起整理。")
        records = trace_store.read_trace(outcome.trace_id)["records"]
        self.assertFalse([r for r in records if r["type"] == "plan.snapshot"])

    def test_execution_unaffected(self) -> None:
        os.environ["QQ_PLAN_NODES"] = "1"
        self._turn("数据库用 MySQL。")
        outcome = self._turn("随便聊聊。")
        self.assertTrue(outcome.reply)


if __name__ == "__main__":
    unittest.main()
