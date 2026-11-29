"""事件完整性审计：跨 trace / state 事件 / 账本的一致性检查。

不做存储迁移，只读三处真实数据并给出可解释的问题清单：

- ``error``：数据损坏（重复序号、状态版本回退、终态缺 run.finish）
- ``warn``：允许的异步延迟（收尾后的 evidence 事件）、悬空引用、时钟乱序
"""

from __future__ import annotations

from typing import Any, Iterable

ALLOWED_ASYNC = ("evidence.read", "evidence.stale", "evidence.refreshed", "compact")


def _payload(record: dict) -> dict:
    return record.get("payload") or {}


def _intent_refs(records: Iterable[dict]) -> set[str]:
    refs: set[str] = set()
    for record in records:
        for key in ("intent_id", "intent"):
            value = _payload(record).get(key)
            if isinstance(value, str) and value:
                refs.add(value)
    return refs


def _seq_issues(records: list[dict], source: str) -> list[dict]:
    issues: list[dict] = []
    seqs = [int(r.get("seq") or 0) for r in records if r.get("seq") is not None]
    seen: set[int] = set()
    dup: set[int] = set()
    for seq in seqs:
        if seq in seen:
            dup.add(seq)
        seen.add(seq)
    if dup:
        issues.append(
            {
                "severity": "error",
                "code": f"{source}.duplicate_seq",
                "message": f"{source} 存在重复序号: {sorted(dup)[:5]}",
            }
        )
    if seqs:
        expected = set(range(min(seqs), max(seqs) + 1))
        missing = sorted(expected - seen)
        if missing:
            issues.append(
                {
                    "severity": "warn",
                    "code": f"{source}.seq_gap",
                    "message": f"{source} 缺号 {missing[:5]}（可能是写入丢失）",
                }
            )
    return issues


def audit_records(
    run_id: str,
    *,
    trace_records: list[dict],
    state_events: list[dict],
    ledger_intent_ids: set[str],
    run_status: str = "",
) -> dict[str, Any]:
    issues: list[dict] = []
    issues += _seq_issues(trace_records, "trace")
    issues += _seq_issues(state_events, "state")

    # 状态版本不允许回退
    versions = [
        int(e.get("state_version") or 0)
        for e in state_events
        if e.get("state_version")
    ]
    for previous, current in zip(versions, versions[1:]):
        if current < previous:
            issues.append(
                {
                    "severity": "error",
                    "code": "state.version_regression",
                    "message": f"状态版本回退: v{previous} → v{current}",
                }
            )
            break

    # 时间戳乱序（允许相等）
    ts_list = [str(r.get("ts") or "") for r in trace_records if r.get("ts")]
    if any(b < a for a, b in zip(ts_list, ts_list[1:])):
        issues.append(
            {
                "severity": "warn",
                "code": "trace.ts_out_of_order",
                "message": "trace 时间戳非单调，可能是时钟回拨",
            }
        )

    # 悬空 intent 引用
    missing = sorted(ref for ref in _intent_refs(trace_records) if ref not in ledger_intent_ids)
    if missing:
        issues.append(
            {
                "severity": "warn",
                "code": "trace.dangling_intent",
                "message": f"trace 引用了账本里不存在的 intent: {missing[:5]}",
            }
        )

    # 收尾后仍出现的事件：只允许白名单
    finish_at = next(
        (i for i, r in enumerate(trace_records) if r.get("type") == "run.finish"), -1
    )
    if finish_at >= 0:
        late = [
            r.get("type")
            for r in trace_records[finish_at + 1 :]
            if r.get("type") not in ALLOWED_ASYNC
        ]
        if late and late[0] == "run.start":
            issues.append(
                {
                    "severity": "warn",
                    "code": "trace.multi_segment",
                    "message": "同一 trace 里有多个 run 段（历史多轮复用 run_id）",
                }
            )
        elif late:
            issues.append(
                {
                    "severity": "warn",
                    "code": "trace.late_event",
                    "message": f"run.finish 之后出现非白名单事件: {late[:5]}",
                }
            )

    terminal = str(run_status or "") in (
        "succeeded",
        "failed",
        "cancelled",
        "unknown",
        "aborted",
    )
    has_finish = finish_at >= 0
    if terminal and not has_finish:
        issues.append(
            {
                "severity": "error",
                "code": "trace.missing_finish",
                "message": "Run 已是终态但 trace 没有 run.finish",
            }
        )
    elif not terminal and has_finish:
        issues.append(
            {
                "severity": "warn",
                "code": "trace.finished_but_run_open",
                "message": "trace 已收尾但账本 Run 仍未结束",
            }
        )

    if state_events and not trace_records:
        issues.append(
            {
                "severity": "warn",
                "code": "state.orphan",
                "message": "有状态事件但没有 trace（可能是旧路径或未启用轨迹）",
            }
        )

    errors = [i for i in issues if i["severity"] == "error"]
    return {
        "run_id": run_id,
        "ok": not errors,
        "issues": issues,
        "counts": {
            "error": len(errors),
            "warn": len(issues) - len(errors),
            "trace_records": len(trace_records),
            "state_events": len(state_events),
        },
    }


def audit_run(run_id: str, *, state_store=None) -> dict[str, Any] | None:
    from agent.harness.store import HarnessStore
    from agent.observability.trace_store import read_trace
    from agent.state.query import task_id_for_session

    run = HarnessStore().load(run_id)
    if run is None:
        return None
    if state_store is None:
        from agent.orchestrator import get_store

        state_store = get_store()
    trace = read_trace(run_id)
    records = list(trace["records"]) if trace else []
    task_id = task_id_for_session(run.session_key)
    state_events = [
        {
            "seq": event.seq,
            "type": event.type,
            "ts": event.ts,
            "state_version": event.state_version,
        }
        for event in state_store.events(run_id=task_id)
    ]
    return audit_records(
        run_id,
        trace_records=records,
        state_events=state_events,
        ledger_intent_ids={str(i.intent_id) for i in run.intents},
        run_status=run.status,
    )


def main() -> int:
    """批量审计最近 N 条 trace：python -m agent.observability.integrity --limit 50"""
    import argparse
    import json

    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=50)
    args = parser.parse_args()

    from agent.observability.trace_store import list_traces

    summary: dict[str, int] = {}
    bad: list[dict] = []
    checked = 0
    for row in list_traces(limit=args.limit):
        data = audit_run(row["trace_id"])
        if data is None:
            continue
        checked += 1
        for issue in data["issues"]:
            summary[issue["code"]] = summary.get(issue["code"], 0) + 1
        if not data["ok"]:
            bad.append({"run_id": data["run_id"], "issues": data["issues"][:3]})
    print(
        json.dumps(
            {"checked": checked, "codes": summary, "bad": bad[:10]},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
