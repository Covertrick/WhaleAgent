"""集成协议的六个核心对象：不可变快照 + 显式版本。

设计要点见 ``docs/architecture/data-protocol.md``：

- 任何状态修改都产生新对象，``version`` 单调 +1；
- 每次变更必须写 ``updated_by`` 与 ``reason``，否则拒绝；
- ``ExecutionResult.status == "unknown"`` 永远不算成功；
- ``ExecutionPlan`` 记录它依赖的状态版本与事实键，失效判定在 store 里做。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


VALID_STATUS = ("active", "paused", "blocked", "done", "aborted")
FACT_STATUS = ("active", "superseded", "stale")
EXEC_STATUS = ("succeeded", "failed", "unknown")
PLAN_STATUS = ("active", "invalidated", "completed", "superseded")


@dataclass(frozen=True)
class FactSlot:
    key: str
    value: str
    scope: str = "default"
    status: str = "active"
    confidence: float = 1.0
    provenance: str = ""
    valid_from: str = ""
    valid_to: str | None = None
    revision: int = 1

    def __post_init__(self) -> None:
        if self.status not in FACT_STATUS:
            raise ValueError(f"非法事实状态: {self.status}")

    @property
    def slot_id(self) -> str:
        return f"{self.key}@{self.scope}"

    @property
    def active(self) -> bool:
        return self.status == "active"


@dataclass(frozen=True)
class ConstraintSlot:
    key: str
    value: str
    polarity: int = 1
    scope: str = "default"
    provenance: str = ""
    status: str = "active"

    def as_tuple(self) -> tuple[str, str, int]:
        return (self.key, self.value, self.polarity)

    @property
    def active(self) -> bool:
        return self.status == "active"


@dataclass(frozen=True)
class SupersededRecord:
    key: str
    value: str
    scope: str
    reason: str
    at_version: int


@dataclass(frozen=True)
class TaskState:
    task_id: str
    version: int = 1
    parent_version: int = 0
    goal: str = ""
    status: str = "active"
    facts: tuple[FactSlot, ...] = ()
    constraints: tuple[ConstraintSlot, ...] = ()
    superseded: tuple[SupersededRecord, ...] = ()
    pending_actions: tuple[str, ...] = ()
    completed_actions: tuple[str, ...] = ()
    confidence: float = 1.0
    updated_at: str = field(default_factory=now_iso)
    updated_by: str = "init"
    reason: str = "created"

    def __post_init__(self) -> None:
        if self.status not in VALID_STATUS:
            raise ValueError(f"非法任务状态: {self.status}")
        if self.version < 1:
            raise ValueError("version 必须 >= 1")

    # —— 只读视图 ——
    def active_facts(self) -> dict[str, str]:
        return {slot.slot_id: slot.value for slot in self.facts if slot.active}

    def constraint_tuples(self) -> tuple[tuple[str, str, int], ...]:
        seen: list[tuple[str, str, int]] = []
        for slot in self.constraints:
            if not slot.active:
                continue
            item = slot.as_tuple()
            if item not in seen:
                seen.append(item)
        return tuple(seen)

    def fact(self, slot_id: str) -> FactSlot | None:
        for slot in self.facts:
            if slot.slot_id == slot_id:
                return slot
        return None

    # —— 派生新版本 ——
    def derive(
        self,
        *,
        updated_by: str,
        reason: str,
        **changes: Any,
    ) -> "TaskState":
        if not str(updated_by or "").strip():
            raise ValueError("derive 必须给 updated_by")
        if not str(reason or "").strip():
            raise ValueError("derive 必须给 reason")
        payload = {
            "task_id": self.task_id,
            "version": self.version + 1,
            "parent_version": self.version,
            "goal": self.goal,
            "status": self.status,
            "facts": self.facts,
            "constraints": self.constraints,
            "superseded": self.superseded,
            "pending_actions": self.pending_actions,
            "completed_actions": self.completed_actions,
            "confidence": self.confidence,
            "updated_at": now_iso(),
            "updated_by": str(updated_by),
            "reason": str(reason),
        }
        payload.update(changes)
        return TaskState(**payload)


@dataclass(frozen=True)
class DecisionContext:
    task_id: str
    task_state_version: int
    question: str = ""
    retrieval: tuple[dict, ...] = ()
    retrieval_confidence: float = 0.0
    budget_tokens: int = 0
    candidates: tuple[dict, ...] = ()
    open_items: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExecutionPlan:
    plan_id: str
    task_state_version: int
    dependencies: tuple[str, ...] = ()
    steps: tuple[str, ...] = ()
    status: str = "active"
    invalidated_by: str = ""
    # 只读的计划节点图（Phase C 原型）：默认空，不影响执行
    nodes: tuple[dict, ...] = ()

    def __post_init__(self) -> None:
        if self.status not in PLAN_STATUS:
            raise ValueError(f"非法计划状态: {self.status}")

    @property
    def active(self) -> bool:
        return self.status == "active"


@dataclass(frozen=True)
class ExecutionResult:
    intent_id: str
    tool: str
    status: str
    verified: bool = False
    evidence: tuple[str, ...] = ()
    error_kind: str = ""
    recovery_action: str = ""

    def __post_init__(self) -> None:
        if self.status not in EXEC_STATUS:
            raise ValueError(f"非法执行状态: {self.status}")

    @property
    def is_success(self) -> bool:
        """未知结果永远不算成功——不交给上层自行解释。"""
        return self.status == "succeeded" and self.verified


@dataclass(frozen=True)
class AgentEvent:
    run_id: str
    seq: int
    ts: str
    type: str
    task_id: str = ""
    state_version: int = 0
    payload: dict = field(default_factory=dict)


def invalidate_plan(plan: ExecutionPlan, reason: str) -> ExecutionPlan:
    return replace(plan, status="invalidated", invalidated_by=reason)
