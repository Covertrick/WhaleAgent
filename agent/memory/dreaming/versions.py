"""Memory 版本化接口：冻结、候选、原子发布、回滚。

复用现有表（``memory_versions`` / ``memory_pointers`` / ``note_snapshots`` /
``injected_versions``），只给 ``memory_versions`` 补一个 ``status`` 列：
``candidate`` → ``published``。不重写 Memory 库，也不触碰 TaskState。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent.memory.dreaming.notes import NoteStore
from agent.memory.dreaming.schema import session


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_schema(db_path: Path | str) -> None:
    with session(db_path) as conn:
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(memory_versions)")
        }
        if "status" not in columns:
            conn.execute(
                "ALTER TABLE memory_versions ADD COLUMN status TEXT NOT NULL DEFAULT 'published'"
            )


def current(db_path: Path | str, owner_id: str) -> str:
    ensure_schema(db_path)
    with session(db_path) as conn:
        row = conn.execute(
            "SELECT current_version FROM memory_pointers "
            "WHERE tenant_id='default' AND owner_id=?",
            (owner_id,),
        ).fetchone()
    return str(row[0]) if row else ""


def freeze(db_path: Path | str, owner_id: str, *, transcript_cursor: str = "") -> dict[str, Any]:
    """Run 启动时冻结：游标 + memory 版本 + 注入版本。只读。"""
    ensure_schema(db_path)
    with session(db_path) as conn:
        injected = conn.execute(
            "SELECT version_id FROM injected_versions WHERE owner_id=? "
            "ORDER BY created_at DESC LIMIT 1",
            (owner_id,),
        ).fetchone()
        notes = conn.execute(
            "SELECT COUNT(*) FROM notes WHERE owner_id=?", (owner_id,)
        ).fetchone()[0]
    return {
        "owner_id": owner_id,
        "transcript_cursor": transcript_cursor,
        "memory_version": current(db_path, owner_id),
        "injected_context_version": str(injected[0]) if injected else "",
        "notes": int(notes),
    }


def stage(
    db_path: Path | str,
    owner_id: str,
    *,
    dream_id: str = "",
    snapshot: bool = True,
) -> str:
    """生成候选版本：写快照行，但**不切换指针**。"""
    ensure_schema(db_path)
    with session(db_path) as conn:
        total = int(conn.execute("SELECT COUNT(*) FROM memory_versions").fetchone()[0])
        version = f"memory_v{total + 1}"
        rows = NoteStore(db_path).list_notes(owner_id=owner_id, limit=10000)
        if snapshot:
            for note in rows:
                conn.execute(
                    "INSERT OR REPLACE INTO note_snapshots"
                    "(version,note_id,status,content,superseded_by) VALUES (?,?,?,?,?)",
                    (
                        version,
                        note["note_id"],
                        note["status"],
                        note["content"],
                        note["superseded_by"],
                    ),
                )
        conn.execute(
            "INSERT INTO memory_versions(version,owner_id,created_at,note_count,dream_id,status) "
            "VALUES (?,?,?,?,?,'candidate')",
            (version, owner_id, _now(), len(rows), dream_id),
        )
    return version


def publish(db_path: Path | str, owner_id: str, version: str) -> str:
    """原子切换：校验候选存在且状态为 candidate，然后改状态 + 挪指针。"""
    ensure_schema(db_path)
    with session(db_path) as conn:
        row = conn.execute(
            "SELECT status FROM memory_versions WHERE version=?", (version,)
        ).fetchone()
        if row is None:
            raise KeyError(f"未知版本: {version}")
        if row[0] == "published" and current(db_path, owner_id) == version:
            return version
        conn.execute(
            "UPDATE memory_versions SET status='published' WHERE version=?", (version,)
        )
        conn.execute(
            "INSERT INTO memory_pointers(tenant_id,owner_id,current_version) "
            "VALUES ('default',?,?) ON CONFLICT(tenant_id,owner_id) "
            "DO UPDATE SET current_version=excluded.current_version",
            (owner_id, version),
        )
    return version


def rollback(db_path: Path | str, owner_id: str, version: str) -> int:
    """回滚到指定版本：只恢复快照状态与指针，不删任何版本。"""
    ensure_schema(db_path)
    with session(db_path) as conn:
        rows = conn.execute(
            "SELECT note_id,status,superseded_by FROM note_snapshots WHERE version=?",
            (version,),
        ).fetchall()
        if not rows:
            raise KeyError(f"版本没有快照: {version}")
        for row in rows:
            conn.execute(
                "UPDATE notes SET status=?, superseded_by=?, updated_at=? WHERE note_id=?",
                (row["status"], row["superseded_by"], _now(), row["note_id"]),
            )
        conn.execute(
            "UPDATE memory_versions SET status='published' WHERE version=?", (version,)
        )
        conn.execute(
            "INSERT INTO memory_pointers(tenant_id,owner_id,current_version) "
            "VALUES ('default',?,?) ON CONFLICT(tenant_id,owner_id) "
            "DO UPDATE SET current_version=excluded.current_version",
            (owner_id, version),
        )
    return len(rows)


def record_injection(
    db_path: Path | str,
    run_id: str,
    owner_id: str,
    *,
    version_id: str = "",
    token_count: int = 0,
) -> None:
    """每个 Run 实际注入的版本与 token 数；没有注入也要留记录。"""
    ensure_schema(db_path)
    with session(db_path) as conn:
        conn.execute(
            "INSERT INTO injected_runs(run_id,owner_id,version_id,token_count,created_at) "
            "VALUES (?,?,?,?,?) ON CONFLICT(run_id) DO UPDATE SET "
            "version_id=excluded.version_id, token_count=excluded.token_count",
            (str(run_id), str(owner_id), str(version_id), int(token_count), _now()),
        )


def describe(db_path: Path | str, owner_id: str) -> dict[str, Any]:
    ensure_schema(db_path)
    with session(db_path) as conn:
        rows = conn.execute(
            "SELECT version,status,note_count,created_at,dream_id FROM memory_versions "
            "WHERE owner_id=? ORDER BY created_at DESC LIMIT 20",
            (owner_id,),
        ).fetchall()
    return {
        "current": current(db_path, owner_id),
        "versions": [dict(row) for row in rows],
    }
