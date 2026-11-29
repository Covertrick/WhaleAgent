"""Runtime Metrics：只从真实事件累计，不生成模拟指标。

数据来源全部写进输出的 ``source`` 字段；没有采集到的指标返回 ``recorded=False``
而不是 0，避免把「没测」伪装成「很好」。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable

NOT_RECORDED = {"value": None, "recorded": False}


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(round((p / 100.0) * (len(ordered) - 1)))))
    return ordered[index]


def _summary(values: list[float], *, unit: str, source: str) -> dict[str, Any]:
    return {
        "p50": percentile(values, 50),
        "p95": percentile(values, 95),
        "p99": percentile(values, 99),
        "min": min(values) if values else None,
        "max": max(values) if values else None,
        "samples": len(values),
        "unit": unit,
        "source": source,
        "recorded": bool(values),
    }


def compute_metrics(
    traces: Iterable[dict],
    *,
    intent_rows: Iterable[dict] = (),
) -> dict[str, Any]:
    """traces: [{"run_id","status","records":[...]}]；intent_rows: 账本 intent 字典。"""
    run_statuses: list[str] = []
    tool_outcomes: list[str] = []
    model_latencies: list[float] = []
    tool_latencies: list[float] = []
    stage_latencies: dict[str, list[float]] = {}
    plan_invalidations = 0
    scripted_steps = 0
    runs_with_plan = 0
    total_tokens = 0
    runs_with_tokens = 0

    for trace in traces:
        status = str(trace.get("status") or "")
        if status:
            run_statuses.append(status)
        records = trace.get("records") or []
        has_plan = False
        for record in records:
            kind = record.get("type")
            if kind == "stage.end":
                stage = str(record.get("stage") or "")
                duration = record.get("duration_ms")
                if stage:
                    has_plan = has_plan or stage == "plan"
                    if isinstance(duration, (int, float)):
                        stage_latencies.setdefault(stage, []).append(float(duration))
            elif kind == "model.step":
                latency = record.get("latency_ms")
                if isinstance(latency, (int, float)):
                    model_latencies.append(float(latency))
                if record.get("llm_calls") == 0:
                    scripted_steps += 1
            elif kind == "tool.end":
                tool_outcomes.append(str(record.get("outcome") or "unknown"))
                latency = record.get("latency_ms")
                if isinstance(latency, (int, float)):
                    tool_latencies.append(float(latency))
            elif kind == "plan.invalidated":
                plan_invalidations += 1
            elif kind == "run.finish":
                usage = record.get("total_usage") or {}
                tokens = usage.get("total_tokens")
                if isinstance(tokens, (int, float)) and tokens:
                    total_tokens += int(tokens)
                    runs_with_tokens += 1
        if has_plan:
            runs_with_plan += 1

    intents = list(intent_rows)
    unknown = [i for i in intents if str(i.get("status")) == "unknown"]
    with_recovery = [i for i in unknown if i.get("recovery")]
    succeeded_runs = [s for s in run_statuses if s == "succeeded"]
    terminal = [s for s in run_statuses if s in ("succeeded", "failed", "aborted", "unknown", "cancelled")]
    tool_ok = [o for o in tool_outcomes if o == "succeeded"]

    def ratio(numerator: int, denominator: int, *, source: str, unit: str = "ratio") -> dict:
        return {
            "value": (numerator / denominator) if denominator else None,
            "numerator": numerator,
            "denominator": denominator,
            "unit": unit,
            "source": source,
            "recorded": bool(denominator),
        }

    metrics: dict[str, Any] = {
        "runs_total": {
            "value": len(run_statuses),
            "unit": "runs",
            "source": "harness/traces + run.finish.status",
            "recorded": bool(run_statuses),
        },
        "run_success_rate": ratio(
            len(succeeded_runs),
            len(terminal),
            source="run.finish.status == succeeded",
        ),
        "tool_success_rate": ratio(
            len(tool_ok),
            len(tool_outcomes),
            source="tool.end.outcome == succeeded",
        ),
        "unknown_intent_rate": ratio(
            len(unknown),
            len(intents),
            source="ledger.intents[].status == unknown",
        ),
        "recovery_coverage": ratio(
            len(with_recovery),
            len(unknown),
            source="ledger.intents[].recovery on unknown",
        ),
        "stale_plan_rate": ratio(
            plan_invalidations,
            runs_with_plan,
            source="trace.plan.invalidated / runs with plan stage",
        ),
        "scripted_model_steps": {
            "value": scripted_steps,
            "samples": len(model_latencies),
            "unit": "steps",
            "source": "model.step.llm_calls == 0",
            "recorded": bool(model_latencies),
        },
        "model_latency_ms": _summary(
            model_latencies, unit="ms", source="model.step.latency_ms"
        ),
        "tool_latency_ms": _summary(
            tool_latencies, unit="ms", source="tool.end.latency_ms"
        ),
        "total_tokens": {
            "value": total_tokens,
            "runs_with_usage": runs_with_tokens,
            "unit": "tokens",
            "source": "run.finish.total_usage.total_tokens",
            "recorded": bool(runs_with_tokens),
        },
        "sqlite_lock_waits": {
            **NOT_RECORDED,
            "unit": "count",
            "reason": "SQLite 锁等待未埋点（S2 只设了 busy_timeout）",
        },
        "sse_disconnects": {
            **NOT_RECORDED,
            "unit": "count",
            "reason": "SSE 断连未计数（preview 只捕获异常）",
        },
    }

    for stage in ("state", "plan", "retrieval", "tool_select", "context"):
        metrics[f"stage_{stage}_ms"] = _summary(
            stage_latencies.get(stage, []),
            unit="ms",
            source=f"stage.end[{stage}].duration_ms",
        )

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "window": {"runs": len(run_statuses), "intents": len(intents)},
        "metrics": metrics,
    }


def collect(limit: int = 50) -> dict[str, Any]:
    """从真实存储收集：最近 N 条 trace + 对应账本 intents。"""
    from agent.harness.store import HarnessStore
    from agent.observability.trace_store import list_traces, read_trace

    store = HarnessStore()
    traces: list[dict] = []
    intents: list[dict] = []
    for row in list_traces(limit=limit):
        run_id = row.get("trace_id") or row.get("run_id") or ""
        if not run_id:
            continue
        data = read_trace(run_id) or {"records": []}
        run = store.load(run_id)
        traces.append(
            {
                "run_id": run_id,
                "status": (run.status if run else row.get("status")) or "",
                "records": data["records"],
            }
        )
        if run:
            intents.extend(
                {
                    "intent_id": i.intent_id,
                    "status": i.status,
                    "recovery": i.recovery,
                    "skill": i.skill,
                }
                for i in run.intents
            )
    return compute_metrics(traces, intent_rows=intents)
