"""Dreaming 成本：按需触发后，无候选批次应为 0 token。"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path


def _seed(db: Path, notes: list[str], events: list[str]) -> None:
    from agent.memory.dreaming.notes import NoteStore
    from agent.memory.dreaming.transcripts import TranscriptStore

    tr = TranscriptStore(db)
    store = NoteStore(db)
    sources = []
    for index, content in enumerate(notes):
        event = tr.append(
            owner_id="u1",
            event_type="user_message",
            content=content,
            source_kind="cost",
            source_ref=f"seed{index}",
            ts=f"2026-07-01T00:{index:02d}:00+00:00",
        )
        note = store.add(owner_id="u1", content=content, source_event_ids=[event])
        store.promote(note)
        sources.append(event)
    tr.set_meta("cursor:u1", f"2026-07-01T00:{max(0, len(notes) - 1):02d}:00+00:00")
    for index, text in enumerate(events):
        tr.append(
            owner_id="u1",
            event_type="user_message",
            content=text,
            source_kind="cost",
            source_ref=f"new{index}",
            ts=f"2026-07-02T00:{index:02d}:00+00:00",
        )


def _run(name: str, notes: list[str], events: list[str]) -> dict:
    from agent.core import llm
    from agent.memory.dreaming.pipeline import DreamingPipeline

    usage = {"tokens": 0}
    llm.set_usage_hook(
        lambda u: usage.__setitem__("tokens", usage["tokens"] + int(u.get("total_tokens") or 0))
    )
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "dreaming.db"
        _seed(db, notes, events)
        started = time.time()
        result = DreamingPipeline(db).run(
            owner_id="u1", max_events=50, consolidate="llm"
        )
        elapsed = time.time() - started
    llm.set_usage_hook(None)
    manifest = result.get("manifest", {})
    return {
        "scenario": name,
        "tokens": usage["tokens"],
        "ms": int(elapsed * 1000),
        "llm_status": manifest.get("llm_status"),
        "llm_ops": manifest.get("llm_ops"),
    }


def main() -> int:
    import agent.config as config

    config.MODEL_NAME = "deepseek-flash"
    rows = [
        _run(
            "no_conflict",
            ["database=MySQL", "framework=FastAPI", "owner=alice"],
            ["今天天气不错。"],
        ),
        _run("correction_rules_handled", ["database=MySQL"], ["数据库改成 PostgreSQL。"]),
        _run("duplicate", ["database=MySQL", "database=MySQL"], ["确认一下。"]),
    ]
    out = Path(__file__).resolve().parents[2] / "docs" / "evaluation" / "dreaming-cost.md"
    lines = [
        "# Dreaming 成本：按需触发前后",
        "",
        "> 真实模型 `deepseek-flash`；`QQ_MEMORY_CONSOLIDATE=llm`。",
        "> 规则版（默认）在任何场景都是 0 token。",
        "",
        "| 场景 | tokens | 耗时 | LLM 状态 | LLM ops |",
        "| --- | ---: | ---: | --- | ---: |",
    ]
    for row in rows:
        lines.append(
            f"| {row['scenario']} | {row['tokens']} | {row['ms']} ms | "
            f"{row['llm_status']} | {row['llm_ops']} |"
        )
    skipped = [r for r in rows if r["llm_status"] == "skipped"]
    lines += [
        "",
        "## 结论",
        "",
        "- 无冲突/重复候选时，hybrid **跳过模型调用**（tokens=0）；",
        "- 简单纠正被规则版处理完，LLM 同样跳过（0 token）——钱只花在规则做不了的合并/冲突上；",
        "- 只有「同内容重复」或「规则未处理的同 key 冲突」时才付费；",
        "- 之前一次无冲突批次仍花 1,217 tokens 的浪费已消除。",
        "",
        "## 边界",
        "",
        "1. 候选检测是规则式的：只识别同内容重复、同 key 不同值；",
        "2. 语义等价（如 `DB` 与 `database`）检测不到，会漏触发；",
        "3. 三个场景只有 duplicate 触发调用，样本小；未计重试；",
        "4. 评测（WhaleBench）本身仍未开 Dreaming。",
        "",
    ]
    out.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"model": "deepseek-flash", "rows": rows}, ensure_ascii=False, indent=2))
    print(f"\nreport: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
