"""L0/L1 影子层：转录去重、来源强制、回填幂等、租户隔离。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agent.memory.dreaming.backfill import backfill
from agent.memory.dreaming.notes import NoteStore
from agent.memory.dreaming.transcripts import TranscriptStore


class TranscriptTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "dreaming.db"
        self.store = TranscriptStore(self.db)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_append_is_idempotent(self) -> None:
        for _ in range(3):
            self.store.append(
                owner_id="u1",
                event_type="user_message",
                content="hello",
                source_kind="trace",
                source_ref="run_1#1",
            )
        self.assertEqual(self.store.count(owner_id="u1"), 1)

    def test_owner_isolation(self) -> None:
        self.store.append(
            owner_id="u1", event_type="msg", source_kind="s", source_ref="a"
        )
        self.store.append(
            owner_id="u2", event_type="msg", source_kind="s", source_ref="b"
        )
        self.assertEqual(self.store.count(owner_id="u1"), 1)
        self.assertEqual(self.store.count(owner_id="u2"), 1)
        self.assertEqual(len(list(self.store.iter_events(owner_id="u1"))), 1)

    def test_cursor_roundtrip(self) -> None:
        self.assertEqual(self.store.get_meta("cursor"), "")
        self.store.set_meta("cursor", "42")
        self.assertEqual(self.store.get_meta("cursor"), "42")


class NoteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "dreaming.db"
        self.notes = NoteStore(self.db)
        self.tr = TranscriptStore(self.db)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_note_without_source_is_incomplete(self) -> None:
        note_id = self.notes.add(owner_id="u1", content="用户喜欢简短回答")
        note = self.notes.get(note_id)
        self.assertEqual(note["status"], "CANDIDATE")
        self.assertEqual(note["source_incomplete"], 1)

    def test_promote_requires_source(self) -> None:
        note_id = self.notes.add(owner_id="u1", content="无来源")
        with self.assertRaises(ValueError):
            self.notes.promote(note_id)

    def test_promote_with_source(self) -> None:
        event_id = self.tr.append(
            owner_id="u1", event_type="user_message", content="用 PostgreSQL",
            source_kind="trace", source_ref="r1#1",
        )
        note_id = self.notes.add(
            owner_id="u1", content="生产用 PostgreSQL", source_event_ids=[event_id]
        )
        self.notes.promote(note_id)
        note = self.notes.get(note_id)
        self.assertEqual(note["status"], "VERIFIED")
        self.assertEqual(note["source_incomplete"], 0)
        self.assertEqual(self.notes.source_coverage(note_id), 1)

    def test_supersede_chain(self) -> None:
        old = self.notes.add(owner_id="u1", content="SQLite")
        new = self.notes.add(owner_id="u1", content="PostgreSQL")
        self.notes.supersede(old, new)
        self.assertEqual(self.notes.get(old)["status"], "SUPERSEDED")
        self.assertEqual(self.notes.get(old)["superseded_by"], new)
        self.assertEqual(self.notes.get(new)["supersedes"], old)

    def test_illegal_status_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.notes.add(owner_id="u1", content="x", status="DONE")


class BackfillTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "harness" / "runs").mkdir(parents=True)
        (self.root / "harness" / "traces").mkdir(parents=True)
        (self.root / "harness" / "sessions").mkdir(parents=True)
        (self.root / "memory").mkdir(parents=True)
        run = {
            "run_id": "run_1",
            "user_id": "u1",
            "session_key": "qq:u1:private",
            "channel": "qq",
            "text": "数据库用 SQLite",
            "reply": "好的",
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:01+00:00",
            "intents": [
                {"intent_id": "int_1", "skill": "read_note", "status": "succeeded"}
            ],
        }
        (self.root / "harness" / "runs" / "run_1.json").write_text(
            json.dumps(run, ensure_ascii=False), encoding="utf-8"
        )
        trace_lines = [
            {"seq": 1, "ts": "2026-01-01T00:00:00+00:00", "type": "run.start"},
            {"seq": 2, "ts": "2026-01-01T00:00:01+00:00", "type": "tool.end"},
        ]
        (self.root / "harness" / "traces" / "run_1.jsonl").write_text(
            "\n".join(json.dumps(item) for item in trace_lines), encoding="utf-8"
        )
        (self.root / "harness" / "sessions" / "qq_u1_private.json").write_text(
            json.dumps([{"role": "user", "content": "hi"}]), encoding="utf-8"
        )
        (self.root / "memory" / "pref.md").write_text(
            "---\ntype: user\ndescription: 偏好\n---\n喜欢简短回答\n", encoding="utf-8"
        )
        (self.root / "memory" / "private_u1").mkdir()
        (self.root / "memory" / "private_u1" / "memories.jsonl").write_text(
            json.dumps({"user_id": "u1", "text": "用 PostgreSQL", "kind": "fact"}) + "\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_backfill_counts_and_incomplete(self) -> None:
        counts = backfill(
            root=self.root,
            db_path=self.root / "dreaming.db",
            memory_dir=self.root / "memory",
        )
        self.assertEqual(counts["transcript_run"], 3)  # user + reply + intent
        self.assertEqual(counts["transcript_trace"], 2)
        self.assertEqual(counts["transcript_session"], 1)
        self.assertEqual(counts["notes_md"], 1)
        self.assertEqual(counts["notes_jsonl"], 1)
        self.assertEqual(counts["notes_incomplete"], 2)

    def test_backfill_is_idempotent(self) -> None:
        first = backfill(
            root=self.root,
            db_path=self.root / "dreaming.db",
            memory_dir=self.root / "memory",
        )
        second = backfill(
            root=self.root,
            db_path=self.root / "dreaming.db",
            memory_dir=self.root / "memory",
        )
        self.assertEqual(first["transcript_total"], second["transcript_total"])
        self.assertEqual(first["notes_total"], second["notes_total"])
        self.assertEqual(first["notes_incomplete"], second["notes_incomplete"])


if __name__ == "__main__":
    unittest.main()
