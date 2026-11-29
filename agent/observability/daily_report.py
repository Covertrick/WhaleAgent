"""Phase F 每日指标：从真实存储汇总，未采集项显式 null。

    python -m agent.observability.daily_report --date 2026-11-29
"""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Any

from agent.observability.runtime_metrics import classify_run

NULL = {"value": None, "recorded": False}


def _bounds(day: date) -> tuple[str, str]:
    tz = datetime.now().astimezone().tzinfo
    start = datetime.combine(day, time.min, tzinfo=tz).isoformat()
    end = datetime.combine(day, time.max, tzinfo=tz).isoformat()
    return start, end


def _same_day(ts: str, day: date) -> bool:
    """按本地时区判断（存储是 UTC；直接字符串比较会跨日错位）。"""
    if not ts:
        return False
    try:
        value = datetime.fromisoformat(str(ts))
    except ValueError:
        return False
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone().date() == day


def _in_day(ts: str, start: str, end: str) -> bool:
    return bool(ts) and start <= ts <= end


def collect_day(
    day: date | None = None,
    *,
    root: Path | None = None,
    dreaming_db: Path | None = None,
) -> dict[str, Any]:
    from agent.config import MEMORY_DIR, QQ_RUNTIME

    day = day or datetime.now().astimezone().date()
    base = Path(root or QQ_RUNTIME)
    start, end = _bounds(day)

    runs_dir = base / "harness" / "runs"
    traces_dir = base / "harness" / "traces"
    kinds: dict[str, dict[str, int]] = {}
    unknown_intents = 0
    intents_total = 0
    runs_total = 0
    succeeded = 0
    failed = 0
    tokens = 0
    plan_invalidations = 0
    tool_calls = 0

    for path in sorted(runs_dir.glob("*.json")):
        try:
            run = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        created = str(run.get("created_at") or "")
        if not _same_day(created, day):
            continue
        runs_total += 1
        kind = classify_run(
            channel=str(run.get("channel") or ""),
            user_id=str(run.get("user_id") or ""),
        )
        bucket = kinds.setdefault(kind, {"runs": 0, "succeeded": 0, "failed": 0})
        bucket["runs"] += 1
        status = str(run.get("status") or "")
        if status == "succeeded":
            succeeded += 1
            bucket["succeeded"] += 1
        elif status in ("failed", "aborted"):
            failed += 1
            bucket["failed"] += 1
        for intent in run.get("intents") or []:
            intents_total += 1
            if str(intent.get("status")) == "unknown":
                unknown_intents += 1

        trace = traces_dir / f"{path.stem}.jsonl"
        if trace.is_file():
            for line in trace.read_text(encoding="utf-8").splitlines():
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                kind_type = str(record.get("type") or "")
                if kind_type == "run.finish":
                    usage = record.get("total_usage") or {}
                    tokens += int(usage.get("total_tokens") or 0)
                elif kind_type == "plan.invalidated":
                    plan_invalidations += 1
                elif kind_type == "tool.end":
                    tool_calls += 1

    memory = {"superseded": 0, "disputed": 0, "dreams": 0, "dream_tokens": 0}
    db = Path(dreaming_db or (Path(MEMORY_DIR) / "dreaming.db"))
    if db.is_file():
        from agent.memory.dreaming.schema import session

        try:
            with session(db) as conn:
                memory["superseded"] = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM notes WHERE status='SUPERSEDED' AND updated_at BETWEEN ? AND ?",
                        (start, end),
                    ).fetchone()[0]
                )
                memory["disputed"] = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM notes WHERE status='DISPUTED' AND updated_at BETWEEN ? AND ?",
                        (start, end),
                    ).fetchone()[0]
                )
                rows = conn.execute(
                    "SELECT manifest_json FROM dreams WHERE finished_at BETWEEN ? AND ?",
                    (start, end),
                ).fetchall()
                memory["dreams"] = len(rows)
                for row in rows:
                    try:
                        memory["dream_tokens"] += int(
                            json.loads(row[0] or "{}").get("token_cost") or 0
                        )
                    except json.JSONDecodeError:
                        continue
        except Exception:
            pass

    return {
        "day": day.isoformat(),
        "window": {"start": start, "end": end, "tz": str(datetime.now().astimezone().tzinfo)},
        "runs": {
            "total": runs_total,
            "succeeded": succeeded,
            "failed": failed,
            "success_rate": (succeeded / runs_total) if runs_total else None,
            "by_kind": kinds,
            "source": "harness/runs/*.json created_at",
        },
        "intents": {
            "total": intents_total,
            "unknown": unknown_intents,
            "unknown_rate": (unknown_intents / intents_total) if intents_total else None,
            "source": "ledger.intents[].status",
        },
        "memory": {
            **memory,
            "corrections": memory["superseded"] + memory["disputed"],
            "source": "dreaming.db notes/dreams 当日更新",
        },
        "plan": {
            "invalidations": plan_invalidations,
            "tool_calls": tool_calls,
            "tokens": tokens,
            "source": "trace plan.invalidated / tool.end / run.finish.total_usage",
        },
        "retrieval_errors": {**NULL, "reason": "检索错误未单独计数"},
        "unnecessary_model_calls": {**NULL, "reason": "无法判定「不必要」，需人工标注"},
        "service_exceptions": {
            "value": failed,
            "recorded": True,
            "source": "run.status in failed/aborted",
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", default="")
    args = parser.parse_args()
    day = date.fromisoformat(args.date) if args.date else None
    print(json.dumps(collect_day(day), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
