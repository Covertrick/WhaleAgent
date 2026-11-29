"""Hybrid Consolidate 与 L3 动态升降级的自检。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agent.memory.dreaming import access
from agent.memory.dreaming.notes import NoteStore
from agent.memory.dreaming.pipeline import DreamingPipeline
from agent.memory.dreaming.transcripts import TranscriptStore


def _seed(db: Path, owner: str, text: str, ref: str, ts: str) -> str:
    return TranscriptStore(db).append(
        owner_id=owner,
        event_type="user_message",
        content=text,
        source_kind="test",
        source_ref=ref,
        role="user",
        ts=ts,
    )


class HybridTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "dreaming.db"
        self.notes = NoteStore(self.db)
        _seed(self.db, "u1", "数据库用 MySQL。", "a1", "2026-01-01T00:00:00+00:00")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_default_rules_does_not_call_llm(self) -> None:
        called = {"n": 0}

        def model(messages, tools=None, **kwargs):
            called["n"] += 1
            return {"role": "assistant", "content": "{}"}

        out = DreamingPipeline(self.db).run(owner_id="u1", consolidate_model=model)
        self.assertEqual(called["n"], 0)
        self.assertNotIn("llm_ops", out["manifest"])

    def test_llm_mode_records_ops(self) -> None:
        _seed(self.db, "u1", "数据库用 PG。", "a2", "2026-01-02T00:00:00+00:00")
        pipeline = DreamingPipeline(self.db)
        pipeline.run(owner_id="u1")

        _seed(self.db, "u1", "数据库改成 PostgreSQL。", "a3", "2026-01-03T00:00:00+00:00")
        notes = NoteStore(self.db).list_notes(owner_id="u1", status="VERIFIED")
        target = notes[0]["note_id"]

        def model(messages, tools=None, **kwargs):
            payload = {
                "ops": [
                    {
                        "type": "supersede",
                        "old_id": target,
                        "content": "database=PostgreSQL",
                        "source_event_ids": [],
                    }
                ]
            }
            return {"role": "assistant", "content": json.dumps(payload)}

        out = pipeline.run(owner_id="u1", consolidate="llm", consolidate_model=model)
        self.assertIn("llm_ops", out["manifest"])

    def test_invalid_llm_output_does_not_break_pipeline(self) -> None:
        import os

        def model(messages, tools=None, **kwargs):
            return {"role": "assistant", "content": "not json"}

        os.environ["QQ_MEMORY_CONSOLIDATE_DEMAND"] = "0"
        try:
            out = DreamingPipeline(self.db).run(
                owner_id="u1", consolidate="llm", consolidate_model=model
            )
        finally:
            os.environ.pop("QQ_MEMORY_CONSOLIDATE_DEMAND", None)
        self.assertEqual(out["status"], "published")
        self.assertEqual(out["manifest"].get("llm_status"), "invalid")


class AccessTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "dreaming.db"
        self.notes = NoteStore(self.db)
        event = _seed(self.db, "u1", "数据库用 MySQL。", "a1", "2026-01-01T00:00:00+00:00")
        self.note_id = self.notes.add(owner_id="u1", content="database=MySQL", source_event_ids=[event])
        self.notes.promote(self.note_id)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_touch_increments_access(self) -> None:
        access.touch(self.db, [self.note_id])
        access.touch(self.db, [self.note_id])
        note = self.notes.get(self.note_id)
        self.assertEqual(note["access_count"], 2)
        self.assertTrue(note["last_accessed_at"])

    def test_decay_reduces_importance(self) -> None:
        before = float(self.notes.get(self.note_id)["importance"])
        changed = access.decay(self.db, stale_days=0)
        self.assertEqual(changed, 1)
        after = float(self.notes.get(self.note_id)["importance"])
        self.assertLess(after, before)
        self.assertGreaterEqual(after, 0.05)

    def test_score_prefers_accessed(self) -> None:
        base = self.notes.get(self.note_id)
        boosted = dict(base, access_count=5)
        self.assertGreater(access.score(boosted), access.score(base))


if __name__ == "__main__":
    unittest.main()
