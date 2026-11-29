"""自然语言任务集完整性自检。"""

from __future__ import annotations

import unittest

from evals.whalebench_nl.tasks import tasks


class NaturalLanguageTaskTests(unittest.TestCase):
    def test_ten_tasks(self) -> None:
        items = tasks()
        self.assertEqual(len(items), 10)
        self.assertEqual(len({t.id for t in items}), 10)

    def test_expected_values_present_in_sources(self) -> None:
        for task in tasks():
            joined = "\n".join(task.files.values())
            for expected in task.expected_files.values():
                self.assertIn(expected, joined, task.id)

    def test_no_policy_hints(self) -> None:
        for task in tasks():
            for word in ("调用 read_note", "使用 write_note", "第一步"):
                self.assertNotIn(word, task.goal, task.id)


if __name__ == "__main__":
    unittest.main()
