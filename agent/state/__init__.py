"""集成协议层：不可变 TaskState + CAS 提交 + 计划版本。"""

from agent.state.protocol import (
    AgentEvent,
    ConstraintSlot,
    DecisionContext,
    ExecutionPlan,
    ExecutionResult,
    FactSlot,
    SupersededRecord,
    TaskState,
    invalidate_plan,
    now_iso,
)
from agent.state.store import MAX_HISTORY, StateConflict, TaskStateStore

__all__ = [
    "AgentEvent",
    "ConstraintSlot",
    "DecisionContext",
    "ExecutionPlan",
    "ExecutionResult",
    "FactSlot",
    "MAX_HISTORY",
    "StateConflict",
    "SupersededRecord",
    "TaskState",
    "TaskStateStore",
    "invalidate_plan",
    "now_iso",
]
