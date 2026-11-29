"""L0 删除传播：transcript 打墓碑 → 受影响 note 归档 → Wiki 重建。

原则：原始事件不物理删除（保留审计壳），但内容清空；引用它的记忆不得继续可用。
不触碰 TaskState。
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent.memory.dreaming.schema import session

TOMBSTONE = "[deleted]"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def delete_event(db_path: Path | str, event_id: str) -> dict[str, Any]:
    from agent.memory.dreaming import representations

    with session(db_path) as conn:
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(transcript_events)")
        }
        if "deleted_at" not in columns:
            conn.execute(
                "ALTER TABLE transcript_events ADD COLUMN deleted_at TEXT NOT NULL DEFAULT ''"
            )
        row = conn.execute(
            "SELECT event_id, owner_id FROM transcript_events WHERE event_id=?",
            (str(event_id),),
        ).fetchone()
        if row is None:
            raise KeyError(event_id)
        owner = str(row["owner_id"])
        conn.execute(
            "UPDATE transcript_events SET content=?, deleted_at=? WHERE event_id=?",
            (TOMBSTONE, _now(), str(event_id)),
        )
        note_rows = conn.execute(
            "SELECT note_id FROM note_sources WHERE event_id=?", (str(event_id),)
        ).fetchall()
        archived: list[str] = []
        kept: list[str] = []
        for note_row in note_rows:
            note_id = str(note_row["note_id"])
            conn.execute(
                "DELETE FROM note_sources WHERE note_id=? AND event_id=?",
                (note_id, str(event_id)),
            )
            remaining = conn.execute(
                "SELECT COUNT(*) FROM note_sources WHERE note_id=?", (note_id,)
            ).fetchone()[0]
            if int(remaining) == 0:
                conn.execute(
                    "UPDATE notes SET status='ARCHIVED', content=?, updated_at=? WHERE note_id=?",
                    (TOMBSTONE, _now(), note_id),
                )
                archived.append(note_id)
            else:
                kept.append(note_id)

    rebuilt = representations.build(db_path, owner) if archived else []
    return {
        "event_id": str(event_id),
        "owner_id": owner,
        "archived_notes": archived,
        "kept_notes": kept,
        "rebuilt_pages": rebuilt,
    }
