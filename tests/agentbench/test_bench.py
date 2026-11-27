"""AgentBench：冻结完整性、指标口径、策略对照。"""

from __future__ import annotations

import hashlib
import unittest

from evals.agentbench.dataset import FROZEN, load
from evals.agentbench.metrics import score_task
from evals.agentbench.policies import (
    FullHistoryPolicy,
    StateEnginePolicy,
    StructuredMemoryPolicy,
)


def _run(factory, task: dict) -> dict:
    policy = factory()
    for index, text in enumerate(task["turns"], start=1):
        policy.observe(text, index)
    return policy.answer(task["question"], len(task["turns"]) + 1)


class FrozenDatasetTests(unittest.TestCase):
    def test_frozen_and_hashed(self) -> None:
        tasks, manifest = load()
        self.assertEqual(len(tasks), 60)
        raw = FROZEN.read_bytes().decode("utf-8")
        self.assertEqual(manifest["sha256"], hashlib.sha256(raw.encode("utf-8")).hexdigest())

    def test_six_categories_ten_each(self) -> None:
        tasks, manifest = load()
        counts: dict[str, int] = {}
        for task in tasks:
            counts[task["category"]] = counts.get(task["category"], 0) + 1
        self.assertEqual(set(counts), set(manifest["categories"]))
        self.assertTrue(all(value == 10 for value in counts.values()))

    def test_expected_shape(self) -> None:
        tasks, _ = load()
        for task in tasks:
            self.assertTrue(task["turns"])
            self.assertTrue(task["expected"]["facts"])


class MetricTests(unittest.TestCase):
    def _task(self) -> dict:
        return {
            "id": "T",
            "category": "scope",
            "expected": {
                "facts": {"database@production": "PostgreSQL", "database@test": "SQLite"},
                "constraints": [["database", "MySQL", -1]],
                "stale_values": ["SQLite"],
            },
        }

    def test_perfect_answer(self) -> None:
        answer = {
            "facts": {"database@production": "PostgreSQL", "database@test": "SQLite"},
            "constraints": [("database", "MySQL", -1)],
            "context_tokens": 10,
        }
        row = score_task(self._task(), answer)
        self.assertEqual(row["fact_accuracy"], 1.0)
        self.assertEqual(row["constraint_satisfaction"], 1.0)
        # SQLite 在新状态里以 test 作用域合法存在，不算陈旧泄漏
        self.assertEqual(row["conflict_resolution"], 1.0)
        self.assertEqual(row["task_completion"], 1.0)

    def test_missing_fact(self) -> None:
        answer = {
            "facts": {"database@production": "PostgreSQL"},
            "constraints": [("database", "MySQL", -1)],
            "context_tokens": 5,
        }
        row = score_task(self._task(), answer)
        self.assertEqual(row["fact_accuracy"], 0.5)
        self.assertEqual(row["task_completion"], 0.0)

    def test_stale_leak_when_value_is_gone(self) -> None:
        task = {
            "id": "U",
            "category": "update",
            "expected": {
                "facts": {"database@default": "PostgreSQL"},
                "constraints": [],
                "stale_values": ["SQLite"],
            },
        }
        answer = {"facts": {"database@default": "SQLite"}, "constraints": [], "context_tokens": 3}
        row = score_task(task, answer)
        self.assertEqual(row["conflict_resolution"], 0.0)
        self.assertEqual(row["fact_accuracy"], 0.0)

    def test_extra_fact_hurts_precision(self) -> None:
        task = {
            "id": "A",
            "category": "add",
            "expected": {
                "facts": {"database@default": "SQLite"},
                "constraints": [],
                "stale_values": [],
            },
        }
        answer = {
            "facts": {"database@default": "SQLite", "cache@default": "Redis"},
            "constraints": [],
            "context_tokens": 3,
        }
        row = score_task(task, answer)
        self.assertEqual(row["memory_precision"], 0.5)
        self.assertEqual(row["task_completion"], 1.0)


class PolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        tasks, _ = load()
        self.scope_tasks = [task for task in tasks if task["category"] == "scope"]
        self.update_tasks = [task for task in tasks if task["category"] == "update"]

    def test_state_engine_solves_scope_tasks(self) -> None:
        for task in self.scope_tasks:
            row = score_task(task, _run(StateEnginePolicy, task))
            self.assertEqual(row["task_completion"], 1.0, task["id"])

    def test_structured_fails_scope_tasks(self) -> None:
        completed = [
            score_task(task, _run(StructuredMemoryPolicy, task))["task_completion"]
            for task in self.scope_tasks
        ]
        self.assertEqual(sum(completed), 0.0)

    def test_full_history_misses_updates(self) -> None:
        # 全量历史 + 「最后一次提到即生效」在作用域类任务上会掉分
        completed = [
            score_task(task, _run(FullHistoryPolicy, task))["task_completion"]
            for task in self.scope_tasks
        ]
        self.assertLess(sum(completed), len(completed))

    def test_state_engine_handles_updates(self) -> None:
        for task in self.update_tasks:
            row = score_task(task, _run(StateEnginePolicy, task))
            self.assertEqual(row["task_completion"], 1.0, task["id"])


if __name__ == "__main__":
    unittest.main()
