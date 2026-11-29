"""LLM Consolidate 的自检：合法 op 生效、非法引用被拒、不碰 TaskState。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agent.memory.dreaming.consolidate_llm import consolidate
from agent.memory.dreaming.notes import NoteStore
from agent.memory.dreaming.transcripts import TranscriptStore
from agent.state.store import TaskStateStore


def _event(tr: TranscriptStore, owner: str, text: str, ref: str) -> str:
    return tr.append(
        owner_id=owner,
        event_type="user_message",
        content=text,
        source_kind="test",
        source_ref=ref,
        role="user",
        ts="2026-03-01T00:00:00+00:00",
    )


def _note(notes: NoteStore, owner: str, content: str, source: str) -> str:
    note_id = notes.add(owner_id=owner, content=content, source_event_ids=[source])
    notes.promote(note_id)
    return note_id


class ConsolidateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "dreaming.db"
        self.tr = TranscriptStore(self.db)
        self.notes = NoteStore(self.db)
        self.owner = "u1"
        self.e1 = _event(self.tr, self.owner, "数据库用 MySQL。", "a1")
        self.e2 = _event(self.tr, self.owner, "数据库改成 PostgreSQL。", "a2")
        self.old = _note(self.notes, self.owner, "database=MySQL", self.e1)
        self.tr.set_meta(f"cursor:{self.owner}", "")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _model(self, payload: dict):
        def step(messages, tools=None, **kwargs):
            return {"role": "assistant", "content": json.dumps(payload)}

        return step

    def test_valid_supersede(self) -> None:
        payload = {
            "ops": [
                {
                    "type": "supersede",
                    "old_id": self.old,
                    "content": "database=PostgreSQL",
                    "source_event_ids": [self.e2],
                    "reason": "user correction",
                }
            ]
        }
        result = consolidate(self.db, self.owner, model_step=self._model(payload))
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["ok_ops"], 1)
        rows = {n["content"]: n["status"] for n in self.notes.list_notes(owner_id=self.owner)}
        self.assertEqual(rows.get("database=MySQL"), "SUPERSEDED")
        self.assertEqual(rows.get("database=PostgreSQL"), "VERIFIED")

    def test_unknown_note_is_rejected(self) -> None:
        payload = {"ops": [{"type": "supersede", "old_id": "note_missing", "content": "x"}]}
        result = consolidate(self.db, self.owner, model_step=self._model(payload))
        self.assertEqual(result["status"], "no_change")
        self.assertFalse(result["applied"][0]["ok"])

    def test_unknown_event_is_rejected(self) -> None:
        payload = {
            "ops": [
                {
                    "type": "supersede",
                    "old_id": self.old,
                    "content": "database=PostgreSQL",
                    "source_event_ids": ["ev_forged"],
                }
            ]
        }
        result = consolidate(self.db, self.owner, model_step=self._model(payload))
        self.assertEqual(result["ok_ops"], 0)
        self.assertEqual(self.notes.get(self.old)["status"], "VERIFIED")

    def test_merge_two_notes(self) -> None:
        second = _note(self.notes, self.owner, "database = MySQL", self.e1)
        payload = {
            "ops": [
                {
                    "type": "merge",
                    "note_ids": [self.old, second],
                    "content": "database=MySQL",
                    "reason": "duplicate",
                }
            ]
        }
        result = consolidate(self.db, self.owner, model_step=self._model(payload))
        self.assertEqual(result["ok_ops"], 1)
        self.assertEqual(self.notes.get(self.old)["status"], "SUPERSEDED")
        self.assertEqual(self.notes.get(second)["status"], "SUPERSEDED")

    def test_malformed_json(self) -> None:
        def step(messages, tools=None, **kwargs):
            return {"role": "assistant", "content": "not json"}

        result = consolidate(self.db, self.owner, model_step=step)
        self.assertEqual(result["status"], "invalid")

    def test_does_not_touch_task_state(self) -> None:
        store = TaskStateStore()
        state = store.create("t1", "g")
        store.commit(state.derive(updated_by="m", reason="x"), expected_version=1)
        before = store.load("t1").version
        payload = {
            "ops": [
                {
                    "type": "supersede",
                    "old_id": self.old,
                    "content": "database=PostgreSQL",
                    "source_event_ids": [self.e2],
                }
            ]
        }
        consolidate(self.db, self.owner, model_step=self._model(payload))
        self.assertEqual(store.load("t1").version, before)


if __name__ == "__main__":
    unittest.main()
