"""L0 删除传播：单来源归档、多来源保留、Wiki 重建、不碰 TaskState。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent.memory.dreaming import representations
from agent.memory.dreaming.deletion import TOMBSTONE, delete_event
from agent.memory.dreaming.notes import NoteStore
from agent.memory.dreaming.transcripts import TranscriptStore
from agent.state.store import TaskStateStore


class DeletionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "dreaming.db"
        self.tr = TranscriptStore(self.db)
        self.notes = NoteStore(self.db)
        self.e1 = self.tr.append(
            owner_id="u1", event_type="user_message", content="数据库用 MySQL。",
            source_kind="test", source_ref="a1", role="user",
        )
        self.e2 = self.tr.append(
            owner_id="u1", event_type="user_message", content="生产库也是 MySQL。",
            source_kind="test", source_ref="a2", role="user",
        )
        self.single = self.notes.add(
            owner_id="u1", content="database=MySQL", source_event_ids=[self.e1]
        )
        self.notes.promote(self.single)
        self.shared = self.notes.add(
            owner_id="u1", content="prod_db=MySQL", source_event_ids=[self.e1, self.e2]
        )
        self.notes.promote(self.shared)
        representations.build(self.db, "u1")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_single_source_archived(self) -> None:
        result = delete_event(self.db, self.e1)
        self.assertIn(self.single, result["archived_notes"])
        note = self.notes.get(self.single)
        self.assertEqual(note["status"], "ARCHIVED")
        self.assertEqual(note["content"], TOMBSTONE)

    def test_shared_source_kept(self) -> None:
        delete_event(self.db, self.e1)
        note = self.notes.get(self.shared)
        self.assertEqual(note["status"], "VERIFIED")
        self.assertNotIn(self.e1, note["source_ids"])
        self.assertIn(self.e2, note["source_ids"])

    def test_representation_rebuilt_without_archived(self) -> None:
        delete_event(self.db, self.e1)
        pages = representations.list_pages(self.db, "u1")
        contents = "\n".join(page["content"] for page in pages)
        self.assertNotIn("database=MySQL", contents)

    def test_task_state_untouched(self) -> None:
        store = TaskStateStore()
        state = store.create("t1", "g")
        store.commit(state.derive(updated_by="m", reason="x"), expected_version=1)
        before = store.load("t1").version
        delete_event(self.db, self.e1)
        self.assertEqual(store.load("t1").version, before)

    def test_unknown_event_raises(self) -> None:
        with self.assertRaises(KeyError):
            delete_event(self.db, "ev_missing")


if __name__ == "__main__":
    unittest.main()
