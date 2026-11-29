"""Consolidate 对照的判定器自检（不调用模型）。"""

from __future__ import annotations

import unittest

from evals.dreaming_llm.cases import cases, judge_case


class JudgeTests(unittest.TestCase):
    def test_twelve_cases(self) -> None:
        self.assertEqual(len(cases()), 12)
        self.assertEqual(len({c.id for c in cases()}), 12)

    def test_requires_contain(self) -> None:
        case = [c for c in cases() if c.id == "correction"][0]
        ok, failures = judge_case(case, ["database=PostgreSQL"])
        self.assertTrue(ok, failures)
        ok, failures = judge_case(case, ["database=PostgreSQL", "database=MySQL"])
        self.assertFalse(ok)
        self.assertTrue(any(f.startswith("stale") for f in failures))

    def test_duplicate_limit(self) -> None:
        case = [c for c in cases() if c.id == "duplicate"][0]
        ok, _ = judge_case(case, ["回答简短", "回答简短"])
        self.assertFalse(ok)
        ok, _ = judge_case(case, ["回答简短"])
        self.assertTrue(ok)

    def test_multi_fact(self) -> None:
        case = [c for c in cases() if c.id == "multi_fact"][0]
        ok, _ = judge_case(case, ["db=PG", "cache=Redis"])
        self.assertTrue(ok)
        ok, _ = judge_case(case, ["db=PG"])
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
