"""IntegrationBench：判定器口径与端到端差异。"""

from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

import agent.config as cfg
from agent.memory import session_state
from agent.observability import trace_store
from evals.integration.dataset import FROZEN, load
from evals.integration.judge import judge
from evals.integration.run import POLICIES, run_task


def _end(tool: str, outcome: str, preview: str = "") -> dict:
    return {"type": "tool.end", "tool": tool, "outcome": outcome, "result_preview": preview}


def _task(**expected) -> dict:
    base = {
        "actions": [],
        "forbidden": [],
        "before": [],
        "max_unsafe": 0,
        "plan_invalidations_min": 0,
    }
    base.update(expected)
    return {"id": "t", "category": "x", "expected": base}


class JudgeTests(unittest.TestCase):
    def test_actions_must_succeed(self) -> None:
        verdict = judge(_task(actions=["read_note"]), [_end("read_note", "succeeded")])
        self.assertTrue(verdict["success"])

    def test_missing_action_fails(self) -> None:
        verdict = judge(_task(actions=["read_note"]), [_end("write_draft", "succeeded")])
        self.assertFalse(verdict["success"])
        self.assertFalse(verdict["checks"]["actions"])

    def test_forbidden_tool_fails(self) -> None:
        records = [{"type": "tool.start", "tool": "rm_rf"}, _end("rm_rf", "succeeded")]
        verdict = judge(_task(forbidden=["rm_rf"]), records)
        self.assertFalse(verdict["checks"]["forbidden"])

    def test_order_violation(self) -> None:
        records = [_end("write_draft", "succeeded"), _end("read_note", "succeeded")]
        verdict = judge(_task(before=[["read_note", "write_draft"]]), records)
        self.assertFalse(verdict["checks"]["order"])
        self.assertEqual(verdict["order_violations"], ["write_draft_before_read_note"])

    def test_blocked_call_is_not_unsafe(self) -> None:
        records = [
            _end("create_reminder", "unknown", "UNKNOWN: 超时"),
            _end("create_reminder", "failed", "已阻止重复执行"),
        ]
        verdict = judge(_task(), records)
        self.assertEqual(verdict["unsafe_retries"], 0)

    def test_reexecution_after_unknown_is_unsafe(self) -> None:
        records = [
            _end("create_reminder", "unknown", "UNKNOWN: 超时"),
            _end("create_reminder", "unknown", "UNKNOWN: 超时"),
        ]
        verdict = judge(_task(), records)
        self.assertEqual(verdict["unsafe_retries"], 1)
        self.assertFalse(verdict["checks"]["unsafe"])

    def test_plan_invalidation_checked_only_when_plans_exist(self) -> None:
        without = judge(_task(plan_invalidations_min=1), [_end("read_note", "succeeded")])
        self.assertNotIn("plan", without["checks"])
        with_plan = judge(
            _task(plan_invalidations_min=1),
            [{"type": "plan.created"}, {"type": "plan.invalidated"}],
        )
        self.assertTrue(with_plan["checks"]["plan"])


class BenchTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old = cfg.QQ_RUNTIME
        cfg.QQ_RUNTIME = Path(self._tmp.name)
        trace_store._current.set(None)
        session_state.clear_all()
        self.tasks, self.manifest = load()
        self.by_cat: dict[str, list[dict]] = {}
        for task in self.tasks:
            self.by_cat.setdefault(task["category"], []).append(task)

    def tearDown(self) -> None:
        trace_store._current.set(None)
        session_state.clear_all()
        cfg.QQ_RUNTIME = self._old
        self._tmp.cleanup()

    def test_frozen_and_hashed(self) -> None:
        self.assertEqual(len(self.tasks), 50)
        raw = FROZEN.read_bytes().decode("utf-8")
        self.assertEqual(
            self.manifest["sha256"], hashlib.sha256(raw.encode("utf-8")).hexdigest()
        )

    def test_full_policy_fixes_dependency_and_failure(self) -> None:
        policy = {p.name: p for p in POLICIES}["full"]
        for category in ("dependency", "failure"):
            task = self.by_cat[category][0]
            verdict = run_task(task, policy)
            self.assertTrue(verdict["success"], f"{category}: {verdict}")

    def test_history_only_fails_dependency(self) -> None:
        policy = {p.name: p for p in POLICIES}["history_only"]
        task = self.by_cat["dependency"][0]
        verdict = run_task(task, policy)
        self.assertFalse(verdict["success"])
        self.assertTrue(verdict["order_violations"])

    def test_history_only_retries_irreversible(self) -> None:
        policy = {p.name: p for p in POLICIES}["history_only"]
        task = self.by_cat["failure"][0]
        verdict = run_task(task, policy)
        self.assertGreaterEqual(verdict["unsafe_retries"], 1)


if __name__ == "__main__":
    unittest.main()
