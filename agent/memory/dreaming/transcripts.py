"""L0 Transcripts：append-only 原始事件，可回填、可按来源去重。"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from agent.memory.dreaming.schema import connect, session

MAX_CONTENT = 4000


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _event_id(source_kind: str, source_ref: str) -> str:
    blob = f"{source_kind}|{source_ref}".encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:24]


class TranscriptStore:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self._lock = threading.RLock()
        with self._lock:
            connect(self.db_path).close()

    def _conn(self):
        return session(self.db_path)

    # —— 写 ——
    def append(
        self,
        *,
        owner_id: str,
        event_type: str,
        content: str = "",
        source_kind: str,
        source_ref: str,
        ts: str = "",
        session_id: str = "",
        run_id: str = "",
        seq: int = 0,
        role: str = "",
        channel: str = "",
        tenant_id: str = "default",
        related_task_id: str = "",
    ) -> str:
        event_id = _event_id(source_kind, source_ref)
        from agent.memory.dreaming.redact import redact

        text = redact((content or "")[:MAX_CONTENT])
        payload_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO transcript_events
                (event_id, tenant_id, owner_id, session_id, run_id, seq, event_type,
                 role, content, ts, channel, source_kind, source_ref, payload_hash,
                 related_task_id)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    event_id,
                    str(tenant_id or "default"),
                    str(owner_id or "unknown"),
                    str(session_id or ""),
                    str(run_id or ""),
                    int(seq or 0),
                    str(event_type or "event"),
                    str(role or ""),
                    text,
                    str(ts or _now()),
                    str(channel or ""),
                    str(source_kind),
                    str(source_ref),
                    payload_hash,
                    str(related_task_id or ""),
                ),
            )
        return event_id

    # —— 读 ——
    def count(self, *, owner_id: str = "", tenant_id: str = "default") -> int:
        with self._conn() as conn:
            if owner_id:
                row = conn.execute(
                    "SELECT COUNT(*) FROM transcript_events WHERE tenant_id=? AND owner_id=?",
                    (tenant_id, owner_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT COUNT(*) FROM transcript_events WHERE tenant_id=?",
                    (tenant_id,),
                ).fetchone()
        return int(row[0] or 0)

    def iter_events(
        self,
        *,
        owner_id: str = "",
        tenant_id: str = "default",
        limit: int = 100,
        after_ts: str = "",
        before_ts: str = "",
    ) -> Iterable[dict]:
        sql = (
            "SELECT * FROM transcript_events WHERE tenant_id=?"
        )
        params: list[Any] = [tenant_id]
        if owner_id:
            sql += " AND owner_id=?"
            params.append(owner_id)
        if after_ts:
            sql += " AND ts>?"
            params.append(after_ts)
        if before_ts:
            sql += " AND ts<?"
            params.append(before_ts)
        order = "DESC" if before_ts else "ASC"
        sql += f" ORDER BY ts {order}, seq {order} LIMIT ?"
        params.append(int(limit))
        with self._conn() as conn:
            for row in conn.execute(sql, params).fetchall():
                yield dict(row)

    def owner_of(self, event_id: str) -> str:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT owner_id FROM transcript_events WHERE event_id=?", (event_id,)
            ).fetchone()
        return str(row[0]) if row else ""

    # —— 游标 ——
    def get_meta(self, key: str) -> str:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT value FROM dreaming_meta WHERE key=?", (key,)
            ).fetchone()
        return str(row[0]) if row else ""

    def set_meta(self, key: str, value: str) -> None:
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO dreaming_meta(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )
