"""TaskState 的版本化存储：CAS 提交 + 计划失效检查 + 事件流。"""

from __future__ import annotations

import threading
from dataclasses import replace

from agent.state.protocol import (
    AgentEvent,
    ConstraintSlot,
    ExecutionPlan,
    FactSlot,
    TaskState,
    invalidate_plan,
    now_iso,
)

MAX_HISTORY = 50


class StateConflict(RuntimeError):
    """CAS 失败：调用方读到的版本已经不是最新。"""

    def __init__(self, task_id: str, expected: int, current: int) -> None:
        super().__init__(
            f"状态冲突：task={task_id} 期望 v{expected}，实际 v{current}"
        )
        self.task_id = task_id
        self.expected = expected
        self.current = current


class TaskStateStore:
    """单进程内的状态仓库。多机一致性不在本层解决（见协议文档限制）。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._states: dict[str, TaskState] = {}
        self._history: dict[str, list[TaskState]] = {}
        self._events: list[AgentEvent] = []
        self._seq = 0

    # —— 读 ——
    def load(self, task_id: str) -> TaskState:
        with self._lock:
            state = self._states.get(task_id)
            if state is None:
                raise KeyError(f"未知 task_id: {task_id}")
            return state

    def exists(self, task_id: str) -> bool:
        with self._lock:
            return task_id in self._states

    def history(self, task_id: str) -> list[TaskState]:
        with self._lock:
            return list(self._history.get(task_id, ()))

    def at_version(self, task_id: str, version: int) -> TaskState | None:
        with self._lock:
            for state in self._history.get(task_id, ()):
                if state.version == version:
                    return state
        return None

    def events(self, *, run_id: str = "") -> list[AgentEvent]:
        with self._lock:
            if not run_id:
                return list(self._events)
            return [event for event in self._events if event.run_id == run_id]

    # —— 写 ——
    def create(
        self,
        task_id: str,
        goal: str,
        *,
        facts: tuple[FactSlot, ...] = (),
        constraints: tuple[ConstraintSlot, ...] = (),
        updated_by: str = "init",
        reason: str = "created",
    ) -> TaskState:
        with self._lock:
            if task_id in self._states:
                raise ValueError(f"task 已存在: {task_id}")
            state = TaskState(
                task_id=task_id,
                version=1,
                parent_version=0,
                goal=goal,
                facts=facts,
                constraints=constraints,
                updated_by=updated_by,
                reason=reason,
                updated_at=now_iso(),
            )
            self._states[task_id] = state
            self._history[task_id] = [state]
            self._emit("state.updated", state, {"reason": reason, "initial": True})
            return state

    def commit(self, state: TaskState, *, expected_version: int) -> TaskState:
        """CAS 提交：版本不匹配就拒绝，且不写入任何部分状态。"""
        with self._lock:
            current = self._states.get(state.task_id)
            if current is None:
                raise KeyError(f"未知 task_id: {state.task_id}")
            if current.version != expected_version:
                self._emit(
                    "state.conflict",
                    current,
                    {"expected": expected_version, "actual": current.version},
                )
                raise StateConflict(state.task_id, expected_version, current.version)
            if state.version != expected_version + 1:
                raise ValueError(
                    f"提交版本必须为 v{expected_version + 1}，实际 v{state.version}"
                )
            if state.parent_version != expected_version:
                raise ValueError("parent_version 与 expected_version 不一致")
            self._states[state.task_id] = state
            history = self._history.setdefault(state.task_id, [])
            history.append(state)
            if len(history) > MAX_HISTORY:
                del history[: len(history) - MAX_HISTORY]
            self._emit(
                "state.updated",
                state,
                {"reason": state.reason, "updated_by": state.updated_by},
            )
            return state

    # —— 计划失效 ——
    def validate_plan(self, plan: ExecutionPlan, task_id: str) -> ExecutionPlan:
        """依赖的事实或约束变了，计划就失效；不靠模型重读聊天记录。"""
        with self._lock:
            current = self.load(task_id)
            if plan.status in ("invalidated", "completed", "superseded"):
                return plan
            base = self.at_version(task_id, plan.task_state_version)
            if base is None:
                return invalidate_plan(plan, f"unknown_version:{plan.task_state_version}")

            now_facts = current.active_facts()
            then_facts = base.active_facts()
            for slot_id in plan.dependencies:
                if then_facts.get(slot_id) != now_facts.get(slot_id):
                    return invalidate_plan(plan, f"fact_changed:{slot_id}")

            keys = {slot_id.split("@")[0] for slot_id in plan.dependencies}
            then_cons = {
                item for item in base.constraint_tuples() if item[0] in keys
            }
            now_cons = {
                item for item in current.constraint_tuples() if item[0] in keys
            }
            if then_cons != now_cons:
                return invalidate_plan(plan, "constraint_changed")
            return replace(plan)

    # —— 事件 ——
    def _emit(self, type_: str, state: TaskState, payload: dict) -> AgentEvent:
        self._seq += 1
        event = AgentEvent(
            run_id=state.task_id,
            seq=self._seq,
            ts=now_iso(),
            type=type_,
            task_id=state.task_id,
            state_version=state.version,
            payload=dict(payload),
        )
        self._events.append(event)
        if len(self._events) > 2000:
            del self._events[: len(self._events) - 2000]
        return event
