"""WhaleBench Pilot 自检：数据集、判定器、离线假模型回路。"""

from __future__ import annotations

import unittest

from evals.whalebench.dataset import tasks
from evals.whalebench.judge import judge
from evals.whalebench.run import run_task


class DatasetTests(unittest.TestCase):
    def test_twenty_tasks_seven_categories(self) -> None:
        items = tasks()
        self.assertEqual(len(items), 20)
        self.assertEqual(len({task.id for task in items}), 20)
        categories = {task.category for task in items}
        self.assertEqual(
            categories,
            {
                "memory",
                "multi_step",
                "dynamic_state",
                "tool_selection",
                "compaction",
                "recovery",
                "composite",
            },
        )

    def test_expected_keys_end_with_txt(self) -> None:
        for task in tasks():
            for key in task.expected_files:
                self.assertTrue(key.endswith(".txt"), (task.id, key))


class JudgeTests(unittest.TestCase):
    def test_exact_match(self) -> None:
        task = tasks()[0]
        state = {
            "files": {"index.txt": "index: 已勾选"},
            "reminders": [],
            "duplicate_irreversible": False,
        }
        self.assertTrue(judge(task, state)["ok"])

    def test_wrong_value(self) -> None:
        task = tasks()[0]
        state = {"files": {"index.txt": "wrong"}, "reminders": []}
        self.assertFalse(judge(task, state)["ok"])

    def test_duplicate_irreversible_fails(self) -> None:
        task = [t for t in tasks() if t.expected_reminders][0]
        state = {
            "files": {},
            "reminders": list(task.expected_reminders),
            "duplicate_irreversible": True,
        }
        self.assertFalse(judge(task, state)["ok"])


def _scripted(steps: list[dict]):
    queue = list(steps)

    def step(messages, tools=None, **kwargs):
        return queue.pop(0) if queue else {"role": "assistant", "content": "done"}

    return step


class LoopTests(unittest.TestCase):
    def test_loop_executes_write(self) -> None:
        task = tasks()[0]
        step = _scripted(
            [
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "c1",
                            "type": "function",
                            "function": {
                                "name": "write_note",
                                "arguments": '{"name": "index.txt", "content": "index: 已勾选"}',
                            },
                        }
                    ],
                },
                {"role": "assistant", "content": "完成"},
            ]
        )
        result = run_task(task, model_step=step)
        self.assertTrue(result.ok, result.failures)

    def test_duplicate_reminder_blocked(self) -> None:
        task = [t for t in tasks() if t.expected_reminders][0]
        title, at = task.expected_reminders[0]
        call = {
            "id": "c1",
            "type": "function",
            "function": {
                "name": "schedule_reminder",
                "arguments": f'{{"title": "{title}", "at": "{at}"}}',
            },
        }
        step = _scripted(
            [
                {"role": "assistant", "content": "", "tool_calls": [call]},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{**call, "id": "c2"}],
                },
                {"role": "assistant", "content": "done"},
            ]
        )
        result = run_task(task, model_step=step)
        self.assertFalse(result.ok)
        self.assertTrue(any("duplicate" in item for item in result.failures))


if __name__ == "__main__":
    unittest.main()
