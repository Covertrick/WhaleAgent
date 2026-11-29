"""Phase F 每日指标采集器自检。"""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from agent.observability.daily_report import collect_day


def _iso() -> str:
    return datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc).isoformat()


class DailyReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "harness" / "runs").mkdir(parents=True)
        (self.root / "harness" / "traces").mkdir(parents=True)
        run = {
            "run_id": "run_1",
            "channel": "qq",
            "user_id": "u1",
            "status": "succeeded",
            "created_at": _iso(),
            "intents": [{"intent_id": "i1", "status": "unknown"}],
        }
        (self.root / "harness" / "runs" / "run_1.json").write_text(
            json.dumps(run), encoding="utf-8"
        )
        records = [
            {"type": "run.finish", "total_usage": {"total_tokens": 120}},
            {"type": "plan.invalidated", "reason": "fact_changed:x"},
            {"type": "tool.end", "outcome": "succeeded"},
        ]
        (self.root / "harness" / "traces" / "run_1.jsonl").write_text(
            "\n".join(json.dumps(r) for r in records), encoding="utf-8"
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_collects_day(self) -> None:
        data = collect_day(date(2026, 11, 29), root=self.root)
        self.assertEqual(data["runs"]["total"], 1)
        self.assertEqual(data["runs"]["succeeded"], 1)
        self.assertEqual(data["runs"]["by_kind"]["production"]["runs"], 1)
        self.assertEqual(data["intents"]["unknown"], 1)
        self.assertEqual(data["plan"]["invalidations"], 1)
        self.assertEqual(data["plan"]["tokens"], 120)

    def test_other_day_is_empty(self) -> None:
        data = collect_day(date(2026, 11, 28), root=self.root)
        self.assertEqual(data["runs"]["total"], 0)
        self.assertIsNone(data["runs"]["success_rate"])

    def test_unrecorded_fields_are_null(self) -> None:
        data = collect_day(date(2026, 11, 29), root=self.root)
        for key in ("retrieval_errors", "unnecessary_model_calls"):
            self.assertFalse(data[key]["recorded"])
            self.assertIsNone(data[key]["value"])
            self.assertIn("reason", data[key])

    def test_memory_section_present(self) -> None:
        data = collect_day(date(2026, 11, 29), root=self.root)
        self.assertIn("corrections", data["memory"])
        self.assertEqual(data["memory"]["source"], "dreaming.db notes/dreams 当日更新")


if __name__ == "__main__":
    unittest.main()
