"""Phase B 收尾：调度阈值、Conflict Review、版本 Diff。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from agent.memory.dreaming import scheduler, versions
from agent.memory.dreaming.notes import NoteStore
from agent.memory.dreaming.pipeline import DreamingPipeline
from agent.memory.dreaming.transcripts import TranscriptStore


def _seed(db: Path, owner: str, count: int, *, start: int = 0, day: str = "01") -> None:
    tr = TranscriptStore(db)
    for index in range(start, start + count):
        tr.append(
            owner_id=owner,
            event_type="user_message",
            content=f"数据库用 DB{index}。",
            source_kind="test",
            source_ref=f"{owner}-{index}",
            role="user",
            ts=f"2026-{day}-{index + 1:02d}T00:00:00+00:00",
        )


class SchedulerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "dreaming.db"

    def tearDown(self) -> None:
        scheduler.reset_worker()
        self._tmp.cleanup()

    def test_below_threshold_does_not_dream(self) -> None:
        _seed(self.db, "u1", 3)
        due, reason = scheduler.should_dream(self.db, "u1", threshold=10, idle_after_minutes=1e9)
        self.assertFalse(due, reason)
        self.assertIn("pending=3", reason)

    def test_threshold_triggers(self) -> None:
        _seed(self.db, "u1", 12)
        due, reason = scheduler.should_dream(self.db, "u1", threshold=10)
        self.assertTrue(due, reason)

    def test_idle_triggers_when_pending(self) -> None:
        _seed(self.db, "u1", 2)
        due, reason = scheduler.should_dream(
            self.db, "u1", threshold=10, idle_after_minutes=0.0
        )
        self.assertTrue(due, reason)
        self.assertIn("idle=", reason)

    def test_disabled_by_default(self) -> None:
        _seed(self.db, "u1", 12)
        run = type("R", (), {"user_id": "u1"})()
        result = scheduler.maybe_schedule(run, db_path=self.db)
        self.assertFalse(result["scheduled"])

    def test_enabled_enqueues(self) -> None:
        old = os.environ.get("QQ_MEMORY_DREAMING")
        os.environ["QQ_MEMORY_DREAMING"] = "1"
        try:
            _seed(self.db, "u1", 12)
            run = type("R", (), {"user_id": "u1"})()
            result = scheduler.maybe_schedule(run, db_path=self.db, threshold=10)
            self.assertTrue(result["scheduled"], result)
            import time

            deadline = time.time() + 5
            while time.time() < deadline and not scheduler.worker_for(self.db).status():
                time.sleep(0.05)
            self.assertTrue(scheduler.worker_for(self.db).status())
        finally:
            if old is None:
                os.environ.pop("QQ_MEMORY_DREAMING", None)
            else:
                os.environ["QQ_MEMORY_DREAMING"] = old


class ConflictAndDiffTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "dreaming.db"
        _seed(self.db, "u1", 2)
        self.pipe = DreamingPipeline(self.db)
        self.pipe.run(owner_id="u1")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_conflicts_lists_disputed(self) -> None:
        notes = NoteStore(self.db)
        note_id = notes.list_notes(owner_id="u1")[0]["note_id"]
        notes.mark(note_id, "DISPUTED")
        from agent.memory.dreaming import query as memory_query

        data = memory_query.conflicts(self.db)
        self.assertTrue(data["recorded"])
        self.assertEqual(data["items"][0]["note_id"], note_id)
        self.assertTrue(data["items"][0]["sources"])

    def test_diff_detects_status_change(self) -> None:
        notes = NoteStore(self.db)
        note_id = notes.list_notes(owner_id="u1")[0]["note_id"]
        old = versions.current(self.db, "u1")
        notes.mark(note_id, "STALE")
        new = versions.stage(self.db, "u1")
        from agent.memory.dreaming import query as memory_query

        diff = memory_query.diff_versions(self.db, old, new)
        self.assertTrue(diff["recorded"])
        changed = {row["note_id"]: row for row in diff["changed"]}
        self.assertEqual(changed[note_id]["to_status"], "STALE")

    def test_diff_missing_version(self) -> None:
        from agent.memory.dreaming import query as memory_query

        diff = memory_query.diff_versions(self.db, "memory_v999", "memory_v998")
        self.assertFalse(diff["recorded"])


if __name__ == "__main__":
    unittest.main()
