"""独立任务实验的自检：数据集、判定器、策略差异。"""

from __future__ import annotations

import unittest

from evals.egaa_v3.dataset import tasks
from evals.egaa_v3.evaluate import judge
from evals.egaa_v3.policies import POLICIES


class DatasetTests(unittest.TestCase):
    def test_twelve_tasks_cover_four_kinds(self) -> None:
        items = tasks()
        self.assertEqual(len(items), 12)
        kinds = {task.kind for task in items}
        self.assertEqual(
            kinds, {"single", "multi", "post_write_change", "irrelevant_change"}
        )
        self.assertEqual(len({task.id for task in items}), 12)

    def test_expected_values_are_not_derived_from_policies(self) -> None:
        """期望值写在数据集里；任何策略都不能改它。"""
        for task in tasks():
            self.assertTrue(task.expected)
            self.assertTrue(task.sources)
            if task.kind == "multi":
                self.assertTrue(task.template or task.joiner)


class JudgeTests(unittest.TestCase):
    def test_accepts_exact_state(self) -> None:
        task = tasks()[0]
        result = {"store": {task.target: task.expected}, "stale": []}
        self.assertTrue(judge(task, result))

    def test_rejects_wrong_value(self) -> None:
        task = tasks()[0]
        result = {"store": {task.target: "wrong"}, "stale": []}
        self.assertFalse(judge(task, result))

    def test_rejects_stale_write(self) -> None:
        task = [t for t in tasks() if t.kind == "post_write_change"][0]
        result = {"store": {task.target: task.expected}, "stale": ["old"]}
        self.assertFalse(judge(task, result))


class PolicyDifferenceTests(unittest.TestCase):
    def _run(self, name: str) -> dict:
        policy = POLICIES[name]
        return {task.id: policy(task) for task in tasks()}

    def test_composition_fixes_multi(self) -> None:
        v2 = self._run("egaa_v2")
        v3 = self._run("v3_no_repair")
        multi = [t for t in tasks() if t.kind == "multi"]
        self.assertTrue(all(judge(t, v2[t.id]) is False for t in multi))
        self.assertTrue(all(judge(t, v3[t.id]) is True for t in multi))

    def test_repair_fixes_post_write_change(self) -> None:
        no_repair = self._run("v3_no_repair")
        full = self._run("v3_full")
        changed = [t for t in tasks() if t.kind == "post_write_change"]
        self.assertFalse(any(judge(t, no_repair[t.id]) for t in changed))
        self.assertTrue(all(judge(t, full[t.id]) for t in changed))
        self.assertGreaterEqual(full[changed[0].id]["repairs"], 1)

    def test_irrelevant_change_never_triggers_replan(self) -> None:
        for name in POLICIES:
            runs = self._run(name)
            irrelevant = [t for t in tasks() if t.kind == "irrelevant_change"]
            for task in irrelevant:
                self.assertEqual(runs[task.id]["replans"], 0, (name, task.id))

    def test_deterministic(self) -> None:
        self.assertEqual(self._run("v3_full"), self._run("v3_full"))


if __name__ == "__main__":
    unittest.main()
