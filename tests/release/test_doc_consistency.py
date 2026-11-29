"""文档数字必须与结果文件一致，防止文档漂移。"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "evals" / "whalebench" / "results"
DOCS = ROOT / "docs"


def _read(name: str) -> str:
    return (DOCS / name).read_text(encoding="utf-8")


def _summary(name: str) -> tuple[int, int]:
    data = json.loads((RESULTS / name).read_text(encoding="utf-8"))
    return int(data["passed"]), int(data["tasks"])


class BenchNumbersTests(unittest.TestCase):
    def test_flash_test_180(self) -> None:
        passed, tasks = _summary("test_deepseek-flash_180.json")
        self.assertEqual((passed, tasks), (180, 180))
        self.assertIn("180/180", _read("evaluation/whalebench-splits.md"))

    def test_flash_dev_100(self) -> None:
        passed, tasks = _summary("dev_deepseek-flash_100.json")
        self.assertEqual((passed, tasks), (100, 100))
        self.assertIn("100/100", _read("evaluation/whalebench-splits.md"))

    def test_chat_180_total(self) -> None:
        a = _summary("test_deepseek-chat_60.json")
        b = _summary("test_deepseek-chat_60_60.json")
        c = _summary("test_deepseek-chat_60_120.json")
        self.assertEqual((a, b, c), ((58, 60), (60, 60), (56, 60)))
        text = _read("evaluation/whalebench-splits.md")
        self.assertIn("174/180", text)
        self.assertIn("58/60", text)
        self.assertIn("56/60", text)

    def test_hard_numbers(self) -> None:
        self.assertEqual(_summary("hard_deepseek-flash_40.json"), (40, 40))
        self.assertEqual(_summary("hard2_deepseek-flash_24.json"), (24, 24))
        self.assertEqual(_summary("hard2_deepseek-chat_24.json"), (22, 24))
        text = _read("evaluation/whalebench-hard.md")
        self.assertIn("22/24", text)


class OtherNumbersTests(unittest.TestCase):
    def test_paired_doc_numbers(self) -> None:
        text = _read("evaluation/paired-stats.md")
        for needle in ("180", "96.7%", "3.33 pp", "0.031"):
            self.assertIn(needle, text)

    def test_injection_heldout(self) -> None:
        text = _read("evaluation/injection-redteam.md")
        self.assertIn("留出集2（5，未调参）", text)

    def test_rc_gate_matrix_still_7_blocked(self) -> None:
        text = _read("release/v0.9.0-rc.1.md")
        self.assertGreaterEqual(text.count("**BLOCKED**"), 7)


if __name__ == "__main__":
    unittest.main()
