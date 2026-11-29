"""Go/No-Go 记录必须覆盖 A–F，且不得把阻塞写成 PASS。"""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "release" / "go-no-go.md"


class GoNoGoTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = DOC.read_text(encoding="utf-8")

    def test_all_phases_present(self) -> None:
        for phase in ("Phase A", "Phase B", "Phase C", "Phase D", "Phase E", "Phase F"):
            self.assertIn(phase, self.text, phase)

    def test_each_phase_has_decision(self) -> None:
        self.assertEqual(self.text.count("**决策："), 6)

    def test_a_and_f_are_no_go(self) -> None:
        self.assertIn("**决策：No-Go（RC Gate 未过）**", self.text)
        self.assertIn("**决策：No-Go（未执行）**", self.text)

    def test_blocked_not_claimed_pass(self) -> None:
        self.assertIn("v1.0 **未达成**", self.text)
        self.assertIn("RC tag 不创建", self.text)
        # 不允许出现「7 项 BLOCKED」被写成全 PASS 的句子
        self.assertNotIn("7 项 PASS", self.text)
        self.assertNotIn("全部 PASS", self.text)

    def test_paired_numbers_current(self) -> None:
        self.assertIn("174/180", self.text)
        self.assertIn("0.031", self.text)
        self.assertNotIn("p=0.5", self.text)

    def test_blocked_count_matches_status(self) -> None:
        status = (ROOT / "docs" / "release" / "v1.0-status.md").read_text(encoding="utf-8")
        self.assertIn("7 BLOCKED", status)
        self.assertIn("7 个 BLOCKED", self.text)


if __name__ == "__main__":
    unittest.main()
