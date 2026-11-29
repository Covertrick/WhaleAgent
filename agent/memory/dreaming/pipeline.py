"""Dreaming 五阶段管线：Orient → Gather → Consolidate → Prune → Validate/Publish。

v1 是确定性实现（不调模型）：用 ``extract_claims`` 抽取事实候选，规则合并/纠正，
每步留 dream_changes 审计。任何验证失败都只写 candidate 版本，不切指针。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent.memory.dreaming.notes import NoteStore
from agent.memory.dreaming.schema import connect, session
from agent.memory.dreaming.transcripts import TranscriptStore

TOKEN_CHAR = 4  # 粗估：4 字符 ≈ 1 token


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // TOKEN_CHAR)


def _preference(text: str) -> bool:
    return any(cue in text for cue in ("以后", "偏好", "记住", "每次都", "习惯"))


class DreamingPipeline:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.tr = TranscriptStore(self.db_path)
        self.notes = NoteStore(self.db_path)
        with session(self.db_path) as conn:
            conn.executescript("")

    # —— 版本 ——
    def current_version(self, owner_id: str) -> str:
        with session(self.db_path) as conn:
            row = conn.execute(
                "SELECT current_version FROM memory_pointers WHERE tenant_id='default' AND owner_id=?",
                (owner_id,),
            ).fetchone()
        return str(row[0]) if row else ""

    def _publish(self, *, owner_id: str, dream_id: str) -> str:
        from agent.memory.dreaming import versions

        version = versions.stage(self.db_path, owner_id, dream_id=dream_id)
        versions.publish(self.db_path, owner_id, version)
        return version

    def rollback(self, *, owner_id: str, version: str) -> int:
        with session(self.db_path) as conn:
            rows = conn.execute(
                "SELECT note_id,status,superseded_by FROM note_snapshots WHERE version=?",
                (version,),
            ).fetchall()
            if not rows:
                raise KeyError(version)
            for row in rows:
                conn.execute(
                    "UPDATE notes SET status=?, superseded_by=?, updated_at=? WHERE note_id=?",
                    (row["status"], row["superseded_by"], _now(), row["note_id"]),
                )
            conn.execute(
                "INSERT INTO memory_pointers(tenant_id,owner_id,current_version) "
                "VALUES ('default',?,?) ON CONFLICT(tenant_id,owner_id) "
                "DO UPDATE SET current_version=excluded.current_version",
                (owner_id, version),
            )
        return len(rows)

    # —— 注入层 ——
    def build_injected(self, *, owner_id: str, budget_tokens: int = 400) -> dict[str, Any]:
        notes = [
            n
            for n in self.notes.list_notes(owner_id=owner_id, status="VERIFIED", limit=200)
        ]
        from agent.memory.dreaming import access

        notes.sort(key=lambda n: (-access.score(n), n["updated_at"]), reverse=False)
        lines: list[str] = []
        used: list[str] = []
        chosen: list[tuple[str, str, float]] = []
        tokens = 0
        for note in notes:
            line = f"- {note['content']} [{note['note_id']}]"
            cost = _estimate_tokens(line)
            if tokens + cost > budget_tokens:
                continue
            lines.append(line)
            used.append(note["note_id"])
            chosen.append(
                (
                    note["note_id"],
                    f"importance={float(note['importance']):.2f} "
                    f"access={int(note.get('access_count') or 0)} status=VERIFIED",
                    float(note["importance"]),
                )
            )
            tokens += cost
        content = "# Injected Memory\n\n" + "\n".join(lines) if lines else ""
        version_id = f"inj_{uuid.uuid4().hex[:10]}"
        with session(self.db_path) as conn:
            conn.execute(
                "INSERT INTO injected_versions(version_id,owner_id,content,token_count,note_ids,created_at) "
                "VALUES (?,?,?,?,?,?)",
                (version_id, owner_id, content, tokens, json.dumps(used), _now()),
            )
            for note_id, reason, score in chosen:
                conn.execute(
                    "INSERT OR REPLACE INTO injected_items(version_id,note_id,reason,score) "
                    "VALUES (?,?,?,?)",
                    (version_id, note_id, reason, score),
                )
        access.touch(self.db_path, used)
        return {
            "version_id": version_id,
            "content": content,
            "token_count": tokens,
            "note_ids": used,
        }

    def current_injected(self, owner_id: str) -> dict[str, Any] | None:
        with session(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM injected_versions WHERE owner_id=? ORDER BY created_at DESC LIMIT 1",
                (owner_id,),
            ).fetchone()
        return dict(row) if row else None

    # —— 主流程 ——
    def run(
        self,
        *,
        owner_id: str,
        budget_tokens: int = 400,
        max_events: int = 200,
        validate_hook=None,
        consolidate: str = "rules",
        consolidate_model=None,
    ) -> dict[str, Any]:
        from agent.memory.state_engine import extract_claims

        dream_id = f"dream_{uuid.uuid4().hex[:10]}"
        started = _now()
        cursor_key = f"cursor:{owner_id}"
        cursor = self.tr.get_meta(cursor_key)
        events = list(
            self.tr.iter_events(owner_id=owner_id, after_ts=cursor, limit=max_events)
        )
        manifest = {
            "dream_id": dream_id,
            "owner_id": owner_id,
            "input_version": self.current_version(owner_id),
            "transcript_cursor": cursor,
            "events": len(events),
            "notes_created": 0,
            "notes_merged": 0,
            "notes_corrected": 0,
            "notes_staled": 0,
            "injected_context_changed": False,
        }
        if not events:
            return {"status": "noop", "manifest": manifest}

        changes: list[dict] = []
        last_key = ""
        for event in events:
            from agent.memory.dreaming.sanitize import sanitize

            text = sanitize(str(event.get("content") or "").strip())
            if not text or event.get("role") not in (None, "", "user"):
                continue
            if event.get("event_type") not in ("user_message", "message"):
                continue
            if _preference(text):
                content = text
                note_type, scope, key, value = "user_preference", "user", "preference", ""
            else:
                claims = [
                    c
                    for c in extract_claims(text, 0, last_key=last_key)
                    if c.kind == "fact"
                ]
                if not claims:
                    continue
                claim = claims[-1]
                last_key = claim.key
                note_type, scope, key, value = (
                    "project_fact",
                    claim.scope or "default",
                    claim.key,
                    claim.value,
                )
                content = f"{key}={value}"
            existing = [
                n
                for n in self.notes.list_notes(owner_id=owner_id, limit=10000)
                if n["type"] == note_type and n["scope"] == scope
            ]
            same_value = next((n for n in existing if n["content"] == content), None)
            if same_value is not None:
                with session(self.db_path) as conn:
                    conn.execute(
                        "INSERT OR IGNORE INTO note_sources(note_id,event_id,quoted_text) "
                        "VALUES (?,?,?)",
                        (same_value["note_id"], event["event_id"], text[:200]),
                    )
                manifest["notes_merged"] += 1
                changes.append(
                    {
                        "entity_id": same_value["note_id"],
                        "change": "merge_source",
                        "reason": "duplicate_content",
                    }
                )
                continue

            note_id = self.notes.add(
                owner_id=owner_id,
                content=content,
                type=note_type,
                scope=scope,
                confidence=0.7,
                importance=0.6,
                source_event_ids=[event["event_id"]],
                quoted={event["event_id"]: text[:200]},
                status="VERIFIED",
            )
            manifest["notes_created"] += 1
            changes.append(
                {"entity_id": note_id, "change": "create", "reason": event["event_type"]}
            )
            if key and value:
                # 只淘汰「同一个 key」的旧值；不同 key 的记忆不能被误伤
                def _same_key(text: str) -> bool:
                    head = text.split("=", 1)[0].strip()
                    return "=" in text and head == key

                older = [
                    n
                    for n in existing
                    if n["status"] == "VERIFIED"
                    and n["content"] != content
                    and _same_key(n["content"])
                ]
                for old in older:
                    self.notes.supersede(old["note_id"], note_id)
                    manifest["notes_corrected"] += 1
                    changes.append(
                        {
                            "entity_id": old["note_id"],
                            "change": "supersede",
                            "reason": f"new_value:{key}={value}",
                        }
                    )

        # 验证：所有 VERIFIED 必须有来源，且来源属于同一 owner
        for note in self.notes.list_notes(owner_id=owner_id, status="VERIFIED", limit=10000):
            ids = note.get("source_ids") or []
            if not ids:
                self.notes.mark(note["note_id"], "CANDIDATE")
                manifest["notes_staled"] += 1
                changes.append(
                    {"entity_id": note["note_id"], "change": "demote_no_source", "reason": "validation"}
                )
            for event_id in ids:
                owner = self.tr.owner_of(event_id)
                if owner and owner != owner_id:
                    raise ValueError("跨用户来源，拒绝发布")

        if validate_hook is not None:
            validate_hook(manifest)

        if consolidate == "llm":
            # hybrid：规则负责「创建」，LLM 只负责在既有记忆里合并/纠正
            from agent.memory.dreaming.consolidate_llm import consolidate as llm_consolidate

            import os

            demand = os.getenv("QQ_MEMORY_CONSOLIDATE_DEMAND", "1").strip() != "0"
            llm_result = llm_consolidate(
                self.db_path,
                owner_id,
                model_step=consolidate_model,
                demand_only=demand,
            )
            manifest["llm_status"] = llm_result.get("status")
            manifest["llm_ops"] = int(llm_result.get("ok_ops") or 0)

        version = self._publish(owner_id=owner_id, dream_id=dream_id)
        injected = self.build_injected(owner_id=owner_id, budget_tokens=budget_tokens)
        manifest["output_version"] = version
        manifest["injected_context_changed"] = bool(injected["content"])
        manifest["injected_tokens"] = injected["token_count"]
        manifest["notes_total"] = self.notes.count()
        new_cursor = str(events[-1].get("ts") or cursor)
        self.tr.set_meta(cursor_key, new_cursor)

        with session(self.db_path) as conn:
            conn.execute(
                "INSERT INTO dreams(dream_id,owner_id,input_version,output_version,status,"
                "manifest_json,started_at,finished_at,error) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    dream_id,
                    owner_id,
                    manifest["input_version"],
                    version,
                    "published",
                    json.dumps(manifest, ensure_ascii=False),
                    started,
                    _now(),
                    "",
                ),
            )
            for change in changes:
                conn.execute(
                    "INSERT INTO dream_changes(dream_id,entity_kind,entity_id,change,reason,"
                    "source_event_ids) VALUES (?,?,?,?,?,?)",
                    (
                        dream_id,
                        "note",
                        change["entity_id"],
                        change["change"],
                        change.get("reason", ""),
                        "",
                    ),
                )
        return {"status": "published", "manifest": manifest, "changes": changes}
