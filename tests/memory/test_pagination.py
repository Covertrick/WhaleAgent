"""分页：notes 用 cursor、transcripts 用 before，均不重复不丢。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent.memory.dreaming import query
from agent.memory.dreaming.notes import NoteStore
from agent.memory.dreaming.schema import session
from agent.memory.dreaming.transcripts import TranscriptStore


class NotePaginationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "dreaming.db"
        self.notes = NoteStore(self.db)
        for index in range(5):
            self.notes.add(owner_id="u1", content=f"n{index}", source_event_ids=[])
        with session(self.db) as conn:
            for index in range(5):
                conn.execute(
                    "UPDATE notes SET updated_at=? WHERE content=?",
                    (f"2026-01-0{index + 1}T00:00:00+00:00", f"n{index}"),
                )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_cursor_pages_without_overlap(self) -> None:
        seen: list[str] = []
        cursor = ""
        pages = 0
        while True:
            data = query.notes(self.db, limit=2, cursor=cursor)
            rows = data["items"]
            self.assertLessEqual(len(rows), 2)
            seen.extend(row["content"] for row in rows)
            pages += 1
            if len(rows) < 2:
                break
            cursor = rows[-1]["updated_at"]
            self.assertLess(pages, 10)
        self.assertEqual(sorted(seen), [f"n{i}" for i in range(5)])
        self.assertEqual(len(seen), len(set(seen)))
        self.assertEqual(pages, 3)


class TranscriptPaginationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "dreaming.db"
        self.tr = TranscriptStore(self.db)
        for index in range(6):
            self.tr.append(
                owner_id="u1",
                event_type="user_message",
                content=f"t{index}",
                source_kind="test",
                source_ref=f"r{index}",
                ts=f"2026-02-0{index + 1}T00:00:00+00:00",
            )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_before_pages_backwards(self) -> None:
        first = query.transcripts(self.db, limit=2, before_ts="9999")
        self.assertEqual(len(first["items"]), 2)
        oldest = first["items"][-1]["ts"]
        second = query.transcripts(self.db, limit=2, before_ts=oldest)
        self.assertEqual(len(second["items"]), 2)
        first_ids = {row["event_id"] for row in first["items"]}
        second_ids = {row["event_id"] for row in second["items"]}
        self.assertFalse(first_ids & second_ids)


if __name__ == "__main__":
    unittest.main()
