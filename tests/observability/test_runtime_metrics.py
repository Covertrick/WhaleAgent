"""Runtime Metrics：分位数、比率、未采集指标不得伪装成 0。"""

from __future__ import annotations

import unittest

from agent.observability.runtime_metrics import compute_metrics, percentile


def _trace(run_id: str, status: str, records: list[dict]) -> dict:
    return {"run_id": run_id, "status": status, "records": records}


class PercentileTests(unittest.TestCase):
    def test_nearest_rank(self) -> None:
        values = [10, 20, 30, 40, 50]
        self.assertEqual(percentile(values, 50), 30)
        self.assertEqual(percentile(values, 99), 50)
        self.assertIsNone(percentile([], 50))


class MetricsTests(unittest.TestCase):
    def test_rates_and_latencies(self) -> None:
        traces = [
            _trace(
                "r1",
                "succeeded",
                [
                    {"type": "model.step", "latency_ms": 100},
                    {"type": "tool.end", "outcome": "succeeded", "latency_ms": 20},
                    {"type": "stage.end", "stage": "plan", "duration_ms": 5},
                    {"type": "plan.invalidated", "reason": "fact_changed:x"},
                    {
                        "type": "run.finish",
                        "total_usage": {"total_tokens": 300},
                    },
                ],
            ),
            _trace(
                "r2",
                "failed",
                [
                    {"type": "model.step", "latency_ms": 300},
                    {"type": "tool.end", "outcome": "failed", "latency_ms": 40},
                    {"type": "stage.end", "stage": "plan", "duration_ms": 15},
                    {"type": "run.finish", "total_usage": {"total_tokens": 100}},
                ],
            ),
        ]
        intents = [
            {"status": "unknown", "recovery": "ask_user"},
            {"status": "succeeded", "recovery": ""},
        ]
        m = compute_metrics(traces, intent_rows=intents)["metrics"]
        self.assertAlmostEqual(m["run_success_rate"]["value"], 0.5)
        self.assertAlmostEqual(m["tool_success_rate"]["value"], 0.5)
        self.assertAlmostEqual(m["unknown_intent_rate"]["value"], 0.5)
        self.assertAlmostEqual(m["recovery_coverage"]["value"], 1.0)
        self.assertAlmostEqual(m["stale_plan_rate"]["value"], 0.5)
        self.assertEqual(m["model_latency_ms"]["p50"], 100)
        self.assertEqual(m["model_latency_ms"]["p99"], 300)
        self.assertEqual(m["model_latency_ms"]["samples"], 2)
        self.assertEqual(m["stage_plan_ms"]["samples"], 2)
        self.assertEqual(m["total_tokens"]["value"], 400)

    def test_empty_window_marks_unrecorded(self) -> None:
        m = compute_metrics([], intent_rows=[])["metrics"]
        self.assertFalse(m["run_success_rate"]["recorded"])
        self.assertIsNone(m["run_success_rate"]["value"])
        self.assertFalse(m["model_latency_ms"]["recorded"])

    def test_uninstrumented_metrics_are_null_not_zero(self) -> None:
        m = compute_metrics([], intent_rows=[])["metrics"]
        for key in ("sqlite_lock_waits", "sse_disconnects"):
            self.assertFalse(m[key]["recorded"])
            self.assertIsNone(m[key]["value"])
            self.assertIn("reason", m[key])

    def test_sources_are_labelled(self) -> None:
        m = compute_metrics([], intent_rows=[])["metrics"]
        self.assertIn("run.finish.status", m["run_success_rate"]["source"])
        self.assertIn("model.step.latency_ms", m["model_latency_ms"]["source"])

    def test_zero_denominator_is_null(self) -> None:
        m = compute_metrics([{"run_id": "r", "status": "", "records": []}])["metrics"]
        self.assertIsNone(m["run_success_rate"]["value"])

    def test_scripted_model_steps_are_counted(self) -> None:
        traces = [
            _trace(
                "r1",
                "succeeded",
                [{"type": "model.step", "latency_ms": 0, "llm_calls": 0}],
            )
        ]
        m = compute_metrics(traces)["metrics"]
        self.assertEqual(m["scripted_model_steps"]["value"], 1)
        self.assertEqual(m["scripted_model_steps"]["samples"], 1)


if __name__ == "__main__":
    unittest.main()
