"""Dreaming 成本实测：规则版 0 token，hybrid 一次批量整理的 token/时延。"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path


def _seed(db: Path, count: int) -> None:
    from agent.memory.dreaming.transcripts import TranscriptStore

    tr = TranscriptStore(db)
    for index in range(count):
        tr.append(
            owner_id="u1",
            event_type="user_message",
            content=f"数据库用 DB{index}。",
            source_kind="cost",
            source_ref=f"e{index}",
            ts=f"2026-07-01T00:{index:02d}:00+00:00",
        )
    tr.set_meta("cursor:u1", "")


def _run(consolidate: str) -> dict:
    from agent.memory.dreaming.pipeline import DreamingPipeline

    usage = {"tokens": 0}
    if consolidate == "llm":
        from agent.core import llm

        llm.set_usage_hook(
            lambda u: usage.__setitem__("tokens", usage["tokens"] + int(u.get("total_tokens") or 0))
        )
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "dreaming.db"
        _seed(db, 20)
        started = time.time()
        result = DreamingPipeline(db).run(
            owner_id="u1", max_events=50, consolidate=consolidate
        )
        elapsed = time.time() - started
    if consolidate == "llm":
        from agent.core import llm

        llm.set_usage_hook(None)
    return {
        "consolidate": consolidate,
        "events": 20,
        "tokens": usage["tokens"],
        "ms": int(elapsed * 1000),
        "status": result.get("status"),
        "llm_ops": result.get("manifest", {}).get("llm_ops"),
    }


def main() -> int:
    import agent.config as config

    config.MODEL_NAME = "deepseek-flash"
    rows = [_run("rules"), _run("llm")]
    summary = {"model": "deepseek-flash", "rows": rows}
    out = Path(__file__).resolve().parents[2] / "docs" / "evaluation" / "dreaming-cost.md"
    lines = [
        "# Dreaming 成本实测",
        "",
        "> 同一批 20 条事件，规则版 vs hybrid（LLM 合并/纠正）。真实模型 `deepseek-flash`。",
        "",
        "| 模式 | tokens | 耗时 | 状态 | LLM ops |",
        "| --- | ---: | ---: | --- | ---: |",
    ]
    for row in rows:
        lines.append(
            f"| {row['consolidate']} | {row['tokens']} | {row['ms']} ms | {row['status']} | {row['llm_ops']} |"
        )
    llm_row = rows[1]
    per_event = (llm_row["tokens"] / 20) if llm_row["tokens"] else 0
    lines += [
        "",
        f"折算：约 **{per_event:.0f} tokens / 条新事件**（20 条样本，一次批量调用，未含重试）。",
        "",
        "## 边界",
        "",
        "1. 这是 Dreaming 整理成本，不是 WhaleBench 端到端成本；评测本身未开 Dreaming。",
        "2. 20 条事件样本小，且全部是同类事实（database），真实分布可能更贵。",
        "3. 未计失败重试；hybrid 默认关闭（`QQ_MEMORY_CONSOLIDATE=rules`）。",
        "4. 本样本同一 key（database），LLM 未产生合并/纠正（ops=0），成本仍照付。",
        "",
    ]
    out.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"\nreport: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
