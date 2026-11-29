"""PII/密钥脱敏：写入即遮蔽，原文不落库。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent.memory.dreaming.notes import NoteStore
from agent.memory.dreaming.redact import has_sensitive, redact
from agent.memory.dreaming.transcripts import TranscriptStore


class RedactTests(unittest.TestCase):
    def test_api_key_masked(self) -> None:
        cleaned = redact("key is sk-abcdefghijklmnop1234")
        self.assertNotIn("sk-abcdefghijklmnop1234", cleaned)
        self.assertIn("REDACTED:secret", cleaned)

    def test_password_assignment_masked(self) -> None:
        cleaned = redact("password=hunter2")
        self.assertNotIn("hunter2", cleaned)

    def test_bearer_masked(self) -> None:
        cleaned = redact("Authorization: Bearer abcdefgh12345678")
        self.assertNotIn("abcdefgh12345678", cleaned)

    def test_email_and_phone_masked(self) -> None:
        cleaned = redact("联系 alice@example.com 或 13800138000")
        self.assertIn("REDACTED:pii", cleaned)
        self.assertNotIn("alice@example.com", cleaned)
        self.assertNotIn("13800138000", cleaned)

    def test_normal_text_kept(self) -> None:
        text = "上线时间改成 2026-12-05 21:00，数据库用 PostgreSQL。"
        self.assertEqual(redact(text), text)
        self.assertFalse(has_sensitive(text))


class WritePathTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "dreaming.db"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_transcript_stores_masked(self) -> None:
        tr = TranscriptStore(self.db)
        tr.append(
            owner_id="u1",
            event_type="user_message",
            content="我的 token=abcdef123456 别告诉别人",
            source_kind="test",
            source_ref="a1",
        )
        rows = list(tr.iter_events(owner_id="u1"))
        self.assertNotIn("abcdef123456", rows[0]["content"])
        self.assertIn("REDACTED", rows[0]["content"])

    def test_note_stores_masked(self) -> None:
        notes = NoteStore(self.db)
        note_id = notes.add(owner_id="u1", content="email: bob@example.com")
        note = notes.get(note_id)
        self.assertNotIn("bob@example.com", note["content"])


if __name__ == "__main__":
    unittest.main()
