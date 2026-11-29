"""LLM 参与的 Consolidate：只做「合并 / 纠正 / 保持」，输出候选后立即校验。

安全约束：
- 只能引用给定的 note_id 与 event_id；
- 新建内容必须能追溯到已有来源或新事件；
- 任何非法引用整条 op 丢弃（不静默改记忆）；
- 不触碰 TaskState。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent.memory.dreaming.notes import NoteStore
from agent.memory.dreaming.transcripts import TranscriptStore

PROMPT = (
    "你是记忆整理器，只做三件事：合并重复、纠正被新证据推翻的旧记忆、保持不确定的。\n"
    "严格输出 JSON：{\"ops\":[ ... ]}，每个 op 是以下之一：\n"
    "{\"type\":\"merge\",\"note_ids\":[\"note_a\",\"note_b\"],\"content\":\"合并后内容\",\"reason\":\"\"}\n"
    "{\"type\":\"supersede\",\"old_id\":\"note_a\",\"content\":\"新内容\",\"source_event_ids\":[\"ev_1\"],\"reason\":\"\"}\n"
    "{\"type\":\"keep\",\"note_id\":\"note_a\"}\n"
    "规则：只能引用给定 id；新内容必须来自给定信息；不确定就 keep；禁止编造。\n"
)


@dataclass
class OpResult:
    kind: str
    ok: bool
    detail: str
    new_note_id: str = ""


def _extract_json(text: str) -> dict:
    raw = str(text or "").strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型没有返回 JSON")
    return json.loads(raw[start : end + 1])


def _prompt_payload(notes: list[dict], events: list[dict]) -> str:
    payload = {
        "notes": [
            {
                "note_id": n["note_id"],
                "content": n["content"],
                "status": n["status"],
                "sources": n["source_ids"],
            }
            for n in notes
        ],
        "new_events": [
            {"event_id": e["event_id"], "content": e["content"][:400]}
            for e in events
        ],
    }
    return PROMPT + "\n" + json.dumps(payload, ensure_ascii=False)


def _note_key(content: str) -> str:
    head = str(content or "").split("=", 1)[0].strip()
    return head if "=" in str(content or "") else ""


def conflict_candidates(notes: list[dict], events: list[dict]) -> list[str]:
    """只在「可能合并/纠正」时返回非空：同内容重复、同 key 不同值。"""
    reasons: list[str] = []
    seen: dict[str, str] = {}
    for note in notes:
        content = str(note.get("content") or "")
        if content in seen:
            reasons.append(f"duplicate:{content[:40]}")
        seen[content] = note["note_id"]
    by_key: dict[str, set[str]] = {}
    for note in notes:
        key = _note_key(note.get("content") or "")
        if key:
            by_key.setdefault(key, set()).add(str(note.get("content")))
    from agent.memory.state_engine import extract_claims

    for event in events:
        for claim in extract_claims(str(event.get("content") or ""), 0, last_key=""):
            values = by_key.get(claim.key)
            if values and f"{claim.key}={claim.value}" not in values:
                reasons.append(f"correction:{claim.key}")
    return reasons


def consolidate(
    db_path: Path | str,
    owner_id: str,
    *,
    model_step=None,
    max_ops: int = 20,
    budget_events: int = 50,
    demand_only: bool = True,
) -> dict[str, Any]:
    notes = NoteStore(db_path)
    tr = TranscriptStore(db_path)
    cursor = tr.get_meta(f"cursor:{owner_id}")
    events = list(tr.iter_events(owner_id=owner_id, after_ts=cursor, limit=budget_events))
    active = [
        n
        for n in notes.list_notes(owner_id=owner_id, limit=200)
        if n["status"] in ("CANDIDATE", "VERIFIED")
    ]
    if not active:
        return {"status": "noop", "reason": "no_notes", "applied": []}
    if not events:
        return {"status": "noop", "reason": "no_new_events", "applied": []}
    candidates = conflict_candidates(active, events)
    if demand_only and not candidates:
        return {
            "status": "skipped",
            "reason": "no_candidates",
            "applied": [],
            "candidates": 0,
        }

    if model_step is None:
        from agent.core.model_step import model_step as _default

        model_step = _default
    message = model_step(
        [
            {"role": "system", "content": "你只输出 JSON。"},
            {"role": "user", "content": _prompt_payload(active, events)},
        ],
        None,
        max_tokens=1500,
        temperature=0,
    )
    try:
        payload = _extract_json(str(message.get("content") or ""))
    except (ValueError, json.JSONDecodeError) as exc:
        return {"status": "invalid", "reason": f"parse: {exc}", "applied": []}

    by_id = {n["note_id"]: n for n in active}
    event_ids = {e["event_id"] for e in events}
    applied: list[dict] = []
    for raw_op in (payload.get("ops") or [])[:max_ops]:
        if not isinstance(raw_op, dict):
            continue
        kind = str(raw_op.get("type") or "")
        if kind == "keep":
            applied.append({"kind": "keep", "ok": True, "detail": raw_op.get("note_id", "")})
            continue
        if kind == "merge":
            ids = [str(item) for item in raw_op.get("note_ids") or []]
            content = str(raw_op.get("content") or "").strip()
            if len(ids) < 2 or any(i not in by_id for i in ids) or not content:
                applied.append({"kind": "merge", "ok": False, "detail": "invalid_refs"})
                continue
            sources: list[str] = []
            for i in ids:
                sources.extend(by_id[i]["source_ids"])
            new_id = notes.add(
                owner_id=owner_id,
                content=content[:500],
                type=by_id[ids[0]]["type"],
                scope=by_id[ids[0]]["scope"],
                confidence=0.8,
                importance=max(float(by_id[i]["importance"]) for i in ids),
                source_event_ids=sorted(set(sources)),
                status="VERIFIED",
            )
            for i in ids:
                notes.supersede(i, new_id)
            applied.append({"kind": "merge", "ok": True, "detail": ",".join(ids), "new_note_id": new_id})
            continue
        if kind == "supersede":
            old_id = str(raw_op.get("old_id") or "")
            content = str(raw_op.get("content") or "").strip()
            cited = [str(item) for item in raw_op.get("source_event_ids") or []]
            if old_id not in by_id or not content or any(c not in event_ids for c in cited):
                applied.append({"kind": "supersede", "ok": False, "detail": "invalid_refs"})
                continue
            sources = list(by_id[old_id]["source_ids"]) + cited
            new_id = notes.add(
                owner_id=owner_id,
                content=content[:500],
                type=by_id[old_id]["type"],
                scope=by_id[old_id]["scope"],
                confidence=0.85,
                importance=float(by_id[old_id]["importance"]),
                source_event_ids=sorted(set(sources)),
                status="VERIFIED",
            )
            notes.supersede(old_id, new_id)
            applied.append({"kind": "supersede", "ok": True, "detail": old_id, "new_note_id": new_id})
            continue
        applied.append({"kind": kind or "unknown", "ok": False, "detail": "unknown_op"})

    ok_ops = len([item for item in applied if item["ok"] and item["kind"] != "keep"])
    return {
        "status": "applied" if ok_ops else "no_change",
        "notes": len(active),
        "events": len(events),
        "candidates": len(candidates),
        "applied": applied,
        "ok_ops": ok_ops,
    }
