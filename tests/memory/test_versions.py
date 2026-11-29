"""S6：Memory 版本化——冻结、候选、发布、回滚，且不触碰 TaskState。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent.memory.dreaming import versions
from agent.memory.dreaming.pipeline import DreamingPipeline
from agent.memory.dreaming.transcripts import TranscriptStore
from agent.state.store import TaskStateStore


class VersionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "dreaming.db"
        self.tr = TranscriptStore(self.db)
        self.pipe = DreamingPipeline(self.db)
        self.tr.append(
            owner_id="u1",
            event_type="user_message",
            content="数据库用 MySQL。",
            source_kind="test",
            source_ref="u1#1",
            role="user",
            ts="2026-01-01T00:00:00+00:00",
        )
        self.v1 = self.pipe.run(owner_id="u1")["manifest"]["output_version"]

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_freeze_reads_current_versions(self) -> None:
        snap = versions.freeze(self.db, "u1", transcript_cursor="ts-1")
        self.assertEqual(snap["owner_id"], "u1")
        self.assertEqual(snap["memory_version"], self.v1)
        self.assertTrue(snap["injected_context_version"])
        self.assertEqual(snap["transcript_cursor"], "ts-1")

    def test_stage_does_not_move_pointer(self) -> None:
        candidate = versions.stage(self.db, "u1", dream_id="dream_x")
        self.assertEqual(versions.current(self.db, "u1"), self.v1)
        desc = versions.describe(self.db, "u1")
        by_version = {row["version"]: row for row in desc["versions"]}
        self.assertEqual(by_version[candidate]["status"], "candidate")

    def test_publish_moves_pointer(self) -> None:
        candidate = versions.stage(self.db, "u1")
        versions.publish(self.db, "u1", candidate)
        self.assertEqual(versions.current(self.db, "u1"), candidate)

    def test_rollback_restores_notes_and_pointer(self) -> None:
        self.tr.append(
            owner_id="u1",
            event_type="user_message",
            content="数据库改成 PostgreSQL。",
            source_kind="test",
            source_ref="u1#2",
            role="user",
            ts="2026-02-01T00:00:00+00:00",
        )
        v2 = self.pipe.run(owner_id="u1")["manifest"]["output_version"]
        versions.rollback(self.db, "u1", self.v1)
        self.assertEqual(versions.current(self.db, "u1"), self.v1)
        from agent.memory.dreaming.notes import NoteStore

        rows = {n["content"]: n["status"] for n in NoteStore(self.db).list_notes(owner_id="u1")}
        self.assertEqual(rows.get("database=MySQL"), "VERIFIED")
        self.assertNotEqual(v2, self.v1)

    def test_rollback_does_not_touch_task_state(self) -> None:
        store = TaskStateStore()
        state = store.create("t1", "g")
        store.commit(state.derive(updated_by="m", reason="x"), expected_version=1)
        before = store.load("t1").version
        versions.rollback(self.db, "u1", self.v1)
        self.assertEqual(store.load("t1").version, before)

    def test_versions_view_defaults_to_latest_owner(self) -> None:
        from agent.memory.dreaming import query as memory_query

        view = memory_query.versions_view(self.db)
        self.assertTrue(view["recorded"])
        self.assertEqual(view["owner_id"], "u1")
        self.assertEqual(view["current"], self.v1)
        self.assertEqual(view["freeze"]["memory_version"], self.v1)


class RunRecordTests(unittest.TestCase):
    def test_memory_snapshot_roundtrip(self) -> None:
        import agent.config as cfg
        import tempfile
        from pathlib import Path
        from agent.harness.runtime import get_runtime

        with tempfile.TemporaryDirectory() as tmp:
            old = cfg.QQ_RUNTIME
            cfg.QQ_RUNTIME = Path(tmp)
            try:
                runtime = get_runtime()
                run = runtime.start_run(
                    channel="test", user_id="u9", group_id=None, text="hi"
                )
                run.memory_snapshot = {"memory_version": "memory_v3"}
                runtime.store.save(run)
                reloaded = runtime.store.load(run.run_id)
                self.assertEqual(reloaded.memory_snapshot["memory_version"], "memory_v3")
            finally:
                cfg.QQ_RUNTIME = old


if __name__ == "__main__":
    unittest.main()
