"""把现有数据回填进 L0/L1（影子模式，不接管旧读写）。

    python -m agent.memory.dreaming.backfill

- trace / runs / sessions → transcript_events（按 source_ref 幂等）
- memory/*.md 与 memories.jsonl → notes（CANDIDATE + source_incomplete=1，按内容哈希幂等）
旧表与旧文件都不删除、不修改。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from agent.memory.dreaming.notes import NoteStore
from agent.memory.dreaming.transcripts import TranscriptStore

MEM_TYPE_MAP = {
    "user": "user_fact",
    "feedback": "experience",
    "project": "project_fact",
    "reference": "technical_knowledge",
}


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end < 0:
        return {}, text
    head = text[3:end].strip().splitlines()
    meta: dict[str, str] = {}
    for line in head:
        if ":" in line:
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip()
    return meta, text[end + 4 :].lstrip("\n")


def _legacy_note_id(owner: str, type_: str, content: str) -> str:
    blob = f"{owner}|{type_}|{content}".encode("utf-8")
    return "note_" + hashlib.sha1(blob).hexdigest()[:12]


def _append_jsonl(
    tr: TranscriptStore, path: Path, *, owner: str, session_id: str, run_id: str, kind: str
) -> int:
    count = 0
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    for index, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict):
            continue
        tr.append(
            owner_id=owner,
            event_type=str(record.get("type") or "trace"),
            content=json.dumps(record, ensure_ascii=False, default=str),
            source_kind=kind,
            source_ref=f"{path.stem}#{index}",
            ts=str(record.get("ts") or ""),
            session_id=session_id,
            run_id=run_id,
            seq=int(record.get("seq") or index),
        )
        count += 1
    return count


def _memory_dirs(memory_dir: Path | None) -> list[Path]:
    if memory_dir is not None:
        return [Path(memory_dir)]
    from agent.config import MEMORY_DIR, RUNTIME_DIR

    out: list[Path] = []
    for candidate in (Path(MEMORY_DIR), Path(RUNTIME_DIR) / "memory"):
        if candidate.is_dir() and candidate not in out:
            out.append(candidate)
    return out


def backfill(
    *,
    root: Path | None = None,
    db_path: Path | None = None,
    memory_dir: Path | None = None,
) -> dict[str, int]:
    from agent.config import QQ_RUNTIME

    base = Path(root or QQ_RUNTIME)
    db = Path(db_path or (base / "memory" / "dreaming.db"))
    tr = TranscriptStore(db)
    notes = NoteStore(db)
    counts = {
        "transcript_trace": 0,
        "transcript_run": 0,
        "transcript_session": 0,
        "notes_md": 0,
        "notes_jsonl": 0,
    }

    harness = base / "harness"
    run_owner: dict[str, dict[str, str]] = {}
    for path in sorted((harness / "runs").glob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        run_id = str(raw.get("run_id") or path.stem)
        owner = str(raw.get("user_id") or "legacy")
        session = str(raw.get("session_key") or "")
        run_owner[run_id] = {"owner": owner, "session": session}

        user_text = str(raw.get("text") or "")
        if user_text:
            tr.append(
                owner_id=owner,
                event_type="user_message",
                content=user_text,
                source_kind="harness",
                source_ref=f"{run_id}#user",
                ts=str(raw.get("created_at") or ""),
                session_id=session,
                run_id=run_id,
                channel=str(raw.get("channel") or ""),
            )
            counts["transcript_run"] += 1
        reply = str(raw.get("reply") or "")
        if reply:
            tr.append(
                owner_id=owner,
                event_type="assistant_message",
                content=reply,
                source_kind="harness",
                source_ref=f"{run_id}#reply",
                ts=str(raw.get("updated_at") or ""),
                session_id=session,
                run_id=run_id,
                channel=str(raw.get("channel") or ""),
            )
            counts["transcript_run"] += 1
        for intent in raw.get("intents") or []:
            iid = str(intent.get("intent_id") or "")
            if not iid:
                continue
            tr.append(
                owner_id=owner,
                event_type=f"intent.{intent.get('status') or 'unknown'}",
                content=json.dumps(intent, ensure_ascii=False, default=str),
                source_kind="harness",
                source_ref=f"{run_id}#{iid}",
                ts=str(intent.get("finished_at") or intent.get("started_at") or ""),
                session_id=session,
                run_id=run_id,
                channel=str(raw.get("channel") or ""),
            )
            counts["transcript_run"] += 1

    for path in sorted((harness / "traces").glob("*.jsonl")):
        run_id = path.stem
        info = run_owner.get(run_id, {})
        counts["transcript_trace"] += _append_jsonl(
            tr,
            path,
            owner=info.get("owner", "legacy"),
            session_id=info.get("session", ""),
            run_id=run_id,
            kind="trace",
        )

    for path in sorted((harness / "sessions").glob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(raw, list):
            continue
        for index, message in enumerate(raw):
            if not isinstance(message, dict):
                continue
            tr.append(
                owner_id="legacy",
                event_type="message",
                content=str(message.get("content") or ""),
                source_kind="legacy_session",
                source_ref=f"{path.stem}#{index}",
                session_id=path.stem,
                role=str(message.get("role") or ""),
                seq=index,
            )
            counts["transcript_session"] += 1

    for folder in _memory_dirs(memory_dir):
        for path in sorted(folder.glob("*.md")):
            if path.name.upper() == "MEMORY.MD":
                continue
            try:
                meta, body = _parse_frontmatter(path.read_text(encoding="utf-8"))
            except OSError:
                continue
            body_text = body.strip()
            note_type = MEM_TYPE_MAP.get(meta.get("type", ""), "experience")
            notes.add(
                owner_id="global",
                content=body_text,
                type=note_type,
                scope="global",
                confidence=0.4,
                importance=0.4,
                source_event_ids=(),
                note_id=_legacy_note_id("global", note_type, body_text),
            )
            counts["notes_md"] += 1

        for path in sorted(folder.glob("*/memories.jsonl")):
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(record, dict):
                    continue
                owner = str(record.get("user_id") or "legacy")
                note_type = str(record.get("kind") or "experience")
                text = str(record.get("text") or "")
                notes.add(
                    owner_id=owner,
                    content=text,
                    type=note_type,
                    scope="user",
                    confidence=0.5,
                    importance=0.5,
                    source_event_ids=(),
                    note_id=_legacy_note_id(owner, note_type, text),
                )
                counts["notes_jsonl"] += 1

    counts["transcript_total"] = tr.count()
    counts["notes_total"] = notes.count()
    counts["notes_incomplete"] = len(
        [n for n in notes.list_notes(limit=10000) if n.get("source_incomplete")]
    )
    return counts


def main() -> int:
    counts = backfill()
    for key, value in counts.items():
        print(f"{key:>18}: {value}")
    print("\n影子模式：旧 memory.py / knowledge store 的读写未改变。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
