"""L3 动态晋升/降级：访问计数 + 陈旧衰减，供 Injected 排序使用。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from agent.memory.dreaming.schema import session


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def touch(db_path: Path | str, note_ids: list[str]) -> int:
    """被注入到上下文的 note 记一次访问。"""
    if not note_ids:
        return 0
    marks = ",".join("?" for _ in note_ids)
    with session(db_path) as conn:
        conn.execute(
            f"UPDATE notes SET access_count = access_count + 1, last_accessed_at=? "
            f"WHERE note_id IN ({marks})",
            [_now(), *note_ids],
        )
    return len(note_ids)


def decay(
    db_path: Path | str, *, stale_days: int = 30, factor: float = 0.8
) -> int:
    """长期未访问的 VERIFIED 记忆降权；不删除、不改状态。"""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=stale_days)).isoformat()
    with session(db_path) as conn:
        rows = conn.execute(
            "SELECT note_id, importance FROM notes WHERE status='VERIFIED' "
            "AND (last_accessed_at='' OR last_accessed_at < ?)",
            (cutoff,),
        ).fetchall()
        for row in rows:
            conn.execute(
                "UPDATE notes SET importance=?, updated_at=? WHERE note_id=?",
                (max(0.05, float(row["importance"]) * factor), _now(), row["note_id"]),
            )
    return len(rows)


def score(note: dict) -> float:
    """重要性 + 访问热度；用于 Injected 排序。"""
    access = min(int(note.get("access_count") or 0), 5) / 5.0
    return float(note.get("importance") or 0.5) + 0.1 * access
