"""L0/L1 影子层：转录去重、来源强制、回填幂等、租户隔离。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agent.memory.dreaming.backfill import backfill
from agent.memory.dreaming.notes import NoteStore
from agent.memory.dreaming.pipeline import DreamingPipeline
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


class PipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "dreaming.db"
        self.tr = TranscriptStore(self.db)
        self.notes = NoteStore(self.db)
        self.pipe = DreamingPipeline(self.db)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _seed(self, owner: str, texts: list[str], day: str = "01") -> None:
        for index, text in enumerate(texts):
            self.tr.append(
                owner_id=owner,
                event_type="user_message",
                content=text,
                source_kind="test",
                source_ref=f"{owner}-{day}#{index}",
                role="user",
                ts=f"2026-{day}-{index + 1:02d}T00:00:00+00:00",
            )

    def test_correction_supersedes_old_value(self) -> None:
        self._seed("u1", ["生产数据库用 MySQL。", "生产数据库改成 PostgreSQL。"])
        out = self.pipe.run(owner_id="u1")
        rows = {n["content"]: n["status"] for n in self.notes.list_notes(owner_id="u1")}
        self.assertEqual(rows["database=MySQL"], "SUPERSEDED")
        self.assertEqual(rows["database=PostgreSQL"], "VERIFIED")
        self.assertEqual(out["manifest"]["output_version"], "memory_v1")

    def test_duplicates_merge_sources(self) -> None:
        self._seed("u2", ["以后回答简短一点。"] * 3)
        self.pipe.run(owner_id="u2")
        prefs = [n for n in self.notes.list_notes(owner_id="u2") if n["type"] == "user_preference"]
        self.assertEqual(len(prefs), 1)
        self.assertEqual(len(prefs[0]["source_ids"]), 3)

    def test_owners_do_not_mix(self) -> None:
        self._seed("u3", ["数据库用 MySQL。"], day="03")
        self._seed("u4", ["数据库用 PostgreSQL。"], day="04")
        self.pipe.run(owner_id="u3")
        self.pipe.run(owner_id="u4")
        u3 = [n["content"] for n in self.notes.list_notes(owner_id="u3")]
        u4 = [n["content"] for n in self.notes.list_notes(owner_id="u4")]
        self.assertEqual(u3, ["database=MySQL"])
        self.assertEqual(u4, ["database=PostgreSQL"])

    def test_failed_validation_keeps_pointer(self) -> None:
        self._seed("u5", ["数据库用 MySQL。"])
        self.pipe.run(owner_id="u5")
        before = self.pipe.current_version("u5")
        self._seed("u5", ["数据库改成 PostgreSQL。"], day="06")

        def boom(_manifest):
            raise RuntimeError("validation failed")

        with self.assertRaises(RuntimeError):
            self.pipe.run(owner_id="u5", validate_hook=boom)
        self.assertEqual(self.pipe.current_version("u5"), before)

    def test_rollback_restores_snapshot(self) -> None:
        self._seed("u6", ["数据库用 MySQL。"])
        self.pipe.run(owner_id="u6")
        self._seed("u6", ["数据库改成 PostgreSQL。"], day="07")
        self.pipe.run(owner_id="u6")
        self.pipe.rollback(owner_id="u6", version="memory_v1")
        rows = {n["content"]: n["status"] for n in self.notes.list_notes(owner_id="u6")}
        self.assertEqual(rows.get("database=MySQL"), "VERIFIED")

    def test_injected_respects_budget(self) -> None:
        self._seed("u7", ["数据库用 MySQL。"])
        self.pipe.run(owner_id="u7")
        injected = self.pipe.build_injected(owner_id="u7", budget_tokens=4)
        self.assertLessEqual(injected["token_count"], 4)


if __name__ == "__main__":
    unittest.main()
