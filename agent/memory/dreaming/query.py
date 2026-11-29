"""Memory 查询层：只读聚合，供控制台渲染；缺数据返回 recorded=False。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agent.memory.dreaming.notes import NoteStore
from agent.memory.dreaming.schema import session
from agent.memory.dreaming.transcripts import TranscriptStore


def default_db() -> Path:
    from agent.config import MEMORY_DIR

    return Path(MEMORY_DIR) / "dreaming.db"


def _db(db_path: Path | None = None) -> Path:
    return Path(db_path or default_db())


def overview(db_path: Path | None = None) -> dict[str, Any]:
    path = _db(db_path)
    if not path.is_file():
        return {"recorded": False, "note": "尚无 Dreaming 数据库，先跑 backfill"}
    tr, ns = TranscriptStore(path), NoteStore(path)
    with session(path) as conn:
        by_status = {
            row[0]: int(row[1])
            for row in conn.execute(
                "SELECT status, COUNT(*) FROM notes GROUP BY status"
            ).fetchall()
        }
        versions = int(conn.execute("SELECT COUNT(*) FROM memory_versions").fetchone()[0])
        dreams = int(conn.execute("SELECT COUNT(*) FROM dreams").fetchone()[0])
        last = conn.execute(
            "SELECT dream_id, status, finished_at, manifest_json FROM dreams "
            "ORDER BY finished_at DESC LIMIT 1"
        ).fetchone()
        injected = conn.execute(
            "SELECT version_id, owner_id, token_count, created_at FROM injected_versions "
            "ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
    return {
        "recorded": True,
        "transcripts": tr.count(),
        "notes": ns.count(),
        "notes_by_status": by_status,
        "versions": versions,
        "dreams": dreams,
        "last_dream": dict(last) if last else None,
        "injected": dict(injected) if injected else None,
        "db_path": str(path),
    }


def notes(
    db_path: Path | None = None,
    *,
    status: str = "",
    limit: int = 100,
    cursor: str = "",
) -> dict[str, Any]:
    path = _db(db_path)
    if not path.is_file():
        return {"recorded": False, "items": []}
    rows = NoteStore(path).list_notes(status=status, limit=limit, cursor=cursor)
    items = [
        {
            "note_id": row["note_id"],
            "owner_id": row["owner_id"],
            "type": row["type"],
            "scope": row["scope"],
            "content": row["content"],
            "status": row["status"],
            "confidence": row["confidence"],
            "importance": row["importance"],
            "source_incomplete": bool(row["source_incomplete"]),
            "source_count": len(row.get("source_ids") or []),
            "superseded_by": row["superseded_by"],
            "updated_at": row["updated_at"],
        }
        for row in rows
    ]
    return {"recorded": True, "items": items}


def transcripts(
    db_path: Path | None = None, *, limit: int = 50, before_ts: str = ""
) -> dict[str, Any]:
    path = _db(db_path)
    if not path.is_file():
        return {"recorded": False, "items": []}
    rows = list(TranscriptStore(path).iter_events(limit=limit, before_ts=before_ts))
    items = [
        {
            "event_id": row["event_id"],
            "owner_id": row["owner_id"],
            "event_type": row["event_type"],
            "role": row["role"],
            "content": row["content"][:500],
            "ts": row["ts"],
            "channel": row["channel"],
            "source_kind": row["source_kind"],
        }
        for row in rows
    ]
    return {"recorded": bool(items), "items": items}


def dreams(db_path: Path | None = None, *, limit: int = 30) -> dict[str, Any]:
    path = _db(db_path)
    if not path.is_file():
        return {"recorded": False, "items": []}
    with session(path) as conn:
        rows = conn.execute(
            "SELECT dream_id, owner_id, input_version, output_version, status, "
            "manifest_json, started_at, finished_at, error FROM dreams "
            "ORDER BY finished_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        changes = {
            row[0]: int(row[1])
            for row in conn.execute(
                "SELECT dream_id, COUNT(*) FROM dream_changes GROUP BY dream_id"
            ).fetchall()
        }
    items = []
    for row in rows:
        item = dict(row)
        try:
            item["manifest"] = json.loads(item.pop("manifest_json") or "{}")
        except json.JSONDecodeError:
            item["manifest"] = {}
        item["changes"] = changes.get(item["dream_id"], 0)
        items.append(item)
    return {"recorded": bool(items), "items": items}


def versions_view(db_path: Path | None = None, *, owner_id: str = "") -> dict[str, Any]:
    path = _db(db_path)
    if not path.is_file():
        return {"recorded": False, "owner_id": owner_id}
    from agent.memory.dreaming import versions

    owner = str(owner_id or "").strip()
    if not owner:
        with session(path) as conn:
            row = conn.execute(
                "SELECT owner_id FROM memory_versions ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
        owner = str(row[0]) if row else "global"
    data = versions.describe(path, owner)
    data["recorded"] = True
    data["owner_id"] = owner
    data["freeze"] = versions.freeze(path, owner)
    return data


def representations_view(
    db_path: Path | None = None, *, owner_id: str = ""
) -> dict[str, Any]:
    path = _db(db_path)
    if not path.is_file():
        return {"recorded": False, "owner_id": owner_id, "pages": [], "health": {}}
    from agent.memory.dreaming import representations

    owner = str(owner_id or "").strip()
    if not owner:
        with session(path) as conn:
            row = conn.execute(
                "SELECT owner_id FROM representations ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
        owner = str(row[0]) if row else "global"
    pages = representations.list_pages(path, owner)
    return {
        "recorded": bool(pages),
        "owner_id": owner,
        "pages": pages,
        "health": representations.health(path, owner),
    }


def run_injection(db_path: Path | None = None, run_id: str = "") -> dict[str, Any]:
    path = _db(db_path)
    if not path.is_file():
        return {"recorded": False}
    with session(path) as conn:
        row = conn.execute(
            "SELECT * FROM injected_runs WHERE run_id=?", (str(run_id),)
        ).fetchone()
    if not row:
        return {"recorded": False}
    return {"recorded": True, **dict(row)}


def conflicts(db_path: Path | None = None, *, limit: int = 50) -> dict[str, Any]:
    """DISPUTED 笔记：双方证据并列，供人工裁决。"""
    path = _db(db_path)
    if not path.is_file():
        return {"recorded": False, "items": []}
    with session(path) as conn:
        rows = conn.execute(
            "SELECT note_id, owner_id, scope, type, content, updated_at "
            "FROM notes WHERE status='DISPUTED' ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        items = []
        for row in rows:
            sources = conn.execute(
                "SELECT event_id, quoted_text FROM note_sources WHERE note_id=?",
                (row["note_id"],),
            ).fetchall()
            items.append(
                {
                    **dict(row),
                    "sources": [dict(s) for s in sources],
                }
            )
    return {"recorded": bool(items), "items": items}


def diff_versions(
    db_path: Path | None, from_version: str, to_version: str
) -> dict[str, Any]:
    """两个 memory 版本的差异：新增 / 删除 / 状态变化。"""
    path = _db(db_path)
    if not path.is_file():
        return {"recorded": False, "added": [], "removed": [], "changed": []}
    with session(path) as conn:
        def _snap(version: str) -> dict[str, dict]:
            rows = conn.execute(
                "SELECT note_id, status, content FROM note_snapshots WHERE version=?",
                (version,),
            ).fetchall()
            return {row["note_id"]: dict(row) for row in rows}

        before = _snap(from_version)
        after = _snap(to_version)
    if not before or not after:
        return {
            "recorded": False,
            "from": from_version,
            "to": to_version,
            "added": [],
            "removed": [],
            "changed": [],
            "note": "版本快照缺失",
        }
    added = [
        {"note_id": nid, **after[nid]} for nid in sorted(set(after) - set(before))
    ]
    removed = [
        {"note_id": nid, **before[nid]} for nid in sorted(set(before) - set(after))
    ]
    changed = [
        {
            "note_id": nid,
            "from_status": before[nid]["status"],
            "to_status": after[nid]["status"],
            "content": after[nid]["content"],
        }
        for nid in sorted(set(before) & set(after))
        if before[nid]["status"] != after[nid]["status"]
    ]
    return {
        "recorded": True,
        "from": from_version,
        "to": to_version,
        "added": added,
        "removed": removed,
        "changed": changed,
    }


def injected(db_path: Path | None = None) -> dict[str, Any]:
    path = _db(db_path)
    if not path.is_file():
        return {"recorded": False, "content": "", "token_count": 0, "note_ids": []}
    with session(path) as conn:
        row = conn.execute(
            "SELECT version_id, owner_id, content, token_count, note_ids, created_at "
            "FROM injected_versions ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
    if not row:
        return {"recorded": False, "content": "", "token_count": 0, "note_ids": []}
    item = dict(row)
    try:
        item["note_ids"] = json.loads(item["note_ids"] or "[]")
    except json.JSONDecodeError:
        item["note_ids"] = []
    with session(path) as conn:
        rows = conn.execute(
            "SELECT i.note_id, i.reason, i.score, n.content "
            "FROM injected_items i LEFT JOIN notes n ON n.note_id=i.note_id "
            "WHERE i.version_id=? ORDER BY i.score DESC",
            (item["version_id"],),
        ).fetchall()
    item["items"] = [dict(entry) for entry in rows]
    return {"recorded": True, **item}
