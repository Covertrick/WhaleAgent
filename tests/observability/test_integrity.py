"""完整性审计：重复序号、缺号、版本回退、悬空引用、收尾后事件。"""

from __future__ import annotations

import unittest

from agent.observability.integrity import audit_records


def _trace(*types: str, seqs: list[int] | None = None, ts: str = "2026-01-01T00:00:00+00:00") -> list[dict]:
    seq_values = seqs or list(range(1, len(types) + 1))
    return [
        {"seq": seq, "type": kind, "ts": ts, "payload": {}}
        for seq, kind in zip(seq_values, types)
    ]


def _state(versions: list[int]) -> list[dict]:
    return [
        {"seq": i + 1, "type": "state.updated", "ts": "t", "state_version": v}
        for i, v in enumerate(versions)
    ]


class AuditTests(unittest.TestCase):
    def _run(self, **kwargs):
        base = dict(
            run_id="r1",
            trace_records=_trace("run.start", "run.finish"),
            state_events=_state([1]),
            ledger_intent_ids=set(),
            run_status="succeeded",
        )
        base.update(kwargs)
        return audit_records(**base)

    def test_clean_run(self) -> None:
        result = self._run()
        self.assertTrue(result["ok"], result["issues"])

    def test_duplicate_seq_is_error(self) -> None:
        records = _trace("run.start", "run.finish", seqs=[1, 1])
        result = self._run(trace_records=records)
        self.assertFalse(result["ok"])
        self.assertIn("trace.duplicate_seq", [i["code"] for i in result["issues"]])

    def test_seq_gap_is_warning(self) -> None:
        records = _trace("run.start", "run.finish", seqs=[1, 3])
        result = self._run(trace_records=records)
        self.assertTrue(result["ok"])
        self.assertIn("trace.seq_gap", [i["code"] for i in result["issues"]])

    def test_version_regression_is_error(self) -> None:
        result = self._run(state_events=_state([3, 2]))
        self.assertFalse(result["ok"])
        self.assertIn("state.version_regression", [i["code"] for i in result["issues"]])

    def test_dangling_intent_is_warning(self) -> None:
        records = _trace("run.start", "tool.end", "run.finish")
        records[1]["payload"] = {"intent_id": "int_missing"}
        result = self._run(trace_records=records)
        self.assertTrue(result["ok"])
        self.assertIn("trace.dangling_intent", [i["code"] for i in result["issues"]])

    def test_evidence_after_finish_is_allowed(self) -> None:
        records = _trace("run.start", "run.finish", "evidence.read")
        result = self._run(trace_records=records)
        codes = [i["code"] for i in result["issues"]]
        self.assertNotIn("trace.late_event", codes)

    def test_non_whitelisted_after_finish_warns(self) -> None:
        records = _trace("run.start", "run.finish", "tool.start")
        result = self._run(trace_records=records)
        self.assertIn("trace.late_event", [i["code"] for i in result["issues"]])

    def test_missing_finish_for_terminal_run_is_error(self) -> None:
        result = self._run(trace_records=_trace("run.start"))
        self.assertFalse(result["ok"])
        self.assertIn("trace.missing_finish", [i["code"] for i in result["issues"]])

    def test_aborted_run_with_finish_is_clean(self) -> None:
        result = self._run(run_status="aborted")
        self.assertTrue(result["ok"], result["issues"])
        self.assertNotIn(
            "trace.finished_but_run_open", [i["code"] for i in result["issues"]]
        )

    def test_second_segment_is_warning_not_error(self) -> None:
        records = _trace("run.start", "run.finish", "run.start")
        result = self._run(trace_records=records)
        self.assertTrue(result["ok"])
        codes = [i["code"] for i in result["issues"]]
        self.assertIn("trace.multi_segment", codes)
        self.assertNotIn("trace.late_event", codes)

    def test_orphan_state_warns(self) -> None:
        result = self._run(trace_records=[], state_events=_state([1]))
        self.assertIn("state.orphan", [i["code"] for i in result["issues"]])


if __name__ == "__main__":
    unittest.main()
