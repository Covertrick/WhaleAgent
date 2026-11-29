"""L2 Memory Representations：把 VERIFIED notes 聚合成可导航的 Wiki 页面。

页面内容每行带 ``[note_id]``，保证每个陈述都能回溯到 L1 → L0。
不做 LLM 生成：v1 是确定性聚合，宁少不错。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent.memory.dreaming.notes import NoteStore
from agent.memory.dreaming.schema import session

LINK = re.compile(r"\[\[([^\]]+)\]\]")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _page_path(owner: str, kind: str, type_: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]", "_", owner)[:40] or "owner"
    return f"{kind}/{slug}/{type_}.md"


def build(
    db_path: Path | str, owner_id: str, *, tenant_id: str = "default"
) -> list[dict[str, Any]]:
    """按 type 聚合 VERIFIED notes，重建页面与来源；返回受影响页面。"""
    notes = NoteStore(db_path).list_notes(
        owner_id=owner_id, status="VERIFIED", limit=10000
    )
    groups: dict[tuple[str, str], list[dict]] = {}
    for note in notes:
        kind = "projects" if note["type"] in ("project_fact", "constraint") else "users"
        groups.setdefault((kind, note["type"]), []).append(note)

    pages: list[dict[str, Any]] = []
    with session(db_path) as conn:
        # 页面重建是幂等的：先清空该 owner 的旧页面与来源
        old = [
            row[0]
            for row in conn.execute(
                "SELECT rep_id FROM representations WHERE tenant_id=? AND owner_id=?",
                (tenant_id, owner_id),
            ).fetchall()
        ]
        for rep_id in old:
            conn.execute("DELETE FROM representation_sources WHERE rep_id=?", (rep_id,))
        conn.execute(
            "DELETE FROM representations WHERE tenant_id=? AND owner_id=?",
            (tenant_id, owner_id),
        )
        for (kind, note_type), items in sorted(groups.items()):
            path = _page_path(owner_id, kind, note_type)
            lines = [f"# {note_type}", ""]
            for note in sorted(items, key=lambda n: n["content"]):
                lines.append(f"- {note['content']} [{note['note_id']}]")
            content = "\n".join(lines) + "\n"
            rep_id = f"rep_{kind}_{note_type}_{len(pages)}"
            conn.execute(
                "INSERT INTO representations"
                "(rep_id,tenant_id,owner_id,kind,title,path,content,version,stale,updated_at) "
                "VALUES (?,?,?,?,?,?,?,1,0,?)",
                (rep_id, tenant_id, owner_id, kind, note_type, path, content, _now()),
            )
            for note in items:
                conn.execute(
                    "INSERT OR IGNORE INTO representation_sources(rep_id,note_id) VALUES (?,?)",
                    (rep_id, note["note_id"]),
                )
            pages.append(
                {
                    "rep_id": rep_id,
                    "path": path,
                    "kind": kind,
                    "title": note_type,
                    "notes": len(items),
                }
            )
    return pages


def list_pages(
    db_path: Path | str, owner_id: str, *, tenant_id: str = "default"
) -> list[dict[str, Any]]:
    with session(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM representations WHERE tenant_id=? AND owner_id=? ORDER BY path",
            (tenant_id, owner_id),
        ).fetchall()
        counts = {
            row[0]: int(row[1])
            for row in conn.execute(
                "SELECT rep_id, COUNT(*) FROM representation_sources GROUP BY rep_id"
            ).fetchall()
        }
    return [
        {
            "rep_id": row["rep_id"],
            "path": row["path"],
            "kind": row["kind"],
            "title": row["title"],
            "content": row["content"],
            "version": row["version"],
            "stale": bool(row["stale"]),
            "notes": counts.get(row["rep_id"], 0),
        }
        for row in rows
    ]


def get_page(
    db_path: Path | str, owner_id: str, path: str, *, tenant_id: str = "default"
) -> dict[str, Any] | None:
    with session(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM representations WHERE tenant_id=? AND owner_id=? AND path=?",
            (tenant_id, owner_id, path),
        ).fetchone()
        if row is None:
            return None
        sources = [
            r[0]
            for r in conn.execute(
                "SELECT note_id FROM representation_sources WHERE rep_id=?", (row["rep_id"],)
            ).fetchall()
        ]
    return {**dict(row), "source_note_ids": sources}


def health(db_path: Path | str, owner_id: str, *, tenant_id: str = "default") -> dict[str, Any]:
    """孤儿页、失效链接、无来源页。"""
    pages = list_pages(db_path, owner_id, tenant_id=tenant_id)
    paths = {page["path"] for page in pages}
    broken: list[dict[str, str]] = []
    orphans: list[str] = []
    unsourced: list[str] = []
    for page in pages:
        links = LINK.findall(page["content"])
        for link in links:
            if link not in paths:
                broken.append({"from": page["path"], "to": link})
        if not links:
            orphans.append(page["path"])
        if page["notes"] == 0:
            unsourced.append(page["path"])
    return {"pages": len(pages), "broken_links": broken, "orphans": orphans, "unsourced": unsourced}


def delete_propagation(
    db_path: Path | str, note_id: str, *, tenant_id: str = "default"
) -> dict[str, Any]:
    """删除一条 note 时，标记受影响页面 stale，并重建其 owner 的页面。"""
    with session(db_path) as conn:
        rows = conn.execute(
            "SELECT rep_id FROM representation_sources WHERE note_id=?", (note_id,)
        ).fetchall()
        reps = [r[0] for r in rows]
        for rep_id in reps:
            conn.execute(
                "UPDATE representations SET stale=1, updated_at=? WHERE rep_id=?",
                (_now(), rep_id),
            )
            conn.execute("DELETE FROM representation_sources WHERE rep_id=? AND note_id=?", (rep_id, note_id))
        owner_row = conn.execute(
            "SELECT owner_id FROM notes WHERE note_id=?", (note_id,)
        ).fetchone()
    rebuilt: list[dict[str, Any]] = []
    if owner_row:
        rebuilt = build(db_path, str(owner_row[0]), tenant_id=tenant_id)
    return {"affected_reps": reps, "rebuilt": rebuilt}
