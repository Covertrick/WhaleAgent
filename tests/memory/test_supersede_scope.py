"""回归：改一个 key 不能把其它 key 的记忆 supersede 掉。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent.memory.dreaming.notes import NoteStore
from agent.memory.dreaming.pipeline import DreamingPipeline
from agent.memory.dreaming.transcripts import TranscriptStore


class SupersedeScopeTests(unittest.TestCase):
    def test_only_same_key_is_superseded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "dreaming.db"
            tr = TranscriptStore(db)
            notes = NoteStore(db)
            owner = "u1"
            for index, (content, key) in enumerate(
                (("database=MySQL", "database"), ("cache=Redis", "cache"))
            ):
                event = tr.append(
                    owner_id=owner,
                    event_type="user_message",
                    content=content,
                    source_kind="seed",
                    source_ref=f"seed-{index}",
                    role="user",
                    ts=f"2026-05-0{index + 1}T00:00:00+00:00",
                )
                note_id = notes.add(
                    owner_id=owner, content=content, type="project_fact",
                    scope="default", source_event_ids=[event],
                )
                notes.promote(note_id)
            tr.set_meta(f"cursor:{owner}", "2026-05-02T00:00:00+00:00")
            tr.append(
                owner_id=owner,
                event_type="user_message",
                content="数据库改成 PostgreSQL。",
                source_kind="new",
                source_ref="new-1",
                role="user",
                ts="2026-06-01T00:00:00+00:00",
            )
            DreamingPipeline(db).run(owner_id=owner, max_events=20)
            rows = {n["content"]: n["status"] for n in notes.list_notes(owner_id=owner)}
            self.assertEqual(rows.get("database=MySQL"), "SUPERSEDED")
            self.assertEqual(rows.get("cache=Redis"), "VERIFIED")
            self.assertEqual(rows.get("database=PostgreSQL"), "VERIFIED")


if __name__ == "__main__":
    unittest.main()
