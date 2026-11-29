"""离线重判：有 outputs 才能重判；旧结果必须明确报错。"""

from __future__ import annotations

import unittest

from evals.whalebench.rejudge import rejudge_rows


class RejudgeTests(unittest.TestCase):
    def test_dual_verdict_from_outputs(self) -> None:
        rows = [
            {"id": "nl_final", "outputs": {"files": {"out.txt": "数据库: pg-final"}, "reminders": []}},
            {"id": "nl_approved", "outputs": {"files": {"chosen.txt": "方案: B"}, "reminders": []}},
        ]
        result = rejudge_rows(rows)
        self.assertEqual(result["n"], 2)
        self.assertEqual(result["lenient"], 2)
        self.assertEqual(result["strict"], 0)

    def test_strict_when_exact(self) -> None:
        rows = [{"id": "nl_final", "outputs": {"files": {"out.txt": "pg-final"}, "reminders": []}}]
        result = rejudge_rows(rows)
        self.assertEqual(result["strict"], 1)
        self.assertEqual(result["lenient"], 1)

    def test_missing_outputs_raises(self) -> None:
        with self.assertRaises(ValueError):
            rejudge_rows([{"id": "test_mem_0"}])

    def test_unknown_task_marked(self) -> None:
        rows = [{"id": "nope", "outputs": {"files": {}, "reminders": []}}]
        result = rejudge_rows(rows)
        self.assertEqual(result["rows"][0]["task"], "unknown")


if __name__ == "__main__":
    unittest.main()
