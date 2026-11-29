"""查询层：把 Run / TaskState / Intent / Plan / Trace 组装成前端可直接渲染的视图。

原则：**前端不推导状态**。这里给出的每个字段要么来自账本，要么来自状态快照，
要么来自事件；没有记录的字段显式标 ``recorded=False``，不补造。
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from agent.state.protocol import TaskState
from agent.state.store import TaskStateStore


def task_id_for_session(session_key: str) -> str:
    """通道约定：一个会话一个任务。与 ``channel/turn.py`` 的 ``task:{session_key}`` 一致。"""
    return f"task:{session_key}"


# —— 纯函数（可单测，不依赖磁盘）——
def diff_states(before: TaskState | None, after: TaskState | None) -> dict[str, Any]:
    if before is None or after is None:
        return {
            "recorded": False,
            "changes": [],
            "note": "缺少版本快照",
        }
    old_facts = before.active_facts()
    new_facts = after.active_facts()
    changes: list[dict] = []
    for slot_id in sorted(set(old_facts) | set(new_facts)):
        if slot_id not in old_facts:
            changes.append(
                {
                    "field": slot_id,
                    "operation": "ADD",
                    "old_value": None,
                    "new_value": new_facts[slot_id],
                    "reason": after.reason,
                    "updated_by": after.updated_by,
                    "state_version": after.version,
                }
            )
        elif slot_id not in new_facts:
            changes.append(
                {
                    "field": slot_id,
                    "operation": "REMOVE",
                    "old_value": old_facts[slot_id],
                    "new_value": None,
                    "reason": after.reason,
                    "updated_by": after.updated_by,
                    "state_version": after.version,
                }
            )
        elif old_facts[slot_id] != new_facts[slot_id]:
            changes.append(
                {
                    "field": slot_id,
                    "operation": "CHANGE",
                    "old_value": old_facts[slot_id],
                    "new_value": new_facts[slot_id],
                    "reason": after.reason,
                    "updated_by": after.updated_by,
                    "state_version": after.version,
                }
            )

    def _cons(state: TaskState) -> set[tuple[str, str, int]]:
        return set(state.constraint_tuples())

    old_cons, new_cons = _cons(before), _cons(after)
    for item in sorted(new_cons - old_cons):
        changes.append(
            {
                "field": f"constraint:{item[0]}",
                "operation": "ADD",
                "old_value": None,
                "new_value": f"{item[1]} (polarity={item[2]})",
                "reason": after.reason,
                "updated_by": after.updated_by,
                "state_version": after.version,
            }
        )
    for item in sorted(old_cons - new_cons):
        changes.append(
            {
                "field": f"constraint:{item[0]}",
                "operation": "REMOVE",
                "old_value": f"{item[1]} (polarity={item[2]})",
                "new_value": None,
                "reason": after.reason,
                "updated_by": after.updated_by,
                "state_version": after.version,
            }
        )

    superseded = [
        asdict(record)
        for record in after.superseded
        if record not in before.superseded
    ]
    return {
        "recorded": True,
        "from_version": before.version,
        "to_version": after.version,
        "changes": changes,
        "superseded": superseded,
        "from_reason": before.reason,
        "to_reason": after.reason,
        "to_updated_by": after.updated_by,
    }


def map_intents(run: Any) -> list[dict]:
    """账本 → 前端视图。没有记录的字段标 False，不假装有回执。"""
    out: list[dict] = []
    for intent in getattr(run, "intents", []) or []:
        data = intent.to_dict() if hasattr(intent, "to_dict") else dict(intent)
        out.append(
            {
                "intent_id": data.get("intent_id"),
                "operation_id": data.get("intent_id"),
                "skill": data.get("skill"),
                "version": data.get("version"),
                "status": data.get("status"),
                "effect_class": data.get("effect_class"),
                "recovery": data.get("recovery"),
                "args_hash": data.get("args_hash"),
                "idempotency_key": data.get("idempotency_key"),
                "started_at": data.get("started_at"),
                "finished_at": data.get("finished_at"),
                "result_digest": data.get("result_digest"),
                "error": data.get("error"),
                "usage": data.get("usage") or {},
                # 以下字段当前没有独立记录
                "receipt_recorded": False,
                "receipt": None,
                "residual_race_recorded": False,
            }
        )
    return out


def plans_from_records(records: list[dict]) -> dict[str, Any]:
    """从 trace 的 plan.* 事件重建计划视图。只有开局快照时如实说明。"""
    snapshots = [r for r in records if r.get("type") == "plan.snapshot"]
    created = [r for r in records if r.get("type") == "plan.created"]
    invalidated = [r for r in records if r.get("type") == "plan.invalidated"]
    nodes: list[dict] = []
    if snapshots:
        for node in snapshots[0].get("nodes") or []:
            item = dict(node)
            if "depends_on" not in item and item.get("depends_on_nodes"):
                item["depends_on"] = list(item["depends_on_nodes"])
            nodes.append({**item, "status_recorded": False})
    timeline = [
        {
            "type": "plan.created",
            "plan_id": r.get("plan_id"),
            "task_state_version": r.get("task_state_version"),
            "dependencies": r.get("dependencies"),
            "cause": r.get("cause"),
            "ts": r.get("ts"),
        }
        for r in created
    ] + [
        {
            "type": "plan.invalidated",
            "plan_id": r.get("plan_id"),
            "reason": r.get("reason"),
            "from_version": r.get("from_version"),
            "to_version": r.get("to_version"),
            "ts": r.get("ts"),
        }
        for r in invalidated
    ]
    return {
        "nodes": nodes,
        "timeline": timeline,
        "node_status_recorded": False,
        "note": (
            "有创建/失效事件，但没有节点图：ReAct 路径不产生 PlanNode，"
            "只有 EGAA 的 plan.snapshot 才有节点"
            if timeline and not nodes
            else (
                "只有计划快照与创建/失效事件；节点级状态流转未记录"
                if nodes
                else "该 Run 没有计划事件（可能走的是旧路径或未启用计划）"
            )
        ),
    }


def evidence_from_records(records: list[dict]) -> dict[str, Any]:
    """从 trace 的 evidence.* 事件重建证据板。没有记录就如实说没有。"""
    reads: list[dict] = []
    timeline: list[dict] = []
    for record in records:
        kind = record.get("type")
        if kind == "evidence.read":
            reads.append(
                {
                    "evidence_id": record.get("evidence_id"),
                    "path": record.get("path"),
                    "source_hash": record.get("source_hash"),
                    "revision": record.get("revision"),
                    "query": record.get("query"),
                    "status": record.get("status") or "VALID",
                    "ts": record.get("ts"),
                }
            )
            timeline.append({"type": kind, "path": record.get("path"), "ts": record.get("ts")})
        elif kind in ("evidence.stale", "evidence.refreshed"):
            timeline.append(
                {
                    "type": kind,
                    "path": record.get("path"),
                    "old_hash": record.get("old_hash"),
                    "new_hash": record.get("new_hash"),
                    "ts": record.get("ts"),
                }
            )
    return {
        "recorded": bool(reads),
        "items": reads,
        "timeline": timeline,
        "note": "" if reads else "该 Run 没有 evidence 事件（读取未经过 Vault 检索）",
    }


# —— 读取真实存储 ——
def list_runs(limit: int = 50) -> list[dict]:
    from agent.harness.trace import list_traces

    return list_traces(limit=limit)


def run_bundle(run_id: str, *, state_store: TaskStateStore | None = None) -> dict | None:
    from agent.harness.store import HarnessStore
    from agent.harness.trace import trace_for

    run = HarnessStore().load(run_id)
    if run is None:
        return None
    trace = trace_for(run_id) or {}
    task_id = task_id_for_session(run.session_key)
    store = state_store or TaskStateStore()
    has_state = store.exists(task_id)
    return {
        "run_id": run.run_id,
        "status": run.status,
        "channel": run.channel,
        "session_key": run.session_key,
        "text": run.text,
        "reply": run.reply,
        "error": run.error,
        "policy": f"{run.policy_name}@{run.policy_version}",
        "created_at": run.created_at,
        "updated_at": run.updated_at,
        "task_id": task_id,
        "state_recorded": has_state,
        "state_version": store.load(task_id).version if has_state else None,
        "memory_snapshot": getattr(run, "memory_snapshot", {}) or {},
        "intents": map_intents(run),
        "decisions": trace.get("decisions") or [],
    }


def state_snapshot(task_id: str, store: TaskStateStore) -> dict | None:
    if not store.exists(task_id):
        return None
    state = store.load(task_id)
    return {
        "task_id": state.task_id,
        "version": state.version,
        "goal": state.goal,
        "status": state.status,
        "facts": [
            {
                "slot_id": slot.slot_id,
                "value": slot.value,
                "status": slot.status,
                "provenance": slot.provenance,
                "confidence": slot.confidence,
            }
            for slot in state.facts
        ],
        "constraints": [
            {
                "key": slot.key,
                "value": slot.value,
                "polarity": slot.polarity,
                "status": slot.status,
            }
            for slot in state.constraints
        ],
        "completed_actions": list(state.completed_actions),
        "updated_at": state.updated_at,
        "updated_by": state.updated_by,
        "reason": state.reason,
    }


def state_history(task_id: str, store: TaskStateStore) -> list[dict]:
    return [
        {
            "version": state.version,
            "parent_version": state.parent_version,
            "updated_at": state.updated_at,
            "updated_by": state.updated_by,
            "reason": state.reason,
            "facts": len(state.active_facts()),
            "constraints": len(state.constraint_tuples()),
        }
        for state in store.history(task_id)
    ]


def state_diff(task_id: str, from_version: int, to_version: int, store: TaskStateStore) -> dict:
    before = store.at_version(task_id, from_version)
    after = store.at_version(task_id, to_version)
    result = diff_states(before, after)
    result.update({"task_id": task_id})
    return result


def run_state_diff(
    run_id: str, from_version: int, to_version: int, store: TaskStateStore
) -> dict | None:
    from agent.harness.store import HarnessStore

    run = HarnessStore().load(run_id)
    if run is None:
        return None
    return state_diff(task_id_for_session(run.session_key), from_version, to_version, store)


def run_plans(run_id: str) -> dict | None:
    from agent.observability.trace_store import read_trace

    data = read_trace(run_id)
    if data is None:
        return None
    return plans_from_records(data["records"])


def run_evidence(run_id: str) -> dict | None:
    from agent.observability.trace_store import read_trace

    data = read_trace(run_id)
    if data is None:
        return None
    return evidence_from_records(data["records"])


def run_timeline(run_id: str, store: TaskStateStore) -> dict | None:
    """回放用的合并时间线（trace + state），按时间排序，带 seq 与 state_version。"""
    from agent.harness.store import HarnessStore

    run = HarnessStore().load(run_id)
    if run is None:
        return None
    return {"run_id": run_id, "events": run_events(run_id, store)}


def run_events(run_id: str, store: TaskStateStore) -> list[dict]:
    """合并 trace 与 state 事件，按时间排序。未记录的一律不补。"""
    from agent.harness.store import HarnessStore
    from agent.observability.trace_store import read_trace

    run = HarnessStore().load(run_id)
    if run is None:
        return []
    task_id = task_id_for_session(run.session_key)
    rows: list[dict] = []
    trace = read_trace(run_id)
    if trace:
        for record in trace["records"]:
            rows.append(
                {
                    "source": "trace",
                    "type": record.get("type"),
                    "seq": record.get("seq"),
                    "ts": record.get("ts"),
                    "state_version": None,
                    "payload": {
                        k: v
                        for k, v in record.items()
                        if k not in ("type", "seq", "ts", "trace_id", "run_id")
                    },
                }
            )
    for event in store.events(run_id=task_id):
        rows.append(
            {
                "source": "state",
                "type": event.type,
                "seq": event.seq,
                "ts": event.ts,
                "state_version": event.state_version,
                "payload": event.payload,
            }
        )
    rows.sort(key=lambda item: (item.get("ts") or "", item.get("seq") or 0))
    return rows
