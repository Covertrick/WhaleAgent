"""Studio 只读接口：评测索引、System 自检、Playground 离线对照。"""

from __future__ import annotations

import unittest

from agent.observability import studio


class EvaluationIndexTests(unittest.TestCase):
    def test_lists_real_result_files(self) -> None:
        data = studio.list_evaluations()
        self.assertTrue(data["recorded"])
        paths = [item["path"] for item in data["items"]]
        self.assertTrue(any("whalebench" in path for path in paths))
        self.assertTrue(all(item["name"] for item in data["items"]))
        self.assertTrue(all(item.get("kind") for item in data["items"]))
        self.assertIn("whalebench", data["by_kind"])


class DoctorTests(unittest.TestCase):
    def test_doctor_shape(self) -> None:
        data = studio.system_doctor()
        self.assertTrue(data["recorded"])
        self.assertIsInstance(data["checks"], list)
        self.assertEqual(data["errors"], len(
            [c for c in data["checks"] if not c["ok"] and c["severity"] == "error"]
        ))


class PlaygroundTests(unittest.TestCase):
    def test_compare_four_policies(self) -> None:
        data = studio.playground_compare()
        self.assertEqual([row["policy"] for row in data["rows"]], [
            "react", "egaa_v2", "v3_no_repair", "v3_full",
        ])
        full = next(row for row in data["rows"] if row["policy"] == "v3_full")
        v2 = next(row for row in data["rows"] if row["policy"] == "egaa_v2")
        self.assertGreaterEqual(full["passed"], v2["passed"])
        self.assertEqual(data["kind"], "offline_simulation")
        self.assertIn("无外部副作用", data["note"])

    def test_subset_tasks(self) -> None:
        data = studio.playground_compare(task_ids=["m1"])
        self.assertEqual(data["tasks"], ["m1"])
        self.assertTrue(all(row["total"] == 1 for row in data["rows"]))

    def test_unknown_task_returns_empty_rows(self) -> None:
        data = studio.playground_compare(task_ids=["nope"])
        self.assertEqual(data["tasks"], [])
        self.assertTrue(all(row["total"] == 0 for row in data["rows"]))


if __name__ == "__main__":
    unittest.main()
