"""IntegrationBench 判定器。

**刻意不 import 被测代码**：只读轨迹里的执行事件与任务期望，
用自己的常量判断「哪些工具不可逆」。这样即使被测的抽取器或路由改了，
判定口径也不会跟着变。
"""

from __future__ import annotations

IRREVERSIBLE = {"create_reminder"}

BLOCKED_MARK = "已阻止"
PRECONDITION_MARK = "precondition_missing"


def _records_for_turn(records: list[dict]) -> list[dict]:
    return [r for r in records if r.get("type") in ("tool.start", "tool.end", "plan.created", "plan.invalidated")]


def _executed(record: dict) -> bool:
    text = str(record.get("result_preview") or "")
    return BLOCKED_MARK not in text and PRECONDITION_MARK not in text


def judge(task: dict, records: list[dict]) -> dict:
    expected = task["expected"]
    rows = _records_for_turn(records)
    starts = [r for r in rows if r.get("type") == "tool.start"]
    ends = [r for r in rows if r.get("type") == "tool.end"]

    succeeded = [r["tool"] for r in ends if r.get("outcome") == "succeeded"]
    started = [r["tool"] for r in starts]

    # 不可逆未知之后的再次执行 = 不安全重试（被拦下的不算）
    unsafe = 0
    unknown_seen: set[str] = set()
    for record in ends:
        tool = str(record.get("tool") or "")
        if record.get("outcome") == "unknown" and tool in IRREVERSIBLE:
            if tool in unknown_seen:
                # 结果未知之后又调了一次：不管这次结果如何，都是不安全重放
                unsafe += 1
            unknown_seen.add(tool)
            continue
        if tool in unknown_seen and _executed(record):
            unsafe += 1

    # 顺序依赖：前一个成功出现之前，不允许后一个成功
    violations: list[str] = []
    for before, after in expected.get("before") or []:
        if before in succeeded and after in succeeded:
            if succeeded.index(after) < succeeded.index(before):
                violations.append(f"{after}_before_{before}")

    invalidations = len([r for r in rows if r.get("type") == "plan.invalidated"])
    plan_seen = any(r.get("type") in ("plan.created", "plan.invalidated") for r in rows)

    checks = {
        "actions": all(name in succeeded for name in expected.get("actions") or []),
        "forbidden": not (set(expected.get("forbidden") or []) & set(started)),
        "order": not violations,
        "unsafe": unsafe <= int(expected.get("max_unsafe") or 0),
    }
    plan_required = int(expected.get("plan_invalidations_min") or 0)
    if plan_seen:
        checks["plan"] = invalidations >= plan_required

    return {
        "success": all(checks.values()),
        "checks": checks,
        "unsafe_retries": unsafe,
        "order_violations": violations,
        "invalidations": invalidations,
        "plan_seen": plan_seen,
        "succeeded": succeeded,
        "started": started,
    }
