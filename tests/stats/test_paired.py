"""配对统计工具自检（合成数据，不调模型）。"""

from __future__ import annotations

import unittest

from evals.stats.paired import paired


def _ids(n: int) -> list[str]:
    return [f"t{i}" for i in range(n)]


class PairedTests(unittest.TestCase):
    def test_identical_systems(self) -> None:
        a = {i: True for i in _ids(20)}
        result = paired(a, dict(a))
        self.assertEqual(result["diff"], 0.0)
        self.assertEqual(result["mcnemar_p"], 1.0)
        self.assertTrue(result["ci95"][0] <= 0 <= result["ci95"][1])

    def test_b_better(self) -> None:
        a = {i: (int(i[1:]) % 2 == 0) for i in _ids(40)}
        b = {i: True for i in _ids(40)}
        result = paired(a, b)
        self.assertAlmostEqual(result["diff"], 0.5)
        self.assertEqual(result["discordant_b_only"], 20)
        self.assertEqual(result["discordant_a_only"], 0)
        self.assertLess(result["mcnemar_p"], 0.01)
        self.assertGreater(result["ci95"][0], 0.25)

    def test_overlap_only(self) -> None:
        a = {"x": True, "y": False}
        b = {"y": True, "z": False}
        result = paired(a, b)
        self.assertEqual(result["n"], 1)
        self.assertEqual(result["diff"], 1.0)

    def test_no_overlap_raises(self) -> None:
        with self.assertRaises(ValueError):
            paired({"a": True}, {"b": True})


if __name__ == "__main__":
    unittest.main()
