"""L1 Memory Notes：候选 → 验证，来源强制，状态机受控。"""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from agent.memory.dreaming.schema import NOTE_STATUS, connect, session


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class NoteStore:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self._lock = threading.RLock()
        with self._lock:
            connect(self.db_path).close()

    def _conn(self):
        return session(self.db_path)

    # —— 写 ——
    def add(
        self,
        *,
        owner_id: str,
        content: str,
        type: str = "experience",
        scope: str = "user",
        confidence: float = 0.5,
        importance: float = 0.5,
        source_event_ids: Iterable[str] = (),
        quoted: dict[str, str] | None = None,
        tenant_id: str = "default",
        status: str = "",
        valid_from: str = "",
        valid_until: str = "",
        note_id: str = "",
    ) -> str:
        """没有来源的笔记只能是 CANDIDATE + source_incomplete。"""
        from agent.memory.dreaming.redact import redact

        content = redact(content)
        sources = [str(item) for item in source_event_ids if item]
        note_id = note_id or f"note_{uuid.uuid4().hex[:12]}"
        final_status = status or ("CANDIDATE" if sources else "CANDIDATE")
        if final_status not in NOTE_STATUS:
            raise ValueError(f"非法笔记状态: {final_status}")
        incomplete = 0 if sources else 1
        now = _now()
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO notes
                (note_id, tenant_id, owner_id, scope, type, content, confidence,
                 importance, status, source_incomplete, valid_from, valid_until,
                 created_at, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    note_id,
                    tenant_id,
                    str(owner_id or "unknown"),
                    str(scope or "user"),
                    str(type or "experience"),
                    str(content)[:4000],
                    float(confidence),
                    float(importance),
                    final_status,
                    incomplete,
                    str(valid_from),
                    str(valid_until),
                    now,
                    now,
                ),
            )
            for event_id in sources:
                conn.execute(
                    "INSERT OR IGNORE INTO note_sources(note_id,event_id,quoted_text) "
                    "VALUES (?,?,?)",
                    (note_id, event_id, (quoted or {}).get(event_id, "")),
                )
        return note_id

    def promote(self, note_id: str) -> None:
        """无来源的笔记不允许晋升为 VERIFIED。"""
        note = self.get(note_id)
        if note is None:
            raise KeyError(note_id)
        if note["source_incomplete"]:
            raise ValueError("来源不完整，不能晋升")
        if not note["source_ids"]:
            raise ValueError("没有来源事件，不能晋升")
        self._set_status(note_id, "VERIFIED")

    def supersede(self, old_id: str, new_id: str) -> None:
        with self._lock, self._conn() as conn:
            conn.execute(
                "UPDATE notes SET status='SUPERSEDED', superseded_by=?, updated_at=? "
                "WHERE note_id=?",
                (new_id, _now(), old_id),
            )
            conn.execute(
                "UPDATE notes SET supersedes=?, updated_at=? WHERE note_id=?",
                (old_id, _now(), new_id),
            )

    def mark(self, note_id: str, status: str) -> None:
        self._set_status(note_id, status)

    def _set_status(self, note_id: str, status: str) -> None:
        if status not in NOTE_STATUS:
            raise ValueError(f"非法笔记状态: {status}")
        with self._lock, self._conn() as conn:
            conn.execute(
                "UPDATE notes SET status=?, updated_at=? WHERE note_id=?",
                (status, _now(), note_id),
            )

    # —— 读 ——
    def get(self, note_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM notes WHERE note_id=?", (note_id,)).fetchone()
            if not row:
                return None
            note = dict(row)
            ids = [
                r[0]
                for r in conn.execute(
                    "SELECT event_id FROM note_sources WHERE note_id=?", (note_id,)
                ).fetchall()
            ]
        note["source_ids"] = ids
        return note

    def list_notes(
        self,
        *,
        owner_id: str = "",
        status: str = "",
        limit: int = 100,
        tenant_id: str = "default",
        cursor: str = "",
    ) -> list[dict]:
        sql = "SELECT * FROM notes WHERE tenant_id=?"
        params: list[Any] = [tenant_id]
        if owner_id:
            sql += " AND owner_id=?"
            params.append(owner_id)
        if status:
            sql += " AND status=?"
            params.append(status)
        if cursor:
            sql += " AND updated_at < ?"
            params.append(str(cursor))
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(int(limit))
        with self._conn() as conn:
            rows = [dict(row) for row in conn.execute(sql, params).fetchall()]
            if not rows:
                return []
            marks = ",".join("?" for _ in rows)
            pairs = conn.execute(
                f"SELECT note_id, event_id FROM note_sources WHERE note_id IN ({marks})",
                [row["note_id"] for row in rows],
            ).fetchall()
        sources: dict[str, list[str]] = {}
        for pair in pairs:
            sources.setdefault(str(pair[0]), []).append(str(pair[1]))
        for row in rows:
            row["source_ids"] = sources.get(row["note_id"], [])
        return rows

    def count(self, *, status: str = "", tenant_id: str = "default") -> int:
        with self._conn() as conn:
            if status:
                row = conn.execute(
                    "SELECT COUNT(*) FROM notes WHERE tenant_id=? AND status=?",
                    (tenant_id, status),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT COUNT(*) FROM notes WHERE tenant_id=?", (tenant_id,)
                ).fetchone()
        return int(row[0] or 0)

    def source_coverage(self, note_id: str) -> int:
        note = self.get(note_id)
        return len(note["source_ids"]) if note else 0
