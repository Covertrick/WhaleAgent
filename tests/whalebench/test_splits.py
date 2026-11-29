"""WhaleBench 三分冻结与生成质量自检。"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from evals.whalebench.build_splits import FROZEN, load_split, verify_frozen


class SplitTests(unittest.TestCase):
    def test_total_is_300(self) -> None:
        counts = {
            name: len(load_split(name))
            for name in ("pilot_v1", "dev_v1", "test_v1", "hard_v1", "hard2_v1")
        }
        self.assertEqual(
            counts,
            {
                "pilot_v1": 20,
                "dev_v1": 100,
                "test_v1": 180,
                "hard_v1": 40,
                "hard2_v1": 24,
            },
        )
        self.assertEqual(sum(counts.values()), 364)

    def test_ids_are_disjoint(self) -> None:
        sets = [
            {t.id for t in load_split(n)}
            for n in ("pilot_v1", "dev_v1", "test_v1", "hard_v1", "hard2_v1")
        ]
        union = set().union(*sets)
        self.assertEqual(len(union), 364)

    def test_frozen_hashes_match(self) -> None:
        report = verify_frozen()
        self.assertEqual(report, {"dev_v1": "ok", "pilot_v1": "ok", "test_v1": "ok", "hard_v1": "ok", "hard2_v1": "ok"})

    def test_test_split_has_manifest(self) -> None:
        self.assertTrue((FROZEN / "test_v1.sha256").is_file())
        digest = (FROZEN / "test_v1.sha256").read_text(encoding="utf-8").strip()
        self.assertEqual(len(digest), 64)

    def test_loaded_tasks_are_runnable(self) -> None:
        for task in load_split("dev_v1")[:5]:
            self.assertTrue(task.goal)
            self.assertTrue(task.files)
            for key in task.expected_files:
                self.assertTrue(key.endswith(".txt"))
            for pair in task.expected_reminders:
                self.assertEqual(len(pair), 2)

    def test_json_is_readable_and_stable(self) -> None:
        raw = json.loads((FROZEN / "test_v1.json").read_text(encoding="utf-8"))
        self.assertEqual(len(raw), 180)
        self.assertTrue(all(row["id"].startswith("test_") for row in raw))


if __name__ == "__main__":
    unittest.main()
