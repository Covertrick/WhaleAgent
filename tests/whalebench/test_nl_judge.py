"""宽松诊断判定：只回答「值选对没」，不回答「格式对不对」。"""

from __future__ import annotations

import unittest

from evals.whalebench_nl.normalize import judge_lenient, normalize
from evals.whalebench_nl.tasks import tasks


class LenientJudgeTests(unittest.TestCase):
    def _task(self, task_id: str):
        return next(t for t in tasks() if t.id == task_id)

    def test_label_prefix_still_passes(self) -> None:
        task = self._task("nl_final")
        verdict = judge_lenient(task, {"files": {"out.txt": "数据库: pg-final"}, "reminders": []})
        self.assertTrue(verdict["ok"], verdict)

    def test_wrong_value_still_fails(self) -> None:
        task = self._task("nl_final")
        verdict = judge_lenient(task, {"files": {"out.txt": "数据库: pg-draft"}, "reminders": []})
        self.assertFalse(verdict["ok"])

    def test_missing_file_fails(self) -> None:
        task = self._task("nl_approved")
        verdict = judge_lenient(task, {"files": {}, "reminders": []})
        self.assertFalse(verdict["ok"])

    def test_normalize_strips_label(self) -> None:
        self.assertEqual(normalize("数据库: pg-final"), "pg-final")
        self.assertEqual(normalize("（来源: new.md）qq-new"), "（来源: new.md）qq-new")


if __name__ == "__main__":
    unittest.main()
